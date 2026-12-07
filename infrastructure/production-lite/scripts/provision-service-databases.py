#!/usr/bin/env python3
"""Create missing PRODUCTION-LITE schemas without rotating existing accounts."""

from __future__ import annotations

import argparse
import fcntl
import os
import pathlib
import pwd
import re
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass


@dataclass(frozen=True)
class ServiceDatabase:
    service_name: str
    database_name: str
    account_name: str


SERVICES = (
    ServiceDatabase("auth", "auth_db", "vicartech_auth"),
    ServiceDatabase("clients", "vicartech_clients", "vicartech_clients"),
    ServiceDatabase("appointments", "vicartech_appointments", "vicartech_appointments"),
    ServiceDatabase("interventions", "vicartech_interventions", "vicartech_interventions"),
    ServiceDatabase("inventory", "vicartech_inventory", "vicartech_inventory"),
    ServiceDatabase("billing", "vicartech_billing", "vicartech_billing"),
    ServiceDatabase("accounting", "vicartech_accounting", "vicartech_accounting"),
    ServiceDatabase("company", "vicartech_company", "vicartech_company"),
)
CONFIGURATION_ROOT = pathlib.Path(os.environ.get("VICARTECH_CONFIG_ROOT", "/etc/vicartech"))
SECRET_ROOT = CONFIGURATION_ROOT / "secrets" / "database"
MARIADB = ("mariadb", "--no-defaults", "--protocol=socket", "--user=root")


