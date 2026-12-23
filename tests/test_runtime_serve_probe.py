import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import verify_jat_serve


@pytest.mark.skipif(not os.environ.get("CONDA_PREFIX") or not shutil.which("hauler"),
                    reason="requires the acquired Hauler executable")
def test_registry_upload_and_readback_rejects_wrong_payload(tmp_path):
    payload = tmp_path / "payload file.txt"
    payload.write_bytes(b"synthetic registry probe\n")
    store = tmp_path / "store"
    subprocess.run(["hauler", "--store", str(store), "store", "add", "file",
                    payload.name, "--name", "probe.txt"], cwd=tmp_path, check=True, timeout=30)
    command = [sys.executable, "scripts/verify_hauler_registry.py", str(store), str(payload)]
    passed = subprocess.run(command, capture_output=True, check=True, timeout=90)
    result = json.loads(passed.stdout)
    assert result["registry"] == "loopback"
    assert result["verified_manifest"] == json.loads((store / "index.json").read_bytes())["manifests"][0]["digest"]

    payload.write_bytes(b"unexpected file\n")
    rejected = subprocess.run(command, capture_output=True, check=False, timeout=90)
    assert rejected.returncode != 0
    assert b"Registry returned a different file" in rejected.stderr


def test_serve_probe_downloads_content_and_stops_owned_child(tmp_path, monkeypatch):
    content = b'synthetic workspace archive'
    (tmp_path / 'joshs-all-the-things-workspace.tar.zst').write_bytes(content)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    original = subprocess.Popen
    children = []

    def start_server(_argv, **options):
        child = original([sys.executable, '-m', 'http.server', str(port), '--bind', '127.0.0.1'], cwd=tmp_path, **options)
        children.append(child)
        return child

    monkeypatch.setattr(verify_jat_serve.subprocess, 'Popen', start_server)
    verify_jat_serve.verify_serving(Path('synthetic.haul'), tmp_path / 'probe', port)
    assert (tmp_path / 'probe/served-workspace.tar.zst').read_bytes() == content
    assert len(children) == 1 and children[0].poll() is not None
