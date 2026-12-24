"""Build a self-contained site from exported public-hub.json files."""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if (ROOT / "src" / "researchgraph").is_dir():
    sys.path.insert(0, str(ROOT / "src"))


def main() -> None:
    from researchgraph.public_hub import build_public_hub

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--brief", action="append", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        print(build_public_hub(args.brief, args.out))
    except (OSError, ValueError, OverflowError, RecursionError):
        parser.error("Use valid public-hub.json exports and a dedicated output directory.")


if __name__ == "__main__":
    main()
