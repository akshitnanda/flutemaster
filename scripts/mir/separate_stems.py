import json
import os
import shutil
import subprocess
import sys
import soundfile as sf

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
MANIFEST_PATH = os.path.join(ROOT, "data", "mir-validation", "manifest.json")
STEMS_ROOT = os.path.join(ROOT, "data", "mir-validation", "stems")


def main():
    manifest = json.load(open(MANIFEST_PATH, encoding="utf-8"))
    os.makedirs(STEMS_ROOT, exist_ok=True)
    tmp_demucs = os.path.join(STEMS_ROOT, "_demucs_out")
    os.makedirs(tmp_demucs, exist_ok=True)

    pending_wavs = []
    for sid, info in manifest.items():
        if info.get("status") != "ok":
            continue
        out_dir = os.path.join(STEMS_ROOT, sid)
        voc = os.path.join(out_dir, "vocals.wav")
        drm = os.path.join(out_dir, "drums.wav")
        expected_dur = float(info.get("durationSec") or 0.0)
        if os.path.exists(voc) and os.path.exists(drm) and os.path.getsize(voc) > 100_000:
            try:
                voc_dur = sf.info(voc).duration
                if abs(voc_dur - expected_dur) <= 2.5:
                    print(f"[SKIP] Stems already up-to-date for {sid} ({voc_dur:.1f}s)", flush=True)
                    continue
            except Exception:
                pass
        wav_path = os.path.join(ROOT, info["wavPath"])
        pending_wavs.append((sid, wav_path))

    if not pending_wavs:
        print("All stems already separated.", flush=True)
        return

    print(f"Running Demucs htdemucs on {len(pending_wavs)} OEM tracks in batches of 3...", flush=True)
    for b_idx in range(0, len(pending_wavs), 3):
        batch = pending_wavs[b_idx : b_idx + 3]
        print(f"  Batch {b_idx // 3 + 1}: {[sid for sid, _ in batch]}", flush=True)
        cmd = [
            sys.executable,
            "-m",
            "demucs",
            "-n",
            "htdemucs",
            "--jobs",
            "4",
            "-o",
            tmp_demucs,
            *[w for _, w in batch],
        ]
        subprocess.run(cmd, check=True)

        for sid, _ in batch:
            src_dir = os.path.join(tmp_demucs, "htdemucs", sid)
            dst_dir = os.path.join(STEMS_ROOT, sid)
            os.makedirs(dst_dir, exist_ok=True)
            for stem in ("vocals.wav", "drums.wav", "bass.wav", "other.wav"):
                sfile = os.path.join(src_dir, stem)
                if os.path.exists(sfile):
                    shutil.move(sfile, os.path.join(dst_dir, stem))
            print(f"[OK] Stems ready: {dst_dir}", flush=True)

    shutil.rmtree(tmp_demucs, ignore_errors=True)
    print("Demucs v4 stem separation complete.", flush=True)


if __name__ == "__main__":
    main()
