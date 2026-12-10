#!/usr/bin/env python3
"""Rehearse LOCAL-TEST migrations on two private, disposable MariaDB instances."""

from __future__ import annotations

import argparse
import grp
import hashlib
import json
import os
import pathlib
import pwd
import re
import secrets
import shutil
import shlex
import signal
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from collections.abc import Sequence


SERVICES = ("auth", "clients", "appointments", "interventions", "inventory", "billing", "accounting", "company")
REQUIRED_TABLES = {
    "auth": ("users", "sessions", "companies", "company_memberships", "company_membership_roles",
             "company_permission_grants", "company_security_nonces", "company_security_audits"),
    "clients": ("owner_subjects", "clients", "vehicles"),
    "appointments": ("owner_subjects", "client_vehicle_associations", "appointments", "appointment_schedules"),
    "interventions": ("company_subjects", "interventions", "intervention_idempotency_keys"),
    "inventory": ("company_subjects", "inventory_products", "inventory_movements", "inventory_intervention_lines"),
    "billing": ("company_subjects", "billing_invoices", "billing_payments", "company_commercial_settings"),
    "accounting": ("company_subjects", "company_security_policies", "company_security_audits"),
    "company": ("companies", "company_creation_requests", "company_memberships", "company_membership_roles",
                "company_permission_grants", "company_security_nonces", "company_security_audits",
                "company_authorization_policies"),
}
DATABASE_PREFIX = "vicartech_local_test_"
BACKUP_DIRECTORY = pathlib.Path("/srv/garagetech-local-test/backups/rehearsals")
CONFIGURATION_ROOT = pathlib.Path("/etc/vicartech-local-test")
APPLICATION_ROOT = pathlib.Path("/srv/garagetech-local-test")
BACKEND_ROOT = pathlib.Path("/home/vitalie/Projects/garagetech-backend-company-service")
RUN_ROOT = pathlib.Path("/var/lib/vicartech-local-test-migration-rehearsal")
DIAGNOSTIC_ROOT = pathlib.Path("/var/log/garagetech-local-test-migration-rehearsal")
INSTALLED_RUNTIME_ROOT = pathlib.Path("/usr/local/libexec/garagetech-local-test")
INSTALLED_REHEARSAL = INSTALLED_RUNTIME_ROOT / "rehearse-garagetech-local-test-migrations.py"
INSTALLED_BACKUP_VALIDATOR = INSTALLED_RUNTIME_ROOT / "validate_local_test_backup.py"


class RehearsalError(RuntimeError):
    pass


def system_environment() -> dict[str, str]:
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": "/root", "LANG": "C", "LC_ALL": "C"}


def run(arguments: Sequence[str], *, input_path: pathlib.Path | None = None, env: dict[str, str] | None = None,
        check: bool = True, capture: bool = True,
        cwd: pathlib.Path | None = None) -> subprocess.CompletedProcess[str]:
    input_stream = input_path.open("rb") if input_path else None
    try:
        result = subprocess.run(
            list(arguments), stdin=input_stream, text=input_stream is None,
            stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.PIPE if capture else None, env=env or system_environment(), check=False,
            cwd=cwd,
        )
    finally:
        if input_stream:
            input_stream.close()
    if check and result.returncode != 0:
        details = result.stderr or result.stdout or "command failed"
        if isinstance(details, bytes):
            details = details.decode(errors="replace")
        details = details.strip()
        raise RehearsalError(f"Command failed ({pathlib.Path(arguments[0]).name}): {details[-1200:]}")
    return result


def require_regular_file(path: pathlib.Path, description: str) -> None:
    if not path.is_file() or path.is_symlink() or path.stat().st_size == 0:
        raise RehearsalError(f"{description} is missing, empty, or not a regular file: {path}")


def validate_installed_root_file(path: pathlib.Path, description: str) -> None:
    try:
        metadata = path.stat(follow_symlinks=False)
        resolved_path = path.resolve(strict=True)
    except OSError as error:
        raise RehearsalError(f"The installed {description} is missing or inaccessible.") from error
    if (resolved_path != path or not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0
            or metadata.st_gid != 0 or metadata.st_mode & 0o022):
        raise RehearsalError(f"The installed {description} must be a root-owned regular file that users cannot modify.")

    for parent_path in path.parents:
        if parent_path == pathlib.Path("/"):
            break
        try:
            parent_metadata = parent_path.stat(follow_symlinks=False)
        except OSError as error:
            raise RehearsalError(f"The installed {description} has an inaccessible parent directory.") from error
        if (not stat.S_ISDIR(parent_metadata.st_mode) or parent_path.is_symlink()
                or parent_metadata.st_uid != 0 or parent_metadata.st_gid != 0
                or parent_metadata.st_mode & 0o022):
            raise RehearsalError(f"The installed {description} has an unsafe parent directory.")


def has_pending_migrations(status_output: str) -> bool:
    return re.search(r"(?m)^\s*\|?\s*Pending\s*\|", status_output, re.IGNORECASE) is not None


def describe_filesystem_metadata(path: pathlib.Path) -> str:
    try:
        metadata = path.stat(follow_symlinks=False)
    except FileNotFoundError:
        return f"{path}: missing"

    file_type = stat.S_IFMT(metadata.st_mode)
    type_name = {
        stat.S_IFDIR: "directory",
        stat.S_IFREG: "regular file",
        stat.S_IFSOCK: "Unix socket",
        stat.S_IFLNK: "symbolic link",
        stat.S_IFIFO: "FIFO",
        stat.S_IFCHR: "character device",
        stat.S_IFBLK: "block device",
    }.get(file_type, "unknown")
    try:
        owner_name = pwd.getpwuid(metadata.st_uid).pw_name
    except KeyError:
        owner_name = "unknown"
    try:
        group_name = grp.getgrgid(metadata.st_gid).gr_name
    except KeyError:
        group_name = "unknown"

    return (f"{path}: uid={metadata.st_uid} ({owner_name}), gid={metadata.st_gid} ({group_name}), "
            f"mode={stat.S_IMODE(metadata.st_mode):04o}, type={type_name}")


def sha256_file(path: pathlib.Path) -> str:
    file_hasher = hashlib.sha256()
    with path.open("rb") as source_file:
        for source_chunk in iter(lambda: source_file.read(1024 * 1024), b""):
            file_hasher.update(source_chunk)
    return file_hasher.hexdigest()


def redact_diagnostic_text(text: str) -> str:
    return re.sub(
        r"(?i)(password|passwd|pwd|token|secret)(\s*[=:]\s*)\S+",
        r"\1\2[redacted]",
        text,
    )


def preserve_failure_diagnostics(run_directory: pathlib.Path, error: Exception,
                                 servers: Sequence[IsolatedMariaDB], *,
                                 diagnostic_root: pathlib.Path = DIAGNOSTIC_ROOT) -> pathlib.Path:
    if os.geteuid() != 0:
        raise RehearsalError("Failure diagnostics must be preserved by root.")

    if not diagnostic_root.exists():
        diagnostic_root.mkdir(mode=0o700, parents=True)
        os.chown(diagnostic_root, 0, 0)
        os.chmod(diagnostic_root, 0o700)

    root_metadata = diagnostic_root.stat(follow_symlinks=False)
    if (diagnostic_root.is_symlink() or not stat.S_ISDIR(root_metadata.st_mode)
            or root_metadata.st_uid != 0 or root_metadata.st_gid != 0
            or stat.S_IMODE(root_metadata.st_mode) != 0o700):
        raise RehearsalError("The protected migration diagnostic directory needs manual review.")

    diagnostic_directory = diagnostic_root / f"{run_directory.name}-failure"
    diagnostic_directory.mkdir(mode=0o700)
    os.chown(diagnostic_directory, 0, 0)
    os.chmod(diagnostic_directory, 0o700)
    report_lines = [
        f"failureType={type(error).__name__}",
        f"failureSummary={redact_diagnostic_text(str(error))[:2000]}",
        f"runDirectory={run_directory}",
        f"runFilesystem={filesystem_summary(run_directory)}",
    ]

    for server in servers:
        report_lines.extend((
            f"instance={server.root.name}",
            f"port={server.port}",
            f"runtime={filesystem_summary(server.root)}",
            f"datadir={filesystem_summary(server.data_directory)}",
            f"tmpdir={filesystem_summary(server.temporary_directory)}",
            f"socket={filesystem_summary(server.socket_path)}",
            f"pidfile={filesystem_summary(server.pid_path)}",
            f"errorlog={filesystem_summary(server.error_log)}",
            f"listener={capture_listener_state(server.port)}",
            f"apparmorProfile={capture_mariadb_apparmor_profile()}",
            f"apparmorDenials={capture_mariadb_apparmor_denials(run_directory)}",
        ))
        if server.error_log.is_file() and not server.error_log.is_symlink():
            log_text = redact_diagnostic_text(server.error_log.read_text(encoding="utf-8", errors="replace")[-12000:])
            write_root_only_file(diagnostic_directory / f"{server.root.name}.mariadb.log", log_text)

    write_root_only_file(
        diagnostic_directory / "system-report.txt",
        redact_diagnostic_text("\n".join(report_lines) + "\n"),
    )
    return diagnostic_directory


def filesystem_summary(path: pathlib.Path) -> str:
    try:
        metadata = path.stat(follow_symlinks=False)
        filesystem = os.statvfs(path if stat.S_ISDIR(metadata.st_mode) else path.parent)
    except OSError as error:
        return f"unavailable:{type(error).__name__}"
    free_bytes = filesystem.f_bavail * filesystem.f_frsize
    return (f"uid={metadata.st_uid},gid={metadata.st_gid},mode={stat.S_IMODE(metadata.st_mode):04o},"
            f"type={stat.S_IFMT(metadata.st_mode):06o},freeBytes={free_bytes}")


def capture_listener_state(port: int) -> str:
    result = subprocess.run(
        ["/usr/bin/ss", "-ltnp", "sport", "=", f":{port}"],
        check=False,
        capture_output=True,
        text=True,
        env=system_environment(),
    )
    return redact_diagnostic_text(result.stdout.strip() or result.stderr.strip() or "no-listener")[:2000]


def capture_mariadb_apparmor_profile() -> str:
    profile_file = pathlib.Path("/sys/kernel/security/apparmor/profiles")
    try:
        matching_profiles = [
            line.strip() for line in profile_file.read_text(encoding="utf-8").splitlines()
            if "mariadbd" in line or "mysqld" in line
        ]
    except OSError:
        return "profile-status-unavailable"
    return ";".join(matching_profiles) or "no-mariadb-profile-listed"


