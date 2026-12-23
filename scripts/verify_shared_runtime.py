"""Probe the acquired prefix with isolated Python. Never search a host PATH."""

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
from pathlib import Path


def digest(path, prefix):
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(prefix):
        raise ValueError(f"{path.name} is not owned by the acquired prefix")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def probe():
    import boto3
    import zstandard

    prefix = Path(os.environ["CONDA_PREFIX"]).resolve(strict=True)
    if not sys.flags.isolated or Path(sys.prefix).resolve() != prefix:
        raise ValueError("expected an isolated artifact interpreter")
    for path in (sys.executable, boto3.__file__, zstandard.__file__):
        if not Path(path).resolve(strict=True).is_relative_to(prefix):
            raise ValueError("shared runtime resolved outside the acquired prefix")
    versions = {"python": platform.python_version(), "boto3": boto3.__version__, "zstandard": zstandard.__version__}
    if versions != {"python": "3.13.11", "boto3": "1.43.82", "zstandard": "0.25.0"}:
        raise ValueError("unexpected shared package version")
    proof = {**versions, "age": "1.3.1", "restic": "0.19.1", "protocol": 1, "imports_sha256": None}
    binary = prefix / ("Scripts" if os.name == "nt" else "bin")
    for name, key in (("age", "age"), ("age-keygen", "age_keygen"),
                      ("restic", "restic"), ("josh-room-restic", "reader")):
        executable = binary / (name + (".exe" if os.name == "nt" else ""))
        proof[key + "_sha256"] = digest(executable, prefix)
        if name.startswith("age"):
            actual = subprocess.check_output([str(executable), "--version"], timeout=10, text=True)
            if actual.strip() != "v" + proof["age"]:
                raise ValueError("wrong age executable")
        else:
            version = subprocess.check_output([str(executable), "version"], timeout=10, text=True)
            if version.split()[:2] != ["restic", proof["restic"]]:
                raise ValueError("wrong Restic executable")
        if key == "reader":
            for command in ("room-read", "room-inspect", "room-append"):
                subprocess.run([str(executable), command, "--help"], check=True, timeout=10, stdout=subprocess.DEVNULL)
    for key, filename in (("restic", "jat-restic.json"), ("reader", "josh-room-restic-reader.json")):
        path = prefix / filename
        digest(path, prefix)
        record = json.loads(path.read_bytes())
        if record["binary_sha256"] != proof[key + "_sha256"]:
            raise ValueError("Restic executable differs from installation receipt")
        if key == "reader" and (record["inspect_protocol"], record["append_protocol"]) != (1, 1):
            raise ValueError("missing exact reader/writer protocol")
    if sys.platform == "linux":
        proof["imports_sha256"] = digest(prefix / "josh-room-startup.zip", prefix)
        receipt = prefix / "josh-room-startup.json"
        digest(receipt, prefix)
        if json.loads(receipt.read_bytes()) != {
            "schema": 1, "python": sys.implementation.cache_tag, "sha256": proof["imports_sha256"],
        }:
            raise ValueError("shared import archive does not match its receipt")
    return proof


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path)
    mode.add_argument("--compare", type=Path)
    args = parser.parse_args()
    proof = probe()
    if args.output:
        with args.output.open("x", encoding="utf-8") as stream:
            json.dump(proof, stream, sort_keys=True)
    elif json.loads(args.compare.read_bytes())["verified_shared_runtime"] != proof:
        raise ValueError("shared runtime changed since qualification")


if __name__ == "__main__":
    main()
