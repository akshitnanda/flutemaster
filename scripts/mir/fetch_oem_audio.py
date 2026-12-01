import glob
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
VAL_SET_PATH = os.path.join(ROOT, "scripts", "mir", "validation_set.json")
LIB_PATH = os.path.join(ROOT, "public", "data", "library.json")
OUT_DIR = os.path.join(ROOT, "data", "mir-validation")
AUDIO_DIR = os.path.join(OUT_DIR, "audio")
MANIFEST_PATH = os.path.join(OUT_DIR, "manifest.json")

BANNED_RX = re.compile(
    r"\b(?:remix|cover|karaoke|instrumental|lofi|lo-fi|slowed|reverb|flute|bansuri|piano|"
    r"guitar|violin|unplugged|reprise|live|concert|mashup|status|shorts|8d|ringtone|"
    r"tutorial|sargam|dj|reaction|jukebox|full album|playlist|teaser|trailer|making|dialogue)\b",
    re.I,
)
OFFICIAL_LABELS = (
    "saregama",
    "t-series",
    "sonymusicindia",
    "sony music india",
    "yrf",
    "zee music",
    "tips",
    "shemaroo",
    "ultra bollywood",
    "ishtar",
    "gaane sune ansune",
    "universal music india",
    "venus",
    "hmv",
    "emi",
)
BOT_BLOCK_RX = re.compile(
    r"(sign in to confirm you.?re not a bot|captcha|http error 429)", re.I
)
OEM_QUERY_OVERRIDES = {
    "tu-mile-dil-khile": {
        "title": "Tu Mile Dil Khile",
        "movie": "Criminal",
        "singer": "Kumar Sanu",
    },
    "ranjish-hi-sahi": {
        "title": "Ranjish Hi Sahi",
        "movie": "",
        "singer": "Mehdi Hassan",
        "require_singer_tok": "mehdi",
    },
    "kal-ho-na-ho-har-ghadi-badal-rahi-hai": {
        "title": "Kal Ho Naa Ho",
        "movie": "Kal Ho Naa Ho",
        "singer": "Sonu Nigam",
    },
}


def norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9\s]+", " ", s.lower()).strip()


def resolve_yt_dlp() -> str:
    cand = os.path.join(os.path.dirname(sys.executable), "yt-dlp.exe")
    if os.path.exists(cand):
        return cand
    found = shutil.which("yt-dlp")
    if found:
        return found
    raise FileNotFoundError("yt-dlp executable not found in .venv-mir or PATH")


def yt_base_cmd(yt_dlp_bin: str) -> list[str]:
    cmd = [yt_dlp_bin]
    if shutil.which("node"):
        cmd += ["--js-runtimes", "node"]
    return cmd


def check_bot_block(stderr_text: str):
    m = BOT_BLOCK_RX.search(stderr_text or "")
    if m:
        lines = [ln.strip() for ln in (stderr_text or "").splitlines() if m.re.search(ln)]
        detail = lines[0][:260] if lines else (stderr_text or "").strip()[-260:]
        raise RuntimeError(f"YOUTUBE_BOT_OR_AUTH_BLOCK ({m.group(0)}): {detail}")


def search_yt_candidates(yt_dlp_bin: str, query: str) -> list[dict]:
    cmd = yt_base_cmd(yt_dlp_bin) + ["--dump-json", "--skip-download", "--no-playlist", query]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45)
    check_bot_block(proc.stderr)
    items = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            items.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return items


def primary_singer(singers: str) -> str:
    if not singers:
        return ""
    part = re.split(r"[,&/\-\u2013]", singers)[0].strip()
    return "" if part.lower() == "classic vocal" else part


def score_candidate(cand: dict, song: dict, ov: dict | None = None) -> float | None:
    title_raw = cand.get("title") or ""
    channel_raw = cand.get("channel") or ""
    uploader_raw = cand.get("uploader") or ""
    desc_raw = cand.get("description") or ""
    dur = cand.get("duration")

    if dur is None or not (120 <= float(dur) <= 480):
        return None
    if BANNED_RX.search(title_raw) or BANNED_RX.search(channel_raw):
        return None

    cand_title_norm = norm_text(title_raw)
    base_title = re.sub(r"\([^)]*\)", "", ov["title"] if ov else song["t"]).strip() or song["t"]
    sig_tokens = [t for t in norm_text(base_title).split() if len(t) >= 3]
    if sig_tokens:
        hits = sum(1 for tok in sig_tokens if tok in cand_title_norm)
        if hits < math.ceil(len(sig_tokens) / 2):
            return None

    hay_all = norm_text(f"{title_raw} {desc_raw[:600]} {channel_raw} {uploader_raw}")
    if ov and ov.get("require_singer_tok"):
        if ov["require_singer_tok"] not in hay_all:
            return None

    score = 10.0
    if "provided to youtube by" in desc_raw.lower() or channel_raw.lower().endswith(" - topic"):
        score += 50.0
    label_hay = f"{channel_raw} {uploader_raw}".lower()
    if any(lbl in label_hay for lbl in OFFICIAL_LABELS):
        score += 25.0

    movie_str = ov["movie"] if ov else song.get("m", "")
    singer_str = ov["singer"] if ov else primary_singer(song.get("sg", ""))
    movie_toks = [t for t in norm_text(movie_str).split() if len(t) >= 4]
    singer_toks = [t for t in norm_text(singer_str).split() if len(t) >= 3]
    if any(t in hay_all for t in movie_toks):
        score += 10.0
    if singer_toks and all(t in hay_all for t in singer_toks):
        score += 20.0
    elif any(t in hay_all for t in singer_toks):
        score += 8.0

    title_low = title_raw.lower()
    if "lyrical" in title_low or "video song" in title_low:
        score -= 15.0

    return score


