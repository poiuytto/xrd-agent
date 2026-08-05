from __future__ import annotations

import json
from pathlib import Path


def load_scenarios(root: Path) -> list[dict]:
    return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(root.glob("*.json"))]


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    print(json.dumps(load_scenarios(parser.parse_args().root), indent=2))
