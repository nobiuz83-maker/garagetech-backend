#!/usr/bin/env python3
"""Create LOCAL-TEST-only Laravel environment and HMAC key files."""

from __future__ import annotations

import base64
import argparse
import os
import pathlib
import pwd
import re
import secrets
import shutil
import stat
import tempfile

from local_test_auth_key_manifest import AUTH_KEY_SPECS, expected_environment_key_paths


REPOSITORY_ROOT = pathlib.Path(__file__).resolve().parents[3]
CONFIGURATION_ROOT = pathlib.Path("/etc/vicartech-local-test")
DATABASE_ROOT = CONFIGURATION_ROOT / "database"
ENVIRONMENT_ROOT = CONFIGURATION_ROOT / "services"
KEY_ROOT = CONFIGURATION_ROOT / "keys"
PKI_ROOT = CONFIGURATION_ROOT / "pki"
SERVICES = (
    "auth",
    "clients",
    "appointments",
    "interventions",
    "inventory",
    "billing",
    "accounting",
    "company",
)
AUTH_CONSUMERS = ("clients", "appointments", "interventions", "inventory", "billing", "accounting")
LOCAL_TEST_URL = "https://vicartech-local.localhost:8444"
AUTH_SESSION_COOKIE = "vicartech-local-test-auth-session"


def require_root() -> None:
    if os.geteuid() != 0:
        raise SystemExit("Run this LOCAL-TEST environment preparation script with sudo.")


def read_environment(path: pathlib.Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped_line = line.strip()
        if not stripped_line or stripped_line.startswith("#") or "=" not in stripped_line:
            continue
        key, value = stripped_line.split("=", 1)
        values[key] = value
    return values


def render_environment(values: dict[str, str]) -> str:
    return "".join(f"{key}={value}\n" for key, value in values.items())


def require_regular_private_file(path: pathlib.Path, expected_group: int) -> None:
    try:
        file_status = path.lstat()
    except FileNotFoundError as error:
        raise SystemExit(f"A required LOCAL-TEST file is missing: {path}.") from error
    if not stat.S_ISREG(file_status.st_mode):
        raise SystemExit(f"Expected a regular LOCAL-TEST file at {path}.")
    if stat.S_IMODE(file_status.st_mode) != 0o640 or file_status.st_uid != 0 or file_status.st_gid != expected_group:
        raise SystemExit(f"LOCAL-TEST file ownership or permissions need manual review: {path}.")


def update_environment_key_paths(path: pathlib.Path, expected_paths: dict[str, str]) -> bool:
    original_lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    updated_lines = list(original_lines)
    for environment_variable, expected_path in expected_paths.items():
        matching_indexes = [
            index
            for index, line in enumerate(original_lines)
            if line.partition("=")[0] == environment_variable
        ]
        if len(matching_indexes) != 1:
            raise SystemExit(
                f"Expected exactly one {environment_variable} entry in {path}; no key or environment value was changed."
            )
        line_index = matching_indexes[0]
        line_ending = "\r\n" if original_lines[line_index].endswith("\r\n") else "\n"
        updated_lines[line_index] = f"{environment_variable}={expected_path}{line_ending}"

    updated_content = "".join(updated_lines)
    original_content = "".join(original_lines)
    if updated_content == original_content:
        return False

    return replace_environment_content_atomically(path, updated_content)


def replace_environment_content_atomically(path: pathlib.Path, updated_content: str) -> bool:
    original_content = path.read_text(encoding="utf-8")
    if updated_content == original_content:
        return False

    original_status = path.stat()
    temporary_descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.repair.", dir=path.parent)
    temporary_path = pathlib.Path(temporary_name)
    try:
        with os.fdopen(temporary_descriptor, "w", encoding="utf-8", newline="") as temporary_file:
            temporary_file.write(updated_content)
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        shutil.copystat(path, temporary_path, follow_symlinks=False)
        os.chown(temporary_path, original_status.st_uid, original_status.st_gid)
        os.chmod(temporary_path, stat.S_IMODE(original_status.st_mode))
        os.replace(temporary_path, path)
        directory_descriptor = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_descriptor)
        finally:
            os.close(directory_descriptor)
    finally:
        temporary_path.unlink(missing_ok=True)
    return True


def ensure_environment_key_path(path: pathlib.Path, environment_variable: str, expected_path: str) -> bool:
    entries = read_environment_entries_for_provisioning(path)
    existing_values = entries.get(environment_variable, [])
    if len(existing_values) > 1:
        raise SystemExit(f"Expected at most one {environment_variable} entry in {path}; no environment value was changed.")
    if existing_values:
        return update_environment_key_paths(path, {environment_variable: expected_path})

    original_content = path.read_text(encoding="utf-8")
    line_ending = "\r\n" if "\r\n" in original_content else "\n"
    separator = "" if not original_content or original_content.endswith(("\n", "\r")) else line_ending
    updated_content = f"{original_content}{separator}{environment_variable}={expected_path}{line_ending}"
    return replace_environment_content_atomically(path, updated_content)


def remove_known_environment_key_path(
    path: pathlib.Path,
    environment_variable: str,
    obsolete_path: str,
) -> bool:
    entries = read_environment_entries_for_provisioning(path)
    existing_values = entries.get(environment_variable, [])
    if not existing_values:
        return False
    if existing_values != [obsolete_path]:
        raise SystemExit(f"The obsolete {environment_variable} entry needs manual review in {path}.")

    original_lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    updated_lines = [
        line for line in original_lines
        if line.partition("=")[0] != environment_variable
    ]
    return replace_environment_content_atomically(path, "".join(updated_lines))


