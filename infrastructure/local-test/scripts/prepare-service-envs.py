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
    file_status = path.lstat()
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
            "COMPANY_AUTH_INTERNAL_KEY_FILE": str(KEY_ROOT / "company" / "auth-v1-company.key"),
        }
    )
    for consumer in AUTH_CONSUMERS:
        values[f"INTERNAL_AUTH_V2_{consumer.upper()}_KEY_FILE"] = str(
            KEY_ROOT / "company" / f"auth-v2-{consumer}.key"
        )
    return values


def add_company_environment_and_keys(
    company_environment_path: pathlib.Path,
    company_key_directory: pathlib.Path,
    company_group_id: int,
    database_password: str,
    key_sources: dict[str, pathlib.Path],
) -> None:
    planned_destinations = [company_environment_path, *(company_key_directory / name for name in key_sources)]
    existing_destinations = [path for path in planned_destinations if path.exists() or path.is_symlink()]
    if existing_destinations:
        if len(existing_destinations) == len(planned_destinations):
            return
        raise SystemExit("CompanyService environment/key files are partially present; preserve and inspect them manually.")

    for key_name, source_path in key_sources.items():
        source_status = source_path.lstat()
        if not stat.S_ISREG(source_status.st_mode) or stat.S_IMODE(source_status.st_mode) != 0o640:
            raise SystemExit(f"The existing relationship key has unsafe file metadata: {source_path}.")
        if re.fullmatch(rb"[a-f0-9]{64}\n", source_path.read_bytes()) is None:
            raise SystemExit(f"The existing relationship key is invalid: {source_path}.")

    if company_key_directory.is_symlink():
        raise SystemExit(f"Refusing to provision through a CompanyService key-directory symlink: {company_key_directory}.")
    if company_key_directory.exists():
        directory_status = company_key_directory.stat(follow_symlinks=False)
        if (directory_status.st_uid, directory_status.st_gid, stat.S_IMODE(directory_status.st_mode)) != (
            0,
            company_group_id,
            0o750,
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
        with os.fdopen(environment_descriptor, "w", encoding="utf-8") as environment_file:
            environment_file.write(render_environment(company_environment_values(database_password)))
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
                key_file.write(source_path.read_bytes())
                key_file.flush()
                os.fsync(key_file.fileno())
            os.chmod(staged_key, 0o640)
            os.chown(staged_key, 0, company_group_id)
            staged_files[destination] = staged_key

        for destination, staged_file in staged_files.items():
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
        help="Add only CompanyService environment and copies of existing paired HMAC keys to a complete seven-service installation.",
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
        (key_name, tuple(service_name for service_name, _ in references))
        for key_name, references in AUTH_KEY_SPECS
    ]
    planned_key_paths = {
        (service_name, key_name): KEY_ROOT / service_name / key_name
        for key_name, participating_services in key_specs
        for service_name in participating_services
    }
    planned_environment_paths = {service_name: ENVIRONMENT_ROOT / f"{service_name}.env" for service_name in SERVICES}
    all_planned_paths = [*planned_key_paths.values(), *planned_environment_paths.values()]
    existing_paths = [path for path in all_planned_paths if path.exists() or path.is_symlink()]
    if arguments.add_company and not existing_paths:
        raise SystemExit("--add-company requires an existing seven-service environment/key installation.")
    if existing_paths:
        if len(existing_paths) != len(all_planned_paths):
            company_paths = [path for path in all_planned_paths if path.parent.name == "company" or path == planned_environment_paths["company"]]
            missing_company_paths = [path for path in company_paths if not path.exists() and not path.is_symlink()]
            is_company_only_gap = (
                arguments.add_company
                and len(missing_company_paths) == len(company_paths)
                and all(path.exists() and not path.is_symlink() for path in all_planned_paths if path not in company_paths)
            )
            if not is_company_only_gap:
                raise SystemExit("A partial LOCAL-TEST environment/key set exists; preserve it and inspect it manually.")
            if not ENVIRONMENT_ROOT.is_dir() or not KEY_ROOT.is_dir():
                raise SystemExit("The existing LOCAL-TEST service environment or key directory is missing.")
            if (KEY_ROOT / "company").is_symlink():
                raise SystemExit("Refusing to add CompanyService keys through a symbolic-link directory.")
            for service_name, account in accounts.items():
                if service_name == "company":
                    continue
                require_regular_private_file(planned_environment_paths[service_name], account.pw_gid)
                for (key_service, _key_name), key_path in planned_key_paths.items():
                    if key_service == service_name:
                        require_regular_private_file(key_path, account.pw_gid)
            for key_name, participating_services in key_specs:
                existing_copies = [
                    planned_key_paths[(service_name, key_name)].read_bytes()
                    for service_name in participating_services
                    if service_name != "company"
                ]
                if existing_copies and any(key_copy != existing_copies[0] for key_copy in existing_copies[1:]):
                    raise SystemExit(f"The existing LOCAL-TEST HMAC key copies do not match: {key_name}.")

            company_key_sources: dict[str, pathlib.Path] = {}
            for key_name, participating_services in key_specs:
                if "company" not in participating_services:
                    continue
                existing_service = next(service_name for service_name in participating_services if service_name != "company")
                company_key_sources[key_name] = planned_key_paths[(existing_service, key_name)]

            for pki_file in (PKI_ROOT / "company-service" / "client.crt", PKI_ROOT / "company-service" / "client.key", PKI_ROOT / "ca.crt"):
                if not pki_file.is_file() or pki_file.is_symlink():
                    raise SystemExit(f"The LOCAL-TEST CompanyService certificate file is missing or unsafe: {pki_file}.")
            company_database = database_values["company"]
            add_company_environment_and_keys(
                planned_environment_paths["company"],
                KEY_ROOT / "company",
                accounts["company"].pw_gid,
                company_database["DB_PASSWORD"],
                company_key_sources,
            )
            print("Added only the CompanyService environment and paired copies of existing HMAC keys; existing service secrets were preserved.")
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
        expected_paths_by_service = expected_environment_key_paths(str(KEY_ROOT))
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
