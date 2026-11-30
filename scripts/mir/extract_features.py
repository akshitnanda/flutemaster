import json
import math
import os
import warnings
import librosa
import numpy as np
import soundfile as sf
import torch
import torchcrepe
from beat_this.inference import File2Beats

warnings.filterwarnings("ignore")

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
MANIFEST_PATH = os.path.join(ROOT, "data", "mir-validation", "manifest.json")
SCORES_DIR = os.path.join(ROOT, "data", "mir-validation", "scores")
STEMS_DIR = os.path.join(ROOT, "data", "mir-validation", "stems")
FEAT_DIR = os.path.join(ROOT, "data", "mir-validation", "features")

SCALE_ROOT_HZ = {
    "D_BASS": 293.66,
    "D_SHARP_BASS": 311.13,
    "E_BASS": 329.63,
    "F_BASS": 349.23,
    "F_SHARP_MEDIUM": 369.99,
    "G_BASS": 392.00,
    "G_SHARP_MEDIUM": 415.30,
    "A_MEDIUM": 440.00,
    "A_SHARP_MEDIUM": 466.16,
    "B_MEDIUM": 493.88,
    "C_MEDIUM": 523.25,
    "C_SHARP_MEDIUM": 554.37,
}
PITCH_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
SWARA_SEMI = {
    "S": 0, "Rk": 1, "R": 2, "Gk": 3, "G": 4, "M": 5,
    "Mt": 6, "P": 7, "Dk": 8, "D": 9, "Nk": 10, "N": 11,
}


