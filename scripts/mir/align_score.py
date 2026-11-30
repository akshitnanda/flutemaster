import json
import math
import os
import numba
import numpy as np
from scipy.ndimage import median_filter

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
MANIFEST_PATH = os.path.join(ROOT, "data", "mir-validation", "manifest.json")
SCORES_DIR = os.path.join(ROOT, "data", "mir-validation", "scores")
FEAT_DIR = os.path.join(ROOT, "data", "mir-validation", "features")
ALIGN_DIR = os.path.join(ROOT, "data", "mir-validation", "aligned")

SWARA_SEMI = {
    "S": 0, "Rk": 1, "R": 2, "Gk": 3, "G": 4, "M": 5,
    "Mt": 6, "P": 7, "Dk": 8, "D": 9, "Nk": 10, "N": 11,
}


def note_semi_rel(note):
    return float(SWARA_SEMI[note[0]] + (note[1] - 1) * 12)


@numba.njit(cache=True)
def _semi_markov_viterbi_numba(
    targets,
    nom_durs,
    breath_after,
    audio_semi,
    audio_voiced,
    onset_norm,
    min_q_frames,
    gap_cap,
    max_d_cap,
):
    """
    Minimum-dwell Semi-Markov Viterbi forced alignment of M notes over T 50Hz frames.
    - Free start s0 across audio [0..T)
    - Free end t_end across audio [0..T)
    - Explicit O(T) rest/gap state after notes with breath_after[i-1] == 1
    - Uses pitch-cost prefix sums for O(1) segment evaluation
    Returns (total_cost, seg_starts, seg_ends).
    """
    M = len(targets)
    T = len(audio_semi)
    INF = 1e12

    # Prefix sums of frame costs per note: pref[i, t] = cost on audio[0..t)
    pref = np.zeros((M, T + 1), dtype=np.float64)
    for i in range(M):
        ti = targets[i]
        acc = 0.0
        for t in range(T):
            if audio_voiced[t]:
                d = abs(audio_semi[t] - ti)
                if d > 5.0:
                    d = 5.0
                c = (d ** 1.35) - 0.12  # Slight reward on accurate voiced match
            else:
                c = 2.40  # Strong penalty for mapping a note onto unvoiced/silent audio
            acc += c
            pref[i, t + 1] = acc

    dp_end = np.full((M, T + 1), INF, dtype=np.float64)
    back_start = np.full((M, T + 1), -1, dtype=np.int32)
    prev_end_at_start = np.full((M, T + 1), -1, dtype=np.int32)

    avail = np.zeros(T + 1, dtype=np.float64)
    avail_src_end = np.full(T + 1, -1, dtype=np.int32)

    for i in range(M):
        nom_d = nom_durs[i]
        min_d = max(min_q_frames, int(round(0.35 * nom_d)))
        max_d_floor = 28 if max_d_cap >= 200 else 16
        max_d = max(min_d + 6, min(max_d_cap, max(max_d_floor, int(round(4.5 * nom_d)))))

        if i == 0:
            for s in range(T):
                # Prefer starting on an onset peak if voiced
                avail[s] = -0.35 * onset_norm[s]
                avail_src_end[s] = s
        else:
            has_breath = breath_after[i - 1] == 1
            for s in range(T + 1):
                avail[s] = INF
                avail_src_end[s] = -1

            if not has_breath:
                for s in range(T):
                    if dp_end[i - 1, s] < INF * 0.5:
                        avail[s] = dp_end[i - 1, s] - 0.35 * onset_norm[s]
                        avail_src_end[s] = s
            else:
                # Allow 0..280 frames (up to 5.6s at 50 Hz) of silence/inter-phrase gap via O(T) scan
                best_gap = INF
                best_src = -1
                for s in range(T):
                    if s > 0 and best_gap < INF * 0.5:
                        gap_step = 0.12 if not audio_voiced[s - 1] else 2.00
                        best_gap = best_gap + gap_step
                        if s - best_src > gap_cap:
                            best_gap = INF
                            best_src = -1
                    if dp_end[i - 1, s] < best_gap:
                        best_gap = dp_end[i - 1, s]
                        best_src = s
                    if best_gap < INF * 0.5:
                        avail[s] = best_gap - 0.35 * onset_norm[s]
                        avail_src_end[s] = best_src

        prev_end_at_start[i] = avail_src_end
        p_row = pref[i]

        for t in range(min_d, T + 1):
            s_lo = max(0, t - max_d)
            s_hi = t - min_d + 1
            best_c = INF
            best_s = -1
            for s in range(s_lo, s_hi):
                base = avail[s]
                if base >= INF * 0.5:
                    continue
                d = t - s
                log_r = abs(math.log(d / max(2.0, nom_d)))
                dur_reg = 0.16 * (log_r ** 1.5)
                cand = base + (p_row[t] - p_row[s]) + dur_reg
                if cand < best_c:
                    best_c = cand
                    best_s = s
            dp_end[i, t] = best_c
            back_start[i, t] = best_s

    best_total = INF
    best_t_end = -1
    for t in range(min(T, M * min_q_frames), T + 1):
        if dp_end[M - 1, t] < best_total:
            best_total = dp_end[M - 1, t]
            best_t_end = t

    if best_t_end < 0 or best_total >= INF * 0.5:
        return INF, np.empty(0, dtype=np.int32), np.empty(0, dtype=np.int32)

    seg_starts = np.empty(M, dtype=np.int32)
    seg_ends = np.empty(M, dtype=np.int32)
    cur_t = best_t_end
    for i in range(M - 1, -1, -1):
        s = back_start[i, cur_t]
        if s < 0:
            return INF, np.empty(0, dtype=np.int32), np.empty(0, dtype=np.int32)
        seg_starts[i] = s
        seg_ends[i] = cur_t
        if i > 0:
            cur_t = prev_end_at_start[i, s]
            if cur_t < 0:
                return INF, np.empty(0, dtype=np.int32), np.empty(0, dtype=np.int32)

    return best_total, seg_starts, seg_ends