def download_150s_wav(yt_dlp_bin: str, video_url: str, wav_path: str) -> float:
    os.makedirs(os.path.dirname(wav_path), exist_ok=True)
    tmp_prefix = wav_path + ".raw_dl"
    for f in glob.glob(tmp_prefix + ".*"):
        os.remove(f)

    cmd = yt_base_cmd(yt_dlp_bin) + [
        "-f",
        "bestaudio/best",
        "--no-playlist",
        "-o",
        tmp_prefix + ".%(ext)s",
        video_url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    check_bot_block(proc.stderr)
    if proc.returncode != 0:
        raise RuntimeError(f"yt-dlp download failed ({proc.returncode}): {proc.stderr.strip()[:300]}")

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
                "150",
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


def main():
    os.makedirs(AUDIO_DIR, exist_ok=True)
    yt_dlp_bin = resolve_yt_dlp()
    val_cfg = json.load(open(VAL_SET_PATH, encoding="utf-8"))
    lib = json.load(open(LIB_PATH, encoding="utf-8"))
    by_id = {s["id"]: s for s in lib}
    manifest = json.load(open(MANIFEST_PATH, encoding="utf-8")) if os.path.exists(MANIFEST_PATH) else {}

    targets = []
    for item in val_cfg["validation"]:
        targets.append(("validation", by_id[item["id"]]))
    for item in val_cfg["benchmark"]:
        targets.append((
            "benchmark",
            {
                "id": item["id"],
                "t": item["title"],
                "m": item["movie"],
                "y": item["year"],
                "sg": item["singers"],
                "c": item["composer"],
                "sc": item["scaleId"],
            },
        ))

    for group, song in targets:
        sid = song["id"]
        wav_path = os.path.join(AUDIO_DIR, f"{sid}.wav")
        prev = manifest.get(sid, {})
        if (
            prev.get("sourceMode") == "full_oem_150s"
            and os.path.exists(wav_path)
            and float(prev.get("durationSec", 0.0)) >= 90.0
        ):
            print(f"[SKIP] {sid:38s} | already full_oem_150s ({prev['durationSec']:.1f}s)", flush=True)
            continue

        ov = OEM_QUERY_OVERRIDES.get(sid)
        q_title = ov["title"] if ov else (re.sub(r"\([^)]*\)", "", song["t"]).strip() or song["t"])
        singer = ov["singer"] if ov else primary_singer(song.get("sg", ""))
        movie = ov["movie"] if ov else song.get("m", "")
        if "bollywood classic" in movie.lower():
            movie = ""
        queries = [
            f"ytsearch6:{q_title} {singer} Provided to YouTube".strip(),
            f"ytsearch6:{q_title} {movie} {singer} official audio".strip(),
        ]

        candidates = {}
        for q in queries:
            for cand in search_yt_candidates(yt_dlp_bin, q):
                vid = cand.get("id")
                if not vid or vid in candidates:
                    continue
                sc = score_candidate(cand, song, ov)
                if sc is not None:
                    candidates[vid] = (sc, cand)
            time.sleep(0.25)

        if not candidates:
            if prev.get("status") == "ok" and os.path.exists(wav_path):
                prev["sourceMode"] = "itunes_30s_fallback"
                manifest[sid] = prev
                print(f"[FALLBACK] {sid:34s} | keeping existing 30s iTunes OEM WAV", flush=True)
            else:
                manifest[sid] = {"group": group, "status": "no_oem_match"}
                print(f"[MISS]     {sid:34s} | no strict OEM match", flush=True)
            continue

        best_sc, best = max(candidates.values(), key=lambda x: x[0])
        vid = best["id"]
        url = best.get("webpage_url") or f"https://www.youtube.com/watch?v={vid}"
        dur_150 = download_150s_wav(yt_dlp_bin, url, wav_path)

        manifest[sid] = {
            "group": group,
            "status": "ok",
            "sourceMode": "full_oem_150s",
            "title": song["t"],
            "movie": song["m"],
            "year": song["y"],
            "source": "youtube_oem",
            "youtubeId": vid,
            "track": best.get("title"),
            "artist": singer or song.get("sg"),
            "channel": best.get("channel") or best.get("uploader"),
            "oemScore": round(best_sc, 1),
            "fullTrackDurationSec": round(float(best["duration"]), 2),
            "wavPath": os.path.relpath(wav_path, ROOT).replace("\\", "/"),
            "durationSec": dur_150,
        }
        print(
            f"[OK 150s]  {sid:34s} -> {best.get('channel')} | {best.get('title')} [{dur_150:.1f}s / {best['duration']:.0f}s]",
            flush=True,
        )

    with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)

    full_cnt = sum(1 for v in manifest.values() if v.get("sourceMode") == "full_oem_150s")
    ok_cnt = sum(1 for v in manifest.values() if v.get("status") == "ok")
    print(f"\nManifest saved to {MANIFEST_PATH}: {full_cnt}/{len(targets)} full_oem_150s, {ok_cnt}/{len(targets)} total ready.")


if __name__ == "__main__":
    main()