def capture_mariadb_apparmor_denials(run_directory: pathlib.Path) -> str:
    kernel_log = subprocess.run(
        ["/usr/bin/journalctl", "--kernel", "--no-pager", "--output=cat", "-n", "2000"],
        check=False,
        capture_output=True,
        text=True,
        env=system_environment(),
    )
    matching_lines = [
        line.strip() for line in kernel_log.stdout.splitlines()
        if 'apparmor="DENIED"' in line
        and ("comm=\"mariadbd\"" in line or str(run_directory) in line)
    ]
    syslog_path = pathlib.Path("/var/log/syslog")
    if syslog_path.is_file() and not syslog_path.is_symlink():
        try:
            matching_lines.extend(
                line.strip() for line in syslog_path.read_text(encoding="utf-8", errors="replace").splitlines()
                if 'apparmor="DENIED"' in line
                and ("comm=\"mariadbd\"" in line or str(run_directory) in line)
            )
        except OSError:
            pass
    unique_lines = list(dict.fromkeys(matching_lines))
    return redact_diagnostic_text("\n".join(unique_lines) or "no-mariadbd-denial-record-found")[:6000]


def write_root_only_file(path: pathlib.Path, contents: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        os.fchown(descriptor, 0, 0)
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8", closefd=False) as output_file:
            output_file.write(contents)
    finally:
        os.close(descriptor)


def validate_sha256_sidecar(archive: pathlib.Path, sidecar: pathlib.Path) -> None:
    sidecar_line = sidecar.read_text(encoding="ascii").strip()
    match = re.fullmatch(r"([a-f0-9]{64}) [ *](.+)", sidecar_line)
    if match is None or match.group(2) not in {str(archive), archive.name}:
        raise RehearsalError("SHA256 sidecar does not name exactly its adjacent archive.")
    if sha256_file(archive) != match.group(1):
        raise RehearsalError("SHA256 verification failed for the encrypted archive.")
    subprocess.run(["/usr/bin/sha256sum", "--check", "--status", sidecar.name],
                   cwd=sidecar.parent, check=True, stdout=subprocess.DEVNULL, env=system_environment())


def free_port(used_ports: set[int]) -> int:
    for port in range(43000, 44000):
        if port in used_ports:
            continue
        with socket.socket() as server_socket:
            try:
                server_socket.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RehearsalError("No free port was found in the isolated MariaDB range 43000-43999.")


def create_private_run_directory(run_identifier: str) -> pathlib.Path:
    if not RUN_ROOT.exists():
        RUN_ROOT.mkdir(mode=0o711)
        os.chown(RUN_ROOT, 0, 0)
        os.chmod(RUN_ROOT, 0o711)

    run_root_metadata = RUN_ROOT.stat(follow_symlinks=False)
    if (RUN_ROOT.is_symlink() or not stat.S_ISDIR(run_root_metadata.st_mode)
            or run_root_metadata.st_uid != 0 or run_root_metadata.st_gid != 0
            or stat.S_IMODE(run_root_metadata.st_mode) != 0o711):
        raise RehearsalError("The protected migration scratch directory must be root-owned mode 0711.")

    for parent_path in RUN_ROOT.parents:
        if parent_path == pathlib.Path("/"):
            break
        parent_metadata = parent_path.stat(follow_symlinks=False)
        if (parent_path.is_symlink() or not stat.S_ISDIR(parent_metadata.st_mode)
                or parent_metadata.st_uid != 0 or parent_metadata.st_gid != 0
                or parent_metadata.st_mode & 0o022):
            raise RehearsalError("A parent of the protected migration scratch directory is unsafe.")

    run_directory = pathlib.Path(tempfile.mkdtemp(
        prefix=f"garagetech-migration-{run_identifier}-", dir=RUN_ROOT
    ))
    os.chown(run_directory, 0, 0)
    os.chmod(run_directory, 0o711)
    metadata = run_directory.stat(follow_symlinks=False)
    if (metadata.st_uid != 0 or metadata.st_gid != 0 or stat.S_IMODE(metadata.st_mode) != 0o711
            or run_directory.is_symlink()):
        raise RehearsalError("The private rehearsal parent directory has unexpected ownership or permissions.")
    return run_directory


def run_as_mysql(arguments: Sequence[str], *, cwd: pathlib.Path,
                 env: dict[str, str] | None = None,
                 check: bool = True) -> subprocess.CompletedProcess[str]:
    return run(["/usr/sbin/runuser", "--user=mysql", "--", *arguments], cwd=cwd, env=env, check=check)


def process_credentials(process_id: int) -> tuple[int, int]:
    status_path = pathlib.Path(f"/proc/{process_id}/status")
    try:
        status_content = status_path.read_text(encoding="ascii")
    except OSError as error:
        raise RehearsalError("Unable to verify the isolated MariaDB process identity.") from error
    user_match = re.search(r"(?m)^Uid:\s+(\d+)", status_content)
    group_match = re.search(r"(?m)^Gid:\s+(\d+)", status_content)
    if user_match is None or group_match is None:
        raise RehearsalError("The isolated MariaDB process does not expose verifiable credentials.")
    return int(user_match.group(1)), int(group_match.group(1))


def validate_mysql_path_access(path: pathlib.Path, mysql_account: pwd.struct_passwd,
                               *, writable: bool, expected_owner: tuple[int, int]) -> None:
    access_test = "-w" if writable else "-x"
    access_description = "write" if writable else "traverse"
    run_as_mysql(["/usr/bin/test", access_test, str(path)], cwd=path.parent)
    metadata = path.stat(follow_symlinks=False)
    if (metadata.st_uid, metadata.st_gid) != expected_owner:
        raise RehearsalError(f"Isolated MariaDB {access_description} path ownership is unexpected.")


def validate_mysql_parent_traversal(path: pathlib.Path) -> None:
    ancestor_paths = tuple(reversed((path, *path.parents)))
    for ancestor_path in ancestor_paths:
        metadata = ancestor_path.stat(follow_symlinks=False)
        if (not stat.S_ISDIR(metadata.st_mode) or ancestor_path.is_symlink()
                or metadata.st_mode & 0o022):
            raise RehearsalError("An isolated MariaDB parent is not a real directory.")
        run_as_mysql(["/usr/bin/test", "-x", str(ancestor_path)], cwd=ancestor_path.parent)


class IsolatedMariaDB:
    def __init__(self, run_directory: pathlib.Path, label: str, port: int):
        self.root = run_directory / label
        self.data_directory = self.root / "data"
        self.temporary_directory = self.root / "tmp"
        self.runtime_directory: pathlib.Path | None = None
        self.socket_path = self.root / "mariadb.sock"
        self.pid_path = self.root / "mariadb.pid"
        self.error_log = self.root / "mariadb.err"
        self.port = port
        self.process: subprocess.Popen[bytes] | None = None

    def start(self) -> None:
        mysql_account = pwd.getpwnam("mysql")
        run_directory = self.root.parent
        run_metadata = run_directory.stat(follow_symlinks=False)
        if (run_metadata.st_uid != 0 or run_metadata.st_gid != 0
                or stat.S_IMODE(run_metadata.st_mode) != 0o711 or run_directory.is_symlink()):
            raise RehearsalError("The isolated MariaDB parent must be root-owned mode 0711 for safe traversal.")
        for system_directory in reversed((RUN_ROOT, *RUN_ROOT.parents)):
            system_directory_metadata = system_directory.stat(follow_symlinks=False)
            if (system_directory_metadata.st_uid != 0 or system_directory_metadata.st_gid != 0
                    or system_directory_metadata.st_mode & 0o022 or system_directory.is_symlink()):
                raise RehearsalError("A system parent of the run directory has unsafe ownership or permissions.")
        self.root.mkdir(mode=0o700)
        self.data_directory.mkdir(mode=0o700)
        self.temporary_directory.mkdir(mode=0o700)
        os.chown(self.root, mysql_account.pw_uid, mysql_account.pw_gid)
        os.chown(self.data_directory, mysql_account.pw_uid, mysql_account.pw_gid)
        os.chown(self.temporary_directory, mysql_account.pw_uid, mysql_account.pw_gid)
        os.chmod(self.root, 0o700)
        os.chmod(self.data_directory, 0o700)
        os.chmod(self.temporary_directory, 0o700)
        self.runtime_directory = pathlib.Path(tempfile.mkdtemp(prefix="vct-", dir="/run"))
        os.chown(self.runtime_directory, mysql_account.pw_uid, mysql_account.pw_gid)
        os.chmod(self.runtime_directory, 0o700)
        self.socket_path = self.runtime_directory / "m.sock"
        self.pid_path = self.runtime_directory / "m.pid"
        validate_mysql_parent_traversal(self.data_directory)
        validate_mysql_path_access(RUN_ROOT, mysql_account, writable=False, expected_owner=(0, 0))
        validate_mysql_path_access(run_directory, mysql_account, writable=False, expected_owner=(0, 0))
        validate_mysql_path_access(self.root, mysql_account, writable=True,
                                   expected_owner=(mysql_account.pw_uid, mysql_account.pw_gid))
        validate_mysql_path_access(self.data_directory, mysql_account, writable=True,
                                   expected_owner=(mysql_account.pw_uid, mysql_account.pw_gid))
        validate_mysql_path_access(self.temporary_directory, mysql_account, writable=True,
                                   expected_owner=(mysql_account.pw_uid, mysql_account.pw_gid))
        safe_environment = {**system_environment(), "HOME": "/var/lib/mysql"}
        effective_user_id = int(run_as_mysql(["/usr/bin/id", "-u"], cwd=self.root,
                                             env=safe_environment).stdout.strip())
        effective_group_id = int(run_as_mysql(["/usr/bin/id", "-g"], cwd=self.root,
                                              env=safe_environment).stdout.strip())
        if (effective_user_id, effective_group_id) != (mysql_account.pw_uid, mysql_account.pw_gid):
            raise RehearsalError("mariadb-install-db must run with the dedicated mysql UID/GID.")
        run_as_mysql([
            "/usr/bin/mariadb-install-db", "--no-defaults", f"--datadir={self.data_directory}",
            f"--tmpdir={self.temporary_directory}",
            "--auth-root-authentication-method=socket", "--auth-root-socket-user=root", "--skip-test-db",
        ], cwd=self.root, env=safe_environment)
        log_stream = self.error_log.open("ab", buffering=0)
        os.fchmod(log_stream.fileno(), 0o600)
        self.process = subprocess.Popen(
            self.server_arguments(), stdin=subprocess.DEVNULL, stdout=log_stream, stderr=log_stream, close_fds=True,
            env=safe_environment, user=mysql_account.pw_uid, group=mysql_account.pw_gid,
            extra_groups=os.getgrouplist("mysql", mysql_account.pw_gid), umask=0o077, cwd=self.root)
        log_stream.close()
        if process_credentials(self.process.pid) != (mysql_account.pw_uid, mysql_account.pw_gid):
            raise RehearsalError("Isolated MariaDB did not start with the dedicated mysql UID/GID.")
        expected_identity = (
            f"{self.port}|{self.data_directory}/|{self.socket_path}|127.0.0.1|OFF"
        )
        observed_identity = "not ready"
        for _ in range(100):
            if self.process.poll() is not None:
                raise RehearsalError(f"Isolated MariaDB {self.root.name} exited; inspect its private run log.")
            result = run(self.client(
                "-N", "-e", "SELECT CONCAT(@@port, '|', @@datadir, '|', @@socket, '|', @@bind_address, '|', "
                "IF(@@skip_networking, 'ON', 'OFF'))"
            ), check=False)
            if result.returncode == 0:
                observed_identity = result.stdout.strip()
            if result.returncode == 0 and result.stdout.strip() == expected_identity:
                os.chmod(self.socket_path, 0o600)
                self.normalize_pid_permissions(mysql_account)
                self.validate_runtime_files(mysql_account)
                self.validate_root_authentication()
                return
            time.sleep(0.2)
        if observed_identity != "not ready":
            print(
                f"Isolated MariaDB startup network settings for {self.root.name}: "
                f"expected={expected_identity!r}, observed={observed_identity!r}; "
                f"server arguments={shlex.join(self.server_arguments())}",
                file=sys.stderr,
                flush=True,
            )
        raise RehearsalError(f"Isolated MariaDB did not become ready on its private socket: {self.root.name}.")

    def server_arguments(self) -> list[str]:
        return [
            "/usr/sbin/mariadbd", "--no-defaults", f"--datadir={self.data_directory}",
            f"--tmpdir={self.temporary_directory}", f"--socket={self.socket_path}",
            f"--pid-file={self.pid_path}", f"--port={self.port}", "--bind-address=127.0.0.1",
            "--skip-name-resolve", "--skip-log-error", "--performance-schema=OFF", "--max-connections=40",
        ]

    def tcp_authentication_arguments(self) -> list[str]:
        return [
            "/usr/bin/mariadb", "--no-defaults", "--protocol=tcp", "--host=127.0.0.1",
            f"--port={self.port}", "--user=root", "--connect-timeout=3", "--batch",
            "--skip-column-names", "-e", "SELECT 1",
        ]

    def validate_root_authentication(self) -> None:
        self.query("ALTER USER 'root'@'localhost' IDENTIFIED VIA unix_socket")
        root_authentication_metadata = self.query(
            "SELECT CONCAT(COALESCE(JSON_UNQUOTE(JSON_EXTRACT(account.Priv, '$.plugin')), '<missing>'), '|', "
            "COALESCE((SELECT GROUP_CONCAT(authentication_options.plugin_name "
            "ORDER BY authentication_options.option_index SEPARATOR ',') "
            "FROM JSON_TABLE(COALESCE(JSON_EXTRACT(account.Priv, '$.auth_or'), JSON_ARRAY()), '$[*]' "
            "COLUMNS (option_index FOR ORDINALITY, plugin_name VARCHAR(64) PATH '$.plugin' NULL ON EMPTY)) "
            "AS authentication_options WHERE authentication_options.plugin_name IS NOT NULL), '')) "
            "FROM mysql.global_priv AS account WHERE User='root' AND Host='localhost'"
        )
        unexpected_root_hosts = self.query(
            "SELECT COUNT(*) FROM mysql.global_priv WHERE User='root' AND Host<>'localhost'"
        )
        network_configuration = self.query(
            "SELECT CONCAT('port=', @@port, '|bind_address=', @@bind_address, '|skip_networking=', "
            "IF(@@skip_networking, 'ON', 'OFF'))"
        )
        tcp_arguments = self.tcp_authentication_arguments()
        tcp_result = run(tcp_arguments, check=False)
        non_root_socket_result = run_as_mysql([
            "/usr/bin/mariadb", "--no-defaults", "--protocol=socket", f"--socket={self.socket_path}",
            "--user=root", "--connect-timeout=3", "--batch", "--skip-column-names", "-e", "SELECT 1",
        ], cwd=self.root, env={**system_environment(), "HOME": "/var/lib/mysql"}, check=False)

        tcp_access_denied = self.is_authentication_denial(tcp_result)
        non_root_socket_denied = self.is_authentication_denial(non_root_socket_result)
        failures: list[str] = []
        if not self.is_socket_only_authentication(root_authentication_metadata):
            failures.append("root@localhost is not configured with only unix_socket")
        if unexpected_root_hosts != "0":
            failures.append("root accounts exist outside localhost")
        if not tcp_access_denied:
            failures.append("TCP root authentication was not denied")
        if not non_root_socket_denied:
            failures.append("the non-root mysql system account was not denied on the local socket")

        if failures:
            diagnostics = (
                f"Isolated MariaDB root-authentication diagnostics for {self.root.name}:",
                f"  MariaDB version: {self.query('SELECT VERSION()')}",
                f"  root@localhost plugin metadata (primary|alternatives): {root_authentication_metadata!r}",
                f"  root accounts outside localhost: {unexpected_root_hosts}",
                f"  effective network settings: {network_configuration}",
                f"  MariaDB start arguments: {shlex.join(self.server_arguments())}",
                f"  TCP client arguments: {shlex.join(tcp_arguments)}",
                f"  root over TCP: {self.authentication_probe_result(tcp_result)}",
                f"  mysql system account over the local socket: "
                f"{self.authentication_probe_result(non_root_socket_result)}",
                f"  failures: {', '.join(failures)}",
            )
            print("\n".join(diagnostics), file=sys.stderr, flush=True)
            raise RehearsalError("Isolated MariaDB root authentication is not restricted to the local root socket.")

    @staticmethod
    def is_socket_only_authentication(metadata: str) -> bool:
        primary_plugin, separator, alternative_plugins = metadata.partition("|")
        return separator == "|" and primary_plugin == "unix_socket" and not alternative_plugins

    @staticmethod
    def mariadb_client_error(result: subprocess.CompletedProcess[str]) -> tuple[int, str, str] | None:
        client_output = (result.stderr or result.stdout or "").strip()
        error_match = re.search(
            r"ERROR\s+(\d+)\s+\(([^)]+)\)(?:\s+at line \d+)?:\s*(.*)",
            client_output,
            re.IGNORECASE,
        )
        if error_match is None:
            return None
        error_message = re.sub(r"(?i)(password|passwd|pwd)\s*[=:]\s*\S+", r"\1=[redacted]",
                               error_match.group(3))
        return int(error_match.group(1)), error_match.group(2), error_message[:400]

    @classmethod
    def is_authentication_denial(cls, result: subprocess.CompletedProcess[str]) -> bool:
        error_details = cls.mariadb_client_error(result)
        return result.returncode != 0 and error_details is not None and error_details[0] in {1045, 1130, 1698}

    @classmethod
    def is_database_access_denial(cls, result: subprocess.CompletedProcess[str]) -> bool:
        error_details = cls.mariadb_client_error(result)
        return result.returncode != 0 and error_details is not None and error_details[0] in {
            1044, 1045, 1130, 1142, 1698,
        }

    @classmethod
    def authentication_probe_result(cls, result: subprocess.CompletedProcess[str]) -> str:
        if result.returncode == 0:
            return "unexpectedly accepted"
        error_details = cls.mariadb_client_error(result)
        if error_details is None:
            client_output = (result.stderr or result.stdout or "no client error output").strip()
            client_output = re.sub(r"(?i)(password|passwd|pwd)\s*[=:]\s*\S+", r"\1=[redacted]", client_output)
            return f"client failure without a MariaDB error code (exit status {result.returncode}): {client_output[:400]}"
        error_number, sql_state, error_message = error_details
        if error_number in {1045, 1130, 1698}:
            return f"authentication denied (MariaDB error {error_number}, SQLSTATE {sql_state}: {error_message})"
        if error_number in {2002, 2003, 2005, 2006, 2013}:
            return f"connection or transport failure (MariaDB client error {error_number}, SQLSTATE {sql_state}: {error_message})"
        return f"MariaDB client/server error {error_number}, SQLSTATE {sql_state}: {error_message}"

    def normalize_pid_permissions(self, mysql_account: pwd.struct_passwd) -> None:
        expected_parent = self.runtime_directory or self.root
        if self.pid_path.parent != expected_parent:
            raise RehearsalError("The isolated MariaDB PID path is outside its private runtime directory.")

        try:
            parent_metadata = expected_parent.stat(follow_symlinks=False)
        except OSError as error:
            raise RehearsalError("The isolated MariaDB PID parent cannot be safely inspected.") from error
        if (not stat.S_ISDIR(parent_metadata.st_mode) or expected_parent.is_symlink()
                or (parent_metadata.st_uid, parent_metadata.st_gid) != (mysql_account.pw_uid, mysql_account.pw_gid)
                or stat.S_IMODE(parent_metadata.st_mode) != 0o700):
            raise RehearsalError("The isolated MariaDB PID parent ownership or permissions are unexpected.")

        file_descriptor: int | None = None
        try:
            file_descriptor = os.open(
                self.pid_path,
                os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW,
            )
            pid_metadata = os.fstat(file_descriptor)
            if (not stat.S_ISREG(pid_metadata.st_mode)
                    or (pid_metadata.st_uid, pid_metadata.st_gid) != (mysql_account.pw_uid, mysql_account.pw_gid)):
                raise RehearsalError(
                    "The isolated MariaDB PID must be a mysql-owned regular file in its private runtime directory."
                )
            os.fchmod(file_descriptor, 0o600)
            normalized_metadata = os.fstat(file_descriptor)
            if stat.S_IMODE(normalized_metadata.st_mode) != 0o600:
                raise RehearsalError("The isolated MariaDB PID permissions could not be restricted to mode 0600.")
        except OSError as error:
            raise RehearsalError(
                "The isolated MariaDB PID could not be safely inspected or restricted to mode 0600."
            ) from error
        finally:
            if file_descriptor is not None:
                os.close(file_descriptor)

    def validate_runtime_files(self, mysql_account: pwd.struct_passwd) -> None:
        expected_metadata = (
            (self.pid_path, stat.S_IFREG, mysql_account.pw_uid, mysql_account.pw_gid, 0o600),
            (self.socket_path, stat.S_IFSOCK, mysql_account.pw_uid, mysql_account.pw_gid, 0o600),
            (self.error_log, stat.S_IFREG, 0, 0, 0o600),
        )
        failures: list[str] = []
        diagnostics = [f"Isolated MariaDB runtime metadata for {self.root.name}:"]

        for protected_path, expected_type, expected_user_id, expected_group_id, expected_mode in expected_metadata:
            expected_type_name = "Unix socket" if expected_type == stat.S_IFSOCK else "regular file"
            try:
                expected_owner_name = pwd.getpwuid(expected_user_id).pw_name
            except KeyError:
                expected_owner_name = "unknown"
            try:
                expected_group_name = grp.getgrgid(expected_group_id).gr_name
            except KeyError:
                expected_group_name = "unknown"
            diagnostics.append(
                f"  expected {protected_path.name}: uid={expected_user_id} ({expected_owner_name}), "
                f"gid={expected_group_id} ({expected_group_name}), mode={expected_mode:04o}, "
                f"type={expected_type_name}"
            )
            diagnostics.append(f"  observed {describe_filesystem_metadata(protected_path)}")

            try:
                metadata = protected_path.stat(follow_symlinks=False)
            except FileNotFoundError:
                failures.append(protected_path.name)
                continue
            if (stat.S_IFMT(metadata.st_mode) != expected_type or metadata.st_uid != expected_user_id
                    or metadata.st_gid != expected_group_id or stat.S_IMODE(metadata.st_mode) != expected_mode):
                failures.append(protected_path.name)

        parent_paths = (self.root.parent, self.root, self.data_directory, self.temporary_directory)
        if self.runtime_directory is not None:
            parent_paths = (*parent_paths, self.runtime_directory)
        for parent_path in parent_paths:
            diagnostics.append(f"  parent {describe_filesystem_metadata(parent_path)}")

        if failures:
            print("\n".join(diagnostics), file=sys.stderr, flush=True)
            raise RehearsalError(
                f"Isolated MariaDB runtime file permissions need manual review: {', '.join(failures)}."
            )

    def client(self, *arguments: str) -> list[str]:
        return ["/usr/bin/mariadb", "--no-defaults", "--protocol=socket", f"--socket={self.socket_path}",
                "--user=root", *arguments]

    def query(self, statement: str) -> str:
        return run(self.client("--batch", "--skip-column-names", "-e", statement)).stdout.strip()

    def stop(self) -> None:
        if self.process and self.process.poll() is None:
            run(self.client("-e", "SHUTDOWN"), check=False)
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.send_signal(signal.SIGTERM)
                try:
                    self.process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=5)
        if self.process and self.process.poll() is None:
            raise RehearsalError(f"Isolated MariaDB did not stop cleanly: {self.root.name}.")
        self.process = None
        if any(path.exists() or path.is_symlink() for path in (self.socket_path, self.pid_path)):
            raise RehearsalError(f"Isolated MariaDB left a socket or PID file after shutdown: {self.root.name}.")
        if self.runtime_directory is not None:
            self.runtime_directory.rmdir()
            self.runtime_directory = None


