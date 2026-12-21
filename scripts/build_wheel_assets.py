"""Stage or clean bundled offline model assets for PyPI / uvx wheel builds.

Usage:
    uv run python scripts/build_wheel_assets.py          # copy assets into src/allfather/_assets/
    uv build                                             # build wheel with bundled assets
    uv run python scripts/build_wheel_assets.py --clean  # remove staged assets from source tree
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "web" / "src" / "assets"
DST = ROOT / "src" / "allfather" / "_assets"
ASSET_FILES = ("ranker.json", "confidence.json", "static-model.bin")


def stage() -> list[Path]:
    DST.mkdir(parents=True, exist_ok=True)
    copied: list[Path] = []
    for name in ASSET_FILES:
        src = SRC / name
        if not src.is_file():
            raise FileNotFoundError(f"Missing required asset: {src}")
        dst = DST / name
        shutil.copy2(src, dst)
        copied.append(dst)
    return copied


def clean() -> None:
    if DST.exists():
        shutil.rmtree(DST)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--clean", action="store_true", help="Remove staged wheel assets")
    args = p.parse_args()
    if args.clean:
        clean()
        print(f"Removed {DST}")
    else:
        copied = stage()
        total_mb = sum(f.stat().st_size for f in copied) / (1024 * 1024)
        print(f"Staged {len(copied)} assets ({total_mb:.1f} MB) into {DST}")


if __name__ == "__main__":
    main()
