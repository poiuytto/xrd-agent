"""Run a non-scan SmartLab content-recognition and click benchmark."""

from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from smartlab_xrd.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main(["native-ui-benchmark", *sys.argv[1:]]))
