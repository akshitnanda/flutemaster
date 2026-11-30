import json
import os

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SOURCES = [
    (
        "validation",
        os.path.join(ROOT, "data", "mir-validation", "validation_report.json"),
        os.path.join(ROOT, "data", "mir-validation", "aligned"),
    ),
    (
        "batch",
        os.path.join(ROOT, "data", "mir-batch", "batch_report.json"),
        os.path.join(ROOT, "data", "mir-batch", "aligned"),
    ),
]
OUT_JSON = os.path.join(ROOT, "data", "mir-aligned-overrides.json")


def main():
    overrides = {}
    for expected_group, report_path, align_dir in SOURCES:
        if not os.path.exists(report_path):
            continue
        with open(report_path, encoding="utf-8") as f:
            report = json.load(f)

        for row in report:
            if row.get("group") != expected_group or row.get("verdict") != "PASS":
                continue
            sid = row["id"]
            if sid in overrides:
                continue

            # If reused from validation inside batch_report, load aligned JSON from validation when needed
            aligned_path = os.path.join(align_dir, f"{sid}.json")
            if not os.path.exists(aligned_path):
                val_fallback = os.path.join(ROOT, "data", "mir-validation", "aligned", f"{sid}.json")
                if os.path.exists(val_fallback):
                    aligned_path = val_fallback
                else:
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
