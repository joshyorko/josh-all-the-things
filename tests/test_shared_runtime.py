import hashlib
import importlib.util
import json
import zipfile
from pathlib import Path

import pytest

from scripts import sync_runtime, verify_rcc_pins, verify_shared_runtime


def test_only_conda_is_authored_and_the_selected_freeze_is_bound_to_the_hooks():
    for path, expected in sync_runtime.descriptors().items():
        assert path.read_text() == expected
    recipe = Path("conda.yaml").read_text()
    windows = Path("environment_windows_amd64.yaml").read_text()
    frozen = Path("environment_linux_amd64_freeze.yaml").read_text()
    for package in ("python=3.13.11", "boto3==1.43.82", "zstandard==0.25.0"):
        assert all(package in text for text in (recipe, windows, frozen))
    for hook in recipe.split("rccPostInstall:\n")[1].splitlines():
        assert hook.strip() in windows and hook.strip() in frozen
    assert "josh_room" not in Path("runtime/tools/prepare_startup.py").read_text()


def test_rcc_provenance_rejects_retargeting_and_binary_or_index_drift():
    pins = json.loads(Path("runtime/rcc.json").read_bytes())
    url = pins["source"]["repository"] + "/releases/download/" + pins["version"] + "/"
    tag = {"ref": "refs/tags/" + pins["version"], "object": {"sha": pins["source"]["commit"], "type": "commit"}}
    record = {"version": pins["version"]}
    assets = []
    for key, field in verify_rcc_pins.FIELDS.items():
        pin = pins["platforms"][key]
        record[field] = pin["url"]
        assets.append({"name": pin["asset"], "browser_download_url": pin["url"], "digest": "sha256:" + pin["sha256"]})
    raw = json.dumps({"tested": [record]}).encode()
    pins["index_sha256"] = hashlib.sha256(raw).hexdigest()
    assets.append({"name": "index.json", "browser_download_url": url + "index.json", "digest": "sha256:" + pins["index_sha256"]})
    release = {"tag_name": pins["version"], "draft": False, "prerelease": False, "assets": assets}
    verify_rcc_pins.verify(pins, release, tag, raw)
    with pytest.raises(ValueError, match="index differs"):
        verify_rcc_pins.verify(pins, release, tag, raw + b" ")
    with pytest.raises(ValueError, match="tag"):
        verify_rcc_pins.verify(pins, release, {**tag, "object": {"type": "commit", "sha": "0" * 40}}, raw)
    assets[1]["digest"] = "sha256:" + "b" * 64
    with pytest.raises(ValueError, match="asset"):
        verify_rcc_pins.verify(pins, release, tag, raw)


def test_shared_tool_probe_cannot_accept_host_executables(tmp_path):
    prefix = tmp_path / "prefix"
    prefix.mkdir()
    host = tmp_path / "tool"
    host.write_bytes(b"synthetic")
    with pytest.raises(ValueError, match="prefix"):
        verify_shared_runtime.digest(host, prefix)
    link = prefix / "tool"
    link.symlink_to(host)
    with pytest.raises(ValueError, match="prefix"):
        verify_shared_runtime.digest(link, prefix)


@pytest.mark.parametrize("fault", ("source", "unchecked", "hash", "missing"))
def test_shared_import_proof_requires_individual_sources_and_checked_headers(tmp_path, fault):
    source = tmp_path / "module.py"
    source.write_bytes(b"pass\n")
    data = source.read_bytes()
    with zipfile.ZipFile(tmp_path / "josh-room-startup.zip", "w") as archive:
        for module in ("boto3", "botocore"):
            if fault == "missing" and module == "botocore":
                continue
            entry = zipfile.ZipInfo(f"{module}/runtime/module.py")
            entry.comment = hashlib.sha256(data if fault != "source" else b"other").digest()
            flags = 1 if fault == "unchecked" else 3
            digest = importlib.util.source_hash(b"other" if fault == "hash" else data)
            archive.writestr(entry, importlib.util.MAGIC_NUMBER + flags.to_bytes(4, "little") + digest)
    with pytest.raises(ValueError, match="prepared"):
        verify_shared_runtime.check_imports(tmp_path)
