import json
import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
VAL_SET_PATH = os.path.join(ROOT, "scripts", "mir", "validation_set.json")
LIB_PATH = os.path.join(ROOT, "public", "data", "library.json")
SONGS_TS_PATH = os.path.join(ROOT, "src", "data", "songs.ts")
SCORES_DIR = os.path.join(ROOT, "data", "mir-validation", "scores")

OCT_CODE = {"mandra": 0, "madhya": 1, "taar": 2}


def parse_featured_seq(ts_src: str, seq_var: str):
    pat = re.compile(
        rf"const\s+{re.escape(seq_var)}\s*=\s*buildNotes\([^,]+,\s*\[([\s\S]*?)\]\s*(?:,\s*[\d.]+)?\s*\);"
    )
    m = pat.search(ts_src)
    if not m:
        raise ValueError(f"Could not locate {seq_var} in songs.ts")
    body = m.group(1)
    notes = []
    cursor = 0.0
    for line in body.splitlines():
        if "swara:" not in line or "beats:" not in line:
            continue
        sw = re.search(r"swara:\s*'([^']+)'", line).group(1)
        oct_m = re.search(r"octave:\s*'([^']+)'", line)
        oct_c = OCT_CODE[oct_m.group(1)] if oct_m else 1
        beats = float(re.search(r"beats:\s*([\d.]+)", line).group(1))
        lyr_m = re.search(r"lyric:\s*'([^']*)'", line)
        lyr = lyr_m.group(1) if lyr_m else ""
        br_m = re.search(r"breath:\s*([\d.]+)", line)
        br = float(br_m.group(1)) if br_m else 0.0
        notes.append([sw, oct_c, round(cursor, 3), beats, lyr, 1 if br > 0 else 0])
        cursor += beats + br
    return notes, round(cursor)


def main():
    os.makedirs(SCORES_DIR, exist_ok=True)
    val_cfg = json.load(open(VAL_SET_PATH, encoding="utf-8"))
    lib = json.load(open(LIB_PATH, encoding="utf-8"))
    by_id = {s["id"]: s for s in lib}
    ts_src = open(SONGS_TS_PATH, encoding="utf-8").read()

    for item in val_cfg["validation"]:
        sid = item["id"]
        s = by_id[sid]
        out = {
            "id": sid,
            "group": "validation",
            "title": s["t"],
            "movie": s["m"],
            "year": s["y"],
            "scaleId": s["sc"],
            "currentBpm": s["bpm"],
            "currentTala": s["tl"],
            "raga": s["r"],
            "sections": s["sec"],
            "notes": s["n"],
        }
        with open(os.path.join(SCORES_DIR, f"{sid}.json"), "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2, ensure_ascii=False)
        print(f"[SCORE] validation {sid:40s} notes={len(s['n'])} currentBpm={s['bpm']} ({s['tl']})")

    seq_map = {
        "tujhe-dekha-to": "tujheDekhaSeq",
        "lag-ja-gale": "lagJaGaleSeq",
        "kesariya": "kesariyaSeq",
    }
    for item in val_cfg["benchmark"]:
        sid = item["id"]
        notes, tb = parse_featured_seq(ts_src, seq_map[sid])
        out = {
            "id": sid,
            "group": "benchmark",
            "title": item["title"],
            "movie": item["movie"],
            "year": item["year"],
            "scaleId": item["scaleId"],
            "groundTruthBpm": item["groundTruthBpm"],
            "groundTruthTala": item["groundTruthTala"],
            "totalBeats": tb,
            "notes": notes,
        }
        with open(os.path.join(SCORES_DIR, f"{sid}.json"), "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2, ensure_ascii=False)
        print(f"[SCORE] benchmark  {sid:40s} notes={len(notes)} gtBpm={item['groundTruthBpm']} ({item['groundTruthTala']})")


if __name__ == "__main__":
    main()
