from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import pathlib
import os
import pwd
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from unittest import mock


TEST_DIRECTORY = pathlib.Path(__file__).resolve().parent
SCRIPT_CANDIDATES = (
    TEST_DIRECTORY / "rehearse_garagetech_local_test_migrations.py",
    TEST_DIRECTORY.parent / "scripts/rehearse-garagetech-local-test-migrations.py",
    pathlib.Path("/tmp/rehearse_garagetech_local_test_migrations.py"),
)
SCRIPT_PATH = next(candidate for candidate in SCRIPT_CANDIDATES if candidate.is_file())
SPEC = importlib.util.spec_from_file_location("garagetech_migration_rehearsal", SCRIPT_PATH)
REHEARSAL = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
sys.modules[SPEC.name] = REHEARSAL
SPEC.loader.exec_module(REHEARSAL)


class MigrationRehearsalSafetyTest(unittest.TestCase):
    def test_laravel_copy_uses_the_explicit_isolated_server_port(self) -> None:
        script_source = SCRIPT_PATH.read_text(encoding="utf-8")
        script_tree = ast.parse(script_source)
        copy_function = next(
            node for node in script_tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "create_laravel_copy"
        )
        copy_parameter_names = [parameter.arg for parameter in copy_function.args.args]
        self.assertIn("server", copy_parameter_names)
        self.assertTrue(any(
            isinstance(node, ast.Attribute)
            and node.attr == "port"
            and isinstance(node.value, ast.Name)
            and node.value.id == "server"
            for node in ast.walk(copy_function)
        ))
        self.assertFalse(any(
            isinstance(node, ast.Name) and node.id == "db_server"
            for node in ast.walk(copy_function)
        ))

        rehearsal_main = next(
            node for node in script_tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "main"
        )
        copy_call = next(
            node for node in ast.walk(rehearsal_main)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "create_laravel_copy"
        )
        self.assertIsInstance(copy_call.args[1], ast.Name)
        self.assertEqual(copy_call.args[1].id, "first_server")

    def test_new_empty_company_database_uses_laravel_migrate_to_create_history(self) -> None:
        class EmptyCompanyDatabase:
            def __init__(self) -> None:
                self.executed_queries: list[str] = []

            def query(self, statement: str) -> str:
                self.executed_queries.append(statement)
                raise AssertionError("An empty CompanyService database has no migration history to query.")

        company_service_source = SCRIPT_PATH.parents[3] / "services/company-service"
        isolated_server = EmptyCompanyDatabase()

        with mock.patch.object(REHEARSAL, "table_row_counts", return_value={}):
            expected_migrations, pending_migrations = REHEARSAL.migration_state(
                isolated_server, "company", company_service_source
            )

        self.assertGreater(len(expected_migrations), 0)
        self.assertEqual(pending_migrations, expected_migrations)
        self.assertFalse(REHEARSAL.has_laravel_migration_history("company", set()))
        self.assertEqual(isolated_server.executed_queries, [])

    def test_existing_databases_without_migration_history_are_rejected(self) -> None:
        company_service_source = SCRIPT_PATH.parents[3] / "services/company-service"
        clients_service_source = SCRIPT_PATH.parents[3] / "services/clients-service"
        isolated_server = mock.Mock()

        with mock.patch.object(REHEARSAL, "table_row_counts", return_value={"companies": 1}):
            with self.assertRaisesRegex(REHEARSAL.RehearsalError, "application tables but no Laravel migration history"):
                REHEARSAL.migration_state(isolated_server, "company", company_service_source)

        with mock.patch.object(REHEARSAL, "table_row_counts", return_value={}):
            with self.assertRaisesRegex(REHEARSAL.RehearsalError, "only a new CompanyService database may be empty"):
                REHEARSAL.migration_state(isolated_server, "clients", clients_service_source)

        self.assertTrue(REHEARSAL.has_laravel_migration_history("company", {"migrations"}))
        with self.assertRaisesRegex(REHEARSAL.RehearsalError, "application tables but no Laravel migration history"):
            REHEARSAL.has_laravel_migration_history("company", {"companies"})

    def test_legacy_company_projection_uses_private_export_and_import_commands(self) -> None:
        account = pwd.getpwuid(os.geteuid())
        company_export_payload = json.dumps({
            "schemaVersion": 1,
            "companies": [{"id": "00000000-0000-4000-8000-000000000001", "display_name": "Garage synthétique",
                           "status": "active", "authorization_version": 4}],
            "memberships": [{"id": "00000000-0000-4000-8000-000000000002",
                             "company_id": "00000000-0000-4000-8000-000000000001",
                             "user_id": "17", "status": "active"}],
            "roles": [],
            "grants": [],
        }).encode()
        policy_services = ("billing", "inventory", "interventions", "accounting")

        with tempfile.TemporaryDirectory(prefix="garagetech-company-transfer-") as temporary_directory:
            temporary_root = pathlib.Path(temporary_directory)
            applications = {
                "auth": temporary_root / "auth-service",
                "billing": temporary_root / "billing-service",
                "inventory": temporary_root / "inventory-service",
                "interventions": temporary_root / "interventions-service",
                "accounting": temporary_root / "accounting-service",
                "company": temporary_root / "company-service",
            }
            for application_path in applications.values():
                application_path.mkdir(mode=0o700)

            invoked_commands: list[tuple[str, tuple[str, ...]]] = []

            def run_isolated_artisan(service_name, application_path, server, password, run_identifier, *arguments):
                invoked_commands.append((service_name, arguments))
                if service_name in ("auth", *policy_services):
                    export_path = pathlib.Path(arguments[1])
                    export_payload = company_export_payload if service_name == "auth" else json.dumps({
                        "schemaVersion": 1,
                        "service": f"{service_name}-service",
                        "policies": [],
                    }).encode()
                    export_path.write_bytes(export_payload)
                    os.chown(export_path, account.pw_uid, account.pw_gid)
                    export_path.chmod(0o600)
                    return "Export complete"

                for import_path_value in arguments[1:]:
                    if import_path_value.startswith("--"):
                        continue
                    import_file = pathlib.Path(import_path_value)
                    self.assertTrue(import_file.is_relative_to(temporary_root))
                    self.assertNotEqual(import_file.parent, application_path)
                    self.assertEqual(import_file.stat().st_uid, account.pw_uid)
                    self.assertEqual(import_file.stat().st_gid, account.pw_gid)
                    self.assertEqual(stat.S_IMODE(import_file.stat().st_mode), 0o600)
                    if import_file.name.startswith("legacy-company-export"):
                        self.assertEqual(import_file.read_bytes(), company_export_payload)
                return "Import complete"

            with mock.patch.object(REHEARSAL.pwd, "getpwnam", return_value=account):
                with mock.patch.object(REHEARSAL, "run_artisan", side_effect=run_isolated_artisan):
                    server = mock.Mock()
                    server.root = temporary_root / "mariadb-instance"
                    REHEARSAL.reconcile_legacy_company_data(
                        applications, server,
                        {service_name: f"{service_name}-password" for service_name in applications}, "transfer-test",
                    )

            self.assertEqual([service for service, _ in invoked_commands],
                             ["auth", "billing", "inventory", "interventions", "accounting",
                              "company", "company", "company", "company"])
            self.assertEqual(invoked_commands[0][1][0], "auth:export-legacy-companies")
            self.assertEqual(invoked_commands[1][1][0], "security:export-company-policies")
            self.assertEqual(invoked_commands[5][1][0], "company:import-legacy")
            self.assertNotIn("--apply", invoked_commands[5][1])
            self.assertIn("--apply", invoked_commands[6][1])
            self.assertEqual(invoked_commands[7][1][0], "company:import-authorization-policies")
            self.assertNotIn("--apply", invoked_commands[7][1])
            self.assertIn("--apply", invoked_commands[8][1])
            for service_name in (*policy_services, "auth"):
                self.assertEqual(list(applications[service_name].iterdir()), [])
                self.assertFalse((temporary_root / f"legacy-export-{service_name}").exists())
            self.assertEqual(list(applications["company"].iterdir()), [])
            self.assertFalse((temporary_root / "company-transfer").exists())

    def test_company_projection_transfer_runs_after_company_migrations(self) -> None:
        script_source = SCRIPT_PATH.read_text(encoding="utf-8")
        main_source = script_source.split("def main() -> int:", maxsplit=1)[1]
        self.assertIn('if service_name == "company":', main_source)
        self.assertIn("reconcile_legacy_company_data(applications, first_server, passwords, run_identifier)",
                      main_source)
        self.assertLess(main_source.index('"migrate", "--force", "--no-interaction"'),
                        main_source.index("reconcile_legacy_company_data(applications"))

    def test_privileged_rehearsal_rejects_worktree_execution_and_requires_root_owned_sources(self) -> None:
        script_source = SCRIPT_PATH.read_text(encoding="utf-8")
        self.assertIn("INSTALLED_REHEARSAL", script_source)
        self.assertIn("INSTALLED_BACKUP_VALIDATOR", script_source)
        self.assertIn("validate_installed_root_file(INSTALLED_REHEARSAL", script_source)
        self.assertIn("validate_installed_root_file(INSTALLED_BACKUP_VALIDATOR", script_source)
        main_function = next(
            node for node in ast.walk(ast.parse(script_source))
            if isinstance(node, ast.FunctionDef) and node.name == "main"
        )
        main_source = ast.get_source_segment(script_source, main_function)
        self.assertIsNotNone(main_source)
        self.assertIn("os.geteuid() != 0", main_source)
        self.assertIn("pathlib.Path(__file__).resolve(strict=True) != INSTALLED_REHEARSAL", main_source)
        self.assertIn("validate_installed_root_file(INSTALLED_REHEARSAL", main_source)
        self.assertIn("validate_installed_root_file(INSTALLED_BACKUP_VALIDATOR", main_source)

    def test_laravel_commands_only_run_under_local_test_service_accounts(self) -> None:
        script_tree = ast.parse(SCRIPT_PATH.read_text(encoding="utf-8"))
        function_names = {"probe_laravel", "run_artisan"}
        function_nodes = [
            node for node in script_tree.body
            if isinstance(node, ast.FunctionDef) and node.name in function_names
        ]
        self.assertEqual({node.name for node in function_nodes}, function_names)
        for function_node in function_nodes:
            with self.subTest(function=function_node.name):
                self.assertTrue(any(
                    isinstance(node, ast.Constant) and node.value == "/usr/sbin/runuser"
                    for node in ast.walk(function_node)
                ))
                self.assertTrue(any(
                    isinstance(node, ast.Constant) and "vct-local-test-" in node.value
                    for node in ast.walk(function_node)
                    if isinstance(node, ast.Constant) and isinstance(node.value, str)
                ))

        copy_function = next(
            node for node in script_tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "create_laravel_copy"
        )
        self.assertTrue(any(
            isinstance(node, ast.Constant) and node.value == "/usr/sbin/runuser"
            for node in ast.walk(copy_function)
        ))
        self.assertTrue(any(
            isinstance(node, ast.Constant) and node.value == "--no-scripts"
            for node in ast.walk(copy_function)
        ))

    def test_privileged_copy_excludes_local_environment_and_secret_files(self) -> None:
        rehearsal_source = SCRIPT_PATH.read_text(encoding="utf-8")
        for excluded_pattern in (
            '"--exclude=./.env*"', '"--exclude=./.private"', '"--exclude=*.age"',
            '"--exclude=*.pem"', '"--exclude=*.key"', '"--exclude=*.p12"',
        ):
            with self.subTest(pattern=excluded_pattern):
                self.assertIn(excluded_pattern, rehearsal_source)
        self.assertIn('"--no-dereference", "-R"', rehearsal_source)

    def test_privileged_runtime_rejects_a_worktree_owned_python_file(self) -> None:
        with tempfile.TemporaryDirectory(prefix="garagetech-installed-runtime-") as temporary_directory:
            mutable_source_path = pathlib.Path(temporary_directory) / "rehearsal.py"
            mutable_source_path.write_text("# user-owned test file\n", encoding="utf-8")

            with self.assertRaisesRegex(REHEARSAL.RehearsalError, "root-owned regular file"):
                REHEARSAL.validate_installed_root_file(mutable_source_path, "migration rehearsal")

    def test_root_authentication_uses_only_socket_and_rejects_tcp_and_non_root(self) -> None:
        instance = REHEARSAL.IsolatedMariaDB(pathlib.Path("/run"), "authentication-policy", 43003)
        access_denied = subprocess.CompletedProcess([], 1, "", "ERROR 1698 (28000): Access denied")
        query_results = ("", "unix_socket|", "0", "port=43003|bind_address=127.0.0.1|skip_networking=OFF")

        with mock.patch.object(instance, "query", side_effect=query_results) as query_mock:
            with mock.patch.object(REHEARSAL, "run", return_value=access_denied) as tcp_probe_mock:
                with mock.patch.object(REHEARSAL, "run_as_mysql", return_value=access_denied) as socket_probe_mock:
                    instance.validate_root_authentication()

        executed_queries = [call.args[0] for call in query_mock.call_args_list]
        self.assertIn("ALTER USER 'root'@'localhost' IDENTIFIED VIA unix_socket", executed_queries[0])
        self.assertIn("mysql.global_priv", executed_queries[1])
        self.assertNotIn("mysql.user", " ".join(executed_queries))
        self.assertIn("--protocol=tcp", tcp_probe_mock.call_args.args[0])
        self.assertIn("--protocol=socket", socket_probe_mock.call_args.args[0])
        self.assertIn("--host=127.0.0.1", tcp_probe_mock.call_args.args[0])
        self.assertIn("--port=43003", tcp_probe_mock.call_args.args[0])
        self.assertIn("--bind-address=127.0.0.1", instance.server_arguments())
        self.assertNotIn("--password", tcp_probe_mock.call_args.args[0])

    def test_mariadb_106_auth_or_empty_object_is_the_primary_plugin_placeholder(self) -> None:
        auth_metadata_cases = (
            ("unix_socket|", True),
            ("mysql_native_password|unix_socket", False),
            ("unix_socket|mysql_native_password", False),
            ("unix_socket|unix_socket", False),
            ("mysql_native_password|", False),
            ("unix_socket", False),
        )

        for auth_metadata, is_socket_only in auth_metadata_cases:
            with self.subTest(auth_metadata=auth_metadata):
                self.assertEqual(
                    REHEARSAL.IsolatedMariaDB.is_socket_only_authentication(auth_metadata),
                    is_socket_only,
                )

        script_source = SCRIPT_PATH.read_text(encoding="utf-8")
        self.assertIn("FROM JSON_TABLE(", script_source)
        self.assertIn("plugin_name VARCHAR(64) PATH '$.plugin' NULL ON EMPTY", script_source)
        self.assertIn("WHERE authentication_options.plugin_name IS NOT NULL", script_source)

    def test_tcp_probe_distinguishes_mariadb_denials_from_network_and_client_errors(self) -> None:
        probe_cases = (
            ("ERROR 1045 (28000): Access denied", True, "authentication denied (MariaDB error 1045"),
            ("ERROR 1130 (HY000): Host is not allowed", True, "authentication denied (MariaDB error 1130"),
            ("ERROR 1698 (28000): Access denied", True, "authentication denied (MariaDB error 1698"),
            ("ERROR 2002 (HY000): Can't connect to server", False, "transport failure (MariaDB client error 2002"),
            ("ERROR 2003 (HY000): Can't connect to server", False, "transport failure (MariaDB client error 2003"),
            ("ERROR 2027 (HY000): Malformed packet", False, "MariaDB client/server error 2027"),
            ("mariadb: command not found", False, "client failure without a MariaDB error code"),
        )

        for client_error, is_authentication_denial, expected_diagnostic in probe_cases:
            result = subprocess.CompletedProcess([], 1, "", client_error)
            with self.subTest(client_error=client_error):
                self.assertEqual(
                    REHEARSAL.IsolatedMariaDB.is_authentication_denial(result),
                    is_authentication_denial,
                )
                self.assertIn(
                    expected_diagnostic,
                    REHEARSAL.IsolatedMariaDB.authentication_probe_result(result),
                )

        accepted_result = subprocess.CompletedProcess([], 0, "1", "")
        self.assertFalse(REHEARSAL.IsolatedMariaDB.is_authentication_denial(accepted_result))
        self.assertEqual(
            REHEARSAL.IsolatedMariaDB.authentication_probe_result(accepted_result),
            "unexpectedly accepted",
        )

        secret_bearing_error = subprocess.CompletedProcess(
            [], 1, "", "ERROR 2003 (HY000): password=private-value",
        )
        safe_diagnostic = REHEARSAL.IsolatedMariaDB.authentication_probe_result(secret_bearing_error)
        self.assertNotIn("private-value", safe_diagnostic)
        self.assertIn("password=[redacted]", safe_diagnostic)

    def test_cross_database_probe_accepts_only_mariadb_privilege_denials(self) -> None:
        denial_cases = (1044, 1045, 1130, 1142, 1698)
        for error_number in denial_cases:
            error_result = subprocess.CompletedProcess(
                [], 1, "", f"ERROR {error_number} (42000): MariaDB access denied",
            )
            with self.subTest(error_number=error_number):
                self.assertTrue(REHEARSAL.IsolatedMariaDB.is_database_access_denial(error_result))

        mariadb_cli_line_error = subprocess.CompletedProcess(
            [], 1, "", "ERROR 1142 (42000) at line 1: SELECT command denied",
        )
        self.assertTrue(REHEARSAL.IsolatedMariaDB.is_database_access_denial(mariadb_cli_line_error))

        connection_error = subprocess.CompletedProcess(
            [], 1, "", "ERROR 2003 (HY000): Can't connect to server",
        )
        self.assertFalse(REHEARSAL.IsolatedMariaDB.is_database_access_denial(connection_error))

    def test_root_authentication_failure_reports_metadata_without_secrets(self) -> None:
        instance = REHEARSAL.IsolatedMariaDB(pathlib.Path("/run"), "authentication-diagnostic", 43004)
        access_denied = subprocess.CompletedProcess([], 1, "", "ERROR 1045 (28000): Access denied")
        query_results = (
            "", "mysql_native_password|unix_socket", "0",
            "port=43004|bind_address=127.0.0.1|skip_networking=OFF", "10.6.23-MariaDB",
        )
        diagnostic_output = StringIO()

        with mock.patch.object(instance, "query", side_effect=query_results):
            with mock.patch.object(REHEARSAL, "run", return_value=access_denied):
                with mock.patch.object(REHEARSAL, "run_as_mysql", return_value=access_denied):
                    with redirect_stderr(diagnostic_output):
                        with self.assertRaisesRegex(REHEARSAL.RehearsalError, "root authentication"):
                            instance.validate_root_authentication()

        diagnostic = diagnostic_output.getvalue()
        self.assertIn("plugin metadata (primary|alternatives): 'mysql_native_password|unix_socket'", diagnostic)
        self.assertIn("effective network settings: port=43004|bind_address=127.0.0.1|skip_networking=OFF", diagnostic)
        self.assertIn("root over TCP: authentication denied (MariaDB error 1045", diagnostic)
        self.assertIn("mysql system account over the local socket: authentication denied (MariaDB error 1045", diagnostic)
        self.assertIn("MariaDB version: 10.6.23-MariaDB", diagnostic)
        self.assertNotIn("authentication_string", diagnostic.lower())
        self.assertNotIn("using", diagnostic.lower())

    def test_pid_mode_0660_is_safely_normalized_and_symlinks_are_rejected(self) -> None:
        mysql_account = pwd.getpwuid(os.geteuid())
        with tempfile.TemporaryDirectory(prefix="garagetech-pid-mode-") as temp_directory:
            instance = REHEARSAL.IsolatedMariaDB(pathlib.Path(temp_directory), "pid-normalization", 43002)
            instance.root.mkdir(mode=0o700)
            instance.data_directory.mkdir(mode=0o700)
            instance.temporary_directory.mkdir(mode=0o700)
            instance.pid_path.write_text("1234\n", encoding="ascii")
            os.chmod(instance.pid_path, 0o660)

            REHEARSAL.IsolatedMariaDB.normalize_pid_permissions(instance, mysql_account)

            pid_metadata = instance.pid_path.stat(follow_symlinks=False)
            self.assertTrue(stat.S_ISREG(pid_metadata.st_mode))
            self.assertEqual((pid_metadata.st_uid, pid_metadata.st_gid),
                             (mysql_account.pw_uid, mysql_account.pw_gid))
            self.assertEqual(stat.S_IMODE(pid_metadata.st_mode), 0o600)

            instance.pid_path.unlink()
            instance.pid_path.symlink_to(instance.error_log)
            with self.assertRaisesRegex(REHEARSAL.RehearsalError, "PID could not be safely inspected"):
                REHEARSAL.IsolatedMariaDB.normalize_pid_permissions(instance, mysql_account)

    def test_runtime_permission_failure_reports_all_files_and_parent_metadata(self) -> None:
        mysql_account = pwd.getpwuid(os.geteuid())
        with tempfile.TemporaryDirectory(prefix="garagetech-runtime-metadata-") as temp_directory:
            run_directory = pathlib.Path(temp_directory)
            instance = REHEARSAL.IsolatedMariaDB(run_directory, "metadata-diagnostic", 43001)
            instance.root.mkdir(mode=0o700)
            instance.data_directory.mkdir(mode=0o700)
            instance.temporary_directory.mkdir(mode=0o700)
            instance.pid_path.write_text("1234\n", encoding="ascii")
            instance.error_log.write_text("private diagnostic log\n", encoding="ascii")
            os.chmod(instance.pid_path, 0o644)
            diagnostic_output = StringIO()
            with redirect_stderr(diagnostic_output):
                with self.assertRaisesRegex(REHEARSAL.RehearsalError, "mariadb.pid"):
                    instance.validate_runtime_files(mysql_account)

        diagnostic = diagnostic_output.getvalue()
        self.assertIn("expected mariadb.pid:", diagnostic)
        self.assertIn("observed ", diagnostic)
        self.assertIn("mode=0644", diagnostic)
        self.assertIn("type=Unix socket", diagnostic)
        self.assertIn("mariadb.sock", diagnostic)
        self.assertIn("mariadb.sock: missing", diagnostic)
        self.assertIn("mariadb.err", diagnostic)
        self.assertIn("parent ", diagnostic)
        self.assertIn("uid=", diagnostic)
        self.assertIn("gid=", diagnostic)

    def test_private_run_parent_allows_only_mysql_traversal(self) -> None:
        script_source = SCRIPT_PATH.read_text(encoding="utf-8")
        self.assertIn('RUN_ROOT = pathlib.Path("/var/lib/vicartech-local-test-migration-rehearsal")', script_source)
        self.assertIn('stat.S_IMODE(run_root_metadata.st_mode) != 0o711', script_source)
        self.assertIn("os.chmod(run_directory, 0o711)", script_source)
        self.assertIn("stat.S_IMODE(run_metadata.st_mode) != 0o711", script_source)
        self.assertIn("os.chmod(self.root, 0o700)", script_source)
        self.assertIn("os.chmod(self.data_directory, 0o700)", script_source)
        self.assertIn('self.temporary_directory = self.root / "tmp"', script_source)
        self.assertIn('f"--tmpdir={self.temporary_directory}"', script_source)
        self.assertIn('"/usr/bin/mariadb-install-db", "--no-defaults"', script_source)
        self.assertNotIn('"/usr/bin/mariadb-install-db", "--no-defaults", "--user=mysql"', script_source)
        self.assertIn('"--auth-root-authentication-method=socket", "--auth-root-socket-user=root"', script_source)
        self.assertIn('"ALTER USER \'root\'@\'localhost\' IDENTIFIED VIA unix_socket"', script_source)
        self.assertIn("mysql.global_priv", script_source)
        self.assertIn('"--protocol=tcp"', script_source)
        self.assertIn('"--protocol=socket"', script_source)
        self.assertIn("@@skip_networking", script_source)
        self.assertIn("FROM JSON_TABLE(", script_source)
        self.assertIn("def is_authentication_denial(", script_source)
        self.assertIn("user=mysql_account.pw_uid, group=mysql_account.pw_gid", script_source)
        self.assertIn("umask=0o077", script_source)
        self.assertIn('os.fchmod(log_stream.fileno(), 0o600)', script_source)
        self.assertIn('os.chmod(self.socket_path, 0o600)', script_source)
        self.assertIn('self.normalize_pid_permissions(mysql_account)', script_source)
        self.assertIn('os.O_NOFOLLOW', script_source)
        self.assertIn('tempfile.mkdtemp(prefix="vct-", dir="/run")', script_source)
        self.assertIn('self.socket_path = self.runtime_directory / "m.sock"', script_source)
        self.assertIn('self.pid_path = self.runtime_directory / "m.pid"', script_source)

    def test_two_isolated_mariadb_instances_complete_private_lifecycle_under_root_umask_077(self) -> None:
        required_utilities = ("mariadb-install-db", "mariadbd", "mariadb", "runuser")
        if os.geteuid() != 0 or shutil.which("mariadb-install-db") is None:
            self.skipTest("Requires root and the installed MariaDB utilities in Ubuntu LOCAL-TEST.")
        if any(shutil.which(utility) is None for utility in required_utilities):
            self.skipTest("Requires the complete MariaDB utility set in Ubuntu LOCAL-TEST.")
        try:
            mysql_account = pwd.getpwnam("mysql")
        except KeyError:
            self.skipTest("Requires the dedicated system mysql account in Ubuntu LOCAL-TEST.")

        previous_umask = os.umask(0o077)
        run_directory = REHEARSAL.create_private_run_directory("permission-test")
        used_ports: set[int] = set()
        first_port = REHEARSAL.free_port(used_ports)
        used_ports.add(first_port)
        second_port = REHEARSAL.free_port(used_ports)
        instances = (
            REHEARSAL.IsolatedMariaDB(run_directory, "server-before-after", first_port),
            REHEARSAL.IsolatedMariaDB(run_directory, "restore-verification", second_port),
        )
        try:
            self.assertEqual(stat.S_IMODE(run_directory.stat().st_mode), 0o711)
            for instance in instances:
                try:
                    instance.start()
                except Exception as error:
                    diagnostics = REHEARSAL.preserve_failure_diagnostics(
                        run_directory,
                        error,
                        instances,
                    )
                    self.fail(f"Isolated MariaDB startup failed; restricted diagnostics: {diagnostics}")
                self.assertEqual(instance.query("SELECT 1"), "1")
                self.assertEqual(REHEARSAL.process_credentials(instance.process.pid),
                                 (mysql_account.pw_uid, mysql_account.pw_gid))
                for private_directory in (instance.root, instance.data_directory, instance.temporary_directory):
                    metadata = private_directory.stat(follow_symlinks=False)
                    self.assertEqual((metadata.st_uid, metadata.st_gid),
                                     (mysql_account.pw_uid, mysql_account.pw_gid))
                    self.assertEqual(stat.S_IMODE(metadata.st_mode), 0o700)
                for runtime_path in (instance.socket_path, instance.pid_path):
                    metadata = runtime_path.stat(follow_symlinks=False)
                    self.assertEqual((metadata.st_uid, metadata.st_gid),
                                     (mysql_account.pw_uid, mysql_account.pw_gid))
                    self.assertEqual(stat.S_IMODE(metadata.st_mode), 0o600)
                log_metadata = instance.error_log.stat(follow_symlinks=False)
                self.assertEqual((log_metadata.st_uid, log_metadata.st_gid), (0, 0))
                self.assertEqual(stat.S_IMODE(log_metadata.st_mode), 0o600)
            for instance in reversed(instances):
                instance.stop()
                self.assertFalse(instance.socket_path.exists())
                self.assertFalse(instance.pid_path.exists())
        finally:
            cleanup_errors = []
            for instance in reversed(instances):
                if instance.process is not None:
                    try:
                        instance.stop()
                    except Exception as error:
                        cleanup_errors.append(error)
            try:
                if all(instance.process is None for instance in instances):
                    REHEARSAL.shutil.rmtree(run_directory)
            finally:
                os.umask(previous_umask)
            if cleanup_errors:
                raise cleanup_errors[0]

    @unittest.skipUnless(os.geteuid() == 0, "Failure diagnostic files must be verified as root-owned.")
    def test_failed_mariadb_rehearsal_preserves_redacted_diagnostics_before_cleanup(self) -> None:
        with tempfile.TemporaryDirectory(prefix="garagetech-migration-diagnostics-") as temporary_directory:
            temporary_root = pathlib.Path(temporary_directory)
            run_directory = temporary_root / "run"
            run_directory.mkdir(mode=0o711)
            server = REHEARSAL.IsolatedMariaDB(run_directory, "restore-verification", 43009)
            server.root.mkdir(mode=0o700)
            server.data_directory.mkdir(mode=0o700)
            server.temporary_directory.mkdir(mode=0o700)
            server.error_log.write_text("MariaDB startup failed; password=synthetic-secret\n", encoding="utf-8")
            diagnostic_root = temporary_root / "diagnostics"

            diagnostic_directory = REHEARSAL.preserve_failure_diagnostics(
                run_directory,
                REHEARSAL.RehearsalError("MariaDB startup failed; token=synthetic-token"),
                (server,),
                diagnostic_root=diagnostic_root,
            )

            report_path = diagnostic_directory / "system-report.txt"
            error_log_path = diagnostic_directory / "restore-verification.mariadb.log"
            self.assertEqual(stat.S_IMODE(diagnostic_directory.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(report_path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(error_log_path.stat().st_mode), 0o600)
            self.assertIn("restore-verification", report_path.read_text(encoding="utf-8"))
            self.assertIn("token=[redacted]", report_path.read_text(encoding="utf-8"))
            self.assertIn("password=[redacted]", error_log_path.read_text(encoding="utf-8"))
            self.assertNotIn("synthetic-secret", error_log_path.read_text(encoding="utf-8"))
            self.assertEqual(sorted(path.name for path in diagnostic_directory.iterdir()), [
                "restore-verification.mariadb.log",
                "system-report.txt",
            ])

    def test_detects_pending_rows_without_misreading_no_pending_summary(self) -> None:
        self.assertTrue(REHEARSAL.has_pending_migrations("| Pending | 2026_12_07_create_table |"))
        self.assertFalse(REHEARSAL.has_pending_migrations("No pending migrations found."))
        self.assertFalse(REHEARSAL.has_pending_migrations("| Ran | 2026_12_07_create_table |"))

    def test_sha256_sidecar_must_match_its_adjacent_archive(self) -> None:
        with tempfile.TemporaryDirectory(prefix="garagetech-rehearsal-checksum-") as temporary_directory:
            archive = pathlib.Path(temporary_directory) / "rehearsal.tar.gz.age"
            archive.write_bytes(b"encrypted test artifact")
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            sidecar = pathlib.Path(f"{archive}.sha256")
            sidecar.write_text(f"{digest}  {archive}\n", encoding="ascii")
            REHEARSAL.validate_sha256_sidecar(archive, sidecar)
            sidecar.write_text(f"{digest}  other-file\n", encoding="ascii")
            with self.assertRaisesRegex(REHEARSAL.RehearsalError, "does not name exactly"):
                REHEARSAL.validate_sha256_sidecar(archive, sidecar)

    def test_rehearsal_uses_a_dedicated_nonproduction_port_range(self) -> None:
        self.assertTrue(all(43000 <= port <= 43999 for port in range(43000, 44000)))
        self.assertNotIn(3306, range(43000, 44000))
        self.assertNotIn(8443, range(43000, 44000))
        self.assertNotIn(8444, range(43000, 44000))

    def test_source_checks_enforce_database_identity_and_no_database_url(self) -> None:
        script_source = SCRIPT_PATH.read_text(encoding="utf-8")
        self.assertIn("@@datadir AS data_directory", script_source)
        self.assertIn("DB_URL", script_source)
        self.assertIn("CURRENT_USER() AS account_name", script_source)
        self.assertIn("GRANT ALL PRIVILEGES ON `{database}`.*", script_source)
        self.assertIn("validate_company_projection_parity", script_source)
        self.assertIn("historical_data_fingerprints(", script_source)
        self.assertIn("if baseline_data[service_name] != after_data:", script_source)
        for forbidden_operation in ("migrate:fresh", "migrate:reset", "db:wipe", "DROP DATABASE", "TRUNCATE TABLE"):
            with self.subTest(operation=forbidden_operation):
                self.assertNotIn(forbidden_operation, script_source)
        self.assertIn("verify_cross_database_denials=True", script_source)

    def test_accepts_exact_eight_dump_names_from_the_migration_backup(self) -> None:
        with tempfile.TemporaryDirectory(prefix="garagetech-rehearsal-test-") as temp_directory:
            archive_path = pathlib.Path(temp_directory) / "payload.tar.gz"
            dump_names = [f"databases/{REHEARSAL.DATABASE_PREFIX}{service}.sql" for service in REHEARSAL.SERVICES]
            with tarfile.open(archive_path, "w:gz") as archive:
                import io
                manifest_bytes = json.dumps({
                    "environment": "local-test-migration-rehearsal",
                    "databaseServices": list(REHEARSAL.SERVICES),
                    "migrations": {service: "verified" for service in REHEARSAL.SERVICES},
                }).encode()
                manifest = tarfile.TarInfo("manifest.json")
                manifest.size = len(manifest_bytes)
                archive.addfile(manifest, io.BytesIO(manifest_bytes))
                for dump_name in dump_names:
                    source_path = pathlib.Path(temp_directory) / pathlib.Path(dump_name).name
                    source_path.write_bytes(b"-- MariaDB dump\nCREATE TABLE sample (id INT);\n")
                    archive.add(source_path, arcname=dump_name)
            extracted = REHEARSAL.extract_database_dumps(archive_path, pathlib.Path(temp_directory))
            self.assertEqual(tuple(sorted(extracted)), tuple(sorted(REHEARSAL.SERVICES)))

    def test_rejects_missing_database_from_post_migration_backup(self) -> None:
        with tempfile.TemporaryDirectory(prefix="garagetech-rehearsal-test-missing-") as temp_directory:
            archive_path = pathlib.Path(temp_directory) / "payload.tar.gz"
            with tarfile.open(archive_path, "w:gz") as archive:
                import io
                manifest_bytes = json.dumps({
                    "environment": "local-test-migration-rehearsal",
                    "databaseServices": list(REHEARSAL.SERVICES),
                    "migrations": {service: "verified" for service in REHEARSAL.SERVICES},
                }).encode()
                manifest = tarfile.TarInfo("manifest.json")
                manifest.size = len(manifest_bytes)
                archive.addfile(manifest, io.BytesIO(manifest_bytes))
                for service in REHEARSAL.SERVICES[:-1]:
                    dump_path = pathlib.Path(temp_directory) / f"{REHEARSAL.DATABASE_PREFIX}{service}.sql"
                    dump_path.write_bytes(b"-- MariaDB dump\nCREATE TABLE sample (id INT);\n")
                    archive.add(dump_path, arcname=f"databases/{dump_path.name}")
            with self.assertRaisesRegex(REHEARSAL.RehearsalError, "exactly the eight"):
                REHEARSAL.extract_database_dumps(archive_path, pathlib.Path(temp_directory))

    def test_rejects_symlink_entries_in_the_post_migration_archive(self) -> None:
        with tempfile.TemporaryDirectory(prefix="garagetech-rehearsal-test-link-") as temp_directory:
            archive_path = pathlib.Path(temp_directory) / "payload.tar.gz"
            with tarfile.open(archive_path, "w:gz") as archive:
                import io
                manifest_bytes = json.dumps({
                    "environment": "local-test-migration-rehearsal",
                    "databaseServices": list(REHEARSAL.SERVICES),
                    "migrations": {service: "verified" for service in REHEARSAL.SERVICES},
                }).encode()
                manifest = tarfile.TarInfo("manifest.json")
                manifest.size = len(manifest_bytes)
                archive.addfile(manifest, io.BytesIO(manifest_bytes))
                link = tarfile.TarInfo("databases/vicartech_local_test_auth.sql")
                link.type = tarfile.SYMTYPE
                link.linkname = "../../etc/passwd"
                archive.addfile(link)
            with self.assertRaisesRegex(REHEARSAL.RehearsalError, "unsafe path or entry type"):
                REHEARSAL.extract_rehearsal_database_dumps(archive_path, pathlib.Path(temp_directory))


if __name__ == "__main__":
    unittest.main()
