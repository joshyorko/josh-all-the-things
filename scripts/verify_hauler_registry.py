"""Exercise Hauler's registry upload and read back the Windows file probe."""

import hashlib
import json
import sys
import tempfile
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

from verify_hauler_runtime import verify_owned_hauler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from jat.hauler import HaulerAdapter
from jat.models import ServeRequest
from jat.process import ProcessRunner
from jat.services import _registry_config
from jat.serving import serve_children


def verify_probe(store: Path, payload: Path) -> None:
    pin = json.loads((ROOT / "runtime/hauler.json").read_text())["hauler"]["version"]
    binary = verify_owned_hauler(pin)["hauler"]
    entry, = json.loads((store / "index.json").read_bytes())["manifests"]
    expected = payload.read_bytes()

    class Verified(Exception):
        """Stop the foreground registry through its normal cleanup path."""

    def check(endpoints):
        url = urlsplit(endpoints.registry_url)
        if url.hostname != "127.0.0.1" or endpoints.registry_bind != "loopback":
            raise ValueError("Expected the owned loopback registry")

        def get(path, descriptor):
            connection = HTTPConnection(url.hostname, url.port, timeout=10)
            try:
                connection.request("GET", "/v2/hauler/probe.txt/" + path,
                                   headers={"Accept": descriptor["mediaType"]})
                response = connection.getresponse()
                data = response.read(descriptor["size"] + 1)
                if (response.status != 200 or len(data) != descriptor["size"]
                        or "sha256:" + hashlib.sha256(data).hexdigest() != descriptor["digest"]):
                    raise ValueError(f"Registry content mismatch at {path}")
                return data
            finally:
                connection.close()

        manifest = json.loads(get("manifests/latest", entry))
        layer, = manifest["layers"]
        get("blobs/" + manifest["config"]["digest"], manifest["config"])
        if get("blobs/" + layer["digest"], layer) != expected:
            raise ValueError("Registry returned a different file")
        raise Verified

    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch)
        registry = root / "registry"
        registry.mkdir()
        try:
            serve_children(
                HaulerAdapter(ProcessRunner(), executable=binary), store, root, registry,
                root / "files", root / "registry.yaml", "registry",
                ServeRequest(haul=store, mode="registry", startup_timeout=60),
                _registry_config, check, print,
            )
        except Verified:
            print(json.dumps({"hauler": pin, "registry": "loopback", "verified_manifest": entry["digest"]}))
            return
        raise RuntimeError("Hauler registry verification did not complete")


if __name__ == "__main__":
    verify_probe(Path(sys.argv[1]), Path(sys.argv[2]))
