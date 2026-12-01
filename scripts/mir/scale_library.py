from concurrent.futures import ProcessPoolExecutor
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import numpy as np
import soundfile as sf
import torch

MIR_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(MIR_DIR, "..", ".."))
if MIR_DIR not in sys.path:
    sys.path.insert(0, MIR_DIR)

import fetch_oem_audio
import extract_features
import align_score
import render_and_evaluate

LIB_PATH = os.path.join(ROOT, "public", "data", "library.json")
VAL_MANIFEST_PATH = os.path.join(ROOT, "data", "mir-validation", "manifest.json")
VAL_REPORT_PATH = os.path.join(ROOT, "data", "mir-validation", "validation_report.json")

BATCH_ROOT = os.path.join(ROOT, "data", "mir-batch")
SCORES_DIR = os.path.join(BATCH_ROOT, "scores")
AUDIO_DIR = os.path.join(BATCH_ROOT, "audio")
STEMS_DIR = os.path.join(BATCH_ROOT, "stems")
FEAT_DIR = os.path.join(BATCH_ROOT, "features")
ALIGN_DIR = os.path.join(BATCH_ROOT, "aligned")
RENDER_DIR = os.path.join(BATCH_ROOT, "renders")
MANIFEST_PATH = os.path.join(BATCH_ROOT, "manifest.json")
REPORT_JSON = os.path.join(BATCH_ROOT, "batch_report.json")
REPORT_MD = os.path.join(BATCH_ROOT, "batch_report.md")

_WORKER_BEAT_MODEL = None


def _init_worker(threads_per_worker: int):
    """Initialize per-process Beat This! model and configure batch paths/threads."""
    global _WORKER_BEAT_MODEL
    os.environ["OMP_NUM_THREADS"] = str(threads_per_worker)
    os.environ["MKL_NUM_THREADS"] = str(threads_per_worker)
    torch.set_num_threads(threads_per_worker)

    align_score.SCORES_DIR = SCORES_DIR
    align_score.FEAT_DIR = FEAT_DIR
    align_score.ALIGN_DIR = ALIGN_DIR
    render_and_evaluate.SCORES_DIR = SCORES_DIR
    render_and_evaluate.STEMS_DIR = STEMS_DIR
    render_and_evaluate.FEAT_DIR = FEAT_DIR
    render_and_evaluate.ALIGN_DIR = ALIGN_DIR
    render_and_evaluate.RENDER_DIR = RENDER_DIR

    from beat_this.inference import File2Beats

    _WORKER_BEAT_MODEL = File2Beats(checkpoint_path="final0", device="cpu", float16=False, dbn=False)


