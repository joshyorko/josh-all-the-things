"""Check the tagged RCC release against the reviewed native asset and index pins."""

import hashlib
import json
import sys
from pathlib import Path

FIELDS = {"linux_amd64": "linux", "linux_arm64": "linuxarm64", "windows_amd64": "windows"}


def verify(pins, release, tag, index):
    version, source = pins["version"], pins["source"]
    if (source["repository"] != "https://github.com/joshyorko/rcc" or source["tag"] != version
            or tag["ref"] != "refs/tags/" + version or tag["object"]["type"] != "commit"
            or tag["object"]["sha"] != source["commit"] or release["tag_name"] != version
            or release["draft"] is not False or release["prerelease"] is not False):
        raise ValueError("RCC release or tag does not match the pinned source")
    prefix = f"{source['repository']}/releases/download/{version}/"

    def asset(name, expected):
        entry, = (item for item in release["assets"] if item["name"] == name)
        if entry["browser_download_url"] != prefix + name or entry["digest"] != "sha256:" + expected:
            raise ValueError(f"unexpected RCC release asset {name}")

    asset("index.json", pins["index_sha256"])
    if hashlib.sha256(index).hexdigest() != pins["index_sha256"]:
        raise ValueError("RCC index differs from its pin")
    record, = (row for row in json.loads(index)["tested"] if row["version"] == version)
    if pins["platforms"].keys() != FIELDS.keys():
        raise ValueError("incomplete RCC platform set")
    for key, field in FIELDS.items():
        pin = pins["platforms"][key]
        asset(pin["asset"], pin["sha256"])
        if pin["url"] != prefix + pin["asset"] or record[field] != pin["url"]:
            raise ValueError(f"RCC index mismatch for {key}")


if __name__ == "__main__":
    release, tag, index = map(Path, sys.argv[1:])
    verify(json.loads(Path("runtime/rcc.json").read_bytes()), json.loads(release.read_bytes()),
           json.loads(tag.read_bytes()), index.read_bytes())