def validate_archive(archive: pathlib.Path, scratch: pathlib.Path, validator: pathlib.Path,
                     identity: pathlib.Path, mode: str) -> pathlib.Path:
    require_regular_file(archive, "Encrypted LOCAL-TEST backup")
    sidecar = pathlib.Path(f"{archive}.sha256")
    require_regular_file(sidecar, "Encrypted backup SHA256 sidecar")
    for protected_path, description in ((archive, "Encrypted LOCAL-TEST backup"),
                                        (sidecar, "Encrypted backup SHA256 sidecar")):
        metadata = protected_path.stat(follow_symlinks=False)
        if metadata.st_uid != 0 or metadata.st_gid != 0 or metadata.st_mode & 0o077:
            raise RehearsalError(f"{description} ownership or mode needs manual review.")
    require_regular_file(identity, "LOCAL-TEST AGE identity")
    validate_sha256_sidecar(archive, sidecar)
    decrypted = scratch / "source-backup.tar.gz"
    run(["/usr/bin/age", "--decrypt", "--identity", str(identity), "--output", str(decrypted), str(archive)])
    run([sys.executable, "-I", "-B", str(validator), str(decrypted), "--mode", mode])
    return decrypted


def extract_database_dumps(archive: pathlib.Path, destination: pathlib.Path) -> dict[str, pathlib.Path]:
    dumps: dict[str, pathlib.Path] = {}
    with tarfile.open(archive, "r:gz") as source_archive:
        for member in source_archive.getmembers():
            name = pathlib.PurePosixPath(member.name.removeprefix("./"))
            if name.is_absolute() or ".." in name.parts or not (member.isfile() or member.isdir()):
                raise RehearsalError("Validated backup unexpectedly contains an unsafe archive member.")
            if len(name.parts) == 2 and name.parts[0] == "databases" and name.suffix == ".sql":
                service_name = name.stem.removeprefix(DATABASE_PREFIX)
                if service_name not in SERVICES or service_name in dumps:
                    raise RehearsalError("Backup has duplicate or unknown database dump names.")
                source_file = source_archive.extractfile(member)
                if source_file is None:
                    raise RehearsalError(f"Database dump could not be read for {service_name}.")
                target = destination / f"{service_name}.sql"
                with target.open("wb") as target_file:
                    shutil.copyfileobj(source_file, target_file)
                target.chmod(0o600)
                dumps[service_name] = target
    if tuple(sorted(dumps)) != tuple(sorted(SERVICES)):
        raise RehearsalError("Backup does not contain exactly the eight expected LOCAL-TEST database dumps.")
    return dumps


