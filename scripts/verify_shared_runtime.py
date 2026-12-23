"""Probe the acquired prefix with isolated Python. Never search a host PATH."""

import argparse
import hashlib
import importlib.util
import json
import os
import platform
import py_compile
import secrets
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


def digest(path, prefix):
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(prefix):
        raise ValueError(f"{path.name} is not owned by the acquired prefix")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_imports(prefix):
    with tempfile.TemporaryDirectory() as temporary, zipfile.ZipFile(prefix / "josh-room-startup.zip") as entries:
        rebuilt = Path(temporary) / "module.pyc"
        names = set()
        for entry in entries.infolist():
            name, sep, relative = entry.filename.partition("/runtime/")
            source = prefix / relative
            if (not sep or name in names or not relative.endswith(".py")
                    or entry.compress_type != zipfile.ZIP_STORED or entry.file_size > 4 * 1024**2
                    or source.resolve(strict=True) != source or not source.is_relative_to(prefix)):
                raise ValueError("unsafe prepared import")
            content = source.read_bytes()
            header = importlib.util.MAGIC_NUMBER + b"\x03\x00\x00\x00" + importlib.util.source_hash(content)
            compiled = entries.read(entry)
            if entry.comment != hashlib.sha256(content).digest() or not compiled.startswith(header):
                raise ValueError("prepared import differs from its source")
            py_compile.compile(str(source), cfile=str(rebuilt), dfile="runtime/" + relative,
                               doraise=True, invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH)
            if compiled != rebuilt.read_bytes():
                raise ValueError("prepared bytecode differs from its source")
            names.add(name)
        if not {"boto3", "botocore"}.issubset(names):
            raise ValueError("prepared dependency imports missing")


def check_backup(restic, reader):
    """Write and independently read one changed file through the native Save tools."""
    with tempfile.TemporaryDirectory(prefix="jat-check-") as temporary:
        root = Path(temporary).resolve()
        workspace = root / "workspace"
        workspace.mkdir()
        password = root / "password"
        password.write_bytes(secrets.token_hex(32).encode())
        password.chmod(0o600)
        environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("RESTIC_")}
        environment.update(RESTIC_REPOSITORY=str(root / "repo"), RESTIC_PASSWORD_FILE=str(password))

        def run(executable, *arguments, commands=b""):
            return subprocess.run([str(executable), "--no-cache", *arguments], env=environment,
                                  input=commands, capture_output=True, check=True, timeout=90, cwd=workspace).stdout

        run(restic, "init", "--repository-version", "2")
        repository = json.loads(run(restic, "cat", "config"))["id"]
        payload = workspace / "check.txt"
        payload.write_bytes(b"initial")
        run(restic, "backup", ".")
        parent, = json.loads(run(restic, "snapshots", "--json"))
        tag = "composition:jat-" + "a" * 32
        expected = b"verified child bytes"
        payload.write_bytes(expected)
        if sys.platform == "linux":
            excludes = "excludes-" + "c" * 32
            (root / excludes).touch(mode=0o600)
            commands = f"snapshot {parent['id']}\nbackup {excludes}\n".encode()
            run(reader, "room-append", repository, parent["id"], tag, str(root), commands=commands)
        else:
            run(restic, "backup", "--parent", parent["id"], "--tag", tag, ".")
        saved, = json.loads(run(restic, "snapshots", "--tag", tag, "--json"))
        if saved["parent"] != parent["id"] or saved["tree"] == parent["tree"]:
            raise ValueError("unverified Restic parent or tree")
        snapshot = saved["id"]
        frame = run(reader, "room-inspect", repository, commands=f"snapshot {snapshot}\n".encode())
        if (len(frame) < 8 or int.from_bytes(frame[:4], "big") != len(frame) - 8
                or frame[-4:] != bytes(4) or json.loads(frame[4:-4])["id"] != snapshot):
            raise ValueError("unverified Restic snapshot")
        if run(reader, "room-read", repository, snapshot, saved["tree"], "/check.txt", "64") != expected:
            raise ValueError("Restic did not recover the captured bytes")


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
    executables = {}
    for name, key in (("age", "age"), ("age-keygen", "age_keygen"),
                      ("restic", "restic"), ("josh-room-restic", "reader")):
        executable = binary / (name + (".exe" if os.name == "nt" else ""))
        proof[key + "_sha256"] = digest(executable, prefix)
        executables[key] = executable
        if name.startswith("age"):
            actual = subprocess.check_output([str(executable), "--version"], timeout=10, text=True)
            if actual.strip() != "v" + proof["age"]:
                raise ValueError("wrong age executable")
        else:
            version = subprocess.check_output([str(executable), "version"], timeout=10, text=True)
            if version.split()[:2] != ["restic", proof["restic"]]:
                raise ValueError("wrong Restic executable")
    for key, filename in (("restic", "jat-restic.json"), ("reader", "josh-room-restic-reader.json")):
        path = prefix / filename
        digest(path, prefix)
        record = json.loads(path.read_bytes())
        if record["binary_sha256"] != proof[key + "_sha256"]:
            raise ValueError("Restic executable differs from installation receipt")
        if key == "reader" and (
            record["inspect_protocol"] != 1 or record.get("append_protocol") != (1 if sys.platform == "linux" else None)
        ):
            raise ValueError("unexpected native reader/writer protocol")
    check_backup(executables["restic"], executables["reader"])
    proof["verified_writer"] = "room-append-v1" if sys.platform == "linux" else "restic-backup"
    if sys.platform == "linux":
        proof["imports_sha256"] = digest(prefix / "josh-room-startup.zip", prefix)
        receipt = prefix / "josh-room-startup.json"
        digest(receipt, prefix)
        if json.loads(receipt.read_bytes()) != {
            "schema": 1, "python": sys.implementation.cache_tag, "sha256": proof["imports_sha256"],
        }:
            raise ValueError("shared import archive does not match its receipt")
        check_imports(prefix)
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
