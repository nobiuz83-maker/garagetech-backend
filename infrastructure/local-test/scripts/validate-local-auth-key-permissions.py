#!/usr/bin/env python3
"""Validate LOCAL-TEST interservice HMAC key copies and least-privilege access."""

from __future__ import annotations

import grp
import os
import pathlib
import pwd
import re
import stat
import subprocess
import sys

from local_test_auth_key_manifest import AUTH_KEY_SPECS, expected_environment_key_paths


CONFIGURATION_ROOT = pathlib.Path("/etc/vicartech-local-test")
KEY_ROOT = CONFIGURATION_ROOT / "keys"
ENVIRONMENT_ROOT = CONFIGURATION_ROOT / "services"
SERVICE_NAMES = (
    "auth",
    "clients",
    "appointments",
    "interventions",
    "inventory",
    "billing",
    "accounting",
    "company",
)
WWW_DATA = "www-data"


def stop(message: str) -> None:
    raise SystemExit(f"LOCAL-TEST HMAC key validation stopped: {message}")


def diagnose_path(path: pathlib.Path) -> str:
    diagnostic_sections = [f"Permission diagnostics for {path}:"]
    for command in (["namei", "-l", str(path)], ["stat", "-c", "%A %U:%G %a %n", str(path)], ["getfacl", "-p", str(path)]):
        result = subprocess.run(command, check=False, capture_output=True, text=True)
        diagnostic_sections.append(result.stdout or result.stderr)
    return "\n".join(diagnostic_sections)


def account_identity(service_name: str) -> pwd.struct_passwd:
    try:
        account = pwd.getpwnam(f"vct-local-test-{service_name}")
        group = grp.getgrnam(f"vct-local-test-{service_name}")
    except KeyError as error:
        stop(f"The dedicated account/group is missing for {service_name}.")
        raise AssertionError from error
    if account.pw_gid != group.gr_gid:
        stop(f"The {service_name} account primary group does not match its dedicated group.")
    return account


def require_metadata(path: pathlib.Path, expected_uid: int, expected_gid: int, expected_mode: int) -> None:
    if path.is_symlink() or not path.is_file():
        stop(f"Expected a regular, non-symlink file: {path}\n{diagnose_path(path)}")
    file_status = path.stat(follow_symlinks=False)
    actual_mode = stat.S_IMODE(file_status.st_mode)
    if (file_status.st_uid, file_status.st_gid, actual_mode) != (expected_uid, expected_gid, expected_mode):
        stop(
            f"Unexpected owner/group/mode for {path}; expected uid={expected_uid}, gid={expected_gid}, "
            f"mode={expected_mode:04o}, got uid={file_status.st_uid}, gid={file_status.st_gid}, "
            f"mode={actual_mode:04o}.\n{diagnose_path(path)}"
        )


def require_directory_metadata(path: pathlib.Path, expected_uid: int, expected_gid: int, expected_mode: int) -> None:
    if path.is_symlink() or not path.is_dir():
        stop(f"Expected a real directory: {path}\n{diagnose_path(path)}")
    directory_status = path.stat(follow_symlinks=False)
    actual_mode = stat.S_IMODE(directory_status.st_mode)
    if (directory_status.st_uid, directory_status.st_gid, actual_mode) != (
        expected_uid,
        expected_gid,
        expected_mode,
    ):
        stop(
            f"Unexpected owner/group/mode for {path}; expected uid={expected_uid}, gid={expected_gid}, "
            f"mode={expected_mode:04o}, got uid={directory_status.st_uid}, gid={directory_status.st_gid}, "
            f"mode={actual_mode:04o}.\n{diagnose_path(path)}"
        )


def check_access(account_name: str, access_mode: str, path: pathlib.Path, expected: bool) -> None:
    result = subprocess.run(
        ["runuser", "-u", account_name, "--", "test", access_mode, str(path)],
        check=False,
        capture_output=True,
        text=True,
    )
    access_granted = result.returncode == 0
    if access_granted != expected:
        expectation = "must have" if expected else "must not have"
        stop(
            f"{account_name} {expectation} test {access_mode} access to {path}. "
            f"{result.stderr}{diagnose_path(path)}"
        )