def align_slice_semi_markov(
    f0_semi: np.ndarray,
    voiced_arr: np.ndarray,
    odf_arr: np.ndarray,
    vocal_onsets: np.ndarray,
    notes: list,
    bpm: float,
    oct_shift: float,
    t_lo: int,
    t_hi: int,
    fps: float = 50.0,
):
    sub_semi = np.nan_to_num(f0_semi[t_lo:t_hi], nan=0.0)
    sub_voiced = voiced_arr[t_lo:t_hi]
    sub_odf = odf_arr[t_lo:t_hi]
    T = len(sub_semi)
    M = len(notes)
    if T < int(round(1.2 * fps)) or M < 8:
        return None

    dt = 1.0 / fps
    spb = 60.0 / max(45.0, bpm)
    max_d_cap = 220 if fps >= 45.0 else 115
    gap_cap = 280 if fps >= 45.0 else 150
    min_q_frames = max(2, int(round(0.125 * spb * fps)))
    targets = np.array([note_semi_rel(n) + oct_shift for n in notes], dtype=np.float64)
    nom_durs = np.array([max(float(min_q_frames), float(n[3]) * spb * fps) for n in notes], dtype=np.float64)
    breath_after = np.array([int(n[5]) for n in notes], dtype=np.int32)

    if np.sum(nom_durs) > T * 1.45:
        return None

    onset_norm = sub_odf / (np.max(sub_odf) + 1e-8)

    total_cost, seg_starts, seg_ends = _semi_markov_viterbi_numba(
        targets, nom_durs, breath_after, sub_semi, sub_voiced, onset_norm, min_q_frames, gap_cap, max_d_cap
    )
    if len(seg_starts) != M:
        return None

    intervals_sec = []
    hits_50c = 0
    hits_fold_50c = 0
    total_voiced = 0
    voiced_notes = 0
    abs_errs = []

    for i in range(M):
        at0 = int(seg_starts[i])
        at1 = int(seg_ends[i])
        end_trim = at1
        while end_trim - at0 > 2 and not sub_voiced[end_trim - 1]:
            end_trim -= 1
        t0_sec = (t_lo + at0) * dt
        t1_sec = (t_lo + end_trim) * dt
        intervals_sec.append((t0_sec, t1_sec))

        v_mask = sub_voiced[at0:end_trim]
        v_cnt = int(np.sum(v_mask))
        if v_cnt >= (2 if fps >= 45.0 else 1):
            voiced_notes += 1
        if v_cnt > 0:
            rel = sub_semi[at0:end_trim][v_mask]
            errs = np.abs(rel - targets[i])
            fold_errs = np.abs(((rel - targets[i] + 6.0) % 12.0) - 6.0)
            abs_errs.extend(errs.tolist())
            hits_50c += int(np.sum(errs <= 0.50))
            hits_fold_50c += int(np.sum(fold_errs <= 0.50))
            total_voiced += int(len(errs))

    voiced_note_frac = voiced_notes / max(1, M)
    min_vf = 36 if fps >= 45.0 else 18
    if voiced_note_frac < 0.75 or total_voiced < min_vf:
        return None

    rpa_50c = hits_50c / total_voiced
    fold_rpa_50c = hits_fold_50c / total_voiced
    mean_err = float(np.mean(abs_errs))
    actual_span = intervals_sec[-1][1] - intervals_sec[0][0]
    nom_span = float(np.sum(nom_durs)) * dt
    span_ratio = actual_span / max(0.5, nom_span)
    if span_ratio < 0.65 or span_ratio > 1.55:
        return None

    onset_hits = 0
    if len(vocal_onsets) > 0:
        for t0_s, _ in intervals_sec:
            if np.min(np.abs(vocal_onsets - t0_s)) <= 0.055:
                onset_hits += 1
    onset_rate = onset_hits / len(intervals_sec)

    active_span_sec = max(4.0, T * dt)
    cov_frac = min(1.0, actual_span / min(28.0, active_span_sec * 0.85))
    score = 1.45 * rpa_50c + 0.18 * cov_frac + 0.12 * onset_rate - 0.16 * mean_err - 0.12 * abs(math.log2(span_ratio))

    return {
        "score": float(score),
        "rpa50c": float(rpa_50c),
        "octaveFoldedRpa50c": float(fold_rpa_50c),
        "voicedNoteFrac": float(voiced_note_frac),
        "meanSemiErr": float(mean_err),
        "onsetHitRate": float(onset_rate),
        "spanRatio": float(span_ratio),
        "startSec": float(intervals_sec[0][0]),
        "endSec": float(intervals_sec[-1][1]),
        "octShift": float(oct_shift),
        "intervalsSec": intervals_sec,
    }


