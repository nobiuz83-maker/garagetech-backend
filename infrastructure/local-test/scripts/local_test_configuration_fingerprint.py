#!/usr/bin/env python3
"""Create a non-reversible fingerprint of private LOCAL-TEST environments."""

from __future__ import annotations

import hashlib
import hmac
import pathlib
import stat
import sys


def read_application_key(environment_path: pathlib.Path) -> bytes:
    environment_status = environment_path.lstat()
    if not stat.S_ISREG(environment_status.st_mode):
        raise ValueError(f"Expected a regular private environment file: {environment_path}.")

    application_keys = [
        line.partition("=")[2]
        for line in environment_path.read_text(encoding="utf-8").splitlines()
        if line.startswith("APP_KEY=")
    ]
    if len(application_keys) != 1 or not application_keys[0]:
        raise ValueError(f"Expected one non-empty APP_KEY in {environment_path}.")
    return application_keys[0].encode("utf-8")


def create_configuration_fingerprint(environment_root: pathlib.Path, services: tuple[str, ...]) -> str:
    fingerprint = hashlib.sha256()
    for service_name in services:
        environment_path = environment_root / f"{service_name}.env"
        application_key = read_application_key(environment_path)
        service_fingerprint = hmac.new(application_key, environment_path.read_bytes(), hashlib.sha256).digest()
        fingerprint.update(service_name.encode("ascii"))
        fingerprint.update(b"\0")
        fingerprint.update(service_fingerprint)
    return fingerprint.hexdigest()


def main() -> None:
    if len(sys.argv) < 4:
        raise SystemExit("Usage: local_test_configuration_fingerprint.py OUTPUT ENV_ROOT SERVICE...")

    output_path = pathlib.Path(sys.argv[1])
    environment_root = pathlib.Path(sys.argv[2])
    fingerprint = create_configuration_fingerprint(environment_root, tuple(sys.argv[3:]))
    output_path.write_text(f"{fingerprint}\n", encoding="ascii")
    output_path.chmod(0o644)


if __name__ == "__main__":
    main()
