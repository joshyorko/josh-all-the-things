"""Bind every shared post-install input to the RCC environment specification."""

import hashlib
import subprocess
import sys
from pathlib import Path


def input_digest():
    tools = Path(__file__).resolve().parent
    root = tools.parents[1]
    files = [root / "runtime/hauler.json", root / "scripts/install_hauler.py"]
    files.extend(sorted(p for p in tools.iterdir() if p.suffix in {".go", ".py"}))
    digest = hashlib.sha256()
    for path in files:
        if path.is_symlink() or not path.is_file():
            raise ValueError("invalid runtime build input")
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).digest())
    return digest.hexdigest()


def main():
    if sys.argv[1:] != [input_digest()]:
        raise SystemExit("shared runtime inputs changed, regenerate the environment descriptors")
    for name, *args in (("install_age.py", "1.3.1"), ("install_restic.py",),
                        ("build_restic.py",), ("prepare_startup.py",)):
        subprocess.run([sys.executable, str(Path(__file__).with_name(name)), *args], check=True, timeout=720)


if __name__ == "__main__":
    main()
