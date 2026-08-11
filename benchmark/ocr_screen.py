"""Offline OCR screen for recorded SmartLab General Measurement frames.

This tool never attaches to SmartLab and never sends input. It compares the
current RapidOCR default on the whole frame with the production table-region
strategy used by ``SmartLabMeasurementTable``.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from time import perf_counter


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except AttributeError:
    pass

from smartlab_xrd.runtime.ocr import RapidOCREngine  # noqa: E402


TABLE_REGION = (0.18, 0.32, 0.51, 0.645)
EXPECTED = ("start", "stop", "step", "speed", "5.0000", "50.0000", "0.0020", "1.0")


def normalized(value: str) -> str:
    return re.sub(r"[^a-z0-9.]", "", value.casefold())


def matches(expected: str, actual: str) -> bool:
    text = normalized(actual)
    # ``Startup`` is an unrelated button on the SmartLab frame, not the table
    # header ``Start``. Only Speed has a unit suffix in the expected UI.
    return text == expected or (expected == "speed" and text.startswith("speed"))


def run(frames: list[Path], *, table_region: bool) -> dict:
    engine = RapidOCREngine(min_confidence=0.0)
    records = []
    for frame in frames:
        began = perf_counter()
        if table_region:
            boxes = engine.recognize_region(frame, TABLE_REGION, scale=3, min_confidence=0.0)
        else:
            boxes = engine.recognize(frame, min_confidence=0.0)
        elapsed = perf_counter() - began
        labels = [box.text for box in boxes]
        found = {expected: any(matches(expected, label) for label in labels) for expected in EXPECTED}
        records.append(
            {
                "frame": str(frame),
                "seconds": round(elapsed, 3),
                "matched": found,
                "all_required": all(found.values()),
                "labels": labels,
            }
        )
    return {
        "candidate": "rapidocr_table_region_3x" if table_region else "rapidocr_full_frame",
        "frames": len(records),
        "complete_frames": sum(record["all_required"] for record in records),
        "mean_seconds": round(sum(record["seconds"] for record in records) / max(1, len(records)), 3),
        "records": records,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frames", nargs="+", type=Path, help="Recorded General Measurement dialog PNG files")
    parser.add_argument("--output", type=Path, help="Optional JSON report path")
    args = parser.parse_args()
    missing = [str(path) for path in args.frames if not path.is_file()]
    if missing:
        parser.error(f"frame files are missing: {', '.join(missing)}")
    report = {
        "purpose": "Offline SmartLab OCR selection; no UI input is sent.",
        "expected": list(EXPECTED),
        "candidates": [run(args.frames, table_region=False), run(args.frames, table_region=True)],
    }
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