def _process_one_song(task: tuple) -> tuple:
    """Extract features (if missing), align, and evaluate one song inside a worker."""
    sid, info = task
    try:
        out_npz = os.path.join(FEAT_DIR, f"{sid}.npz")
        out_json = os.path.join(FEAT_DIR, f"{sid}_summary.json")
        expected_dur = float(info.get("durationSec") or 0.0)
        need_feat = True
        if os.path.exists(out_npz) and os.path.exists(out_json):
            try:
                if abs(len(np.load(out_npz)["f0_hz"]) / 100.0 - expected_dur) <= 2.5:
                    need_feat = False
            except Exception:
                pass

        if need_feat:
            mix_path = os.path.join(ROOT, info["wavPath"])
            voc_path = os.path.join(STEMS_DIR, sid, "vocals.wav")
            drm_path = os.path.join(STEMS_DIR, sid, "drums.wav")
            score_data = json.load(open(os.path.join(SCORES_DIR, f"{sid}.json"), encoding="utf-8"))

            f0_hz, f0_conf, vocal_rms, vocal_odf, vocal_onset_times = extract_features.compute_vocal_f0_and_onsets(voc_path)
            voiced_f = (f0_conf >= 0.50) & (vocal_rms >= 0.045) & (f0_hz > 60.0)
            active_vocal_sec = float(np.sum(voiced_f)) / 100.0
            concert_sa_hz, cents_off, tonic_label, tonic_cands = extract_features.estimate_concert_tonics(
                f0_hz, f0_conf, vocal_rms, score_data["notes"], score_data["scaleId"]
            )
            mix_beats, mix_db = _WORKER_BEAT_MODEL(mix_path)
            drm_beats, drm_db = _WORKER_BEAT_MODEL(drm_path)
            beats_sec, downbeats_sec, est_bpm, est_tala, drift_std, beat_src = extract_features.disambiguate_tala_and_bpm(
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

        align_score.align_song(sid)
        res = render_and_evaluate.evaluate_song(sid, info)
        if res.get("verdict") in ("PASS", "PARTIAL"):
            res["stereoLrWav"] = f"data/mir-batch/renders/{sid}/{sid}_stereo_lr.wav"
            res["drumsOverlayWav"] = f"data/mir-batch/renders/{sid}/{sid}_drums_overlay.wav"
        else:
            shutil.rmtree(os.path.join(RENDER_DIR, sid), ignore_errors=True)
            res.pop("stereoLrWav", None)
            res.pop("drumsOverlayWav", None)
        return sid, res
    except Exception as e:
        return sid, {
            "id": sid,
            "group": "batch",
            "title": info.get("title", ""),
            "verdict": "FAIL",
            "reason": f"proc_error: {str(e)[:120]}",
        }


def download_clip_wav(yt_dlp_bin: str, video_url: str, wav_path: str, clip_sec: int) -> float:
    os.makedirs(os.path.dirname(wav_path), exist_ok=True)
    tmp_prefix = wav_path + ".raw_dl"
    for f in glob.glob(tmp_prefix + ".*"):
        os.remove(f)

    cmd = fetch_oem_audio.yt_base_cmd(yt_dlp_bin) + [
        "-f",
        "bestaudio/best",
        "--no-playlist",
        "-o",
        tmp_prefix + ".%(ext)s",
        video_url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    fetch_oem_audio.check_bot_block(proc.stderr)
    if proc.returncode != 0:
        raise RuntimeError(f"yt-dlp download failed ({proc.returncode}): {proc.stderr.strip()[:240]}")

    dl_files = glob.glob(tmp_prefix + ".*")
    if not dl_files:
        raise RuntimeError(f"No downloaded audio file found for prefix {tmp_prefix}")
    src_file = dl_files[0]

    try:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-i",
                src_file,
                "-t",
                str(clip_sec),
                "-ac",
                "2",
                "-ar",
                "44100",
                "-c:a",
                "pcm_s16le",
                wav_path,
            ],
            check=True,
        )
    finally:
        for f in dl_files:
            if os.path.exists(f):
                os.remove(f)

    out = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            wav_path,
        ],
        text=True,
    ).strip()
    return round(float(out), 3)


