"""Validate a release manifest and emit the affected build matrix."""
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVICES = {"immich-album-relay", "immich-people-share", "immich-tagger",
            "immich-unarchiver", "immich-folder-album-creator", "immich-offline-remover"}
SEMVER = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")


def load(version):
    if not SEMVER.fullmatch(version):
        raise ValueError("Invalid semantic version")
    data = json.loads((ROOT / "releases" / (version + ".json")).read_text())
    if data["version"] != version or set(data["images"]) != SERVICES:
        raise ValueError("Manifest version or service inventory mismatch")
    changed = data["changed"]
    if not changed or len(changed) != len(set(changed)) or not set(changed) <= SERVICES:
        raise ValueError("Invalid changed services")
    for service, tag in data["images"].items():
        if not SEMVER.fullmatch(tag) or (service in changed and tag != version):
            raise ValueError("Invalid image version for " + service)
        if not (ROOT / service / "Dockerfile").is_file():
            raise ValueError("Missing Dockerfile for " + service)
    return data


if __name__ == "__main__":
    version = sys.argv[1]
    data = load(version)
    if os.getenv("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            out.write("matrix=" + json.dumps({"service": data["changed"]}, separators=(",", ":")) + "\n")
            out.write("version=" + version + "\n")
    else:
        print(json.dumps(data, indent=2))
