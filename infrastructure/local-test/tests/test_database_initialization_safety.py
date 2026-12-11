import pathlib
import re
import unittest


BACKEND_ROOT = pathlib.Path(__file__).resolve().parents[3]
LOCAL_TEST_ROOT = BACKEND_ROOT / "infrastructure/local-test"


class DatabaseInitializationSafetyTest(unittest.TestCase):
    def test_initializer_targets_active_local_test_apps_and_runs_only_forward_migrations(self):
        initializer = (LOCAL_TEST_ROOT / "scripts/initialize-local-databases.sh").read_text(encoding="utf-8")
        inspector = (LOCAL_TEST_ROOT / "scripts/inspect-local-test-database.php").read_text(encoding="utf-8")

        self.assertIn('application_root="/srv/garagetech-local-test"', initializer)
        self.assertIn('"$application_root/apps/$service_name"', initializer)
        self.assertRegex(initializer, r"artisan\" migrate --force --no-interaction")
        for forbidden_command in ("migrate:fresh", "migrate:reset", "migrate:refresh", "db:wipe", "db:seed"):
            with self.subTest(command=forbidden_command):
                self.assertNotIn(forbidden_command, initializer)

        self.assertIn("vicartech_local_test_$serviceName", inspector)
        self.assertIn("$expectedDatabase@127.0.0.1", inspector)
        self.assertIn("server_port !== '3306'", inspector)
        self.assertIn("unknown entries; no migration was started", inspector)
        self.assertIn("migration history is empty but application tables exist", inspector)
        self.assertIn("count($appliedMigrations) !== count($expectedMigrationNames)", inspector)

    def test_initializer_preflights_every_service_before_the_first_migration(self):
        initializer = (LOCAL_TEST_ROOT / "scripts/initialize-local-databases.sh").read_text(encoding="utf-8")

        preflight_position = initializer.index('preflight\n')
        migration_position = initializer.index('migrate --force --no-interaction')
        self.assertLess(preflight_position, migration_position)
        self.assertEqual(initializer.count('"$service_name" "$service_path" preflight'), 1)
        self.assertEqual(initializer.count('"$service_name" "$application_root/apps/$service_name" preflight'), 1)
        self.assertIn(
            "(auth clients appointments interventions inventory billing accounting company)",
            initializer,
        )

    def test_auth_migration_and_admin_bootstrap_are_limited_to_local_test_auth(self):
        auth_migration = (
            BACKEND_ROOT / "services/auth-service/database/migrations/2026_11_13_170739_create_auth_tables.php"
        ).read_text(encoding="utf-8")
        admin_command = (
            BACKEND_ROOT / "services/auth-service/app/Console/Commands/EnsureLocalTestAdmin.php"
        ).read_text(encoding="utf-8")

        self.assertRegex(auth_migration, r"\['auth_db', 'vicartech_local_test_auth'\]")
        self.assertIn("vicartech_local_test_auth", admin_command)
        self.assertNotIn("ProvisionCompany", initializer := (LOCAL_TEST_ROOT / "scripts/initialize-local-databases.sh").read_text(encoding="utf-8"))
        self.assertIn("auth:ensure-local-test-admin", initializer)
        self.assertNotRegex(auth_migration, r"vicartech_(?!local_test_auth)[a-z_]+\s*'\s*\]")

    def test_validation_checks_migrations_mtls_and_real_authenticated_login(self):
        validator = (LOCAL_TEST_ROOT / "scripts/validate-local-test.sh").read_text(encoding="utf-8")

        for required_check in (
            "inspect-local-test-database.php",
            "migrate:status --no-ansi",
            "__internal-mtls-health",
            "auth:ensure-local-test-admin --check",
            '"$gateway_url/api/user"',
            "getpass.getpass",
            "urllib.parse.unquote(csrf_cookie)",
        ):
            with self.subTest(check=required_check):
                self.assertIn(required_check, validator)
        self.assertIn("if current_user_response.status != 200", validator)
        self.assertIn("== 401", validator)


if __name__ == "__main__":
    unittest.main()