def compute_vocal_f0_and_onsets(voc_path: str):
    y, sr = librosa.load(voc_path, sr=16000, mono=True)
    hop = 160  # 100 Hz
    audio_t = torch.tensor(y, dtype=torch.float32).unsqueeze(0)
    with torch.no_grad():
        f0, pd = torchcrepe.predict(
            audio_t,
            16000,
            hop_length=hop,
            fmin=85.0,
            fmax=950.0,
            model="tiny",
            decoder=torchcrepe.decode.viterbi,
            return_periodicity=True,
            batch_size=2048,
            device="cpu",
        )
    f0_np = f0.squeeze(0).cpu().numpy().astype(np.float64)
    pd_s = torchcrepe.filter.median(pd, 3).squeeze(0).cpu().numpy().astype(np.float64)

    rms = librosa.feature.rms(y=y, frame_length=1024, hop_length=hop, center=True)[0].astype(np.float64)
    n = min(len(f0_np), len(pd_s), len(rms))
    f0_np, pd_s, rms = f0_np[:n], pd_s[:n], rms[:n]
    rms_norm = rms / (np.percentile(rms, 99) + 1e-8)

    S = np.abs(librosa.stft(y, n_fft=1024, hop_length=hop))
    odf = librosa.onset.onset_strength(S=librosa.amplitude_to_db(S, ref=np.max), sr=16000, hop_length=hop)[:n]

    voiced = (pd_s >= 0.35) & (rms_norm >= 0.05) & (f0_np > 60.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        semi = np.where(voiced, 12.0 * np.log2(f0_np / 261.625565), np.nan)
    d_semi = np.zeros(n, dtype=np.float64)
    valid_pair = ~np.isnan(semi[:-1]) & ~np.isnan(semi[1:])
    d_semi[1:][valid_pair] = np.abs(semi[1:][valid_pair] - semi[:-1][valid_pair])
    odf_combined = odf / (np.max(odf) + 1e-8) + 0.55 * np.clip(d_semi, 0.0, 2.0)

    onset_frames = librosa.onset.onset_detect(
        onset_envelope=odf_combined, sr=16000, hop_length=hop, backtrack=True, delta=0.10, wait=6
    )
    onset_times = librosa.frames_to_time(onset_frames, sr=16000, hop_length=hop)
    return f0_np, pd_s, rms_norm, odf_combined, onset_times


def estimate_concert_tonics(f0_hz, f0_conf, vocal_rms, score_notes, declared_scale_id):
    """
    Fine 10-cent (120 bins/octave) concert Sa estimator with Sa/Pa Hindustani tonal weighting.
    Returns (best_sa_hz, cents_off, label, top_candidates_list).
    """
    declared_hz = SCALE_ROOT_HZ.get(declared_scale_id, 440.0)
    voiced = (f0_conf >= 0.36) & (vocal_rms >= 0.06) & (f0_hz > 65.0)
    if np.sum(voiced) < 35:
        return declared_hz, 0.0, "fallback", [{"hz": declared_hz, "centsOff": 0.0, "label": "fallback"}]

    cents_from_c = (1200.0 * np.log2(f0_hz[voiced] / 261.625565)) % 1200.0
    bins = (np.round(cents_from_c / 10.0).astype(int)) % 120
    weights = f0_conf[voiced] * vocal_rms[voiced]
    audio_hist = np.bincount(bins, weights=weights, minlength=120).astype(np.float64)

    kernel_x = np.arange(-4, 5)
    kernel = np.exp(-0.5 * (kernel_x / 1.2) ** 2)
    kernel /= np.sum(kernel)
    padded = np.concatenate([audio_hist[-4:], audio_hist, audio_hist[:4]])
    audio_smooth = np.convolve(padded, kernel, mode="valid")
    audio_smooth /= np.sum(audio_smooth) + 1e-12

    swara_12 = np.zeros(12, dtype=np.float64)
    for n in score_notes:
        swara_12[SWARA_SEMI[n[0]]] += max(0.25, float(n[3]))
    # Hindustani tonal anchoring on Sa (0) and Pa (7) helps separate relative Major/Minor keys
    swara_12[0] *= 1.50
    swara_12[7] *= 1.25

    tmpl_120 = np.zeros(120, dtype=np.float64)
    for semi_idx, w in enumerate(swara_12):
        if w <= 0:
            continue
        for off in range(-4, 5):
            b = (semi_idx * 10 + off) % 120
            tmpl_120[b] += w * math.exp(-0.5 * (off / 1.5) ** 2)
    tmpl_120 /= np.linalg.norm(tmpl_120) + 1e-12

    declared_bin = int(round(((1200.0 * math.log2(declared_hz / 261.625565)) % 1200.0) / 10.0)) % 120

    corrs = np.zeros(120, dtype=np.float64)
    for shift in range(120):
        c = float(np.dot(audio_smooth, np.roll(tmpl_120, shift)))
        d_bins = min(abs(shift - declared_bin), 120 - abs(shift - declared_bin))
        if d_bins <= 3:
            c += 0.015 * np.max(audio_smooth)
        corrs[shift] = c

    order = np.argsort(-corrs)
    top_shifts = []
    for sh in order:
        if all(min(abs(int(sh) - p), 120 - abs(int(sh) - p)) >= 8 for p in top_shifts):
            top_shifts.append(int(sh))
        if len(top_shifts) == 3:
            break

    # Also ensure declared pitch class (tuned locally ±40c around declared_bin) is included as a candidate
    local_window = [(declared_bin + off) % 120 for off in range(-4, 5)]
    best_local = max(local_window, key=lambda b: corrs[b])
    if all(min(abs(best_local - p), 120 - abs(best_local - p)) >= 5 for p in top_shifts):
        top_shifts.append(int(best_local))

    cands = []
    for sh in top_shifts:
        tonic_pc_hz = 261.625565 * (2.0 ** (sh / 120.0))
        oct_mult = 2.0 ** round(math.log2(declared_hz / tonic_pc_hz))
        sa_hz = round(tonic_pc_hz * oct_mult, 2)
        nearest_semi = round(sh / 10.0) * 10
        cents_off = (sh - nearest_semi) * 10.0
        if cents_off > 50.0:
            cents_off -= 100.0
        if cents_off < -50.0:
            cents_off += 100.0
        note_idx = (round(sh / 10.0)) % 12
        cands.append({
            "hz": sa_hz,
            "centsOff": round(cents_off, 1),
            "label": f"{PITCH_NAMES[note_idx]} {cents_off:+.0f}c",
            "corr": round(float(corrs[sh]), 4),
        })

    best = cands[0]
    return best["hz"], best["centsOff"], best["label"], cands


def disambiguate_tala_and_bpm(drm_path, mix_path, mix_beats, mix_db, drm_beats, drm_db, vocal_onsets_count, active_vocal_sec, clip_dur):
    """
    Use Beat This! beat grid over the active steady percussion segment (ignoring rubato intros),
    regress sub-frame continuous BPM via inlier IBI mean, and separate 6/7/8-beat cycles
    using drums+mix autocorrelation + Bayan impulse contrast.
    """
    y_drm, sr = librosa.load(drm_path, sr=22050, mono=True)
    frame_rms = librosa.feature.rms(y=y_drm, frame_length=2048, hop_length=256)[0]
    drm_p90 = float(np.percentile(frame_rms, 90))
    drums_active = drm_p90 >= 0.004

    def ibi_cv(b):
        if len(b) < 6:
            return 9.9
        d = np.diff(b)
        return float(np.std(d) / (np.median(d) + 1e-6))

    if drums_active and len(drm_beats) >= 12 and ibi_cv(drm_beats) <= min(0.18, ibi_cv(mix_beats) * 1.15):
        beats = drm_beats
        downbeats = drm_db if len(drm_db) >= 2 else mix_db
        beat_src = "drums"
    elif len(mix_beats) >= 8:
        beats = mix_beats
        downbeats = mix_db if len(mix_db) >= 2 else drm_db
        beat_src = "mix"
    else:
        beats = drm_beats if len(drm_beats) >= len(mix_beats) else mix_beats
        downbeats = mix_db
        beat_src = "fallback"

    if len(beats) < 5:
        return beats, downbeats, 90.0, "keherwa", 0.0, beat_src

    # Isolate steady percussion beats (ignoring drumless rubato preludes)
    rms_hop_sec = 256.0 / sr
    win_frames = max(1, int(round(0.50 / rms_hop_sec)))
    active_mask = np.zeros(len(beats), dtype=bool)
    for bi, tb in enumerate(beats):
        cf = int(round(tb / rms_hop_sec))
        lo, hi = max(0, cf - win_frames), min(len(frame_rms), cf + win_frames + 1)
        if hi > lo and float(np.max(frame_rms[lo:hi])) >= 0.20 * drm_p90:
            active_mask[bi] = True
    active_beats = beats[active_mask]

    use_active_drums = drums_active and len(active_beats) >= 20
    bpm_beats = active_beats if use_active_drums else beats
    span_db = (
        downbeats[(downbeats >= active_beats[0] - 0.5) & (downbeats <= active_beats[-1] + 0.5)]
        if use_active_drums
        else downbeats
    )
    if len(span_db) < 3:
        span_db = downbeats

    # Compute continuous BPM from the steady inlier cluster (prevents 20ms Beat This frame quantization!)
    ibis = np.diff(bpm_beats)
    med_ibi = float(np.median(ibis))
    inliers = ibis[np.abs(ibis - med_ibi) <= 0.09 * med_ibi]
    if len(inliers) >= 4:
        clean_ibi = float(np.mean(inliers))
        bpm = 60.0 / clean_ibi
        tempo_drift_std = float(np.std(60.0 / inliers))
    else:
        clean_ibi = med_ibi
        bpm = 60.0 / med_ibi
        tempo_drift_std = float(np.std(60.0 / np.clip(ibis, 0.25, 2.0)))

    # Select signal for ODF periodicity: active drums span or mix audio if drums stem is sparse
    if use_active_drums:
        s0 = max(0, int(active_beats[0] * sr))
        s1 = min(len(y_drm), int(active_beats[-1] * sr))
        y_ac = y_drm[s0:s1] if (s1 - s0) >= 6 * sr else y_drm
    elif drums_active:
        act_idx = np.where(frame_rms >= 0.25 * np.max(frame_rms))[0]
        s0 = max(0, int(act_idx[0] * 256))
        s1 = min(len(y_drm), int(act_idx[-1] * 256))
        y_ac = y_drm[s0:s1] if (s1 - s0) >= 6 * sr else y_drm
    else:
        y_ac, sr = librosa.load(mix_path, sr=22050, mono=True)
        # Focus on second half if intro is rubato
        half_mix_beats = beats[beats >= 12.0]
        if len(half_mix_beats) >= 8 and tempo_drift_std > 10.0:
            y_ac = y_ac[int(12.0 * sr):]
            h_ibis = np.diff(half_mix_beats)
            h_med = float(np.median(h_ibis))
            h_inl = h_ibis[np.abs(h_ibis - h_med) <= 0.09 * h_med]
            if len(h_inl) >= 4:
                clean_ibi = float(np.mean(h_inl))
                bpm = 60.0 / clean_ibi
                tempo_drift_std = float(np.std(60.0 / h_inl))

    odf = librosa.onset.onset_strength(y=y_ac, sr=sr, hop_length=256)
    fps = sr / 256.0
    odf0 = odf - np.mean(odf)
    ac = np.correlate(odf0, odf0, mode="full")[len(odf0) - 1 :]
    ac /= ac[0] + 1e-9
    lag_f = (60.0 / max(45.0, bpm)) * fps

    def ac_m(m):
        c = int(round(m * lag_f))
        if c >= len(ac) - 2:
            return 0.0
        return float(np.max(ac[max(1, c - 2) : min(len(ac), c + 3)]))

    s2, s3, s4, s6, s7, s8 = ac_m(2), ac_m(3), ac_m(4), ac_m(6), ac_m(7), ac_m(8)

    # Neural downbeat stride check
    neural_bar_beats = 4.0
    if len(span_db) >= 3:
        db_ibis = np.diff(span_db)
        db_inl = db_ibis[np.abs(db_ibis - np.median(db_ibis)) <= 0.25 * np.median(db_ibis)]
        if len(db_inl) >= 2:
            neural_bar_beats = float(np.median(db_inl)) / max(0.25, clean_ibi)

    # Bayan low-band cycle contrast on actual beat ticks
    hop_b = 220
    S_drm = np.abs(librosa.stft(y_drm if drums_active else y_ac, n_fft=2048, hop_length=hop_b))
    freqs = librosa.fft_frequencies(sr=sr, n_fft=2048)
    bayan_mask = (freqs >= 55) & (freqs <= 185)
    bayan_flux = np.maximum(0.0, np.diff(np.log1p(8.0 * np.sum(S_drm[bayan_mask], axis=0)), prepend=0.0))

    beat_bayan = np.zeros(len(beats), dtype=np.float64)
    for idx, tb in enumerate(beats):
        c = int(round(tb * sr / hop_b))
        lo, hi = max(0, c - 4), min(len(bayan_flux), c + 5)
        if hi > lo:
            beat_bayan[idx] = float(np.max(bayan_flux[lo:hi]))

    def cycle_contrast(period):
        if len(beat_bayan) < period * 2 or float(np.std(beat_bayan)) < 1e-6:
            return 0.0
        means = [np.mean(beat_bayan[p::period]) for p in range(period)]
        return float((max(means) - np.median(means)) / (np.std(beat_bayan) + 1e-6))

    c6, c7, c8 = cycle_contrast(6), cycle_contrast(7), cycle_contrast(8)

    # Combine drums ODF periodicity (s3/s6 vs s2/s4/s8) + neural downbeat spacing + Bayan contrast
    score_dadra = max(s3, s6) + 0.25 * c6 + (0.35 if abs(neural_bar_beats - 3.0) < 0.35 or abs(neural_bar_beats - 6.0) < 0.45 else 0.0)
    score_keherwa = max(s2 * 0.55 + s4 * 0.55, s8) + 0.25 * c8 + (0.35 if abs(neural_bar_beats - 4.0) < 0.4 or abs(neural_bar_beats - 8.0) < 0.5 else 0.0)
    score_rupak = s7 + 0.25 * c7 + (0.55 if (abs(neural_bar_beats - 3.5) < 0.25 or abs(neural_bar_beats - 7.0) < 0.35) and s7 > 0.15 else 0.0)

    if s7 > 0.20 and score_rupak > max(score_dadra, score_keherwa) + 0.20 and len(beats) >= 14:
        est_tala = "rupak"
    elif (s3 > s4 * 1.02 and s3 > 0.16) or (s6 > max(s4, s8) + 0.05) or abs(neural_bar_beats - 3.0) < 0.35:
        est_tala = "dadra"
    else:
        est_tala = "keherwa"

    voiced_onset_rate = vocal_onsets_count / max(1.0, active_vocal_sec)
    if est_tala == "keherwa" and bpm > 124.0 and s2 > 0.25 and voiced_onset_rate < 2.6:
        bpm *= 0.5
        beats = beats[::2]

    return beats, downbeats, round(bpm, 2), est_tala, round(tempo_drift_std, 2), beat_src


def main():
    os.makedirs(FEAT_DIR, exist_ok=True)
    manifest = json.load(open(MANIFEST_PATH, encoding="utf-8"))
    print("Loading Beat This! checkpoint on CPU...", flush=True)
    beat_model = File2Beats(checkpoint_path="final0", device="cpu", float16=False, dbn=False)

    for sid, info in manifest.items():
        if info.get("status") != "ok":
            continue
        out_npz = os.path.join(FEAT_DIR, f"{sid}.npz")
        out_json = os.path.join(FEAT_DIR, f"{sid}_summary.json")
        expected_dur = float(info.get("durationSec") or 0.0)
        if os.path.exists(out_npz) and os.path.exists(out_json):
            try:
                cached_dur = len(np.load(out_npz)["f0_hz"]) / 100.0
                if abs(cached_dur - expected_dur) <= 2.5:
                    print(f"[SKIP] Features already up-to-date for {sid} ({cached_dur:.1f}s)", flush=True)
                    continue
            except Exception:
                pass

        mix_path = os.path.join(ROOT, info["wavPath"])
        voc_path = os.path.join(STEMS_DIR, sid, "vocals.wav")
        drm_path = os.path.join(STEMS_DIR, sid, "drums.wav")
        score_data = json.load(open(os.path.join(SCORES_DIR, f"{sid}.json"), encoding="utf-8"))

        print(f"Extracting features for {sid}...", flush=True)
        f0_hz, f0_conf, vocal_rms, vocal_odf, vocal_onset_times = compute_vocal_f0_and_onsets(voc_path)
        voiced_f = (f0_conf >= 0.50) & (vocal_rms >= 0.045) & (f0_hz > 60.0)
        active_vocal_sec = float(np.sum(voiced_f)) / 100.0
        concert_sa_hz, cents_off, tonic_label, tonic_cands = estimate_concert_tonics(
            f0_hz, f0_conf, vocal_rms, score_data["notes"], score_data["scaleId"]
        )

        mix_beats, mix_db = beat_model(mix_path)
        drm_beats, drm_db = beat_model(drm_path)
        beats_sec, downbeats_sec, est_bpm, est_tala, drift_std, beat_src = disambiguate_tala_and_bpm(
            drm_path,
            mix_path,
            np.asarray(mix_beats, dtype=np.float64),
            np.asarray(mix_db, dtype=np.float64),
            np.asarray(drm_beats, dtype=np.float64),
            np.asarray(drm_db, dtype=np.float64),
            len(vocal_onset_times),
            active_vocal_sec,
            info["durationSec"],
        )

        np.savez_compressed(
            out_npz,
            f0_hz=f0_hz,
            f0_conf=f0_conf,
            vocal_rms=vocal_rms,
            vocal_odf=vocal_odf,
            vocal_onset_times=vocal_onset_times,
            beats_sec=beats_sec,
            downbeats_sec=downbeats_sec,
        )
        summary = {
            "id": sid,
            "estBpm": est_bpm,
            "estTala": est_tala,
            "tempoDriftStd": drift_std,
            "beatSource": beat_src,
            "numBeats": int(len(beats_sec)),
            "numDownbeats": int(len(downbeats_sec)),
            "concertSaHz": concert_sa_hz,
            "concertSaCentsOffset": cents_off,
            "tonicLabel": tonic_label,
            "tonicCandidates": tonic_cands,
            "declaredScaleId": score_data["scaleId"],
            "vocalOnsetsCount": int(len(vocal_onset_times)),
        }
        with open(out_json, "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2)
        print(
            f"  -> {sid:38s} | BPM={est_bpm:6.2f} (std={drift_std:4.2f}, src={beat_src}) | "
            f"Tala={est_tala:7s} | Tonic={tonic_label:9s} cands={[c['label'] for c in tonic_cands]}"
        )

    print("Feature extraction complete.")


if __name__ == "__main__":
    main()
