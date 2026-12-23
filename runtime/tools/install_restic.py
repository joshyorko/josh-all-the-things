"""Install upstream Restic alongside the separately built exact reader/writer."""

import bz2
import hashlib
import json
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from build_restic import RESTIC, download
from transport import platform_key

PINS = {
    "linux-amd64": ("linux_amd64.bz2", 10_107_515, "f415415624dcc452f2a02b8c33641791a8c6d6d3b65bbb3543fcf9a25151585c"),
    "linux-arm64": ("linux_arm64.bz2", 9_044_264, "a5f64aaab53d51e311fa3829124c5b703f2d14cf187d8640b6be3b2b49376465"),
    "windows-amd64": ("windows_amd64.zip", 11_237_567, "da948ad707ed690426473aaba2046cd61f8f90f6f0e7dab6be0d5796531de67d"),
}
MAX_BINARY = 64 * 1024**2


def unpack(archive, windows):
    if not windows:
        with bz2.open(archive, "rb") as stream:
            return stream.read(MAX_BINARY + 1)
    with zipfile.ZipFile(archive) as bundle:
        name = f"restic_{RESTIC}_windows_amd64.exe"
        item, = (info for info in bundle.infolist() if info.filename == name)
        if stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG) or item.file_size > MAX_BINARY:
            raise ValueError("invalid Restic archive member")
        with bundle.open(item) as stream:
            return stream.read(MAX_BINARY + 1)


def main():
    suffix, size, digest = PINS[platform_key()]
    asset = f"restic_{RESTIC}_{suffix}"
    windows = sys.platform == "win32"
    with tempfile.TemporaryDirectory() as work:
        archive = Path(work) / asset
        download(f"https://github.com/restic/restic/releases/download/v{RESTIC}/{asset}", archive, digest, size)
        if archive.stat().st_size != size:
            raise ValueError("incomplete Restic archive")
        data = unpack(archive, windows)
    if not 0 < len(data) <= MAX_BINARY:
        raise ValueError("invalid Restic binary size")
    prefix = Path(sys.prefix)
    target = prefix / ("Scripts/restic.exe" if windows else "bin/restic")
    with target.open("xb") as output:
        output.write(data)
    target.chmod(0o755)
    version = subprocess.check_output([str(target), "version"], text=True, timeout=10)
    if version.split()[:2] != ["restic", RESTIC]:
        raise ValueError("unexpected Restic version")
    receipt = {"version": RESTIC, "archive_sha256": digest, "binary_sha256": hashlib.sha256(data).hexdigest()}
    with (prefix / "jat-restic.json").open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, sort_keys=True)


if __name__ == "__main__":
    main()