def validate_legacy_company_extension(
    planned_key_paths: dict[tuple[str, str], pathlib.Path],
    planned_environment_paths: dict[str, pathlib.Path],
    key_specs: list[tuple[str, tuple[str, ...]]],
    accounts: dict[str, pwd.struct_passwd],
) -> dict[str, bytes]:
    """Validate the seven-service baseline and resolve safe Company key material."""
    if not ENVIRONMENT_ROOT.is_dir() or ENVIRONMENT_ROOT.is_symlink():
        raise SystemExit("The existing LOCAL-TEST service environment directory is missing or unsafe.")
    if not KEY_ROOT.is_dir() or KEY_ROOT.is_symlink():
        raise SystemExit("The existing LOCAL-TEST HMAC key directory is missing or unsafe.")
    company_key_directory = KEY_ROOT / "company"
    if company_key_directory.is_symlink():
        raise SystemExit("Refusing to provision through a CompanyService key-directory symlink.")
    if company_key_directory.exists() and not company_key_directory.is_dir():
        raise SystemExit("The CompanyService key path is not a directory; preserve it for manual review.")
    company_environment_path = planned_environment_paths["company"]
    if company_environment_path.exists() or company_environment_path.is_symlink():
        if company_environment_path.is_symlink() or not company_environment_path.is_file():
            raise SystemExit("The CompanyService environment path is unsafe; preserve it for manual review.")

    legacy_services = tuple(service_name for service_name in SERVICES if service_name != "company")
    new_company_relationship = "auth-v1-company.key"
    company_key_sources: dict[str, bytes] = {}

    for service_name in legacy_services:
        require_regular_private_file(planned_environment_paths[service_name], accounts[service_name].pw_gid)
    for key_name, participating_services in key_specs:
        if key_name == new_company_relationship:
            continue
        for service_name in participating_services:
            if service_name != "company":
                require_regular_private_file(
                    planned_key_paths[(service_name, key_name)],
                    accounts[service_name].pw_gid,
                )

        legacy_paths = [
            planned_key_paths[(service_name, key_name)]
            for service_name in participating_services
            if service_name != "company"
        ]
        if not legacy_paths:
            continue

        source_path = legacy_paths[0]
        source_bytes = source_path.read_bytes()
        if re.fullmatch(rb"[a-f0-9]{64}\n", source_bytes) is None:
            raise SystemExit(f"The existing relationship key is invalid: {source_path}.")
        if any(path.read_bytes() != source_bytes for path in legacy_paths[1:]):
            raise SystemExit(f"The existing LOCAL-TEST HMAC key copies do not match: {key_name}.")
        if "company" in participating_services:
            company_path = planned_key_paths[("company", key_name)]
            if company_path.exists() or company_path.is_symlink():
                require_regular_private_file(company_path, accounts["company"].pw_gid)
                if company_path.read_bytes() != source_bytes:
                    raise SystemExit(f"An existing CompanyService HMAC key needs manual review: {key_name}.")
            company_key_sources[key_name] = source_bytes

    auth_company_path = planned_key_paths[("auth", new_company_relationship)]
    company_company_path = planned_key_paths[("company", new_company_relationship)]
    new_relationship_copies: dict[str, bytes] = {}
    for service_name, key_path in (("auth", auth_company_path), ("company", company_company_path)):
        if not key_path.exists() and not key_path.is_symlink():
            continue
        require_regular_private_file(key_path, accounts[service_name].pw_gid)
        key_bytes = key_path.read_bytes()
        if re.fullmatch(rb"[a-f0-9]{64}\n", key_bytes) is None:
            raise SystemExit(f"An existing CompanyService HMAC key is invalid: {service_name}/{new_company_relationship}.")
        new_relationship_copies[service_name] = key_bytes

    if len(set(new_relationship_copies.values())) > 1:
        raise SystemExit("Existing auth-v1-company.key copies differ; preserve them for manual review.")
    company_key_sources[new_company_relationship] = next(
        iter(new_relationship_copies.values()),
        (secrets.token_hex(32) + "\n").encode("ascii"),
    )

    return company_key_sources


def install_company_relationship_keys(
    planned_key_paths: dict[tuple[str, str], pathlib.Path],
    key_materials: dict[str, bytes],
    accounts: dict[str, pwd.struct_passwd],
) -> None:
    """Install only missing Company extension copies after validating every destination."""
    destinations = [
        (service_name, key_name, planned_key_paths[(service_name, key_name)])
        for key_name in key_materials
        for service_name in ("auth", "company")
        if (service_name, key_name) in planned_key_paths
    ]
    for service_name in ("auth", "company"):
        service_key_directory = KEY_ROOT / service_name
        if service_key_directory.is_symlink():
            raise SystemExit(f"The {service_name} HMAC directory is unsafe: {service_key_directory}.")
        if service_key_directory.exists():
            directory_status = service_key_directory.lstat()
            if (
                not stat.S_ISDIR(directory_status.st_mode)
                or directory_status.st_uid != 0
                or directory_status.st_gid != accounts[service_name].pw_gid
                or stat.S_IMODE(directory_status.st_mode) != 0o750
            ):
                raise SystemExit(f"The {service_name} HMAC directory needs manual review: {service_key_directory}.")
        elif service_name != "company":
            raise SystemExit(f"The existing {service_name} HMAC directory is missing: {service_key_directory}.")

    for service_name, key_name, destination in destinations:
        if destination.is_symlink():
            raise SystemExit(f"An existing CompanyService HMAC path is unsafe: {service_name}/{key_name}.")
        if destination.exists():
            require_regular_private_file(destination, accounts[service_name].pw_gid)
            if destination.read_bytes() != key_materials[key_name]:
                raise SystemExit(f"An existing CompanyService HMAC key needs manual review: {service_name}/{key_name}.")

    for service_name, key_name, destination in destinations:
        if destination.exists():
            continue
        if not destination.parent.exists():
            destination.parent.mkdir(mode=0o750, parents=True)
            os.chown(destination.parent, 0, accounts[service_name].pw_gid)
            os.chmod(destination.parent, 0o750)
        descriptor, temporary_name = tempfile.mkstemp(prefix=f".{key_name}.provision.", dir=destination.parent)
        temporary_path = pathlib.Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as staged_key:
                staged_key.write(key_materials[key_name])
                staged_key.flush()
                os.fsync(staged_key.fileno())
            os.chown(temporary_path, 0, accounts[service_name].pw_gid)
            os.chmod(temporary_path, 0o640)
            try:
                os.link(temporary_path, destination)
            except FileExistsError:
                require_regular_private_file(destination, accounts[service_name].pw_gid)
                if destination.read_bytes() != key_materials[key_name]:
                    raise SystemExit(f"A concurrently created CompanyService HMAC key needs manual review: {service_name}/{key_name}.")
        finally:
            temporary_path.unlink(missing_ok=True)


