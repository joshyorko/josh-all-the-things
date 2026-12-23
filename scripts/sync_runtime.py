"""Derive the Windows build plan and bind the tool sources to the only recipe."""

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from runtime.tools.install import input_digest


def descriptors():
    recipe = ROOT / "conda.yaml"
    command = "python runtime/tools/install.py "
    source, count = re.subn(
        rf"(?m)^{re.escape('  - ' + command)}[a-f0-9]{{64}}$",
        "  - " + command + input_digest(), recipe.read_text(encoding="utf-8"),
    )
    if count != 1:
        raise ValueError("expected exactly one shared runtime hook")
    windows = "# Generated from conda.yaml by scripts/sync_runtime.py. Do not edit.\n"
    for line in source.splitlines(keepends=True):
        if line.rstrip().endswith("# [linux]"):
            if not re.fullmatch(r"        - (coreutils|curl|tar|zstd)  # \[linux\]\n", line):
                raise ValueError("unexpected platform selector")
            continue
        windows += line
    return {recipe: source, ROOT / "environment_windows_amd64.yaml": windows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    for path, expected in descriptors().items():
        if path.exists() and path.read_text(encoding="utf-8") == expected:
            continue
        if args.check:
            raise SystemExit(f"stale {path.name}, run scripts/sync_runtime.py")
        path.write_text(expected, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