def make_time_to_beat_fn(beats_sec: np.ndarray, fallback_bpm: float):
    if len(beats_sec) < 4:
        spb = 60.0 / max(45.0, fallback_bpm)
        return lambda t: t / spb, lambda b: b * spb
    beat_indices = np.arange(len(beats_sec), dtype=np.float64)
    med_ibi = float(np.median(np.diff(beats_sec)))

    def t2b(t: float) -> float:
        if t <= beats_sec[0]:
            return float((t - beats_sec[0]) / med_ibi)
        if t >= beats_sec[-1]:
            return float(beat_indices[-1] + (t - beats_sec[-1]) / med_ibi)
        return float(np.interp(t, beats_sec, beat_indices))

    def b2t(b: float) -> float:
        if b <= 0.0:
            return float(beats_sec[0] + b * med_ibi)
        if b >= beat_indices[-1]:
            return float(beats_sec[-1] + (b - beat_indices[-1]) * med_ibi)
        return float(np.interp(b, beat_indices, beats_sec))

    return t2b, b2t


def snap_end_to_phrase(notes: list, s0: int, s1_raw: int) -> int:
    s1 = min(len(notes), max(s0 + 12, s1_raw))
    best_k = None
    best_dist = 999
    lo = max(s0 + 12, s1 - 6)
    hi = min(len(notes), s1 + 6)
    for k in range(lo, hi + 1):
        if k == len(notes) or notes[k - 1][5] == 1:
            d = abs(k - s1)
            if d < best_dist:
                best_dist = d
                best_k = k
    return best_k if best_k is not None else s1


def vibrato_smooth_semi(f0_semi: np.ndarray, voiced_mask: np.ndarray, win_frames: int) -> np.ndarray:
    """Apply median smoothing strictly inside contiguous voiced runs without bleeding across silence."""
    out = f0_semi.copy()
    i = 0
    n = len(voiced_mask)
    while i < n:
        if voiced_mask[i]:
            j = i
            while j < n and voiced_mask[j]:
                j += 1
            if j - i >= 5:
                w = min(win_frames, (j - i) if (j - i) % 2 == 1 else (j - i - 1))
                if w >= 3:
                    out[i:j] = median_filter(f0_semi[i:j], size=w, mode="nearest")
            i = j
        else:
            i += 1
    return out


