"""Validate a private Compose file without printing resolved configuration."""
import argparse
import json
import re
import subprocess
import sys

IMAGE = re.compile(r"ghcr\.io/nothing2obvi/(immich-[a-z0-9-]+):"
                   r"([0-9]+\.[0-9]+\.[0-9]+)(?:@sha256:[a-f0-9]{64})?$")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("compose")
    parser.add_argument("--verify-registry", action="store_true")
    args = parser.parse_args()
    result = subprocess.run(
        ["docker", "compose", "-f", args.compose, "config", "--no-env-resolution", "--format", "json"],
        capture_output=True, text=True)
    if result.returncode:
        sys.exit("Compose validation failed; inspect the file locally.")
    services = json.loads(result.stdout)["services"]
    errors = []
    for name, service in services.items():
        image = service.get("image", "")
        if "build" in service or not IMAGE.fullmatch(image):
            errors.append(name + ": requires a published versioned GHCR image")
        for mount in service.get("volumes", []):
            if mount.get("type") != "bind":
                continue
            source = mount.get("source", "")
            if ("/GitHub/" in source or source.endswith((".py", ".sh", "Dockerfile"))
                    or mount.get("target") in ("/app", "/script", "/src")):
                errors.append(name + ": application source bind mount")
        if args.verify_registry and IMAGE.fullmatch(image):
            probe = subprocess.run(["docker", "buildx", "imagetools", "inspect", image],
                                   capture_output=True)
            if probe.returncode:
                errors.append(name + ": registry image unavailable")
    if errors:
        sys.exit("\n".join(errors))
    print(f"Validated {len(services)} services")


if __name__ == "__main__":
    main()