def create_schema_and_import(server: IsolatedMariaDB, dumps: dict[str, pathlib.Path]) -> None:
    for service_name in SERVICES:
        database = DATABASE_PREFIX + service_name
        server.query(f"CREATE DATABASE `{database}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
        run(server.client(database), input_path=dumps[service_name], capture=False)


def create_service_accounts(server: IsolatedMariaDB, run_identifier: str) -> dict[str, str]:
    passwords: dict[str, str] = {}
    for service_name in SERVICES:
        database = DATABASE_PREFIX + service_name
        username = f"rehearsal_{run_identifier}_{service_name}"
        password = secrets.token_hex(32)
        passwords[service_name] = password
        try:
            server.query(
                f"CREATE USER '{username}'@'127.0.0.1' IDENTIFIED BY '{password}'; "
                f"GRANT ALL PRIVILEGES ON `{database}`.* TO '{username}'@'127.0.0.1'"
            )
        except RehearsalError as error:
            raise RehearsalError(f"Could not create a least-privilege isolated database account for {service_name}.") from error
    return passwords


def validate_service_account_boundaries(server: IsolatedMariaDB, passwords: dict[str, str],
                                        run_identifier: str, *, verify_cross_database_denials: bool = False) -> None:
    if not verify_cross_database_denials:
        return
    for service_name in SERVICES:
        database = DATABASE_PREFIX + service_name
        username = f"rehearsal_{run_identifier}_{service_name}"
        grants = server.query(f"SHOW GRANTS FOR '{username}'@'127.0.0.1'").splitlines()
        database_grants = [grant for grant in grants if f"ON `{database}`.*" in grant]
        other_database_grants = [grant for grant in grants if " ON `" in grant and f"ON `{database}`.*" not in grant]
        if len(database_grants) != 1 or other_database_grants:
            raise RehearsalError(f"Isolated MariaDB grants are not limited to {service_name}.")
    for service_name in SERVICES:
        username = f"rehearsal_{run_identifier}_{service_name}"
        forbidden_database = DATABASE_PREFIX + ("auth" if service_name != "auth" else "company")
        forbidden_table = "users" if forbidden_database.endswith("_auth") else "companies"
        environment = {**system_environment(), "MYSQL_PWD": passwords[service_name]}
        result = run([
            "/usr/bin/mariadb", "--no-defaults", "--protocol=tcp", "--host=127.0.0.1", f"--port={server.port}",
            f"--user={username}", "--batch", "--skip-column-names", "-e",
            f"SELECT COUNT(*) FROM `{forbidden_database}`.`{forbidden_table}`",
        ], env=environment, check=False)
        if result.returncode == 0:
            raise RehearsalError(f"Isolated account for {service_name} can read another service database.")
        if not IsolatedMariaDB.is_database_access_denial(result):
            raise RehearsalError(
                f"Cross-database access probe failed without a confirmed MariaDB privilege denial for "
                f"{service_name}: {IsolatedMariaDB.authentication_probe_result(result)}."
            )


def logical_dump(server: IsolatedMariaDB, database: str, destination: pathlib.Path) -> str:
    arguments = [
        "/usr/bin/mariadb-dump", "--no-defaults", "--protocol=socket", f"--socket={server.socket_path}", "--user=root",
        "--skip-comments", "--skip-dump-date", "--skip-lock-tables", "--single-transaction",
        "--order-by-primary", "--routines", "--events", "--triggers", database,
    ]
    with destination.open("wb") as output_stream:
        subprocess.run(arguments, stdout=output_stream, stderr=subprocess.PIPE, check=True, env=system_environment())
    return sha256_file(destination)


def table_row_counts(server: IsolatedMariaDB, database: str) -> dict[str, int]:
    table_names = server.query(
        "SELECT table_name FROM information_schema.tables "
        f"WHERE table_schema='{database}' AND table_type='BASE TABLE' ORDER BY table_name"
    ).splitlines()
    row_counts: dict[str, int] = {}
    for table_name in table_names:
        if not re.fullmatch(r"[A-Za-z0-9_]+", table_name):
            raise RehearsalError("Database contains an unexpected table name.")
        row_counts[table_name] = int(server.query(f"SELECT COUNT(*) FROM `{database}`.`{table_name}`"))
    return row_counts


def historical_data_fingerprints(server: IsolatedMariaDB, database: str, table_names: Sequence[str],
                                 destination: pathlib.Path) -> dict[str, str]:
    destination.mkdir(mode=0o700)
    fingerprints: dict[str, str] = {}
    for table_name in sorted(name for name in table_names if name != "migrations"):
        if not re.fullmatch(r"[A-Za-z0-9_]+", table_name):
            raise RehearsalError("Database contains an unexpected table name.")
        table_dump_path = destination / f"{table_name}.sql"
        with table_dump_path.open("wb") as output_stream:
            subprocess.run([
                "/usr/bin/mariadb-dump", "--no-defaults", "--protocol=socket", f"--socket={server.socket_path}", "--user=root",
                "--skip-comments", "--skip-dump-date", "--skip-lock-tables", "--single-transaction",
                "--order-by-primary", "--no-create-info", "--skip-triggers", "--skip-routines", "--skip-events",
                database, table_name,
            ], stdout=output_stream, stderr=subprocess.PIPE, check=True, env=system_environment())
        fingerprints[table_name] = sha256_file(table_dump_path)
    return fingerprints


def has_laravel_migration_history(service_name: str, table_names: set[str]) -> bool:
    if "migrations" in table_names:
        return True
    if service_name == "company" and not table_names:
        return False
    if table_names:
        raise RehearsalError(f"{service_name} has application tables but no Laravel migration history.")
    raise RehearsalError(
        f"{service_name} is empty without Laravel migration history; only a new CompanyService database may be empty."
    )


def migration_state(server: IsolatedMariaDB, service_name: str, service_source: pathlib.Path) -> tuple[list[str], list[str]]:
    database = DATABASE_PREFIX + service_name
    expected = sorted(path.stem for path in (service_source / "database/migrations").glob("*.php"))
    if not expected:
        raise RehearsalError(f"No migration files were found for {service_name}.")
    tables = set(table_row_counts(server, database))
    if not has_laravel_migration_history(service_name, tables):
        applied: list[str] = []
    else:
        applied = server.query(f"SELECT migration FROM `{database}`.migrations ORDER BY migration").splitlines()
    if len(applied) != len(set(applied)):
        raise RehearsalError(f"{service_name} has duplicate Laravel migration history rows.")
    unknown = sorted(set(applied) - set(expected))
    if unknown:
        raise RehearsalError(f"{service_name} migration history contains entries absent from its source code.")
    return expected, sorted(set(expected) - set(applied))


def create_laravel_copy(service_name: str, server: IsolatedMariaDB, backend_root: pathlib.Path,
                        run_root: pathlib.Path, run_identifier: str, db_password: str) -> pathlib.Path:
    service_account = f"vct-local-test-{service_name}"
    try:
        account = pwd.getpwnam(service_account)
    except KeyError as error:
        raise RehearsalError(f"Required LOCAL-TEST service account is missing: {service_account}.") from error
    source = backend_root / "services" / f"{service_name}-service"
    if not (source / "artisan").is_file() or not (source / "composer.lock").is_file():
        raise RehearsalError(f"Source Laravel application is incomplete for {service_name}.")
    if source.is_symlink() or not source.is_dir():
        raise RehearsalError(f"Source Laravel directory is not a real directory for {service_name}.")
    if any(path.is_symlink() for path in source.rglob("*")):
        raise RehearsalError(f"Source Laravel tree contains a symbolic link for {service_name}.")
    apps_root = run_root / "apps"
    apps_root.mkdir(mode=0o755, exist_ok=True)
    os.chmod(apps_root, 0o755)
    clone = apps_root / f"{service_name}-service"
    clone.mkdir(parents=True, mode=0o750)
    # Stream source files through tar without following the real environment or storage links.
    with subprocess.Popen([
        "/usr/bin/tar", "--exclude=./.env*", "--exclude=./.git", "--exclude=./.private",
        "--exclude=./vendor", "--exclude=./storage", "--exclude=*.age", "--exclude=*.pem",
        "--exclude=*.key", "--exclude=*.p12", "--exclude=*.pfx", "--exclude=*.sqlite",
        "--exclude=*.db", "--exclude=./bootstrap/cache/*", "-C", str(source), "-cf", "-", ".",
    ], stdout=subprocess.PIPE, stderr=subprocess.PIPE) as source_tar:
        extracted = subprocess.run(["/usr/bin/tar", "-C", str(clone), "-xf", "-"], stdin=source_tar.stdout,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, close_fds=True)
        source_tar.stdout.close()
        source_stderr = source_tar.stderr.read() if source_tar.stderr else b""
        source_status = source_tar.wait()
        if source_status != 0 or extracted.returncode != 0:
            raise RehearsalError(f"Could not stage isolated Laravel source for {service_name}: "
                                  f"{(source_stderr + extracted.stderr).decode(errors='replace')[-500:]}")
    cache_directory = clone / "bootstrap/cache"
    cache_directory.mkdir(parents=True, exist_ok=True)
    for cached_file in cache_directory.iterdir():
        if cached_file.is_file() or cached_file.is_symlink():
            cached_file.unlink()
        elif cached_file.is_dir():
            shutil.rmtree(cached_file)
    storage_directory = clone / "storage"
    if storage_directory.is_symlink():
        storage_directory.unlink()
    elif storage_directory.exists():
        shutil.rmtree(storage_directory)
    for relative_path in ("framework/cache/data", "framework/sessions", "framework/views", "logs"):
        (storage_directory / relative_path).mkdir(parents=True, exist_ok=True)
    (clone / ".env").write_text(
        "APP_NAME=GarageTech\nAPP_ENV=local\nAPP_DEBUG=false\nAPP_KEY=\n"
        "DB_CONNECTION=mysql\nDB_URL=\nDB_HOST=127.0.0.1\n"
        f"DB_PORT={server.port}\nDB_DATABASE={DATABASE_PREFIX}{service_name}\n"
        f"DB_USERNAME=rehearsal_{run_identifier}_{service_name}\nDB_PASSWORD={db_password}\n"
        "DB_SOCKET=\nCACHE_STORE=array\nSESSION_DRIVER=array\nQUEUE_CONNECTION=sync\nLOG_CHANNEL=stderr\n",
        encoding="utf-8",
    )
    (clone / ".env").chmod(0o600)
    run(["/usr/bin/chown", "--no-dereference", "-R", f"{service_account}:{service_account}", str(clone)])
    os.chmod(run_root, 0o711)
    composer_root = run_root / "composer"
    composer_root.mkdir(mode=0o755, exist_ok=True)
    os.chmod(composer_root, 0o755)
    composer_home = composer_root / service_name
    composer_home.mkdir(parents=True, mode=0o750)
    run(["/usr/bin/chown", "--no-dereference", "-R", f"{service_account}:{service_account}", str(composer_home)])
    composer_environment = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(composer_home),
        "COMPOSER_HOME": str(composer_home), "COMPOSER_CACHE_DIR": str(composer_home / "cache"),
    }
    run(["/usr/sbin/runuser", "-u", service_account, "--", shutil.which("composer") or "composer",
         "install", "--no-dev", "--no-interaction", "--no-progress", "--prefer-dist",
         "--optimize-autoloader", "--no-scripts"], env=composer_environment, cwd=clone)
    if not (clone / "vendor/autoload.php").is_file():
        raise RehearsalError(f"Composer did not install the locked dependencies for {service_name}.")
    return clone


