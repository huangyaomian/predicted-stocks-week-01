"""Sandbox entrypoint for predicted-stocks-week-01 (Python 3.13, stdlib only).

The make.fun grading sandbox runs offline with env_secrets: false, so this
entrypoint does exactly one thing: copy PREDICTED.json (the bind-by-receipt
file linking this entry to the fresh predicted.gg agent) from the repository
root to /output/PREDICTED.json. The live trading bot in python/race_bot.py
runs on the entrant's own machine during the five NYSE sessions; it never
runs here and no API key is ever read by this file.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys


def main() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    output_dir.mkdir(parents=True, exist_ok=True)
    src = bot_dir / "PREDICTED.json"
    dst = output_dir / "PREDICTED.json"
    try:
        shutil.copyfile(src, dst)
    except OSError as exc:
        print(f"PREDICTED.json could not be copied from {bot_dir}: {exc}", file=sys.stderr)
        return 1
    print(f"copied {src} -> {dst} ({dst.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
