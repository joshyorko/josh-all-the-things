"""Compile shared Linux dependency imports into the RCC artifact without embedding build paths."""

import hashlib
import json
import py_compile
import sys
import tempfile
import zipfile
from pathlib import Path


def build():
    import boto3  # noqa: F401

    prefix = Path(sys.prefix).resolve()
    archive = prefix / "josh-room-startup.zip"
    with tempfile.TemporaryDirectory() as scratch, zipfile.ZipFile(archive, "w") as bundle:
        output = Path(scratch) / "module.pyc"
        for name, module in sorted(sys.modules.copy().items()):
            source = getattr(module, "__file__", None)
            if not source or not source.endswith(".py") or name != module.__name__:
                continue
            if name.startswith("_sysconfigdata") or name == "__main__":
                continue
            path = Path(source).resolve()
            if path.is_relative_to(prefix):
                label = "runtime/" + path.relative_to(prefix).as_posix()
            else:
                continue
            py_compile.compile(
                source, cfile=str(output), dfile=label, doraise=True,
                invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH,
            )
            entry = zipfile.ZipInfo(f"{name}/{label}")
            entry.comment = hashlib.sha256(path.read_bytes()).digest()
            bundle.writestr(entry, output.read_bytes())
    receipt = {"schema": 1, "python": sys.implementation.cache_tag,
               "sha256": hashlib.sha256(archive.read_bytes()).hexdigest()}
    (prefix / "josh-room-startup.json").write_text(json.dumps(receipt), encoding="utf-8")


if __name__ == "__main__" and sys.platform == "linux":
    build()