def laravel_environment(service_name: str, server: IsolatedMariaDB, password: str,
                        run_identifier: str, application_path: pathlib.Path) -> dict[str, str]:
    environment = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(application_path),
        "APP_ENV": "local", "APP_CONFIG_CACHE": str(application_path / "bootstrap/cache/config.php"),
        "DB_CONNECTION": "mysql", "DB_URL": "", "DB_HOST": "127.0.0.1", "DB_PORT": str(server.port),
        "DB_DATABASE": DATABASE_PREFIX + service_name,
        "DB_USERNAME": f"rehearsal_{run_identifier}_{service_name}", "DB_PASSWORD": password,
        "DB_SOCKET": "", "CACHE_STORE": "array", "SESSION_DRIVER": "array", "QUEUE_CONNECTION": "sync",
        "LOG_CHANNEL": "stderr",
    }
    return environment


def probe_laravel(service_name: str, application_path: pathlib.Path, server: IsolatedMariaDB,
                  password: str, run_identifier: str) -> None:
    probe_path = application_path / "local-test-migration-probe.php"
    probe_path.write_text("""<?php
declare(strict_types=1);
require __DIR__.'/vendor/autoload.php';
$application = require __DIR__.'/bootstrap/app.php';
$application->make(\\Illuminate\\Contracts\\Console\\Kernel::class)->bootstrap();
$expected = ['driver' => 'mysql', 'host' => '127.0.0.1', 'port' => getenv('DB_PORT'),
    'database' => getenv('DB_DATABASE'), 'username' => getenv('DB_USERNAME'), 'url' => null];
$connectionName = config('database.default');
$configuration = config('database.connections.'.$connectionName);
if ($connectionName !== 'mysql') { throw new RuntimeException('Laravel default connection is not mysql.'); }
foreach ($expected as $key => $value) {
    $actualValue = $configuration[$key] ?? null;
    if ($key === 'url' && $actualValue === '') { $actualValue = null; }
    if ($actualValue !== $value) { throw new RuntimeException('Laravel connection configuration mismatch: '.$key); }
}
$connection = \\Illuminate\\Support\\Facades\\DB::connection();
$identity = $connection->selectOne('SELECT DATABASE() AS database_name, CURRENT_USER() AS account_name, @@port AS server_port, @@datadir AS data_directory');
if ($identity->database_name !== getenv('DB_DATABASE') || $identity->account_name !== getenv('DB_USERNAME').'@127.0.0.1'
    || (string) $identity->server_port !== getenv('DB_PORT') || realpath($identity->data_directory) !== realpath(getenv('REHEARSAL_DATADIR'))) {
    throw new RuntimeException('Connected MariaDB identity does not match the isolated rehearsal target.');
}
fwrite(STDOUT, 'Isolated Laravel/MariaDB target verified for '.getenv('DB_DATABASE').".\\n");
""", encoding="utf-8")
    probe_path.chmod(0o640)
    os.chown(probe_path, pwd.getpwnam(f"vct-local-test-{service_name}").pw_uid,
             pwd.getpwnam(f"vct-local-test-{service_name}").pw_gid)
    environment = laravel_environment(service_name, server, password, run_identifier, application_path)
    environment["REHEARSAL_DATADIR"] = str(server.data_directory)
    service_account = f"vct-local-test-{service_name}"
    run(["/usr/sbin/runuser", "-u", service_account, "--", "/usr/bin/php", str(probe_path)], env=environment)


def run_artisan(service_name: str, application_path: pathlib.Path, server: IsolatedMariaDB, password: str,
                run_identifier: str, *arguments: str) -> str:
    environment = laravel_environment(service_name, server, password, run_identifier, application_path)
    return run(["/usr/sbin/runuser", "-u", f"vct-local-test-{service_name}", "--",
                "/usr/bin/php", str(application_path / "artisan"), *arguments], env=environment).stdout