def extract_candidate_score_slices(score_data: dict, est_bpm: float, active_vocal_sec: float):
    notes = score_data["notes"]
    starts = [0]
    for sec in score_data.get("sections", []):
        sb = sec[2]
        idx = next((i for i, n in enumerate(notes) if n[2] >= sb - 0.05), None)
        if idx is not None and idx not in starts and idx < len(notes) - 10:
            starts.append(idx)

    for i, n in enumerate(notes[:-11]):
        if n[5] == 1 and (i + 1) not in starts:
            starts.append(i + 1)

    if active_vocal_sec > 35.0:
        slices = []
        for span_sec in (10.0, 16.0, 26.0, 38.0):
            b_lim = notes[0][2] + (span_sec * est_bpm) / 60.0
            s1 = 0
            while s1 < len(notes) and notes[s1][2] < b_lim:
                s1 += 1
            if s1 >= 12:
                slices.append((0, snap_end_to_phrase(notes, 0, s1)))

        secs = score_data.get("sections", [])
        if secs:
            mukhda_end_idx = next((i for i, n in enumerate(notes) if n[2] >= secs[0][3] - 0.05), len(notes))
            if 12 <= mukhda_end_idx <= 80:
                slices.append((0, mukhda_end_idx))

        other_starts = [s for s in starts if s > 0]
        if len(other_starts) > 5:
            pick = []
            step = (len(other_starts) - 1) / 4.0
            for k in range(5):
                cand = other_starts[min(len(other_starts) - 1, int(round(k * step)))]
                if cand not in pick:
                    pick.append(cand)
            other_starts = pick

        for s0 in other_starts[:5]:
            b0 = notes[s0][2]
            for span_sec in (12.0, 24.0):
                b_lim = b0 + (span_sec * est_bpm) / 60.0
                s1 = s0
                while s1 < len(notes) and notes[s1][2] < b_lim:
                    s1 += 1
                if s1 - s0 >= 12:
                    slices.append((s0, snap_end_to_phrase(notes, s0, s1)))
        return sorted(set(slices))[:18]

    if len(starts) > 10:
        pick = [starts[0]]
        step = (len(starts) - 1) / 9.0
        for k in range(1, 10):
            cand = starts[min(len(starts) - 1, int(round(k * step)))]
            if cand not in pick:
                pick.append(cand)
        starts = pick

    target_spans = sorted(
        set(round(max(4.0, min(active_vocal_sec * f, s)), 1) for f, s in ((0.90, 12.0), (0.95, 22.0)))
    )

    slices = []
    for s0 in starts[:10]:
        b0 = notes[s0][2]
        for span_sec in target_spans:
            b_lim = b0 + (span_sec * est_bpm) / 60.0
            s1 = s0
            while s1 < len(notes) and notes[s1][2] < b_lim:
                s1 += 1
            if s1 - s0 >= 12 or (active_vocal_sec < 6.0 and s1 - s0 >= 8):
                slices.append((s0, min(len(notes), s1)))

    return sorted(set(slices))[:18]


