import json
import os

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
REPORT_JSON = os.path.join(ROOT, "data", "mir-validation", "validation_report.json")
ALIGN_DIR = os.path.join(ROOT, "data", "mir-validation", "aligned")
OUT_JSON = os.path.join(ROOT, "data", "mir-aligned-overrides.json")


def main():
    with open(REPORT_JSON, encoding="utf-8") as f:
        report = json.load(f)

    overrides = {}
    for row in report:
        if row.get("group") != "validation" or row.get("verdict") != "PASS":
            continue
        sid = row["id"]
        aligned_path = os.path.join(ALIGN_DIR, f"{sid}.json")
        if not os.path.exists(aligned_path):
            continue
        with open(aligned_path, encoding="utf-8") as af:
            aligned = json.load(af)

        aligned_notes = aligned.get("alignedNotes") or []
        if len(aligned_notes) < 12:
            continue

        overrides[sid] = {
            "bpm": aligned["recoveredBpm"],
            "tala": aligned["estTala"],
            "pickupBeats": aligned["pickupBeats"],
            "concertSaHz": aligned["concertSaHz"],
            "concertSaCentsOffset": aligned["concertSaCentsOffset"],
            "noteRange": aligned["noteRange"],
            "alignedSlice": [
                {
                    "origIdx": n["origIdx"],
                    "startBeat": n["startBeat"],
                    "durationBeats": n["durationBeats"],
                }
                for n in aligned_notes
            ],
            "metrics": {
                "medianOnsetErrMs": row["medianOnsetErrMs"],
                "vibRpa50c": row["vibRpa50c"],
                "rawRpa50c": row["rawRpa50c"],
                "negCtrlRpa50c": row["negCtrlRpa50c"],
                "samLockErrBeats": row["samLockErrBeats"],
                "voicedNoteFrac": row["voicedNoteFrac"],
                "noteMedianPitchAcc": row["noteMedianPitchAcc"],
            },
        }

    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(overrides, f, indent=2, ensure_ascii=False)

    print(f"Exported {len(overrides)} validated MIR override(s) to {OUT_JSON}: {list(overrides.keys())}")


if __name__ == "__main__":
    main()