def validate_legacy_company_export(path: pathlib.Path, service_name: str) -> None:
    try:
        metadata = path.stat(follow_symlinks=False)
        account = pwd.getpwnam(f"vct-local-test-{service_name}")
    except (FileNotFoundError, KeyError) as error:
        raise RehearsalError(f"The isolated {service_name} legacy company export is missing.") from error
    if (path.is_symlink() or not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != account.pw_uid
            or metadata.st_gid != account.pw_gid or stat.S_IMODE(metadata.st_mode) != 0o600
            or metadata.st_size == 0):
        raise RehearsalError(f"The isolated {service_name} legacy company export failed its private-file checks.")


def write_private_transfer_copy(payload: bytes, target_path: pathlib.Path, service_name: str) -> None:
    account = pwd.getpwnam(f"vct-local-test-{service_name}")
    try:
        file_descriptor = os.open(target_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError as error:
        raise RehearsalError("A private legacy data transfer path already exists; preserving it.") from error
    try:
        os.fchown(file_descriptor, account.pw_uid, account.pw_gid)
        os.fchmod(file_descriptor, 0o600)
        with os.fdopen(file_descriptor, "wb", closefd=False) as transfer_file:
            transfer_file.write(payload)
    finally:
        os.close(file_descriptor)


def reconcile_legacy_company_data(applications: dict[str, pathlib.Path], server: IsolatedMariaDB,
                                  passwords: dict[str, str], run_identifier: str) -> None:
    company_application = applications["company"]
    company_account = pwd.getpwnam("vct-local-test-company")
    transfer_directory = server.root.parent / "company-transfer"
    if transfer_directory.exists() or transfer_directory.is_symlink():
        raise RehearsalError("The private company transfer directory already exists; preserving it.")
    transfer_directory.mkdir(mode=0o700)
    os.chown(transfer_directory, company_account.pw_uid, company_account.pw_gid)
    os.chmod(transfer_directory, 0o700)
    transfer_metadata = transfer_directory.stat(follow_symlinks=False)
    if (transfer_directory.is_symlink() or not stat.S_ISDIR(transfer_metadata.st_mode)
            or (transfer_metadata.st_uid, transfer_metadata.st_gid) != (company_account.pw_uid, company_account.pw_gid)
            or stat.S_IMODE(transfer_metadata.st_mode) != 0o700):
        raise RehearsalError("The private CompanyService transfer directory failed its ownership and mode checks.")
    export_definitions = (
        ("auth", "auth:export-legacy-companies", "legacy-company-export"),
        ("billing", "security:export-company-policies", "billing-policy-export"),
        ("inventory", "security:export-company-policies", "inventory-policy-export"),
        ("interventions", "security:export-company-policies", "interventions-policy-export"),
        ("accounting", "security:export-company-policies", "accounting-policy-export"),
    )
    export_paths: list[pathlib.Path] = []
    export_directories: list[pathlib.Path] = []
    import_paths: list[pathlib.Path] = []
    try:
        for service_name, export_command, export_name in export_definitions:
            service_account = pwd.getpwnam(f"vct-local-test-{service_name}")
            export_directory = server.root.parent / f"legacy-export-{service_name}"
            if export_directory.exists() or export_directory.is_symlink():
                raise RehearsalError("A private legacy data export path already exists; preserving it.")
            export_directory.mkdir(mode=0o700)
            os.chown(export_directory, service_account.pw_uid, service_account.pw_gid)
            os.chmod(export_directory, 0o700)
            export_directories.append(export_directory)
            export_path = export_directory / f"{export_name}-{run_identifier}.json"
            export_paths.append(export_path)
            run_artisan(service_name, applications[service_name], server, passwords[service_name], run_identifier,
                        export_command, str(export_path))
            validate_legacy_company_export(export_path, service_name)

            import_path = transfer_directory / f"{export_name}-for-company-{run_identifier}.json"
            if import_path.exists() or import_path.is_symlink():
                raise RehearsalError("A private CompanyService import path already exists; preserving it.")
            import_paths.append(import_path)
            write_private_transfer_copy(export_path.read_bytes(), import_path, "company")
            validate_legacy_company_export(import_path, "company")

        company_export = import_paths[0]
        run_artisan("company", company_application, server, passwords["company"], run_identifier,
                    "company:import-legacy", str(company_export))
        run_artisan("company", company_application, server, passwords["company"], run_identifier,
                    "company:import-legacy", str(company_export), "--apply")

        policy_exports = [str(path) for path in import_paths[1:]]
        run_artisan("company", company_application, server, passwords["company"], run_identifier,
                    "company:import-authorization-policies", *policy_exports)
        run_artisan("company", company_application, server, passwords["company"], run_identifier,
                    "company:import-authorization-policies", *policy_exports, "--apply")
    finally:
        for export_path in export_paths:
            export_path.unlink(missing_ok=True)
        for import_path in import_paths:
            import_path.unlink(missing_ok=True)
        for export_directory in export_directories:
            export_directory.rmdir()
        transfer_directory.rmdir()


def validate_company_relations(server: IsolatedMariaDB) -> dict[str, int]:
    company = DATABASE_PREFIX + "company"
    auth = DATABASE_PREFIX + "auth"
    checks = {
        "company_memberships_without_company":
            f"SELECT COUNT(*) FROM `{company}`.company_memberships m LEFT JOIN `{company}`.companies c ON c.id=m.company_id WHERE c.id IS NULL",
        "company_memberships_without_auth_user":
            f"SELECT COUNT(*) FROM `{company}`.company_memberships m LEFT JOIN `{auth}`.users u ON u.id=m.user_id WHERE u.id IS NULL",
        "company_establishments_without_company":
            f"SELECT COUNT(*) FROM `{company}`.establishments e LEFT JOIN `{company}`.companies c ON c.id=e.company_id WHERE c.id IS NULL",
        "company_policies_without_company":
            f"SELECT COUNT(*) FROM `{company}`.company_authorization_policies p LEFT JOIN `{company}`.companies c ON c.id=p.company_id WHERE c.id IS NULL",
        "company_creation_requests_without_auth_user":
            f"SELECT COUNT(*) FROM `{company}`.company_creation_requests r LEFT JOIN `{auth}`.users u ON u.id=r.user_id WHERE u.id IS NULL",
        "company_creation_requests_without_company":
            f"SELECT COUNT(*) FROM `{company}`.company_creation_requests r LEFT JOIN `{company}`.companies c ON c.id=r.company_id WHERE r.company_id IS NOT NULL AND c.id IS NULL",
        "company_roles_without_membership":
            f"SELECT COUNT(*) FROM `{company}`.company_membership_roles r LEFT JOIN `{company}`.company_memberships m ON m.id=r.membership_id WHERE m.id IS NULL",
        "company_grants_without_membership":
            f"SELECT COUNT(*) FROM `{company}`.company_permission_grants g LEFT JOIN `{company}`.company_memberships m ON m.id=g.membership_id WHERE m.id IS NULL",
        "auth_memberships_without_company":
            f"SELECT COUNT(*) FROM `{auth}`.company_memberships m LEFT JOIN `{auth}`.companies c ON c.id=m.company_id WHERE c.id IS NULL",
        "auth_memberships_without_user":
            f"SELECT COUNT(*) FROM `{auth}`.company_memberships m LEFT JOIN `{auth}`.users u ON u.id=m.user_id WHERE u.id IS NULL",
    }
    available_tables = set(server.query(
        "SELECT CONCAT(table_schema, '.', table_name) FROM information_schema.tables "
        f"WHERE table_schema IN ('{company}', '{auth}') AND table_type='BASE TABLE'"
    ).splitlines())
    required_tables = {
        "company_memberships_without_company": (f"{company}.company_memberships", f"{company}.companies"),
        "company_memberships_without_auth_user": (f"{company}.company_memberships", f"{auth}.users"),
        "company_establishments_without_company": (f"{company}.establishments", f"{company}.companies"),
        "company_policies_without_company": (f"{company}.company_authorization_policies", f"{company}.companies"),
        "company_creation_requests_without_auth_user": (f"{company}.company_creation_requests", f"{auth}.users"),
        "company_creation_requests_without_company": (f"{company}.company_creation_requests", f"{company}.companies"),
        "company_roles_without_membership": (f"{company}.company_membership_roles", f"{company}.company_memberships"),
        "company_grants_without_membership": (f"{company}.company_permission_grants", f"{company}.company_memberships"),
        "auth_memberships_without_company": (f"{auth}.company_memberships", f"{auth}.companies"),
        "auth_memberships_without_user": (f"{auth}.company_memberships", f"{auth}.users"),
    }
    results = {
        name: int(server.query(query)) if set(required_tables[name]).issubset(available_tables) else 0
        for name, query in checks.items()
    }
    invalid = {name: count for name, count in results.items() if count != 0}
    if invalid:
        raise RehearsalError("Company/Auth referential integrity failed: " + ", ".join(
            f"{name}={count}" for name, count in invalid.items()))
    return results


def validate_company_projection_parity(server: IsolatedMariaDB) -> None:
    auth = DATABASE_PREFIX + "auth"
    company = DATABASE_PREFIX + "company"
    comparisons = {
        "companies": (
            f"SELECT JSON_ARRAY(id, display_name, status, authorization_version) FROM `{auth}`.companies ORDER BY id",
            f"SELECT JSON_ARRAY(id, display_name, status, authorization_version) FROM `{company}`.companies ORDER BY id",
        ),
        "memberships": (
            f"SELECT JSON_ARRAY(id, company_id, user_id, status) FROM `{auth}`.company_memberships ORDER BY id",
            f"SELECT JSON_ARRAY(id, company_id, user_id, status) FROM `{company}`.company_memberships ORDER BY id",
        ),
        "roles": (
            f"SELECT JSON_ARRAY(membership_id, role_id, revoked_at) FROM `{auth}`.company_membership_roles ORDER BY membership_id, role_id",
            f"SELECT JSON_ARRAY(membership_id, role_id, revoked_at) FROM `{company}`.company_membership_roles ORDER BY membership_id, role_id",
        ),
        "permissions": (
            f"SELECT JSON_ARRAY(membership_id, permission, revoked_at) FROM `{auth}`.company_permission_grants ORDER BY membership_id, permission",
            f"SELECT JSON_ARRAY(membership_id, permission, revoked_at) FROM `{company}`.company_permission_grants ORDER BY membership_id, permission",
        ),
    }
    for relation_name, (auth_query, company_query) in comparisons.items():
        auth_rows = server.query(auth_query).splitlines()
        company_rows = server.query(company_query).splitlines()
        if auth_rows != company_rows:
            raise RehearsalError(
                f"AuthService and CompanyService {relation_name} differ in the isolated migration copy; "
                "a reviewed data-compatibility step is required before deployment."
            )


def create_encrypted_database_backup(server: IsolatedMariaDB, run_directory: pathlib.Path,
                                     recipient_file: pathlib.Path, output_path: pathlib.Path,
                                     source_backup_sha256: str, migration_reports: dict[str, str]) -> pathlib.Path:
    payload = run_directory / "post-migration-payload"
    database_directory = payload / "databases"
    database_directory.mkdir(parents=True, mode=0o700)
    for service_name in SERVICES:
        database = DATABASE_PREFIX + service_name
        dump_path = database_directory / f"{database}.sql"
        with dump_path.open("wb") as output_stream:
            subprocess.run(["/usr/bin/mariadb-dump", "--no-defaults", "--protocol=socket", f"--socket={server.socket_path}",
                            "--user=root", "--single-transaction", "--routines", "--events", "--triggers",
                            "--order-by-primary", database], stdout=output_stream, stderr=subprocess.PIPE, check=True,
                           env=system_environment())
        dump_path.chmod(0o600)
    (payload / "manifest.json").write_text(json.dumps({
        "environment": "local-test-migration-rehearsal", "formatVersion": 1,
        "sourceBackupSha256": source_backup_sha256, "databaseServices": list(SERVICES),
        "migrations": migration_reports,
    }, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    manifest_path = payload / "manifest.json"
    manifest_path.chmod(0o600)
    plain_archive = run_directory / "post-migration.tar.gz"
    with plain_archive.open("wb") as output_stream:
        subprocess.run(["/usr/bin/tar", "-czf", "-", "-C", str(payload), "."],
                       stdout=output_stream, stderr=subprocess.PIPE, check=True, env=system_environment())
    run(["/usr/bin/age", "--encrypt", "--recipients-file", str(recipient_file),
         "--output", str(output_path), str(plain_archive)])
    output_path.chmod(0o600)
    with pathlib.Path(f"{output_path}.sha256").open("w", encoding="ascii") as checksum_file:
        subprocess.run(["/usr/bin/sha256sum", str(output_path)], stdout=checksum_file,
                       stderr=subprocess.PIPE, check=True, env=system_environment())
    pathlib.Path(f"{output_path}.sha256").chmod(0o600)
    validate_sha256_sidecar(output_path, pathlib.Path(f"{output_path}.sha256"))
    return output_path


def verify_rehearsal_archive(archive: pathlib.Path, run_directory: pathlib.Path, identity: pathlib.Path) -> dict[str, pathlib.Path]:
    decrypted = run_directory / "post-migration-verified.tar.gz"
    run(["/usr/bin/age", "--decrypt", "--identity", str(identity), "--output", str(decrypted), str(archive)])
    return extract_rehearsal_database_dumps(decrypted, run_directory)


def extract_rehearsal_database_dumps(decrypted: pathlib.Path, run_directory: pathlib.Path) -> dict[str, pathlib.Path]:
    dumps: dict[str, pathlib.Path] = {}
    with tarfile.open(decrypted, "r:gz") as source_archive:
        members: set[str] = set()
        manifest_content: dict[str, object] | None = None
        for member in source_archive.getmembers():
            member_path = pathlib.PurePosixPath(member.name.removeprefix("./"))
            if member_path.is_absolute() or ".." in member_path.parts or not (member.isfile() or member.isdir()):
                raise RehearsalError("Post-migration archive contains an unsafe path or entry type.")
            normalized = member_path.as_posix()
            if normalized not in {".", "manifest.json", "databases"} and not (
                len(member_path.parts) == 2 and member_path.parts[0] == "databases"
                and member_path.suffix == ".sql" and member.isfile()
            ):
                raise RehearsalError("Post-migration archive contains an unexpected payload path.")
            if normalized == "." and not member.isdir():
                raise RehearsalError("Post-migration archive root entry must be a directory.")
            if normalized in members:
                raise RehearsalError("Post-migration archive contains duplicate paths.")
            members.add(normalized)
            if normalized == "manifest.json" and member.isfile():
                manifest_stream = source_archive.extractfile(member)
                if manifest_stream is None:
                    raise RehearsalError("Post-migration manifest could not be read.")
                try:
                    loaded_manifest = json.load(manifest_stream)
                except (json.JSONDecodeError, UnicodeDecodeError) as error:
                    raise RehearsalError("Post-migration manifest is invalid.") from error
                if not isinstance(loaded_manifest, dict):
                    raise RehearsalError("Post-migration manifest must contain an object.")
                manifest_content = loaded_manifest
            if len(member_path.parts) == 2 and member_path.parts[0] == "databases" and member_path.suffix == ".sql":
                service_name = member_path.stem.removeprefix(DATABASE_PREFIX)
                if service_name not in SERVICES or service_name in dumps:
                    raise RehearsalError("Post-migration archive contains a duplicate or unknown database dump.")
                source_file = source_archive.extractfile(member)
                if source_file is None:
                    raise RehearsalError("Post-migration database dump is unreadable.")
                dump_path = run_directory / f"verified-{service_name}.sql"
                with dump_path.open("wb") as target_file:
                    header = source_file.read(4096)
                    if member.size == 0 or not any(marker in header for marker in (b"MariaDB dump", b"MySQL dump")):
                        raise RehearsalError(f"Post-migration SQL dump has an invalid header for {service_name}.")
                    create_table_found = b"CREATE TABLE" in header
                    overlap = b""
                    while chunk := source_file.read(65536):
                        if b"CREATE TABLE" in overlap + chunk:
                            create_table_found = True
                        overlap = (overlap + chunk)[-11:]
                    if not create_table_found:
                        raise RehearsalError(f"Post-migration database dump has no table definitions for {service_name}.")
                    source_file.seek(0)
                    shutil.copyfileobj(source_file, target_file)
                dumps[service_name] = dump_path
        if tuple(sorted(dumps)) != tuple(sorted(SERVICES)) or manifest_content is None:
            raise RehearsalError("Post-migration archive does not contain exactly eight database dumps and a manifest.")
        if (manifest_content.get("environment") != "local-test-migration-rehearsal"
                or manifest_content.get("databaseServices") != list(SERVICES)
                or not isinstance(manifest_content.get("migrations"), dict)
                or set(manifest_content["migrations"]) != set(SERVICES)):
            raise RehearsalError("Post-migration manifest does not describe the exact eight-service rehearsal archive.")
    return dumps


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", type=pathlib.Path, help="Existing encrypted complete eight-database LOCAL-TEST backup")
    parser.add_argument("--backend-root", type=pathlib.Path, default=BACKEND_ROOT)
    return parser.parse_args()


def main() -> int:
    args = parse_arguments()
    os.umask(0o077)
    if os.geteuid() != 0:
        raise RehearsalError("Run this command with sudo.")
    if pathlib.Path(__file__).resolve(strict=True) != INSTALLED_REHEARSAL:
        raise RehearsalError("Run only the root-owned installed migration rehearsal entrypoint.")
    validate_installed_root_file(INSTALLED_REHEARSAL, "migration rehearsal")
    validate_installed_root_file(INSTALLED_BACKUP_VALIDATOR, "backup validator")
    backend_root = args.backend_root.resolve(strict=True)
    expected_root = BACKEND_ROOT.resolve(strict=True)
    if backend_root != expected_root:
        raise RehearsalError("Backend root must be the designated GarageTech CompanyService worktree.")
    for utility in ("mariadb", "mariadb-dump", "mariadb-install-db", "mariadbd", "age", "age-keygen",
                    "sha256sum", "tar", "php", "runuser"):
        if shutil.which(utility) is None:
            raise RehearsalError(f"Required LOCAL-TEST rehearsal utility is missing: {utility}.")
    if shutil.which("composer") is None:
        raise RehearsalError("Composer is required to install locked Laravel dependencies in the isolated run directory.")
    for service_name in SERVICES:
        if not (backend_root / "services" / f"{service_name}-service/composer.lock").is_file():
            raise RehearsalError(f"The locked Composer dependencies are missing for {service_name}.")
        try:
            pwd.getpwnam(f"vct-local-test-{service_name}")
        except KeyError as error:
            raise RehearsalError(f"Required LOCAL-TEST service account is missing: vct-local-test-{service_name}.") from error
    identity = CONFIGURATION_ROOT / "backup.agekey"
    recipient = CONFIGURATION_ROOT / "backup-recipient.txt"
    validator = INSTALLED_BACKUP_VALIDATOR
    if args.backup.is_symlink():
        raise RehearsalError("The source backup must not be a symbolic link.")
    backup_path = args.backup.resolve(strict=True)
    if not backup_path.is_relative_to(APPLICATION_ROOT / "backups"):
        raise RehearsalError("The source archive must be stored under the LOCAL-TEST backup directory.")
    if not backup_path.name.startswith("vicartech-local-test-") or not backup_path.name.endswith(".tar.gz.age"):
        raise RehearsalError("The source archive name is outside the LOCAL-TEST backup naming scheme.")
    if backup_path.parent != APPLICATION_ROOT / "backups" or backup_path.parent.is_symlink():
        raise RehearsalError("The source backup must be a direct file in the LOCAL-TEST backup directory.")
    backup_directory_metadata = backup_path.parent.stat(follow_symlinks=False)
    if (backup_directory_metadata.st_uid != 0 or backup_directory_metadata.st_gid != 0
            or backup_directory_metadata.st_mode & 0o777 != 0o700):
        raise RehearsalError("The LOCAL-TEST backup directory needs manual permission review; it was not changed.")
    for protected_path, expected_mode, description in (
        (identity, 0o600, "LOCAL-TEST AGE identity"), (recipient, 0o644, "LOCAL-TEST AGE recipient"),
    ):
        require_regular_file(protected_path, description)
        protected_metadata = protected_path.stat(follow_symlinks=False)
        if protected_metadata.st_uid != 0 or protected_metadata.st_mode & 0o777 != expected_mode:
            raise RehearsalError(f"{description} ownership or mode needs manual review; it was not changed.")
    stored_recipient = recipient.read_text(encoding="ascii").strip()
    derived_recipient = run(["/usr/bin/age-keygen", "-y", str(identity)]).stdout.strip()
    if not stored_recipient.startswith("age1") or derived_recipient != stored_recipient:
        raise RehearsalError("The LOCAL-TEST AGE public recipient does not match the existing private identity.")
    run_identifier = secrets.token_hex(6)
    run_directory = create_private_run_directory(run_identifier)
    used_ports: set[int] = set()
    first_server: IsolatedMariaDB | None = None
    second_server: IsolatedMariaDB | None = None
    try:
        decrypted = validate_archive(backup_path, run_directory, validator, identity, "complete")
        with backup_path.open("rb") as source_archive:
            source_hasher = hashlib.sha256()
            for source_chunk in iter(lambda: source_archive.read(1024 * 1024), b""):
                source_hasher.update(source_chunk)
        source_sha = source_hasher.hexdigest()
        dump_paths = extract_database_dumps(decrypted, run_directory)
        first_port = free_port(used_ports)
        used_ports.add(first_port)
        first_server = IsolatedMariaDB(run_directory, "server-before-after", first_port)
        first_server.start()
        create_schema_and_import(first_server, dump_paths)
        passwords = create_service_accounts(first_server, run_identifier)
        validate_service_account_boundaries(first_server, passwords, run_identifier)
        baseline_data = {}
        baseline_counts = {}
        for service_name in SERVICES:
            database = DATABASE_PREFIX + service_name
            baseline_counts[service_name] = table_row_counts(first_server, database)
            baseline_data[service_name] = historical_data_fingerprints(
                first_server, database, tuple(baseline_counts[service_name]),
                run_directory / f"historical-before-{service_name}"
            )
        before_relations = validate_company_relations(first_server)
        migration_reports: dict[str, str] = {}
        applications: dict[str, pathlib.Path] = {}
        for service_name in SERVICES:
            app_path = create_laravel_copy(service_name, first_server, backend_root, run_directory,
                                           run_identifier, passwords[service_name])
            applications[service_name] = app_path
            probe_laravel(service_name, app_path, first_server, passwords[service_name], run_identifier)
            run_artisan(service_name, app_path, first_server, passwords[service_name],
                        run_identifier, "package:discover", "--no-ansi")
            expected_migrations, pending_migrations = migration_state(
                first_server, service_name, backend_root / "services" / f"{service_name}-service"
            )
            if has_laravel_migration_history(service_name, set(baseline_counts[service_name])):
                run_artisan(service_name, app_path, first_server, passwords[service_name],
                            run_identifier, "migrate:status", "--no-ansi", "--no-interaction")
            migration_reports[service_name] = json.dumps({
                "expected": expected_migrations, "pendingBefore": pending_migrations,
            }, sort_keys=True)
            print(f"{service_name}: {len(expected_migrations) - len(pending_migrations)} already applied; "
                  f"{len(pending_migrations)} pending: {', '.join(pending_migrations) if pending_migrations else 'none'}")
            run_artisan(service_name, app_path, first_server, passwords[service_name], run_identifier,
                        "migrate", "--force", "--no-interaction")
            after_status = run_artisan(service_name, app_path, first_server, passwords[service_name],
                                       run_identifier, "migrate:status", "--no-ansi", "--no-interaction")
            if has_pending_migrations(after_status):
                raise RehearsalError(f"Pending migrations remain for {service_name} after forward migration.")
            expected_after, pending_after = migration_state(
                first_server, service_name, backend_root / "services" / f"{service_name}-service"
            )
            if pending_after or expected_after != expected_migrations:
                raise RehearsalError(f"Migration history does not match the source files for {service_name}.")
            current_counts = table_row_counts(first_server, DATABASE_PREFIX + service_name)
            missing_tables = set(REQUIRED_TABLES[service_name]) - set(current_counts)
            if missing_tables:
                raise RehearsalError(f"Required tables are missing for {service_name}: {', '.join(sorted(missing_tables))}.")
            migration_reports[service_name] += "\n--- after ---\n" + after_status.strip()
            if service_name == "company":
                reconcile_legacy_company_data(applications, first_server, passwords, run_identifier)
        for service_name in SERVICES:
            after_data = historical_data_fingerprints(
                first_server, DATABASE_PREFIX + service_name, tuple(baseline_counts[service_name]),
                run_directory / f"historical-after-{service_name}"
            )
            if baseline_data[service_name] != after_data:
                raise RehearsalError(f"Historical row data changed during migrations for {service_name}.")
            final_counts = table_row_counts(first_server, DATABASE_PREFIX + service_name)
            for original_table, original_count in baseline_counts[service_name].items():
                if original_table == "migrations":
                    continue
                if final_counts.get(original_table) != original_count:
                    raise RehearsalError(f"Historical table row count changed for {service_name}.{original_table}.")
        after_relations = validate_company_relations(first_server)
        if before_relations != after_relations:
            raise RehearsalError("Company/Auth relationship counts changed during migrations.")
        validate_company_projection_parity(first_server)
        validate_service_account_boundaries(first_server, passwords, run_identifier, verify_cross_database_denials=True)
        before_repeat = {
            name: logical_dump(first_server, DATABASE_PREFIX + name, run_directory / f"repeat-before-{name}.sql")
            for name in SERVICES
        }
        for service_name in SERVICES:
            run_artisan(service_name, applications[service_name], first_server, passwords[service_name],
                        run_identifier, "migrate", "--force", "--no-interaction")
            repeated_status = run_artisan(service_name, applications[service_name], first_server,
                                          passwords[service_name], run_identifier,
                                          "migrate:status", "--no-ansi", "--no-interaction")
            if has_pending_migrations(repeated_status):
                raise RehearsalError(f"Second migration pass left pending migrations for {service_name}.")
            _, repeated_pending = migration_state(
                first_server, service_name, backend_root / "services" / f"{service_name}-service"
            )
            if repeated_pending:
                raise RehearsalError(f"Second migration pass left ledger entries pending for {service_name}.")
        for service_name in SERVICES:
            after_repeat = logical_dump(first_server, DATABASE_PREFIX + service_name,
                                        run_directory / f"repeat-after-{service_name}.sql")
            if before_repeat[service_name] != after_repeat:
                raise RehearsalError(f"Second migration pass changed schema or data for {service_name}.")
        migration_counts = {
            service_name: int(first_server.query(
                f"SELECT COUNT(*) FROM `{DATABASE_PREFIX}{service_name}`.migrations"
            )) for service_name in SERVICES
        }
        if BACKUP_DIRECTORY.exists():
            metadata = BACKUP_DIRECTORY.stat(follow_symlinks=False)
            if (not BACKUP_DIRECTORY.is_dir() or BACKUP_DIRECTORY.is_symlink() or metadata.st_uid != 0
                    or metadata.st_gid != 0 or metadata.st_mode & 0o777 != 0o700):
                raise RehearsalError("The rehearsal backup directory needs manual permission review; it was not changed.")
        else:
            BACKUP_DIRECTORY.mkdir(parents=True, mode=0o700)
            os.chown(BACKUP_DIRECTORY, 0, 0)
        output_archive = BACKUP_DIRECTORY / (
            f"garagetech-local-test-migration-rehearsal-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{run_identifier}.tar.gz.age"
        )
        if output_archive.exists() or pathlib.Path(f"{output_archive}.sha256").exists():
            raise RehearsalError("The unique migration rehearsal archive path already exists; preserving it.")
        archive = create_encrypted_database_backup(first_server, run_directory, recipient, output_archive,
                                                   source_sha, migration_reports)
        verified_dumps = verify_rehearsal_archive(archive, run_directory, identity)
        second_port = free_port(used_ports)
        second_server = IsolatedMariaDB(run_directory, "restore-verification", second_port)
        second_server.start()
        create_schema_and_import(second_server, verified_dumps)
        restored_passwords = create_service_accounts(second_server, run_identifier + "r")
        validate_service_account_boundaries(second_server, restored_passwords, run_identifier + "r",
                                            verify_cross_database_denials=True)
        for service_name in SERVICES:
            before_hash = logical_dump(first_server, DATABASE_PREFIX + service_name,
                                       run_directory / f"archive-source-{service_name}.sql")
            restored_hash = logical_dump(second_server, DATABASE_PREFIX + service_name,
                                         run_directory / f"archive-restored-{service_name}.sql")
            if before_hash != restored_hash:
                raise RehearsalError(f"Encrypted backup restore differs from migrated source for {service_name}.")
            clone = applications[service_name]
            probe_laravel(service_name, clone, second_server, restored_passwords[service_name], run_identifier + "r")
            restored_status = run_artisan(service_name, clone, second_server, restored_passwords[service_name],
                                          run_identifier + "r", "migrate:status", "--no-ansi", "--no-interaction")
            if has_pending_migrations(restored_status):
                raise RehearsalError(f"Restored rehearsal database has pending migrations for {service_name}.")
            _, restored_pending = migration_state(
                second_server, service_name, backend_root / "services" / f"{service_name}-service"
            )
            if restored_pending:
                raise RehearsalError(f"Restored rehearsal database migration ledger is incomplete for {service_name}.")
        validate_company_relations(second_server)
        validate_company_projection_parity(second_server)
        print("All eight isolated databases migrated; historical data fingerprints remained unchanged.")
        print("A second migration pass was a no-op for schema and data in all eight databases.")
        print(f"Encrypted, SHA256-verified and restore-verified rehearsal backup: {archive}")
        print("Migration row counts: " + json.dumps(migration_counts, sort_keys=True))
        print("Baseline exact table row counts were collected for all services; no active database was contacted.")
        return 0
    except Exception as error:
        servers = tuple(server for server in (first_server, second_server) if server is not None)
        try:
            diagnostic_directory = preserve_failure_diagnostics(run_directory, error, servers)
        except Exception as diagnostic_error:
            print(
                "Protected migration diagnostics could not be saved "
                f"({type(diagnostic_error).__name__}); the private run directory will still be cleaned.",
                file=sys.stderr,
                flush=True,
            )
            raise
        raise RehearsalError(
            f"Migration rehearsal failed: {redact_diagnostic_text(str(error))[:1000]}. "
            f"Restricted diagnostics saved at {diagnostic_directory}."
        ) from error
    finally:
        if second_server:
            second_server.stop()
        if first_server:
            first_server.stop()
        shutil.rmtree(run_directory)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RehearsalError, OSError, subprocess.CalledProcessError, tarfile.TarError) as error:
        print(f"GarageTech isolated migration rehearsal stopped: {error}", file=sys.stderr)
        raise SystemExit(1)