def align_song(sid: str):
    score_path = os.path.join(SCORES_DIR, f"{sid}.json")
    feat_npz = os.path.join(FEAT_DIR, f"{sid}.npz")
    feat_json = os.path.join(FEAT_DIR, f"{sid}_summary.json")
    if not os.path.exists(score_path) or not os.path.exists(feat_npz):
        return None

    score_data = json.load(open(score_path, encoding="utf-8"))
    summary = json.load(open(feat_json, encoding="utf-8"))
    z = np.load(feat_npz)

    f0_hz = z["f0_hz"]
    f0_conf = z["f0_conf"]
    vocal_rms = z["vocal_rms"]
    vocal_odf = z["vocal_odf"]
    beats_sec = z["beats_sec"]
    downbeats_sec = z["downbeats_sec"]
    vocal_onset_times = z["vocal_onset_times"]

    est_bpm = float(summary["estBpm"])
    est_tala = summary["estTala"]
    beats_per_bar = 6 if est_tala == "dadra" else 7 if est_tala == "rupak" else 8
    while est_bpm > 136.0 and len(beats_sec) >= 10:
        est_bpm *= 0.5
        beats_sec = beats_sec[::2]

    n50 = len(f0_hz) // 2
    c_even = f0_conf[: 2 * n50 : 2]
    c_odd = f0_conf[1 : 2 * n50 : 2]
    f0_50 = np.where(c_odd > c_even, f0_hz[1 : 2 * n50 : 2], f0_hz[: 2 * n50 : 2])
    conf_50 = np.maximum(c_even, c_odd)
    rms_50 = np.maximum(vocal_rms[: 2 * n50 : 2], vocal_rms[1 : 2 * n50 : 2])
    odf_50 = np.maximum(vocal_odf[: 2 * n50 : 2], vocal_odf[1 : 2 * n50 : 2])

    voiced_50 = (conf_50 >= 0.50) & (rms_50 >= 0.045) & (f0_50 > 60.0)
    voiced_idxs = np.where(voiced_50)[0]
    if len(voiced_idxs) < 60:
        return {"id": sid, "status": "no_voiced_vocals"}

    t_lo_50 = max(0, int(voiced_idxs[0]) - 10)
    t_hi_50 = min(n50, int(voiced_idxs[-1]) + 20)
    active_vocal_sec = (t_hi_50 - t_lo_50) * 0.02

    # Build 25 Hz arrays for Stage 1 fast global search
    n25 = n50 // 2
    v_even = voiced_50[: 2 * n25 : 2]
    v_odd = voiced_50[1 : 2 * n25 : 2]
    c50_even = conf_50[: 2 * n25 : 2]
    c50_odd = conf_50[1 : 2 * n25 : 2]
    f0_25 = np.where((c50_odd > c50_even) & v_odd, f0_50[1 : 2 * n25 : 2], np.where(v_even, f0_50[: 2 * n25 : 2], f0_50[1 : 2 * n25 : 2]))
    voiced_25 = v_even | v_odd
    odf_25 = np.maximum(odf_50[: 2 * n25 : 2], odf_50[1 : 2 * n25 : 2])
    t_lo_25 = t_lo_50 // 2
    t_hi_25 = min(n25, (t_hi_50 + 1) // 2)

    tonic_cands = summary.get("tonicCandidates") or [
        {"hz": float(summary["concertSaHz"]), "centsOff": summary["concertSaCentsOffset"], "label": summary["tonicLabel"]}
    ]
    notes_all = score_data["notes"]
    slices = extract_candidate_score_slices(score_data, est_bpm, active_vocal_sec)

    coarse_cands = []
    med_score_semi = float(np.median([note_semi_rel(n) for n in notes_all[: min(40, len(notes_all))]]))

    # Stage 1: 25 Hz global Semi-Markov scan with vibrato smoothing and duet-aware 3-octave search
    for tc in tonic_cands:
        sa_hz = float(tc["hz"])
        with np.errstate(divide="ignore", invalid="ignore"):
            f0_semi_25 = np.where(voiced_25, 12.0 * np.log2(np.maximum(1.0, f0_25) / sa_hz), np.nan)
        f0_semi_25_vib = vibrato_smooth_semi(f0_semi_25, voiced_25, 5)
        p25_semi, p50_semi, p75_semi = np.nanpercentile(f0_semi_25[voiced_25], [25, 50, 75])
        c_oct = round((p50_semi - med_score_semi) / 12.0) * 12.0
        oct_set = {
            round((p25_semi - med_score_semi) / 12.0) * 12.0,
            c_oct,
            round((p75_semi - med_score_semi) / 12.0) * 12.0,
            c_oct - 12.0,
            c_oct + 12.0,
        }
        oct_candidates = sorted(oct_set)

        for s0, s1 in slices:
            sub_notes = notes_all[s0:s1]
            for oct_sh in oct_candidates:
                res = align_slice_semi_markov(
                    f0_semi_25_vib, voiced_25, odf_25, vocal_onset_times, sub_notes, est_bpm, oct_sh, t_lo_25, t_hi_25, fps=25.0
                )
                if not res:
                    continue
                adj_score = res["score"] + (0.06 if s0 == 0 else 0.0) + (0.02 if tc == tonic_cands[0] else 0.0)
                coarse_cands.append({
                    **res,
                    "adjScore": float(adj_score),
                    "noteRange": [s0, s1],
                    "subNotes": sub_notes,
                    "tonicCand": tc,
                })

    coarse_cands.sort(key=lambda c: -c["adjScore"])
    top_coarse = []
    seen_keys = set()
    for c in coarse_cands:
        key = (round(float(c["tonicCand"]["hz"]), 1), c["octShift"], tuple(c["noteRange"]))
        if key not in seen_keys:
            seen_keys.add(key)
            top_coarse.append(c)
        if len(top_coarse) >= 3:
            break

    # Stage 2: 50 Hz local polish over top-3 coarse candidates with 180ms vibrato smoothing
    best = None
    best_win_lo = t_lo_50
    best_win_hi = t_hi_50
    for c in top_coarse:
        sa_hz = float(c["tonicCand"]["hz"])
        w_lo = max(t_lo_50, int(round((c["startSec"] - 3.0) * 50.0)))
        w_hi = min(t_hi_50, int(round((c["endSec"] + 3.0) * 50.0)))
        with np.errstate(divide="ignore", invalid="ignore"):
            f0_semi_50 = np.where(voiced_50, 12.0 * np.log2(np.maximum(1.0, f0_50) / sa_hz), np.nan)
        f0_semi_50_vib = vibrato_smooth_semi(f0_semi_50, voiced_50, 9)
        fine_res = align_slice_semi_markov(
            f0_semi_50_vib, voiced_50, odf_50, vocal_onset_times, c["subNotes"], est_bpm, c["octShift"], w_lo, w_hi, fps=50.0
        )
        cand_final = (
            {
                **c,
                **fine_res,
                "adjScore": float(fine_res["score"] + (0.06 if c["noteRange"][0] == 0 else 0.0) + (0.02 if c["tonicCand"] == tonic_cands[0] else 0.0)),
            }
            if fine_res
            else c
        )
        if best is None or cand_final["adjScore"] > best["adjScore"]:
            best = cand_final
            best_win_lo = w_lo
            best_win_hi = w_hi

    if best is not None:
        # 2-pass micro-tonic polish (±45 cents) at 50 Hz
        pitch_names = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
        sa_hz_best = float(best["tonicCand"]["hz"])
        with np.errstate(divide="ignore", invalid="ignore"):
            semi_best = np.where(voiced_50, 12.0 * np.log2(np.maximum(1.0, f0_50) / sa_hz_best), np.nan)
        res_list = []
        for n_note, (t0_s, t1_s) in zip(best["subNotes"], best["intervalsSec"]):
            k0 = max(0, int(round(t0_s * 50.0)))
            k1 = min(len(semi_best), int(round(t1_s * 50.0)))
            if k1 <= k0:
                continue
            t_val = note_semi_rel(n_note) + best["octShift"]
            vm = voiced_50[k0:k1] & np.isfinite(semi_best[k0:k1])
            if np.any(vm):
                res_list.extend((semi_best[k0:k1][vm] - t_val).tolist())
        if len(res_list) >= 24:
            delta_semi = float(np.clip(np.median(res_list), -0.45, 0.45))
            if abs(delta_semi) >= 0.04:
                sa_hz_ref = round(sa_hz_best * (2.0 ** (delta_semi / 12.0)), 2)
                with np.errstate(divide="ignore", invalid="ignore"):
                    semi_ref = np.where(voiced_50, 12.0 * np.log2(np.maximum(1.0, f0_50) / sa_hz_ref), np.nan)
                semi_ref_vib = vibrato_smooth_semi(semi_ref, voiced_50, 9)
                ref_res = align_slice_semi_markov(
                    semi_ref_vib, voiced_50, odf_50, vocal_onset_times, best["subNotes"], est_bpm, best["octShift"], best_win_lo, best_win_hi, fps=50.0
                )
                if ref_res and ref_res["rpa50c"] >= best["rpa50c"]:
                    cents_total = 1200.0 * math.log2(sa_hz_ref / 261.625565)
                    nearest_semi_abs = round(cents_total / 100.0)
                    cents_off_ref = round(cents_total - nearest_semi_abs * 100.0, 1)
                    p_name = pitch_names[nearest_semi_abs % 12]
                    best = {
                        **best,
                        **ref_res,
                        "tonicCand": {
                            "hz": sa_hz_ref,
                            "centsOff": cents_off_ref,
                            "label": f"{p_name} {cents_off_ref:+.0f}c",
                        },
                    }

    if not best:
        print(f"[FAIL] {sid} alignment failed", flush=True)
        os.makedirs(ALIGN_DIR, exist_ok=True)
        with open(os.path.join(ALIGN_DIR, f"{sid}.json"), "w", encoding="utf-8") as f:
            json.dump({"id": sid, "group": score_data["group"], "status": "align_failed"}, f, indent=2)
        return {"id": sid, "status": "align_failed"}

    t2b, b2t = make_time_to_beat_fn(beats_sec, est_bpm)
    sub_notes = best["subNotes"]
    intervals = best["intervalsSec"]

    # Non-cumulative onset quantization directly onto 0.125-beat percussion grid
    raw_onsets_b = [t2b(t0) for t0, _ in intervals]
    base_anchor = round(raw_onsets_b[0] * 8.0) / 8.0
    anchor_beat = base_anchor
    best_grid_err = float("inf")
    for phi in (-0.0625, -0.0417, -0.0208, 0.0, 0.0208, 0.0417, 0.0625):
        cand_anchor = base_anchor + phi
        grid_err = sum(
            ((rb - cand_anchor) - round((rb - cand_anchor) * 8.0) / 8.0) ** 2
            for rb in raw_onsets_b
        )
        if grid_err < best_grid_err:
            best_grid_err = grid_err
            anchor_beat = cand_anchor

    st_grid = []
    for idx, rb in enumerate(raw_onsets_b):
        sq = max(0.0, round((rb - anchor_beat) * 8.0) / 8.0)
        if idx > 0 and sq < st_grid[-1] + 0.125:
            sq = st_grid[-1] + 0.125
        st_grid.append(sq)

    aligned_notes = []
    for idx, ((t0, t1), orig_n) in enumerate(zip(intervals, sub_notes)):
        st_q = st_grid[idx]
        raw_end_b = t2b(t1) - anchor_beat
        end_q = round(raw_end_b * 8.0) / 8.0
        dur_q = max(0.125, round((end_q - st_q) * 8.0) / 8.0)
        if idx + 1 < len(st_grid):
            max_dur = max(0.125, st_grid[idx + 1] - st_q)
            if dur_q > max_dur:
                dur_q = max_dur
            # Close micro-gap <= 0.125 beats inside connected syllable chains
            elif orig_n[5] == 0 and abs((st_grid[idx + 1] - (st_q + dur_q)) - 0.125) < 1e-6:
                dur_q = st_grid[idx + 1] - st_q

        q_t0 = b2t(anchor_beat + st_q)
        q_t1 = b2t(anchor_beat + st_q + dur_q)

        aligned_notes.append({
            "origIdx": best["noteRange"][0] + idx,
            "swara": orig_n[0],
            "octave": orig_n[1],
            "lyric": orig_n[4],
            "breathAfter": orig_n[5],
            "rawOnsetSec": round(t0, 4),
            "rawOffsetSec": round(t1, 4),
            "quantizedOnsetSec": round(q_t0, 4),
            "quantizedOffsetSec": round(q_t1, 4),
            "startBeat": round(st_q, 3),
            "durationBeats": round(dur_q, 3),
        })
    prev_end_b = aligned_notes[-1]["startBeat"] + aligned_notes[-1]["durationBeats"]

    pickup_beats = 0.0
    sam_lock_err_beats = None
    if len(downbeats_sec) > 0:
        downbeat_beats = [t2b(db) - anchor_beat for db in downbeats_sec]
        phases = [((db % beats_per_bar) + beats_per_bar) % beats_per_bar for db in downbeat_beats]
        ang = np.mean(np.exp(1j * 2.0 * np.pi * np.array(phases) / beats_per_bar))
        resultant_r = float(abs(ang))
        mean_phase = ((np.angle(ang) * beats_per_bar / (2.0 * np.pi)) % beats_per_bar)
        pickup_beats = round(mean_phase * 8.0) / 8.0
        if abs(pickup_beats - beats_per_bar) < 0.01:
            pickup_beats = 0.0
        note_beats = np.array([n["startBeat"] for n in aligned_notes], dtype=np.float64)
        errs = [float(np.min(np.abs(note_beats - db))) for db in downbeat_beats if -0.5 <= db <= prev_end_b + 0.5]
        if not errs and len(downbeats_sec) >= 3 and resultant_r >= 0.70:
            k_lo = int(math.floor((-0.5 - pickup_beats) / beats_per_bar))
            k_hi = int(math.ceil((prev_end_b + 0.5 - pickup_beats) / beats_per_bar))
            lattice = [
                k * beats_per_bar + pickup_beats
                for k in range(k_lo, k_hi + 1)
                if -0.5 <= k * beats_per_bar + pickup_beats <= prev_end_b + 0.5
            ]
            if lattice:
                errs = [float(np.min(np.abs(note_beats - sb))) for sb in lattice]
        sam_lock_err_beats = round(min(errs), 3) if errs else None

    win_beats = [b for b in beats_sec if best["startSec"] - 0.5 <= b <= best["endSec"] + 0.5]
    local_bpm = est_bpm
    if len(win_beats) >= 5:
        wb_ibis = np.diff(win_beats)
        wb_med = float(np.median(wb_ibis))
        wb_inl = wb_ibis[np.abs(wb_ibis - wb_med) <= 0.12 * wb_med]
        if len(wb_inl) >= 4:
            local_bpm = 60.0 / float(np.mean(wb_inl))
    while local_bpm > 1.35 * est_bpm:
        local_bpm *= 0.5
    while local_bpm < 0.70 * est_bpm:
        local_bpm *= 2.0
    while local_bpm > 138.0:
        local_bpm *= 0.5

    tc = best["tonicCand"]
    oct_suspect = (best["octaveFoldedRpa50c"] - best["rpa50c"]) >= 0.12
    out = {
        "id": sid,
        "group": score_data["group"],
        "status": "ok",
        "recoveredBpm": int(round(local_bpm)),
        "rawLocalBpm": round(local_bpm, 2),
        "estTala": est_tala,
        "beatsPerBar": beats_per_bar,
        "pickupBeats": pickup_beats,
        "samLockErrBeats": sam_lock_err_beats,
        "concertSaHz": tc["hz"],
        "concertSaCentsOffset": tc["centsOff"],
        "tonicLabel": tc["label"],
        "octShift": best["octShift"],
        "noteRange": best["noteRange"],
        "windowSec": [round(aligned_notes[0]["quantizedOnsetSec"], 3), round(aligned_notes[-1]["quantizedOffsetSec"], 3)],
        "rpa50c": round(best["rpa50c"], 4),
        "octaveFoldedRpa50c": round(best["octaveFoldedRpa50c"], 4),
        "voicedNoteFrac": round(best["voicedNoteFrac"], 4),
        "octaveMismatchSuspect": bool(oct_suspect),
        "meanSemiErr": round(best["meanSemiErr"], 3),
        "alignedNotes": aligned_notes,
        "totalAlignedBeats": round(math.ceil(prev_end_b / beats_per_bar) * beats_per_bar, 2),
    }
    os.makedirs(ALIGN_DIR, exist_ok=True)
    with open(os.path.join(ALIGN_DIR, f"{sid}.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)

    flag = " [OCT_MISMATCH]" if oct_suspect else ""
    print(
        f"[ALIGN] {sid:38s} | {out['recoveredBpm']:3d} BPM {est_tala:7s} pb={pickup_beats:4.2f} | "
        f"tonic={tc['label']:8s} | win={out['windowSec']} notes={best['noteRange']} | "
        f"RPA={out['rpa50c']*100:4.1f}% (fold={out['octaveFoldedRpa50c']*100:4.1f}%){flag}",
        flush=True,
    )
    return out


def main():
    manifest = json.load(open(MANIFEST_PATH, encoding="utf-8"))
    for sid, info in manifest.items():
        if info.get("status") == "ok":
            align_song(sid)


if __name__ == "__main__":
    main()
