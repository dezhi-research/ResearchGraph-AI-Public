"""Build a self-contained, entirely fictional ResearchGraph AI demo page."""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if (ROOT / "src" / "researchgraph").is_dir():
    sys.path.insert(0, str(ROOT / "src"))


def main() -> None:
    from researchgraph.dashboard import build_static_demo

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        required=True,
        type=Path,
        help="An empty directory, or one containing only an earlier generated index.html",
    )
    args = parser.parse_args()
    try:
        output = build_static_demo(args.out)
    except FileExistsError:
        parser.error("Choose an empty output directory; unrelated files are left untouched.")
    except OSError:
        parser.error("The demo output directory could not be created or written.")
    print(output)


if __name__ == "__main__":
    main()
