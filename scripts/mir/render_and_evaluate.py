import json
import os
import numpy as np
import soundfile as sf
from scipy.ndimage import median_filter

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
MANIFEST_PATH = os.path.join(ROOT, "data", "mir-validation", "manifest.json")
SCORES_DIR = os.path.join(ROOT, "data", "mir-validation", "scores")
STEMS_DIR = os.path.join(ROOT, "data", "mir-validation", "stems")
FEAT_DIR = os.path.join(ROOT, "data", "mir-validation", "features")
ALIGN_DIR = os.path.join(ROOT, "data", "mir-validation", "aligned")
RENDER_DIR = os.path.join(ROOT, "data", "mir-validation", "renders")
REPORT_JSON = os.path.join(ROOT, "data", "mir-validation", "validation_report.json")
REPORT_MD = os.path.join(ROOT, "data", "mir-validation", "mir_validation_report.md")

SWARA_SEMI = {
    "S": 0, "Rk": 1, "R": 2, "Gk": 3, "G": 4, "M": 5,
    "Mt": 6, "P": 7, "Dk": 8, "D": 9, "Nk": 10, "N": 11,
}


def synth_bansuri_notes(aligned_notes, concert_sa_hz, oct_shift, sr, total_samples):
    """Synthesize additive Bansuri strictly using quantized playback timestamps."""
    buf = np.zeros(total_samples, dtype=np.float64)
    for n in aligned_notes:
        t0 = n["quantizedOnsetSec"]
        t1 = max(t0 + 0.05, n["quantizedOffsetSec"])
        i0 = max(0, int(round(t0 * sr)))
        i1 = min(total_samples, int(round(t1 * sr)))
        if i1 - i0 < 64:
            continue

        semi = SWARA_SEMI[n["swara"]] + (n["octave"] - 1) * 12 + oct_shift
        hz = concert_sa_hz * (2.0 ** (semi / 12.0))
        dur_len = i1 - i0
        t = np.arange(dur_len, dtype=np.float64) / sr

        vib_depth = np.clip((t - 0.09) / 0.14, 0.0, 1.0) * 0.007
        phase = 2.0 * np.pi * hz * t + (2.0 * np.pi * hz / (2.0 * np.pi * 5.2)) * vib_depth * np.sin(2.0 * np.pi * 5.2 * t)
        sig = 0.72 * np.sin(phase) + 0.20 * np.sin(2.0 * phase) + 0.06 * np.sin(3.0 * phase)

        att = min(dur_len // 3, int(0.025 * sr))
        rel = min(dur_len // 3, int(0.035 * sr))
        env = np.ones(dur_len, dtype=np.float64)
        if att > 0:
            env[:att] = np.linspace(0.0, 1.0, att)
        if rel > 0:
            env[-rel:] = np.linspace(1.0, 0.0, rel)
        buf[i0:i1] += 0.38 * sig * env

    peak = np.max(np.abs(buf))
    if peak > 0.85:
        buf *= 0.85 / peak
    return buf


def evaluate_song(sid: str, manifest_entry: dict):
    align_path = os.path.join(ALIGN_DIR, f"{sid}.json")
    score_path = os.path.join(SCORES_DIR, f"{sid}.json")
    feat_npz = os.path.join(FEAT_DIR, f"{sid}.npz")
    voc_path = os.path.join(STEMS_DIR, sid, "vocals.wav")
    drm_path = os.path.join(STEMS_DIR, sid, "drums.wav")
    if not os.path.exists(align_path) or not os.path.exists(voc_path):
        return {"id": sid, "verdict": "FAIL", "reason": "missing_alignment_or_stems"}

    aligned = json.load(open(align_path, encoding="utf-8"))
    if aligned.get("status") != "ok":
        return {"id": sid, "group": aligned.get("group", "validation"), "title": "", "verdict": "FAIL", "reason": aligned.get("status")}
    score = json.load(open(score_path, encoding="utf-8"))
    z = np.load(feat_npz)
    f0_hz = z["f0_hz"]
    f0_conf = z["f0_conf"]
    vocal_rms = z["vocal_rms"]
    vocal_onsets = z["vocal_onset_times"]

    voc_wav, sr = sf.read(voc_path, always_2d=True)
    drm_wav, _ = sf.read(drm_path, always_2d=True)
    voc_mono = np.mean(voc_wav, axis=1)
    drm_mono = np.mean(drm_wav, axis=1)
    n_samples = min(len(voc_mono), len(drm_mono))

    flute_buf = synth_bansuri_notes(
        aligned["alignedNotes"],
        aligned["concertSaHz"],
        aligned["octShift"],
        sr,
        n_samples,
    )

    w0 = max(0, int((aligned["windowSec"][0] - 2.0) * sr))
    w1 = min(n_samples, int((aligned["windowSec"][1] + 2.0) * sr))
    out_dir = os.path.join(RENDER_DIR, sid)
    os.makedirs(out_dir, exist_ok=True)

    stereo_lr = np.column_stack([voc_mono[w0:w1] * 0.9, flute_buf[w0:w1] * 0.9])
    sf.write(os.path.join(out_dir, f"{sid}_stereo_lr.wav"), stereo_lr, sr)

    mix = np.clip(drm_mono[w0:w1] * 0.85 + flute_buf[w0:w1] * 0.75, -0.98, 0.98)
    sf.write(os.path.join(out_dir, f"{sid}_drums_overlay.wav"), np.column_stack([mix, mix]), sr)

    # Unbiased Metric 1: Quantized playback onsets vs independent vocal_onset_times
    onset_errs_ms = []
    bar_signed_errs_ms = []
    for n in aligned["alignedNotes"]:
        if len(vocal_onsets) == 0:
            break
        t_on = n["quantizedOnsetSec"]
        diffs = vocal_onsets - t_on
        abs_idx = int(np.argmin(np.abs(diffs)))
        err_ms = float(abs(diffs[abs_idx]) * 1000.0)
        if err_ms <= 220.0:
            onset_errs_ms.append(err_ms)
            bar_signed_errs_ms.append((t_on, float(diffs[abs_idx] * 1000.0)))

    median_onset_err_ms = round(float(np.median(onset_errs_ms)), 1) if onset_errs_ms else 999.0
    drift_ms_per_bar = 0.0
    if len(bar_signed_errs_ms) >= 6:
        ts = np.array([x[0] for x in bar_signed_errs_ms])
        es = np.array([x[1] for x in bar_signed_errs_ms])
        slope_ms_per_sec = float(np.polyfit(ts - ts[0], es, 1)[0])
        sec_per_bar = aligned["beatsPerBar"] * (60.0 / aligned["recoveredBpm"])
        drift_ms_per_bar = round(abs(slope_ms_per_sec * sec_per_bar), 1)

    # Unbiased Metric 2: Frame-by-frame pitch agreement over QUANTIZED intervals
    # Evaluate both instantaneous 100 Hz F0 (rawRpa50c) and single-vibrato-cycle smoothed F0 (vibRpa50c),
    # plus a +0.50s time-shifted negative control (negCtrlRpa50c) on the exact same vibrato-filtered contour.
    vm_all = (f0_conf >= 0.50) & (vocal_rms >= 0.045) & (f0_hz > 60.0)
    n_f0 = len(f0_hz)
    with np.errstate(divide="ignore", invalid="ignore"):
        semi_all = np.where(vm_all, 12.0 * np.log2(np.maximum(1.0, f0_hz) / aligned["concertSaHz"]), np.nan)
    semi_vib = semi_all.copy()
    run_i = 0
    while run_i < n_f0:
        if vm_all[run_i]:
            run_j = run_i
            while run_j < n_f0 and vm_all[run_j]:
                run_j += 1
            if run_j - run_i >= 7:
                w = min(19, (run_j - run_i) if (run_j - run_i) % 2 == 1 else (run_j - run_i - 1))
                semi_vib[run_i:run_j] = median_filter(semi_all[run_i:run_j], size=w, mode="nearest")
            run_i = run_j
        else:
            run_i += 1

    raw_hits_50c = 0
    vib_hits_50c = 0
    neg_ctrl_hits_50c = 0
    hits_fold_50c = 0
    total_voiced = 0
    neg_total_voiced = 0
    voiced_notes = 0
    note_med_hits = 0
    for n in aligned["alignedNotes"]:
        f_lo = max(0, int(round(n["quantizedOnsetSec"] * 100)))
        f_hi = min(n_f0, int(round(n["quantizedOffsetSec"] * 100)))
        if f_hi <= f_lo:
            continue
        target_semi = SWARA_SEMI[n["swara"]] + (n["octave"] - 1) * 12 + aligned["octShift"]
        mask = vm_all[f_lo:f_hi]
        if np.any(mask):
            rel_raw = semi_all[f_lo:f_hi][mask]
            rel_vib = semi_vib[f_lo:f_hi][mask]
            if int(np.sum(mask)) >= 3:
                voiced_notes += 1
                if abs(float(np.median(rel_raw)) - target_semi) <= 0.50:
                    note_med_hits += 1
            raw_hits_50c += int(np.sum(np.abs(rel_raw - target_semi) <= 0.50))
            vib_hits_50c += int(np.sum(np.abs(rel_vib - target_semi) <= 0.50))
            fold_err = np.abs(((rel_vib - target_semi + 6.0) % 12.0) - 6.0)
            hits_fold_50c += int(np.sum(fold_err <= 0.50))
            total_voiced += int(np.sum(mask))

        # +0.50s shifted negative control
        n_lo = min(n_f0 - 1, f_lo + 50)
        n_hi = min(n_f0, f_hi + 50)
        if n_hi > n_lo:
            n_mask = vm_all[n_lo:n_hi]
            if np.any(n_mask):
                rel_neg = semi_vib[n_lo:n_hi][n_mask]
                neg_ctrl_hits_50c += int(np.sum(np.abs(rel_neg - target_semi) <= 0.50))
                neg_total_voiced += int(np.sum(n_mask))

    raw_rpa_50c = round(raw_hits_50c / max(1, total_voiced), 4)
    vib_rpa_50c = round(vib_hits_50c / max(1, total_voiced), 4)
    neg_ctrl_rpa_50c = round(neg_ctrl_hits_50c / max(1, neg_total_voiced), 4) if neg_total_voiced > 0 else 0.0
    fold_rpa_50c = round(hits_fold_50c / max(1, total_voiced), 4)
    voiced_note_frac = round(voiced_notes / max(1, len(aligned["alignedNotes"])), 4)
    note_med_acc = round(note_med_hits / max(1, voiced_notes), 4) if voiced_notes > 0 else 0.0
    sam_err = aligned["samLockErrBeats"]
    oct_suspect = bool(aligned.get("octaveMismatchSuspect") or (fold_rpa_50c - vib_rpa_50c) >= 0.12)

    passes_metrics = (
        median_onset_err_ms < 45.0
        and vib_rpa_50c >= 0.85
        and raw_rpa_50c >= 0.78
        and sam_err is not None
        and sam_err <= 0.125
        and voiced_note_frac >= 0.75
        and (vib_rpa_50c - neg_ctrl_rpa_50c) >= 0.25
    )
    verdict = (
        "PASS"
        if passes_metrics
        else ("PARTIAL" if vib_rpa_50c >= 0.75 and median_onset_err_ms < 75.0 and voiced_note_frac >= 0.60 else "FAIL")
    )

    res = {
        "id": sid,
        "group": aligned["group"],
        "title": score["title"],
        "trackMatched": manifest_entry.get("track"),
        "verdict": verdict,
        "recoveredBpm": aligned["recoveredBpm"],
        "rawLocalBpm": aligned["rawLocalBpm"],
        "recoveredTala": aligned["estTala"],
        "pickupBeats": aligned["pickupBeats"],
        "concertSaHz": aligned["concertSaHz"],
        "concertSaCentsOffset": aligned["concertSaCentsOffset"],
        "noteRange": aligned["noteRange"],
        "alignedNoteCount": len(aligned["alignedNotes"]),
        "voicedNoteFrac": round(voiced_note_frac * 100.0, 1),
        "noteMedianPitchAcc": round(note_med_acc * 100.0, 1),
        "medianOnsetErrMs": median_onset_err_ms,
        "driftMsPerBar": drift_ms_per_bar,
        "rpa50c": round(vib_rpa_50c * 100.0, 1),
        "vibRpa50c": round(vib_rpa_50c * 100.0, 1),
        "rawRpa50c": round(raw_rpa_50c * 100.0, 1),
        "negCtrlRpa50c": round(neg_ctrl_rpa_50c * 100.0, 1),
        "octaveFoldedRpa50c": round(fold_rpa_50c * 100.0, 1),
        "octaveMismatchSuspect": oct_suspect,
        "samLockErrBeats": sam_err,
        "stereoLrWav": f"data/mir-validation/renders/{sid}/{sid}_stereo_lr.wav",
        "drumsOverlayWav": f"data/mir-validation/renders/{sid}/{sid}_drums_overlay.wav",
    }
    if aligned["group"] == "benchmark":
        gt_bpm = score["groundTruthBpm"]
        res["gtBpm"] = gt_bpm
        res["gtTala"] = score["groundTruthTala"]
        res["bpmErrPct"] = round(abs(aligned["recoveredBpm"] - gt_bpm) * 100.0 / gt_bpm, 1)
    else:
        res["prevBpm"] = score["currentBpm"]
        res["prevTala"] = score["currentTala"]
    return res


def main():
    manifest = json.load(open(MANIFEST_PATH, encoding="utf-8"))
    results = []
    for sid, entry in manifest.items():
        if entry.get("status") != "ok":
            results.append({"id": sid, "verdict": "FAIL", "reason": entry.get("status")})
            continue
        r = evaluate_song(sid, entry)
        results.append(r)
        oct_flag = " [OCT_SUSPECT]" if r.get("octaveMismatchSuspect") else ""
        print(
            f"[{r['verdict']:7s}] {sid:38s} | BPM={r.get('recoveredBpm')} {r.get('recoveredTala')} "
            f"pb={r.get('pickupBeats')} | OnsetErr={r.get('medianOnsetErrMs')}ms Drift={r.get('driftMsPerBar')}ms | "
            f"vibRPA={r.get('vibRpa50c')}% raw={r.get('rawRpa50c')}% neg={r.get('negCtrlRpa50c')}% (med={r.get('noteMedianPitchAcc')}% vn={r.get('voicedNoteFrac')}%) | SamErr={r.get('samLockErrBeats')}{oct_flag}"
        )

    with open(REPORT_JSON, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)

    lines = [
        "# FluteMaster Deep Stem-MIR & Score-to-Audio Validation Report",
        "",
        "## Held-Out Ground-Truth Benchmark (3 Songs)",
        "",
        "| Song | Verdict | GT BPM / Tala | Recovered BPM / Tala | Pickup | Onset Err | Drift/Bar | VibRPA / RawRPA / NegCtrl | NoteMed / Voiced% | Sam Err |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        if r.get("group") == "benchmark":
            bpm_err = r.get("bpmErrPct")
            bpm_err_str = f"{bpm_err}%" if bpm_err is not None else "-"
            vrpa = r.get("vibRpa50c")
            rrpa = r.get("rawRpa50c")
            nrpa = r.get("negCtrlRpa50c")
            nmed = r.get("noteMedianPitchAcc")
            vn = r.get("voicedNoteFrac")
            rpa_str = f"{vrpa}% / {rrpa}% / {nrpa}%" if vrpa is not None else "-"
            med_vn_str = f"{nmed}% / {vn}%" if nmed is not None else "-"
            med_err = r.get("medianOnsetErrMs")
            med_str = f"{med_err} ms" if med_err is not None else "-"
            drift = r.get("driftMsPerBar")
            drift_str = f"{drift} ms" if drift is not None else "-"
            pb = r.get("pickupBeats")
            pb_str = f"{pb}b" if pb is not None else "-"
            sam = r.get("samLockErrBeats")
            sam_str = f"{sam}b" if sam is not None else "-"
            lines.append(
                f"| `{r['id']}` | **{r['verdict']}** | {r.get('gtBpm', '-')} {r.get('gtTala', '-')} | "
                f"{r.get('recoveredBpm', '-')} {r.get('recoveredTala', '-')} ({bpm_err_str}) | {pb_str} | "
                f"{med_str} | {drift_str} | {rpa_str} | {med_vn_str} | {sam_str} |"
            )

    lines += [
        "",
        "## Validation Set (12 Archive Songs, 1956–2017)",
        "",
        "| Song | Verdict | Prev BPM | Recovered BPM / Tala | Pickup | Concert Sa (cents) | Onset Err | VibRPA / RawRPA / NegCtrl | NoteMed / Voiced% | Sam Err | Note |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        if r.get("group") == "validation":
            note_col = (
                "Octave mismatch"
                if r.get("octaveMismatchSuspect")
                else f"notes {r.get('noteRange', '-')}"
            )
            sa_hz = r.get("concertSaHz")
            sa_cents = r.get("concertSaCentsOffset")
            sa_str = (
                f"{sa_hz:.1f} Hz ({sa_cents:+.0f}c)"
                if sa_hz is not None and sa_cents is not None
                else "-"
            )
            pb = r.get("pickupBeats")
            pb_str = f"{pb}b" if pb is not None else "-"
            med_err = r.get("medianOnsetErrMs")
            med_str = f"{med_err} ms" if med_err is not None else "-"
            vrpa = r.get("vibRpa50c")
            rrpa = r.get("rawRpa50c")
            nrpa = r.get("negCtrlRpa50c")
            nmed = r.get("noteMedianPitchAcc")
            vn = r.get("voicedNoteFrac")
            rpa_str = f"{vrpa}% / {rrpa}% / {nrpa}%" if vrpa is not None else "-"
            med_vn_str = f"{nmed}% / {vn}%" if nmed is not None else "-"
            sam = r.get("samLockErrBeats")
            sam_str = f"{sam}b" if sam is not None else "-"
            lines.append(
                f"| `{r['id']}` | **{r['verdict']}** | {r.get('prevBpm', '-')} {r.get('prevTala', '-')} | "
                f"{r.get('recoveredBpm', '-')} {r.get('recoveredTala', '-')} | {pb_str} | "
                f"{sa_str} | "
                f"{med_str} | {rpa_str} | {med_vn_str} | {sam_str} | {note_col} |"
            )

    with open(REPORT_MD, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"\nSaved evaluation report to {REPORT_MD}")


if __name__ == "__main__":
    main()