def run_mariadb(arguments: list[str], *, sql: str | None = None) -> str:
    result = subprocess.run(
        [*MARIADB, *arguments],
        input=sql,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError("A local MariaDB provisioning check failed; details were suppressed.")
    return result.stdout.strip()


def read_database_environment(service: ServiceDatabase) -> tuple[pathlib.Path, str]:
    service_account = pwd.getpwnam(f"vicartech-{service.service_name}")
    environment_file = SECRET_ROOT / service.service_name / "database.env"
    file_status = environment_file.lstat()
    if stat.S_IFMT(file_status.st_mode) != stat.S_IFREG:
        raise RuntimeError(f"The {service.service_name} database environment must be a regular file.")
    if stat.S_IMODE(file_status.st_mode) != 0o640:
        raise RuntimeError(f"The {service.service_name} database environment must use mode 0640.")
    if file_status.st_uid != 0 or file_status.st_gid != service_account.pw_gid:
        raise RuntimeError(f"The {service.service_name} database environment ownership is incorrect.")

    environment_values = {}
    for line in environment_file.read_text().splitlines():
        key, separator, value = line.partition("=")
        if separator:
            environment_values[key] = value

    expected_values = {
        "DB_CONNECTION": "mysql",
        "DB_HOST": "127.0.0.1",
        "DB_PORT": "3306",
        "DB_DATABASE": service.database_name,
        "DB_USERNAME": service.account_name,
        "DB_CHARSET": "utf8mb4",
        "DB_COLLATION": "utf8mb4_unicode_ci",
    }
    for key, expected_value in expected_values.items():
        if environment_values.get(key) != expected_value:
            raise RuntimeError(f"The {key} setting for {service.service_name} does not match the deployment map.")

    database_password = environment_values.get("DB_PASSWORD", "")
    if not re.fullmatch(r"[a-f0-9]{64}", database_password):
        raise RuntimeError(f"The {service.service_name} database password is missing or malformed.")
    return environment_file, database_password


def count_rows(query: str) -> int:
    return int(run_mariadb(("--batch", "--skip-column-names", "--execute", query)))


def database_exists(service: ServiceDatabase) -> bool:
    return count_rows(
        "SELECT COUNT(*) FROM information_schema.schemata "
        f"WHERE schema_name='{service.database_name}'"
    ) == 1


def validate_database_collation(service: ServiceDatabase) -> None:
    database_settings = run_mariadb(
        (
            "--batch",
            "--skip-column-names",
            "--execute",
            "SELECT DEFAULT_CHARACTER_SET_NAME, DEFAULT_COLLATION_NAME "
            "FROM information_schema.schemata "
            f"WHERE schema_name='{service.database_name}'",
        )
    )
    if database_settings and database_settings != "utf8mb4\tutf8mb4_unicode_ci":
        raise RuntimeError(f"The {service.service_name} database collation requires manual review.")


def account_exists(account_name: str, host_name: str) -> bool:
    return count_rows(
        "SELECT COUNT(*) FROM mysql.global_priv "
        f"WHERE User='{account_name}' AND Host='{host_name}'"
    ) == 1


def validate_no_alternate_hosts(service: ServiceDatabase) -> None:
    alternate_host_count = count_rows(
        "SELECT COUNT(*) FROM mysql.global_priv "
        f"WHERE User='{service.account_name}' AND Host<>'127.0.0.1'"
    )
    if alternate_host_count:
        raise RuntimeError(f"An unexpected MariaDB host entry exists for {service.account_name}.")


def validate_existing_privileges(service: ServiceDatabase) -> None:
    role_count = count_rows(
        "SELECT COUNT(*) FROM mysql.roles_mapping "
        f"WHERE User='{service.account_name}' AND Host='127.0.0.1'"
    )
    proxy_count = count_rows(
        "SELECT COUNT(*) FROM mysql.proxies_priv "
        f"WHERE User='{service.account_name}' AND Host='127.0.0.1'"
    )
    if role_count or proxy_count:
        raise RuntimeError(f"Unexpected role or proxy privileges exist for {service.account_name}.")

    grants = run_mariadb(
        (
            "--batch",
            "--skip-column-names",
            "--execute",
            f"SHOW GRANTS FOR '{service.account_name}'@'127.0.0.1'",
        )
    ).splitlines()
    allowed_grant_patterns = (
        re.compile(r"^GRANT USAGE ON \*\.\* TO ", re.IGNORECASE),
        re.compile(
            rf"^GRANT ALL PRIVILEGES ON `{re.escape(service.database_name)}`\.\* TO ",
            re.IGNORECASE,
        ),
    )
    if any(not any(pattern.search(grant) for pattern in allowed_grant_patterns) for grant in grants):
        raise RuntimeError(f"Unexpected cross-database privileges exist for {service.account_name}.")


def build_additive_sql(
    services: tuple[ServiceDatabase, ...],
    database_states: dict[str, bool],
    account_states: dict[str, bool],
    passwords: dict[str, str],
) -> str:
    statements = []
    for service in services:
        if not database_states[service.service_name]:
            statements.append(
                f"CREATE DATABASE `{service.database_name}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
            )
        if not account_states[service.service_name]:
            statements.append(
                f"CREATE USER '{service.account_name}'@'127.0.0.1' "
                f"IDENTIFIED BY '{passwords[service.service_name]}';"
            )
        statements.append(
            f"GRANT ALL PRIVILEGES ON `{service.database_name}`.* "
            f"TO '{service.account_name}'@'127.0.0.1';"
        )
    return "\n".join(statements) + "\n"


def verify_account_connection(
    service: ServiceDatabase,
    database_password: str,
    database_names: tuple[str, ...],
) -> None:
    with tempfile.NamedTemporaryFile(mode="w", prefix="vicartech-db-check-", dir="/run/lock") as defaults_file:
        os.fchmod(defaults_file.fileno(), 0o600)
        defaults_file.write(
            "[client]\n"
            f"user={service.account_name}\n"
            f"password={database_password}\n"
            "host=127.0.0.1\n"
            "port=3306\n"
        )
        defaults_file.flush()
        own_result = subprocess.run(
            [
                "mariadb",
                f"--defaults-extra-file={defaults_file.name}",
                "--protocol=tcp",
                "--database",
                service.database_name,
                "--batch",
                "--skip-column-names",
                "--execute",
                "SELECT DATABASE()",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if own_result.returncode or own_result.stdout.strip() != service.database_name:
            raise RuntimeError(f"The {service.service_name} account cannot authenticate to its own database.")

        for other_database in database_names:
            if other_database == service.database_name:
                continue
            cross_database_result = subprocess.run(
                [
                    "mariadb",
                    f"--defaults-extra-file={defaults_file.name}",
                    "--protocol=tcp",
                    "--database",
                    other_database,
                    "--execute",
                    "SELECT DATABASE()",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if cross_database_result.returncode == 0:
                raise RuntimeError(f"The {service.service_name} account can access another service database.")


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Create only missing databases/accounts and apply each service's own schema grant.",
    )
    return parser.parse_args()


def main() -> int:
    arguments = parse_arguments()
    if os.geteuid() != 0:
        raise RuntimeError("Run this script as root on the Oracle PRODUCTION-LITE host.")
    lock_descriptor = os.open(
        "/run/lock/vicartech-service-database-provision.lock",
        os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
        0o600,
    )
    lock_status = os.fstat(lock_descriptor)
    if not stat.S_ISREG(lock_status.st_mode) or lock_status.st_uid != 0:
        os.close(lock_descriptor)
        raise RuntimeError("The database provisioning lock file is not a root-owned regular file.")
    os.fchmod(lock_descriptor, 0o600)
    lock_file = os.fdopen(lock_descriptor, "r+")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise RuntimeError("Another service database provisioning process is active.")

    database_states = {}
    account_states = {}
    database_passwords = {}
    for service in SERVICES:
        _environment_file, database_password = read_database_environment(service)
        database_passwords[service.service_name] = database_password
        database_states[service.service_name] = database_exists(service)
        account_states[service.service_name] = account_exists(service.account_name, "127.0.0.1")
        validate_no_alternate_hosts(service)
        if database_states[service.service_name]:
            validate_database_collation(service)
        if account_states[service.service_name]:
            validate_existing_privileges(service)

    statements = build_additive_sql(
        SERVICES,
        database_states,
        account_states,
        database_passwords,
    )
    if arguments.apply:
        run_mariadb((), sql=statements)
        for service in SERVICES:
            validate_existing_privileges(service)
            verify_account_connection(
                service,
                database_passwords[service.service_name],
                tuple(item.database_name for item in SERVICES),
            )
        print("Service database provisioning complete; existing accounts and schemas were preserved.")
    else:
        missing_databases = sum(not exists for exists in database_states.values())
        missing_accounts = sum(not exists for exists in account_states.values())
        print(
            "Dry run complete: "
            f"{missing_databases} schemas and {missing_accounts} accounts are missing. "
            "No database changes were made."
        )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Database provisioning stopped safely: {error}", file=sys.stderr)
        raise SystemExit(1)