def read_environment_entries_for_provisioning(path: pathlib.Path) -> dict[str, list[str]]:
    entries: dict[str, list[str]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
            continue
        variable_name, value = line.split("=", 1)
        entries.setdefault(variable_name, []).append(value)
    return entries


def company_extension_environment_key_paths(
    key_specs: list[tuple[str, tuple[str, ...]]],
    expected_paths_by_service: dict[str, dict[str, str]],
) -> dict[str, dict[str, str]]:
    company_relationship_names = {
        key_name
        for key_name, participating_services in key_specs
        if "company" in participating_services
    }
    extension_paths: dict[str, dict[str, str]] = {}
    for key_name, service_references in AUTH_KEY_SPECS:
        if key_name not in company_relationship_names:
            continue
        for service_name, environment_variable in service_references:
            extension_paths.setdefault(service_name, {})[environment_variable] = (
                expected_paths_by_service[service_name][environment_variable]
            )
    return extension_paths


def historical_environment_key_paths(
    key_specs: list[tuple[str, tuple[str, ...]]],
    expected_paths_by_service: dict[str, dict[str, str]],
) -> dict[str, dict[str, str]]:
    company_relationship_names = {
        key_name
        for key_name, participating_services in key_specs
        if "company" in participating_services
    }
    historical_paths: dict[str, dict[str, str]] = {}
    for key_name, service_references in AUTH_KEY_SPECS:
        if key_name in company_relationship_names:
            continue
        for service_name, environment_variable in service_references:
            historical_paths.setdefault(service_name, {})[environment_variable] = (
                expected_paths_by_service[service_name][environment_variable]
            )
    return historical_paths


def find_missing_environment_key_paths(
    environment_paths: dict[str, pathlib.Path],
    expected_paths_by_service: dict[str, dict[str, str]],
) -> tuple[tuple[str, str, str], ...]:
    missing_references: list[tuple[str, str, str]] = []
    for service_name, expected_paths in expected_paths_by_service.items():
        environment_path = environment_paths[service_name]
        if environment_path.is_symlink():
            raise SystemExit(f"The {service_name} LOCAL-TEST environment path is unsafe: {environment_path}.")
        if not environment_path.exists():
            missing_references.extend(
                (service_name, variable_name, expected_path)
                for variable_name, expected_path in expected_paths.items()
            )
            continue
        if not environment_path.is_file():
            raise SystemExit(f"The {service_name} LOCAL-TEST environment is not a regular file: {environment_path}.")

        environment_entries = read_environment_entries_for_provisioning(environment_path)
        for variable_name, expected_path in expected_paths.items():
            existing_values = environment_entries.get(variable_name, [])
            if len(existing_values) > 1:
                raise SystemExit(
                    f"Duplicate {variable_name} references need manual review in {environment_path}."
                )
            if existing_values and existing_values != [expected_path]:
                raise SystemExit(
                    f"Incorrect {variable_name} reference needs manual review in {environment_path}."
                )
            if not existing_values:
                missing_references.append((service_name, variable_name, expected_path))

    return tuple(missing_references)


def validate_existing_company_environment(
    company_environment_path: pathlib.Path,
    company_group_id: int,
    database_password: str,
) -> None:
    if not company_environment_path.exists() and not company_environment_path.is_symlink():
        return
    if company_environment_path.is_symlink() or not company_environment_path.is_file():
        raise SystemExit("The existing CompanyService environment path is unsafe; preserve it for manual review.")
    environment_status = company_environment_path.stat(follow_symlinks=False)
    if (
        environment_status.st_uid != 0
        or environment_status.st_gid != company_group_id
        or stat.S_IMODE(environment_status.st_mode) != 0o640
    ):
        raise SystemExit("The existing CompanyService environment permissions need manual review.")
    environment_values = read_environment(company_environment_path)
    environment_entries = read_environment_entries_for_provisioning(company_environment_path)
    expected_key_paths = expected_environment_key_paths(str(KEY_ROOT)).get("company", {})
    for variable_name, expected_value in expected_key_paths.items():
        values = environment_entries.get(variable_name, [])
        if len(values) > 1 or (values and values != [expected_value]):
            raise SystemExit("The existing CompanyService environment needs manual review.")
    obsolete_company_reference = KEY_ROOT / "company" / "auth-v1-company.key"
    for variable_name, values in environment_entries.items():
        if variable_name == "COMPANY_AUTH_INTERNAL_KEY_FILE":
            if values != [str(obsolete_company_reference)]:
                raise SystemExit("The obsolete CompanyService HMAC reference needs manual review.")
        elif variable_name.endswith(("_KEY_FILE", "_KEY_PATH")) and any(
            value.startswith(f"{KEY_ROOT}/") for value in values
        ) and variable_name not in expected_key_paths:
            raise SystemExit(f"The existing CompanyService HMAC reference is not authorized: {variable_name}.")
    if not re.fullmatch(r"base64:[A-Za-z0-9+/]{43}=?", environment_values.get("APP_KEY", "")):
        raise SystemExit("The existing CompanyService APP_KEY needs manual review.")
    if environment_values.get("DB_PASSWORD") != database_password:
        raise SystemExit("The existing CompanyService database credential needs manual review.")
    if (
        environment_values.get("APP_ENV") != "local"
        or environment_values.get("APP_DEBUG") != "false"
        or environment_values.get("APP_URL") != LOCAL_TEST_URL
        or environment_values.get("DB_DATABASE") != "vicartech_local_test_company"
        or environment_values.get("DB_USERNAME") != "vicartech_local_test_company"
    ):
        raise SystemExit("The existing CompanyService environment needs manual review.")


def service_account(service_name: str) -> pwd.struct_passwd:
    try:
        return pwd.getpwnam(f"vct-local-test-{service_name}")
    except KeyError as error:
        raise SystemExit(f"Create the dedicated vct-local-test account for {service_name} first.") from error


def stage_relationship_key(
    stage_root: pathlib.Path,
    key_name: str,
    service_names: tuple[str, ...],
) -> tuple[pathlib.Path, ...]:
    secret_value = secrets.token_hex(32)
    staged_paths: list[pathlib.Path] = []
    for service_name in service_names:
        service_key_directory = stage_root / "keys" / service_name
        service_key_directory.mkdir(parents=True, exist_ok=True, mode=0o750)
        staged_key = service_key_directory / key_name
        staged_key.write_text(secret_value + "\n", encoding="ascii")
        os.chmod(staged_key, 0o640)
        staged_paths.append(staged_key)
    return tuple(staged_paths)


def company_environment_values(database_password: str) -> dict[str, str]:
    example_path = REPOSITORY_ROOT / "services" / "company-service" / ".env.example"
    if not example_path.is_file():
        raise SystemExit("The checked-in CompanyService environment example is missing.")

    values = read_environment(example_path)
    values.update(
        {
            "APP_ENV": "local",
            "APP_KEY": "base64:" + base64.b64encode(secrets.token_bytes(32)).decode("ascii"),
            "APP_DEBUG": "false",
            "APP_URL": LOCAL_TEST_URL,
            "FRONTEND_URL": LOCAL_TEST_URL,
            "SANCTUM_STATEFUL_DOMAINS": "vicartech-local.localhost:8444",
            "DB_CONNECTION": "mysql",
            "DB_HOST": "127.0.0.1",
            "DB_PORT": "3306",
            "DB_DATABASE": "vicartech_local_test_company",
            "DB_USERNAME": "vicartech_local_test_company",
            "DB_PASSWORD": database_password,
            "DB_CHARSET": "utf8mb4",
            "DB_COLLATION": "utf8mb4_unicode_ci",
            "SESSION_DRIVER": "file",
            "SESSION_COOKIE": "vicartech-local-test-company-session",
            "SESSION_DOMAIN": "",
            "SESSION_SECURE_COOKIE": "true",
            "SESSION_HTTP_ONLY": "true",
            "SESSION_SAME_SITE": "lax",
            "CACHE_STORE": "file",
            "QUEUE_CONNECTION": "sync",
            "LOG_LEVEL": "debug",
            "MAIL_MAILER": "log",
            "FILESYSTEM_DISK": "local",
            "COMPANY_SECURITY_ENABLED": "true",
            "AUTH_SESSION_COOKIE_NAME": AUTH_SESSION_COOKIE,
            "AUTH_SERVICE_URL": "https://auth-service.internal:8444",
            "AUTH_SERVICE_V2_URL": "https://auth-service.internal:8444",
            "AUTH_CA_CERTIFICATE_FILE": str(PKI_ROOT / "ca.crt"),
            "AUTH_CLIENT_CERTIFICATE_FILE": str(PKI_ROOT / "company-service" / "client.crt"),
            "AUTH_CLIENT_KEY_FILE": str(PKI_ROOT / "company-service" / "client.key"),
            "AUTH_V2_CA_CERTIFICATE_FILE": str(PKI_ROOT / "ca.crt"),
            "AUTH_V2_CLIENT_CERTIFICATE_FILE": str(PKI_ROOT / "company-service" / "client.crt"),
            "AUTH_V2_CLIENT_KEY_FILE": str(PKI_ROOT / "company-service" / "client.key"),
            "AUTH_SIGNING_KEY_FILE": str(KEY_ROOT / "company" / "auth-v1-company.key"),
            "INTERNAL_AUTH_CLIENTS_KEY_FILE": str(KEY_ROOT / "company" / "auth-v1-clients.key"),
            "INTERNAL_AUTH_APPOINTMENTS_KEY_FILE": str(KEY_ROOT / "company" / "auth-v1-appointments.key"),
        }
    )
    for consumer in AUTH_CONSUMERS:
        company_relationship_key_path = str(KEY_ROOT / "company" / f"auth-v2-{consumer}.key")
        values[f"INTERNAL_AUTH_V2_{consumer.upper()}_KEY_FILE"] = company_relationship_key_path
        if consumer not in ("clients", "appointments"):
            values[f"INTERNAL_AUTH_{consumer.upper()}_KEY_FILE"] = company_relationship_key_path
    return values


def add_company_environment_and_keys(
    company_environment_path: pathlib.Path,
    company_key_directory: pathlib.Path,
    company_group_id: int,
    database_password: str,
    key_sources: dict[str, bytes],
) -> None:
    planned_destinations = [company_environment_path, *(company_key_directory / name for name in key_sources)]
    existing_destinations = [path for path in planned_destinations if path.exists() or path.is_symlink()]
    if existing_destinations:
        if company_environment_path.is_symlink() or any(path.is_symlink() for path in existing_destinations):
            raise SystemExit("An existing CompanyService environment/key path is unsafe; preserve it for manual review.")
        validate_existing_company_environment(company_environment_path, company_group_id, database_password)

        for key_name, source_path in key_sources.items():
            destination = company_key_directory / key_name
            if not destination.exists():
                continue
            if destination.is_symlink() or not destination.is_file():
                raise SystemExit("An existing CompanyService HMAC key is unsafe; preserve it for manual review.")
            destination_status = destination.stat(follow_symlinks=False)
            if (
                destination_status.st_uid != 0
                or destination_status.st_gid != company_group_id
                or stat.S_IMODE(destination_status.st_mode) != 0o640
                or destination.read_bytes() != source_path
            ):
                raise SystemExit("An existing CompanyService HMAC key needs manual review.")

        if len(existing_destinations) == len(planned_destinations):
            return

    for key_name, key_bytes in key_sources.items():
        if re.fullmatch(rb"[a-f0-9]{64}\n", key_bytes) is None:
            raise SystemExit(f"The existing relationship key is invalid: {key_name}.")

    if company_key_directory.is_symlink():
        raise SystemExit(f"Refusing to provision through a CompanyService key-directory symlink: {company_key_directory}.")
    if company_key_directory.exists():
        directory_status = company_key_directory.stat(follow_symlinks=False)
        if (
            directory_status.st_uid != 0
            or directory_status.st_gid != company_group_id
            or stat.S_IMODE(directory_status.st_mode) != 0o750
        ):
            raise SystemExit(f"CompanyService key-directory ownership or permissions need manual review: {company_key_directory}.")
    else:
        company_key_directory.mkdir(mode=0o750, parents=True)
        os.chown(company_key_directory, 0, company_group_id)
        os.chmod(company_key_directory, 0o750)
    company_environment_path.parent.mkdir(mode=0o711, parents=True, exist_ok=True)

    staged_files: dict[pathlib.Path, pathlib.Path] = {}
    installed_paths: list[pathlib.Path] = []
    try:
        environment_descriptor, environment_name = tempfile.mkstemp(
            prefix=".company.env.provision.", dir=company_environment_path.parent
        )
        staged_environment = pathlib.Path(environment_name)
        with os.fdopen(environment_descriptor, "wb") as environment_file:
            if company_environment_path.exists():
                environment_file.write(company_environment_path.read_bytes())
            else:
                environment_file.write(
                    render_environment(company_environment_values(database_password)).encode("utf-8")
                )
            environment_file.flush()
            os.fsync(environment_file.fileno())
        os.chown(staged_environment, 0, company_group_id)
        os.chmod(staged_environment, 0o640)
        staged_files[company_environment_path] = staged_environment

        for key_name, source_path in key_sources.items():
            destination = company_key_directory / key_name
            descriptor, temporary_name = tempfile.mkstemp(prefix=f".{key_name}.provision.", dir=company_key_directory)
            staged_key = pathlib.Path(temporary_name)
            with os.fdopen(descriptor, "wb") as key_file:
                key_file.write(source_path)
                key_file.flush()
                os.fsync(key_file.fileno())
            os.chmod(staged_key, 0o640)
            os.chown(staged_key, 0, company_group_id)
            staged_files[destination] = staged_key

        for destination, staged_file in staged_files.items():
            if destination.exists():
                continue
            os.link(staged_file, destination)
            installed_paths.append(destination)
    except BaseException:
        for installed_path in installed_paths:
            installed_path.unlink(missing_ok=True)
        raise
    finally:
        for staged_file in staged_files.values():
            staged_file.unlink(missing_ok=True)


def main() -> None:
    argument_parser = argparse.ArgumentParser()
    argument_parser.add_argument(
        "--repair-key-paths",
        action="store_true",
        help="Correct only existing HMAC key path entries without regenerating secrets or other environment values.",
    )
    argument_parser.add_argument(
        "--add-company",
        action="store_true",
        help="Extend a validated seven-service installation with CompanyService HMAC relationships and environment.",
    )
    arguments = argument_parser.parse_args()
    require_root()
    required_directories = (CONFIGURATION_ROOT, DATABASE_ROOT, PKI_ROOT)
    if any(not directory.is_dir() or directory.is_symlink() for directory in required_directories):
        raise SystemExit("Prepare LOCAL-TEST PHP-FPM directories, databases, and local PKI first.")
    if ENVIRONMENT_ROOT.is_symlink() or KEY_ROOT.is_symlink():
        raise SystemExit("Refusing to follow a symbolic link for the LOCAL-TEST service environments or key directory.")

    accounts = {service_name: service_account(service_name) for service_name in SERVICES}
    database_values: dict[str, dict[str, str]] = {}
    for service_name in SERVICES:
        database_file = DATABASE_ROOT / f"{service_name}.env"
        require_regular_private_file(database_file, accounts[service_name].pw_gid)
        settings = read_environment(database_file)
        expected_database = f"vicartech_local_test_{service_name}"
        if (
            settings.get("DB_CONNECTION") != "mysql"
            or settings.get("DB_HOST") != "127.0.0.1"
            or settings.get("DB_PORT") != "3306"
            or settings.get("DB_DATABASE") != expected_database
            or settings.get("DB_USERNAME") != expected_database
            or not re.fullmatch(r"[a-f0-9]{64}", settings.get("DB_PASSWORD", ""))
        ):
            raise SystemExit(f"The existing LOCAL-TEST database credential file needs review for {service_name}.")
        database_values[service_name] = settings

        pki_identity = PKI_ROOT / f"{service_name}-service"
        for pki_file in (pki_identity / "client.crt", pki_identity / "client.key", PKI_ROOT / "ca.crt"):
            if not pki_file.is_file():
                raise SystemExit(f"The LOCAL-TEST certificate file is missing for {service_name}.")

    key_specs = [
        (key_name, tuple(dict.fromkeys(service_name for service_name, _ in references)))
        for key_name, references in AUTH_KEY_SPECS
    ]
    planned_key_paths = {
        (service_name, key_name): KEY_ROOT / service_name / key_name
        for key_name, participating_services in key_specs
        for service_name in participating_services
    }
    planned_environment_paths = {service_name: ENVIRONMENT_ROOT / f"{service_name}.env" for service_name in SERVICES}
    expected_paths_by_service = expected_environment_key_paths(str(KEY_ROOT))
    company_extension_environment_paths = company_extension_environment_key_paths(
        key_specs,
        expected_paths_by_service,
    )
    historical_environment_paths = historical_environment_key_paths(
        key_specs,
        expected_paths_by_service,
    )
    all_planned_paths = [*planned_key_paths.values(), *planned_environment_paths.values()]
    existing_paths = [path for path in all_planned_paths if path.exists() or path.is_symlink()]
    if arguments.add_company and not existing_paths:
        raise SystemExit("--add-company requires an existing seven-service environment/key installation.")
    if existing_paths:
        if arguments.add_company:
            missing_historical_environment_references = find_missing_environment_key_paths(
                planned_environment_paths,
                historical_environment_paths,
            )
            if missing_historical_environment_references:
                missing_names = ", ".join(
                    f"{service_name}.env:{variable_name}"
                    for service_name, variable_name, _expected_path in missing_historical_environment_references
                )
                raise SystemExit(
                    "The seven-service baseline is missing historical HMAC references; "
                    f"preserve it for manual review: {missing_names}."
                )
        missing_company_environment_references = (
            find_missing_environment_key_paths(
                planned_environment_paths,
                company_extension_environment_paths,
            )
            if arguments.add_company
            else ()
        )
        company_paths = [
            planned_environment_paths["company"],
            *(
                planned_key_paths[(service_name, key_name)]
                for key_name, participating_services in key_specs
                if "company" in participating_services
                for service_name in participating_services
            ),
        ]
        missing_company_paths = [path for path in company_paths if not path.exists() and not path.is_symlink()]
        expected_company_auth_path = expected_environment_key_paths(str(KEY_ROOT))["auth"][
            "INTERNAL_AUTH_COMPANY_KEY_FILE"
        ]
        auth_environment_path = planned_environment_paths["auth"]
        auth_entries = (
            read_environment_entries_for_provisioning(auth_environment_path)
            if auth_environment_path.is_file() and not auth_environment_path.is_symlink()
            else {}
        )
        company_environment_path = planned_environment_paths["company"]
        company_entries = (
            read_environment_entries_for_provisioning(company_environment_path)
            if company_environment_path.is_file() and not company_environment_path.is_symlink()
            else {}
        )
        obsolete_company_reference = KEY_ROOT / "company" / "auth-v1-company.key"
        obsolete_company_values = company_entries.get("COMPANY_AUTH_INTERNAL_KEY_FILE", [])
        if obsolete_company_values and obsolete_company_values != [str(obsolete_company_reference)]:
            raise SystemExit("The obsolete CompanyService HMAC reference needs manual review.")
        company_environment_needs_cleanup = bool(obsolete_company_values)
        existing_company_auth_paths = auth_entries.get("INTERNAL_AUTH_COMPANY_KEY_FILE", [])
        if arguments.add_company and existing_company_auth_paths and existing_company_auth_paths != [expected_company_auth_path]:
            raise SystemExit(
                "The existing INTERNAL_AUTH_COMPANY_KEY_FILE reference needs manual review; no secret was changed."
            )
        company_reference_needs_update = existing_company_auth_paths != [expected_company_auth_path]
        company_extension_requested = arguments.add_company and (
            bool(missing_company_paths)
            or bool(missing_company_environment_references)
            or company_reference_needs_update
            or company_environment_needs_cleanup
        )
        if not company_extension_requested and len(existing_paths) != len(all_planned_paths):
            raise SystemExit("A partial LOCAL-TEST environment/key set exists; preserve it and inspect it manually.")
        if company_extension_requested:
            company_key_sources = validate_legacy_company_extension(
                planned_key_paths,
                planned_environment_paths,
                key_specs,
                accounts,
            )
            auth_environment = planned_environment_paths["auth"]
            if len(auth_entries.get("INTERNAL_AUTH_COMPANY_KEY_FILE", [])) > 1:
                raise SystemExit(
                    "Expected at most one INTERNAL_AUTH_COMPANY_KEY_FILE entry in auth.env; no environment was changed."
                )
            for pki_file in (PKI_ROOT / "company-service" / "client.crt", PKI_ROOT / "company-service" / "client.key", PKI_ROOT / "ca.crt"):
                if not pki_file.is_file() or pki_file.is_symlink():
                    raise SystemExit(f"The LOCAL-TEST CompanyService certificate file is missing or unsafe: {pki_file}.")
            company_database = database_values["company"]
            validate_existing_company_environment(
                planned_environment_paths["company"],
                accounts["company"].pw_gid,
                company_database["DB_PASSWORD"],
            )
            install_company_relationship_keys(planned_key_paths, company_key_sources, accounts)
            add_company_environment_and_keys(
                planned_environment_paths["company"],
                KEY_ROOT / "company",
                accounts["company"].pw_gid,
                company_database["DB_PASSWORD"],
                company_key_sources,
            )
            for variable_name, expected_path in expected_environment_key_paths(str(KEY_ROOT))["company"].items():
                ensure_environment_key_path(
                    planned_environment_paths["company"],
                    variable_name,
                    expected_path,
                )
            remove_known_environment_key_path(
                planned_environment_paths["company"],
                "COMPANY_AUTH_INTERNAL_KEY_FILE",
                str(KEY_ROOT / "company" / "auth-v1-company.key"),
            )
            for service_name, environment_key_paths in company_extension_environment_paths.items():
                environment_path = planned_environment_paths[service_name]
                for variable_name, expected_path in environment_key_paths.items():
                    ensure_environment_key_path(environment_path, variable_name, expected_path)
            print("Added the CompanyService environment and validated HMAC relationship copies; existing service secrets were preserved.")
            return
        for service_name, account in accounts.items():
            require_regular_private_file(planned_environment_paths[service_name], account.pw_gid)
            environment = read_environment(planned_environment_paths[service_name])
            if (
                environment.get("APP_ENV") != "local"
                or environment.get("APP_DEBUG") != "false"
                or environment.get("APP_URL") != LOCAL_TEST_URL
                or environment.get("DB_DATABASE") != f"vicartech_local_test_{service_name}"
                or environment.get("DB_USERNAME") != f"vicartech_local_test_{service_name}"
                or environment.get("SESSION_SECURE_COOKIE") != "true"
                or environment.get("COMPANY_SECURITY_ENABLED") != "true"
                or not environment.get("APP_KEY", "").startswith("base64:")
            ):
                raise SystemExit(f"Existing LOCAL-TEST environment values need manual review for {service_name}.")
        for (service_name, key_name), key_path in planned_key_paths.items():
            require_regular_private_file(key_path, accounts[service_name].pw_gid)
        for key_name, participating_services in key_specs:
            key_copies = [planned_key_paths[(service_name, key_name)].read_bytes() for service_name in participating_services]
            if any(key_copy != key_copies[0] for key_copy in key_copies[1:]):
                raise SystemExit(f"The LOCAL-TEST HMAC key copies do not match: {key_name}.")
        changed_environments = []
        environments_to_repair = []
        for service_name in SERVICES:
            environment_path = planned_environment_paths[service_name]
            expected_paths = expected_paths_by_service.get(service_name, {})
            environment_lines = environment_path.read_text(encoding="utf-8").splitlines()
            environment_values = {
                environment_variable: [
                    line.partition("=")[2]
                    for line in environment_lines
                    if line.partition("=")[0] == environment_variable
                ]
                for environment_variable in expected_paths
            }
            malformed_references = [
                environment_variable
                for environment_variable, values in environment_values.items()
                if len(values) != 1
            ]
            if malformed_references:
                raise SystemExit(
                    f"Expected exactly one entry for each HMAC path variable in {service_name}.env: "
                    f"{', '.join(malformed_references)}. No environment file was changed."
                )
            incorrect_references = [
                environment_variable
                for environment_variable, expected_path in expected_paths.items()
                if environment_values[environment_variable] != [expected_path]
            ]
            if incorrect_references and not arguments.repair_key_paths:
                raise SystemExit(
                    f"LOCAL-TEST HMAC key path references need repair for {service_name}: "
                    f"{', '.join(incorrect_references)}. Run prepare-service-envs.py --repair-key-paths."
                )
            environments_to_repair.append((service_name, environment_path, expected_paths))
        if arguments.repair_key_paths:
            for service_name, environment_path, expected_paths in environments_to_repair:
                if update_environment_key_paths(environment_path, expected_paths):
                    changed_environments.append(service_name)
        if arguments.repair_key_paths:
            updated_summary = ", ".join(changed_environments) if changed_environments else "none"
            print(f"Corrected only HMAC key path entries; changed LOCAL-TEST environments: {updated_summary}.")
            print("No key bytes, APP_KEY, database credential, certificate, or unrelated environment value was regenerated.")
        else:
            print("The eight LOCAL-TEST environments and paired HMAC keys already exist and passed ownership/path checks.")
        return
    if arguments.repair_key_paths:
        raise SystemExit("--repair-key-paths requires the complete existing LOCAL-TEST environment and key set.")

    stage_root = pathlib.Path(tempfile.mkdtemp(prefix="vicartech-local-test-env.", dir="/run"))
    os.chmod(stage_root, 0o700)
    try:
        key_path_values: dict[tuple[str, str], str] = {}
        for key_name, participating_services in key_specs:
            staged_paths = stage_relationship_key(stage_root, key_name, participating_services)
            for service_name, staged_path in zip(participating_services, staged_paths, strict=True):
                key_path_values[(service_name, key_name)] = str(KEY_ROOT / service_name / key_name)
                os.chown(staged_path, 0, accounts[service_name].pw_gid)

        for service_name in SERVICES:
            example_path = REPOSITORY_ROOT / "services" / f"{service_name}-service" / ".env.example"
            if not example_path.is_file():
                raise SystemExit(f"The checked-in Laravel environment example is missing for {service_name}.")
            values = read_environment(example_path)
            database_password = database_values[service_name]["DB_PASSWORD"]
            values.update(
                {
                    "APP_ENV": "local",
                    "APP_KEY": "base64:" + base64.b64encode(secrets.token_bytes(32)).decode("ascii"),
                    "APP_DEBUG": "false",
                    "APP_URL": LOCAL_TEST_URL,
                    "FRONTEND_URL": LOCAL_TEST_URL,
                    "SANCTUM_STATEFUL_DOMAINS": "vicartech-local.localhost:8444",
                    "DB_CONNECTION": "mysql",
                    "DB_HOST": "127.0.0.1",
                    "DB_PORT": "3306",
                    "DB_DATABASE": f"vicartech_local_test_{service_name}",
                    "DB_USERNAME": f"vicartech_local_test_{service_name}",
                    "DB_PASSWORD": database_password,
                    "DB_CHARSET": "utf8mb4",
                    "DB_COLLATION": "utf8mb4_unicode_ci",
                    "SESSION_DRIVER": "file",
                    "SESSION_COOKIE": AUTH_SESSION_COOKIE if service_name == "auth" else f"vicartech-local-test-{service_name}-session",
                    "SESSION_DOMAIN": "",
                    "SESSION_SECURE_COOKIE": "true",
                    "SESSION_HTTP_ONLY": "true",
                    "SESSION_SAME_SITE": "lax",
                    "CACHE_STORE": "file",
                    "QUEUE_CONNECTION": "sync",
                    "LOG_LEVEL": "debug",
                    "MAIL_MAILER": "log",
                    "FILESYSTEM_DISK": "local",
                    "COMPANY_SECURITY_ENABLED": "true",
                    "AUTH_SESSION_COOKIE_NAME": AUTH_SESSION_COOKIE,
                }
            )

            def set_key_path(variable_name: str, key_name: str) -> None:
                values[variable_name] = key_path_values[(service_name, key_name)]

            service_client_certificate = str(PKI_ROOT / f"{service_name}-service" / "client.crt")
            service_client_key = str(PKI_ROOT / f"{service_name}-service" / "client.key")
            ca_certificate = str(PKI_ROOT / "ca.crt")
            if service_name == "auth":
                values["SESSION_COOKIE"] = AUTH_SESSION_COOKIE
                values["INTERNAL_AUTH_CLIENTS_KEY_FILE"] = key_path_values[("auth", "auth-v1-clients.key")]
                values["INTERNAL_AUTH_APPOINTMENTS_KEY_FILE"] = key_path_values[("auth", "auth-v1-appointments.key")]
                values["INTERNAL_AUTH_COMPANY_KEY_FILE"] = key_path_values[("auth", "auth-v1-company.key")]
                for consumer in AUTH_CONSUMERS:
                    values[f"INTERNAL_AUTH_V2_{consumer.upper()}_KEY_FILE"] = key_path_values[("auth", f"auth-v2-{consumer}.key")]
            else:
                values["AUTH_SERVICE_URL"] = f"https://auth-service.internal:8444"
                values["AUTH_SERVICE_V2_URL"] = f"https://auth-service.internal:8444"
                values["AUTH_CA_CERTIFICATE_FILE"] = ca_certificate
                values["AUTH_CLIENT_CERTIFICATE_FILE"] = service_client_certificate
                values["AUTH_CLIENT_KEY_FILE"] = service_client_key
                values["AUTH_V2_CA_CERTIFICATE_FILE"] = ca_certificate
                values["AUTH_V2_CLIENT_CERTIFICATE_FILE"] = service_client_certificate
                values["AUTH_V2_CLIENT_KEY_FILE"] = service_client_key
                if service_name in ("clients", "appointments", "company"):
                    values["AUTH_SIGNING_KEY_FILE"] = key_path_values[(service_name, f"auth-v1-{service_name}.key")]
                if service_name in AUTH_CONSUMERS:
                    values["AUTH_V2_SIGNING_KEY_FILE"] = key_path_values[(service_name, f"auth-v2-{service_name}.key")]

                if service_name == "company":
                    for consumer in AUTH_CONSUMERS:
                        values[f"INTERNAL_AUTH_V2_{consumer.upper()}_KEY_FILE"] = key_path_values[("company", f"auth-v2-{consumer}.key")]
                else:
                    values.update(
                        {
                            "COMPANY_SERVICE_URL": "https://company-service.internal:8444",
                            "COMPANY_CA_CERTIFICATE_FILE": ca_certificate,
                            "COMPANY_CLIENT_CERTIFICATE_FILE": service_client_certificate,
                            "COMPANY_CLIENT_KEY_FILE": service_client_key,
                            "COMPANY_SIGNING_KEY_FILE": key_path_values[(service_name, f"auth-v2-{service_name}.key")],
                        }
                    )

            if service_name == "clients":
                set_key_path("APPOINTMENTS_RELATIONSHIP_KEY_FILE", "appointments-clients-relationship.key")
            elif service_name == "appointments":
                values["CLIENTS_SERVICE_URL"] = "https://clients-service.internal:8444"
                set_key_path("CLIENTS_RELATIONSHIP_KEY_FILE", "appointments-clients-relationship.key")
            elif service_name == "interventions":
                values.update(
                    {
                        "INTERVENTION_CLIENTS_URL": "https://clients-service.internal:8444",
                        "INTERVENTION_APPOINTMENTS_URL": "https://appointments-service.internal:8444",
                        "INTERVENTION_CLIENTS_CA_FILE": ca_certificate,
                        "INTERVENTION_CLIENTS_CERT_FILE": service_client_certificate,
                        "INTERVENTION_CLIENTS_KEY_FILE": service_client_key,
                    }
                )
            elif service_name == "inventory":
                values.update(
                    {
                        "INVENTORY_INTERVENTIONS_URL": "https://interventions-service.internal:8444",
                        "INVENTORY_INTERVENTIONS_CA_FILE": ca_certificate,
                        "INVENTORY_INTERVENTIONS_CERT_FILE": service_client_certificate,
                        "INVENTORY_INTERVENTIONS_KEY_FILE": service_client_key,
                        "INVENTORY_BILLING_URL": "https://billing-service.internal:8444",
                    }
                )
                set_key_path("INVENTORY_TO_BILLING_SIGNING_KEY_FILE", "inventory-billing-relationship.key")
                set_key_path("INVENTORY_BILLING_KEY_FILE", "billing-inventory-relationship.key")
            elif service_name == "billing":
                values.update(
                    {
                        "BILLING_INTERVENTIONS_URL": "https://interventions-service.internal:8444",
                        "BILLING_INTERVENTIONS_CA_FILE": ca_certificate,
                        "BILLING_INTERVENTIONS_CERT_FILE": service_client_certificate,
                        "BILLING_INTERVENTIONS_KEY_FILE": service_client_key,
                        "BILLING_INVENTORY_URL": "https://inventory-service.internal:8444",
                    }
                )
                set_key_path("BILLING_TO_INVENTORY_SIGNING_KEY_FILE", "billing-inventory-relationship.key")
                set_key_path("BILLING_INVENTORY_KEY_FILE", "inventory-billing-relationship.key")

            staged_environment = stage_root / "services" / f"{service_name}.env"
            staged_environment.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            staged_environment.write_text(render_environment(values), encoding="utf-8")
            os.chmod(staged_environment, 0o640)
            os.chown(staged_environment, 0, accounts[service_name].pw_gid)

        for service_name in SERVICES:
            environment_directory = stage_root / "services"
            environment_directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            target_directory = stage_root / "keys" / service_name
            target_directory.mkdir(parents=True, exist_ok=True, mode=0o750)
            os.chown(target_directory, 0, accounts[service_name].pw_gid)
            os.chmod(target_directory, 0o750)

        ENVIRONMENT_ROOT.mkdir(parents=True, exist_ok=True, mode=0o711)
        KEY_ROOT.mkdir(parents=True, exist_ok=True, mode=0o711)
        os.chown(ENVIRONMENT_ROOT, 0, 0)
        os.chmod(ENVIRONMENT_ROOT, 0o711)
        os.chown(KEY_ROOT, 0, 0)
        os.chmod(KEY_ROOT, 0o711)
        for service_name in SERVICES:
            key_directory = KEY_ROOT / service_name
            key_directory.mkdir(mode=0o750, exist_ok=True)
            os.chown(key_directory, 0, accounts[service_name].pw_gid)
            os.chmod(key_directory, 0o750)
        for (service_name, key_name), staged_key in [
            ((service_name, key_name), stage_root / "keys" / service_name / key_name)
            for key_name, participating_services in key_specs
            for service_name in participating_services
        ]:
            destination = KEY_ROOT / service_name / key_name
            shutil.copyfile(staged_key, destination)
            os.chown(destination, 0, accounts[service_name].pw_gid)
            os.chmod(destination, 0o640)
        for service_name in SERVICES:
            destination = ENVIRONMENT_ROOT / f"{service_name}.env"
            shutil.copyfile(stage_root / "services" / f"{service_name}.env", destination)
            os.chown(destination, 0, accounts[service_name].pw_gid)
            os.chmod(destination, 0o640)
    finally:
        shutil.rmtree(stage_root)

    print("Created eight LOCAL-TEST Laravel environments and per-service HMAC key copies.")
    print("APP_KEY, DB_PASSWORD, HMAC material, and private key contents were not printed.")


if __name__ == "__main__":
    main()