def export_score_json(s: dict):
    sid = s["id"]
    out = {
        "id": sid,
        "group": "batch",
        "title": s["t"],
        "movie": s["m"],
        "year": s["y"],
        "singers": s.get("sg", ""),
        "composer": s.get("c", ""),
        "scaleId": s["sc"],
        "currentBpm": s["bpm"],
        "currentTala": s["tl"],
        "raga": s["r"],
        "sections": s["sec"],
        "notes": s["n"],
    }
    with open(os.path.join(SCORES_DIR, f"{sid}.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    return out


def save_checkpoints(manifest: dict, reports_by_id: dict, ordered_ids: list[str]):
    os.makedirs(BATCH_ROOT, exist_ok=True)
    with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)

    ordered_rows = [reports_by_id[sid] for sid in ordered_ids if sid in reports_by_id]
    with open(REPORT_JSON, "w", encoding="utf-8") as f:
        json.dump(ordered_rows, f, indent=2, ensure_ascii=False)

    pass_cnt = sum(1 for r in ordered_rows if r.get("verdict") == "PASS")
    part_cnt = sum(1 for r in ordered_rows if r.get("verdict") == "PARTIAL")
    fail_cnt = sum(1 for r in ordered_rows if r.get("verdict") == "FAIL")

    lines = [
        "# FluteMaster Scaling Batch Alignment Report",
        "",
        f"Processed: **{len(ordered_rows)}** songs — **{pass_cnt} PASS**, **{part_cnt} PARTIAL**, **{fail_cnt} FAIL**",
        "",
        "| # | Song | Source | Verdict | Prev BPM / Tala | Recovered BPM / Tala | Pickup | Onset Err | Drift/Bar | VibRPA / RawRPA / NegCtrl | NoteMed / Voiced% | Sam Err | Slice |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for idx, r in enumerate(ordered_rows, 1):
        src = "val-150s" if r.get("reusedFromValidation") else manifest.get(r["id"], {}).get("sourceMode", "-")
        pb = r.get("pickupBeats")
        pb_str = f"{pb}b" if pb is not None else "-"
        med_err = r.get("medianOnsetErrMs")
        med_str = f"{med_err} ms" if med_err is not None else "-"
        drift = r.get("driftMsPerBar")
        drift_str = f"{drift} ms" if drift is not None else "-"
        vrpa = r.get("vibRpa50c")
        rrpa = r.get("rawRpa50c")
        nrpa = r.get("negCtrlRpa50c")
        rpa_str = f"{vrpa}% / {rrpa}% / {nrpa}%" if vrpa is not None else "-"
        nmed = r.get("noteMedianPitchAcc")
        vn = r.get("voicedNoteFrac")
        med_vn_str = f"{nmed}% / {vn}%" if nmed is not None else "-"
        sam = r.get("samLockErrBeats")
        sam_str = f"{sam}b" if sam is not None else "-"
        note_col = r.get("reason") or (f"notes {r.get('noteRange')}" if r.get("noteRange") else "-")
        lines.append(
            f"| {idx} | `{r['id']}` | {src} | **{r.get('verdict', 'FAIL')}** | "
            f"{r.get('prevBpm', '-')} {r.get('prevTala', '-')} | "
            f"{r.get('recoveredBpm', '-')} {r.get('recoveredTala', '-')} | {pb_str} | "
            f"{med_str} | {drift_str} | {rpa_str} | {med_vn_str} | {sam_str} | {note_col} |"
        )
    with open(REPORT_MD, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def run_batch(args):
    for d in (SCORES_DIR, AUDIO_DIR, STEMS_DIR, FEAT_DIR, ALIGN_DIR, RENDER_DIR):
        os.makedirs(d, exist_ok=True)

    # Point align_score and render_and_evaluate path globals to data/mir-batch
    align_score.SCORES_DIR = SCORES_DIR
    align_score.FEAT_DIR = FEAT_DIR
    align_score.ALIGN_DIR = ALIGN_DIR
    render_and_evaluate.SCORES_DIR = SCORES_DIR
    render_and_evaluate.STEMS_DIR = STEMS_DIR
    render_and_evaluate.FEAT_DIR = FEAT_DIR
    render_and_evaluate.ALIGN_DIR = ALIGN_DIR
    render_and_evaluate.RENDER_DIR = RENDER_DIR

    lib = json.load(open(LIB_PATH, encoding="utf-8"))
    target_songs = lib[args.offset : args.offset + args.limit]

    val_manifest = json.load(open(VAL_MANIFEST_PATH, encoding="utf-8")) if os.path.exists(VAL_MANIFEST_PATH) else {}
    val_report = {}
    if os.path.exists(VAL_REPORT_PATH):
        for r in json.load(open(VAL_REPORT_PATH, encoding="utf-8")):
            if r.get("group") == "validation":
                val_report[r["id"]] = r

    manifest = json.load(open(MANIFEST_PATH, encoding="utf-8")) if os.path.exists(MANIFEST_PATH) else {}
    reports_by_id = {}
    if os.path.exists(REPORT_JSON):
        for r in json.load(open(REPORT_JSON, encoding="utf-8")):
            reports_by_id[r["id"]] = r

    target_id_set = {s["id"] for s in target_songs}
    ordered_ids = [s["id"] for s in lib if s["id"] in target_id_set or s["id"] in reports_by_id]

    pending_songs = []
    reused_cnt = 0
    for s in target_songs:
        sid = s["id"]
        export_score_json(s)
        vm = val_manifest.get(sid, {})
        vr = val_report.get(sid)
        if vr and vm.get("status") == "ok" and float(vm.get("durationSec") or 0.0) >= 90.0:
            reused_row = {**vr, "group": "batch", "reusedFromValidation": True}
            reports_by_id[sid] = reused_row
            manifest[sid] = {
                **vm,
                "group": "batch",
                "sourceMode": vm.get("sourceMode", "full_oem_150s"),
                "reusedFromValidation": True,
            }
            reused_cnt += 1
            print(f"[REUSE] {sid:40s} | {vr['verdict']:7s} | vibRPA={vr.get('vibRpa50c')}% | Onset={vr.get('medianOnsetErrMs')}ms", flush=True)
        elif not args.force and sid in reports_by_id and reports_by_id[sid].get("reason") not in ("fetch_error", "download_error"):
            reused_cnt += 1
            prev_r = reports_by_id[sid]
            print(f"[SKIP]  {sid:40s} | {prev_r.get('verdict', '?'):7s} | vibRPA={prev_r.get('vibRpa50c')}% | Onset={prev_r.get('medianOnsetErrMs')}ms", flush=True)
        else:
            pending_songs.append(s)

    save_checkpoints(manifest, reports_by_id, ordered_ids)
    print(f"\nBatch target: {len(target_songs)} songs (offset={args.offset}, limit={args.limit}) -> {reused_cnt} reused/skipped, {len(pending_songs)} pending.", flush=True)
    if not pending_songs:
        return

    yt_dlp_bin = fetch_oem_audio.resolve_yt_dlp()

    tmp_demucs = os.path.join(STEMS_DIR, "_demucs_out")
    os.makedirs(tmp_demucs, exist_ok=True)

    for b_idx in range(0, len(pending_songs), args.batch_size):
        chunk = pending_songs[b_idx : b_idx + args.batch_size]
        print(f"\n=== Micro-batch {b_idx // args.batch_size + 1}/{(len(pending_songs) + args.batch_size - 1) // args.batch_size}: {[s['id'] for s in chunk]} ===", flush=True)

        # (a) Fetch 120s OEM studio audio
        demucs_queue = []
        ready_sids = []
        for s in chunk:
            sid = s["id"]
            wav_path = os.path.join(AUDIO_DIR, f"{sid}.wav")
            prev = manifest.get(sid, {})
            if (
                prev.get("status") == "ok"
                and prev.get("sourceMode") == f"full_oem_{args.clip_sec}s"
                and os.path.exists(wav_path)
                and float(prev.get("durationSec") or 0.0) >= 90.0
            ):
                print(f"[AUDIO SKIP] {sid}", flush=True)
            else:
                ov = fetch_oem_audio.OEM_QUERY_OVERRIDES.get(sid)
                q_title = ov["title"] if ov else (re.sub(r"\([^)]*\)", "", s["t"]).strip() or s["t"])
                singer = ov["singer"] if ov else fetch_oem_audio.primary_singer(s.get("sg", ""))
                movie = ov["movie"] if ov else s.get("m", "")
                if re.search(r"(bollywood classic|traditional bhajan|popular instrumental)", movie, re.I):
                    movie = ""
                queries = [
                    f"ytsearch6:{q_title} {singer} Provided to YouTube".strip(),
                    f"ytsearch6:{q_title} {movie} {singer} official audio".strip(),
                ]
                candidates = {}
                try:
                    for q in queries:
                        for cand in fetch_oem_audio.search_yt_candidates(yt_dlp_bin, q):
                            vid = cand.get("id")
                            if not vid or vid in candidates:
                                continue
                            sc = fetch_oem_audio.score_candidate(cand, s, ov)
                            if sc is not None:
                                candidates[vid] = (sc, cand)
                        time.sleep(0.20)
                except RuntimeError as e:
                    if "YOUTUBE_BOT_OR_AUTH_BLOCK" in str(e):
                        print(f"[BOT BLOCK] Stopping immediately at {sid}: {e}", flush=True)
                        save_checkpoints(manifest, reports_by_id, ordered_ids)
                        sys.exit(2)
                    manifest[sid] = {"group": "batch", "status": "fetch_error", "error": str(e)[:200]}
                    reports_by_id[sid] = {"id": sid, "group": "batch", "title": s["t"], "verdict": "FAIL", "reason": "fetch_error", "prevBpm": s["bpm"], "prevTala": s["tl"]}
                    continue
                except Exception as e:
                    manifest[sid] = {"group": "batch", "status": "fetch_error", "error": str(e)[:200]}
                    reports_by_id[sid] = {"id": sid, "group": "batch", "title": s["t"], "verdict": "FAIL", "reason": "fetch_error", "prevBpm": s["bpm"], "prevTala": s["tl"]}
                    continue

                if not candidates:
                    print(f"[MISS] {sid} -> no strict OEM match", flush=True)
                    manifest[sid] = {"group": "batch", "status": "no_oem_match"}
                    reports_by_id[sid] = {"id": sid, "group": "batch", "title": s["t"], "verdict": "FAIL", "reason": "no_oem_match", "prevBpm": s["bpm"], "prevTala": s["tl"]}
                    continue

                best_sc, best = max(candidates.values(), key=lambda x: x[0])
                vid = best["id"]
                url = best.get("webpage_url") or f"https://www.youtube.com/watch?v={vid}"
                try:
                    dur_clip = download_clip_wav(yt_dlp_bin, url, wav_path, args.clip_sec)
                except RuntimeError as e:
                    if "YOUTUBE_BOT_OR_AUTH_BLOCK" in str(e):
                        print(f"[BOT BLOCK] Stopping immediately at {sid}: {e}", flush=True)
                        save_checkpoints(manifest, reports_by_id, ordered_ids)
                        sys.exit(2)
                    manifest[sid] = {"group": "batch", "status": "download_error", "error": str(e)[:200]}
                    reports_by_id[sid] = {"id": sid, "group": "batch", "title": s["t"], "verdict": "FAIL", "reason": "download_error", "prevBpm": s["bpm"], "prevTala": s["tl"]}
                    continue
                except Exception as e:
                    manifest[sid] = {"group": "batch", "status": "download_error", "error": str(e)[:200]}
                    reports_by_id[sid] = {"id": sid, "group": "batch", "title": s["t"], "verdict": "FAIL", "reason": "download_error", "prevBpm": s["bpm"], "prevTala": s["tl"]}
                    continue

                manifest[sid] = {
                    "group": "batch",
                    "status": "ok",
                    "sourceMode": f"full_oem_{args.clip_sec}s",
                    "title": s["t"],
                    "movie": s["m"],
                    "year": s["y"],
                    "source": "youtube_oem",
                    "youtubeId": vid,
                    "track": best.get("title"),
                    "artist": singer or s.get("sg"),
                    "channel": best.get("channel") or best.get("uploader"),
                    "oemScore": round(best_sc, 1),
                    "fullTrackDurationSec": round(float(best["duration"]), 2),
                    "wavPath": os.path.relpath(wav_path, ROOT).replace("\\", "/"),
                    "durationSec": dur_clip,
                }
                print(f"[OK {args.clip_sec}s] {sid:36s} -> {best.get('channel')} | {best.get('title')} [{dur_clip:.1f}s]", flush=True)

            # Check stems needed
            voc = os.path.join(STEMS_DIR, sid, "vocals.wav")
            drm = os.path.join(STEMS_DIR, sid, "drums.wav")
            expected_dur = float(manifest[sid].get("durationSec") or 0.0)
            needs_stems = True
            if os.path.exists(voc) and os.path.exists(drm) and os.path.getsize(voc) > 100_000:
                try:
                    if abs(sf.info(voc).duration - expected_dur) <= 2.5:
                        needs_stems = False
                except Exception:
                    pass
            if needs_stems:
                demucs_queue.append((sid, wav_path))
            ready_sids.append(sid)

        # (b) Demucs v4 separation for pending tracks in micro-batch (vocals + drums only)
        if demucs_queue:
            print(f"[DEMUCS] Separating {len(demucs_queue)} track(s) (jobs={args.demucs_jobs}, threads={args.threads_per_worker}): {[x[0] for x in demucs_queue]}", flush=True)
            demucs_env = {
                **os.environ,
                "OMP_NUM_THREADS": str(args.threads_per_worker),
                "MKL_NUM_THREADS": str(args.threads_per_worker),
            }
            subprocess.run(
                [sys.executable, "-m", "demucs", "-n", "htdemucs", "--jobs", str(args.demucs_jobs), "-o", tmp_demucs, *[w for _, w in demucs_queue]],
                check=True,
                env=demucs_env,
            )
            for sid, _ in demucs_queue:
                src_dir = os.path.join(tmp_demucs, "htdemucs", sid)
                dst_dir = os.path.join(STEMS_DIR, sid)
                os.makedirs(dst_dir, exist_ok=True)
                for stem in ("vocals.wav", "drums.wav"):
                    sfile = os.path.join(src_dir, stem)
                    if os.path.exists(sfile):
                        shutil.move(sfile, os.path.join(dst_dir, stem))
                shutil.rmtree(src_dir, ignore_errors=True)

        # (c) Feature extraction + (d) Alignment + Evaluation per track (memory-safe after Demucs finishes)
        work_items = [(sid, manifest[sid]) for sid in ready_sids if manifest.get(sid, {}).get("status") == "ok"]
        if work_items:
            if args.workers > 1 and len(work_items) > 1:
                n_workers = min(args.workers, len(work_items))
                print(f"[WORKERS] Processing {len(work_items)} track(s) across {n_workers} workers (threads={args.threads_per_worker})...", flush=True)
                with ProcessPoolExecutor(
                    max_workers=n_workers,
                    initializer=_init_worker,
                    initargs=(args.threads_per_worker,),
                ) as pool:
                    results = list(pool.map(_process_one_song, work_items))
            else:
                if _WORKER_BEAT_MODEL is None:
                    _init_worker(args.threads_per_worker)
                results = [_process_one_song(item) for item in work_items]

            for sid, res in results:
                reports_by_id[sid] = res
                print(
                    f"[{res.get('verdict', 'FAIL'):7s}] {sid:38s} | BPM={res.get('recoveredBpm')} {res.get('recoveredTala')} "
                    f"pb={res.get('pickupBeats')} | OnsetErr={res.get('medianOnsetErrMs')}ms | "
                    f"vibRPA={res.get('vibRpa50c')}% raw={res.get('rawRpa50c')}% neg={res.get('negCtrlRpa50c')}% | SamErr={res.get('samLockErrBeats')}",
                    flush=True,
                )

        # (e) Checkpoint after every micro-batch
        save_checkpoints(manifest, reports_by_id, ordered_ids)

    shutil.rmtree(tmp_demucs, ignore_errors=True)
    print("\nScaling batch complete.", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Resumable Stem-MIR scaling pipeline")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--batch-size", type=int, default=5)
    parser.add_argument("--clip-sec", type=int, default=120)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--demucs-jobs", type=int, default=3)
    parser.add_argument("--threads-per-worker", type=int, default=4)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    run_batch(args)


if __name__ == "__main__":
    main()