def read_environment_entries(path: pathlib.Path) -> dict[str, list[str]]:
    entries: dict[str, list[str]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped_line = line.strip()
        if not stripped_line or stripped_line.startswith("#") or "=" not in stripped_line:
            continue
        variable_name, value = stripped_line.split("=", 1)
        entries.setdefault(variable_name, []).append(value)
    return entries


def validate_hmac_key_file(
    service_name: str,
    key_name: str,
    authorized_service_names: set[str],
    accounts: dict[str, pwd.struct_passwd],
) -> pathlib.Path:
    service_directory = KEY_ROOT / service_name
    key_path = service_directory / key_name
    service_account = accounts[service_name]

    require_directory_metadata(service_directory, 0, service_account.pw_gid, 0o750)
    require_metadata(key_path, 0, service_account.pw_gid, 0o640)
    key_contents = key_path.read_bytes()
    if re.fullmatch(rb"[a-f0-9]{64}\n", key_contents) is None:
        stop(f"The HMAC key format is not the expected 256-bit LOCAL-TEST token: {key_path}.")

    for reader_name in SERVICE_NAMES:
        reader_account = f"vct-local-test-{reader_name}"
        is_authorized_copy_owner = reader_name == service_name and reader_name in authorized_service_names
        check_access(reader_account, "-x", service_directory, is_authorized_copy_owner)
        check_access(reader_account, "-r", key_path, is_authorized_copy_owner)
        check_access(reader_account, "-w", service_directory, False)
        check_access(reader_account, "-w", key_path, False)
    check_access(WWW_DATA, "-x", service_directory, False)
    check_access(WWW_DATA, "-r", key_path, False)
    check_access(WWW_DATA, "-w", service_directory, False)
    check_access(WWW_DATA, "-w", key_path, False)
    return key_path


def main() -> None:
    if os.geteuid() != 0:
        stop("Run this read-only key preflight with sudo.")

    try:
        pwd.getpwnam(WWW_DATA)
    except KeyError as error:
        stop("The www-data account is missing.")
        raise AssertionError from error
    accounts = {service_name: account_identity(service_name) for service_name in SERVICE_NAMES}
    require_directory_metadata(KEY_ROOT, 0, 0, 0o711)
    require_directory_metadata(ENVIRONMENT_ROOT, 0, 0, 0o711)
    expected_paths = expected_environment_key_paths(str(KEY_ROOT))

    for service_name in SERVICE_NAMES:
        environment_path = ENVIRONMENT_ROOT / f"{service_name}.env"
        account = accounts[service_name]
        require_metadata(environment_path, 0, account.pw_gid, 0o640)
        environment_entries = read_environment_entries(environment_path)
        expected_service_paths = expected_paths.get(service_name, {})
        for variable_name, values in environment_entries.items():
            if variable_name.endswith(("_KEY_FILE", "_KEY_PATH")) and any(
                value.startswith(f"{KEY_ROOT}/") for value in values
            ) and variable_name not in expected_service_paths:
                stop(
                    f"Unexpected HMAC key reference {variable_name} in {environment_path}; "
                    "the LOCAL-TEST key access matrix has no authorized reader for it."
                )
        check_access(f"vct-local-test-{service_name}", "-r", environment_path, True)
        check_access(WWW_DATA, "-r", environment_path, False)
        for other_service_name in SERVICE_NAMES:
            if other_service_name != service_name:
                check_access(f"vct-local-test-{other_service_name}", "-r", environment_path, False)
        for variable_name, expected_path in expected_service_paths.items():
            values = environment_entries.get(variable_name, [])
            if values != [expected_path]:
                stop(
                    f"Incorrect or duplicate {variable_name} reference in {environment_path}; "
                    f"expected the service-local path {expected_path}."
                )

    seen_key_contents: dict[bytes, str] = {}
    for key_name, references in AUTH_KEY_SPECS:
        authorized_services = {service_name for service_name, _environment_variable in references}
        service_key_paths: dict[str, pathlib.Path] = {}
        for service_name, _environment_variable in references:
            if service_name not in service_key_paths:
                service_key_paths[service_name] = validate_hmac_key_file(
                    service_name,
                    key_name,
                    authorized_services,
                    accounts,
                )
        if set(service_key_paths) != authorized_services or len(service_key_paths) < 2:
            stop(f"The HMAC reader matrix is invalid for relationship key {key_name}.")
        relationship_copies = [key_path.read_bytes() for key_path in service_key_paths.values()]
        if any(key_copy != relationship_copies[0] for key_copy in relationship_copies[1:]):
            stop(f"The authorized service-local copies do not match for HMAC relationship key {key_name}.")
        if relationship_copies[0] in seen_key_contents:
            stop(f"The HMAC material is reused between {seen_key_contents[relationship_copies[0]]} and {key_name}.")
        seen_key_contents[relationship_copies[0]] = key_name

    check_access(WWW_DATA, "-r", ENVIRONMENT_ROOT / "clients.env", False)
    print("All interservice HMAC key references and service-local copies passed the eight-service access checks.")
    print("Every relationship has matching copies; only its declared participant accounts can read their own copies.")


if __name__ == "__main__":
    main()
