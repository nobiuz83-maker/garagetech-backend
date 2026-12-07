import os
import importlib.util
import hashlib
import pathlib
import pwd
import shutil
import sys
import subprocess
import tempfile
import unittest
from unittest import mock


BACKEND_ROOT = pathlib.Path(__file__).resolve().parents[3]
ACL_PREPARER = BACKEND_ROOT / "infrastructure/local-test/scripts/prepare-build-acls.sh"
BUILD_SCRIPT = BACKEND_ROOT / "infrastructure/local-test/scripts/build-local-release.sh"
PERMISSION_VALIDATOR = BACKEND_ROOT / "infrastructure/local-test/scripts/validate-release-permissions.sh"
PKI_GENERATOR = BACKEND_ROOT / "infrastructure/local-test/scripts/generate-local-pki.sh"
PKI_VALIDATOR = BACKEND_ROOT / "infrastructure/local-test/scripts/validate-local-pki-permissions.sh"
AUTH_KEY_MANIFEST = BACKEND_ROOT / "infrastructure/local-test/scripts/local_test_auth_key_manifest.py"
AUTH_KEY_VALIDATOR = BACKEND_ROOT / "infrastructure/local-test/scripts/validate-local-auth-key-permissions.py"
sys.path.insert(0, str(AUTH_KEY_MANIFEST.parent))
from local_test_auth_key_manifest import AUTH_KEY_SPECS, expected_environment_key_paths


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
SERVICE_ACCOUNTS = tuple(f"vct-local-test-{name}" for name in SERVICE_NAMES)


class BuildAclPolicyTest(unittest.TestCase):
    def test_permission_preflight_runs_before_composer_and_key_is_root_only(self):
        build_script = BUILD_SCRIPT.read_text(encoding="utf-8")
        pki_generator = PKI_GENERATOR.read_text(encoding="utf-8")
        permission_validator = PERMISSION_VALIDATOR.read_text(encoding="utf-8")
        pki_validator = PKI_VALIDATOR.read_text(encoding="utf-8")
        auth_key_validator = AUTH_KEY_VALIDATOR.read_text(encoding="utf-8")

        self.assertLess(
            build_script.index('python3 "$auth_key_permission_validator"'),
            build_script.index('"$composer_path" install'),
        )
        self.assertLess(
            build_script.index('bash "$pki_permission_validator"'),
            build_script.index('"$composer_path" install'),
        )
        self.assertLess(
            build_script.index('bash "$permission_validator" preflight'),
            build_script.index('"$composer_path" install'),
        )
        self.assertIn('install -o root -g root -m 0600 "$temporary_root/$identity_name/client.key"', pki_generator)
        self.assertIn('== root:root:600', permission_validator)
        self.assertIn(
            'install -d -o "$service_account" -g "$service_account" -m 0750 '
            '"$service_stage" "$composer_home"',
            build_script,
        )
        self.assertIn('runuser -u "$service_account" -- env', build_script)
        self.assertIn('openssl x509 -in "$referenced_path" -noout', permission_validator)
        self.assertIn('private key material referenced by $service_name $secret_variable', permission_validator)
        self.assertIn('readonly service_names=(auth clients appointments interventions inventory billing accounting company)', pki_validator)
        self.assertIn('AUTH_V2_SIGNING_KEY_FILE"] = key_path_values[(service_name, f"auth-v2-{service_name}.key")]',
                      (BACKEND_ROOT / "infrastructure/local-test/scripts/prepare-service-envs.py").read_text())
        self.assertIn("expected_environment_key_paths", auth_key_validator)
        self.assertIn("AUTH_KEY_SPECS", auth_key_validator)
        expected_paths = expected_environment_key_paths("/etc/vicartech-local-test/keys")
        for key_name, references in AUTH_KEY_SPECS:
            for service_name, variable_name in references:
                self.assertEqual(
                    expected_paths[service_name][variable_name],
                    f"/etc/vicartech-local-test/keys/{service_name}/{key_name}",
                )

    def test_key_path_repair_preserves_unrelated_environment_values_and_is_idempotent(self):
        provisioner_spec = importlib.util.spec_from_file_location(
            "prepare_service_envs",
            BACKEND_ROOT / "infrastructure/local-test/scripts/prepare-service-envs.py",
        )
        self.assertIsNotNone(provisioner_spec)
        self.assertIsNotNone(provisioner_spec.loader)
        provisioner = importlib.util.module_from_spec(provisioner_spec)
        provisioner_spec.loader.exec_module(provisioner)

        with tempfile.TemporaryDirectory(prefix="vct-local-test-env-path-repair-") as temporary_directory:
            environment_path = pathlib.Path(temporary_directory) / "clients.env"
            original_environment = (
                "APP_KEY=synthetic-value-must-stay-identical\n"
                "AUTH_V2_SIGNING_KEY_FILE=/etc/vicartech-local-test/keys/auth/auth-v2-clients.key\n"
                "DB_PASSWORD=synthetic-database-secret-must-stay-identical\n"
            )
            environment_path.write_text(original_environment, encoding="utf-8")
            environment_path.chmod(0o640)
            original_status = environment_path.stat()

            changed = provisioner.update_environment_key_paths(
                environment_path,
                {
                    "AUTH_V2_SIGNING_KEY_FILE": (
                        "/etc/vicartech-local-test/keys/clients/auth-v2-clients.key"
                    )
                },
            )

            self.assertTrue(changed)
            repaired_environment = environment_path.read_text(encoding="utf-8")
            self.assertEqual(
                repaired_environment,
                original_environment.replace(
                    "/keys/auth/auth-v2-clients.key",
                    "/keys/clients/auth-v2-clients.key",
                ),
            )
            repaired_status = environment_path.stat()
            self.assertEqual(repaired_status.st_uid, original_status.st_uid)
            self.assertEqual(repaired_status.st_gid, original_status.st_gid)
            self.assertEqual(repaired_status.st_mode & 0o777, 0o640)
            self.assertFalse(
                provisioner.update_environment_key_paths(
                    environment_path,
                    {
                        "AUTH_V2_SIGNING_KEY_FILE": (
                            "/etc/vicartech-local-test/keys/clients/auth-v2-clients.key"
                        )
                    },
                )
            )

    def test_company_can_be_added_to_existing_install_without_rotating_peer_secrets(self):
        provisioner_spec = importlib.util.spec_from_file_location(
            "prepare_service_envs",
            BACKEND_ROOT / "infrastructure/local-test/scripts/prepare-service-envs.py",
        )
        self.assertIsNotNone(provisioner_spec)
        self.assertIsNotNone(provisioner_spec.loader)
        provisioner = importlib.util.module_from_spec(provisioner_spec)
        provisioner_spec.loader.exec_module(provisioner)

        with tempfile.TemporaryDirectory(prefix="vct-local-test-company-add-") as temporary_directory:
            temporary_root = pathlib.Path(temporary_directory)
            services_directory = temporary_root / "services"
            keys_directory = temporary_root / "keys"
            company_environment = services_directory / "company.env"
            company_key_directory = keys_directory / "company"
            services_directory.mkdir()
            keys_directory.mkdir()

            existing_environment_paths = {}
            for service_name in provisioner.SERVICES:
                if service_name == "company":
                    continue
                environment_path = services_directory / f"{service_name}.env"
                environment_path.write_text(f"APP_KEY=preserved-{service_name}\n", encoding="utf-8")
                environment_path.chmod(0o640)
                existing_environment_paths[environment_path] = environment_path.read_bytes()

            key_sources = {}
            existing_peer_key_paths = []
            for key_name, references in AUTH_KEY_SPECS:
                if not any(service_name == "company" for service_name, _variable_name in references):
                    continue
                relationship_key = (key_name.encode("ascii").hex()[:64].ljust(64, "0") + "\n").encode("ascii")
                source_service = next(
                    service_name for service_name, _variable_name in references if service_name != "company"
                )
                source_path = None
                for peer_service, _variable_name in references:
                    if peer_service == "company":
                        continue
                    source_directory = keys_directory / peer_service
                    source_directory.mkdir(exist_ok=True)
                    peer_key_path = source_directory / key_name
                    peer_key_path.write_bytes(relationship_key)
                    peer_key_path.chmod(0o640)
                    existing_peer_key_paths.append(peer_key_path)
                    if peer_service == source_service:
                        source_path = peer_key_path
                self.assertIsNotNone(source_path)
                key_sources[key_name] = source_path

            existing_hashes = {
                path: hashlib.sha256(path.read_bytes()).hexdigest()
                for path in [*existing_environment_paths, *existing_peer_key_paths]
            }
            with mock.patch.object(provisioner.os, "chown"):
                provisioner.add_company_environment_and_keys(
                    company_environment,
                    company_key_directory,
                    0,
                    "a" * 64,
                    key_sources,
                )
                first_company_hashes = {
                    path: hashlib.sha256(path.read_bytes()).hexdigest()
                    for path in [company_environment, *company_key_directory.iterdir()]
                }
                provisioner.add_company_environment_and_keys(
                    company_environment,
                    company_key_directory,
                    0,
                    "b" * 64,
                    key_sources,
                )

            self.assertEqual(company_environment.stat().st_mode & 0o777, 0o640)
            company_values = provisioner.read_environment(company_environment)
            self.assertEqual(company_values["DB_DATABASE"], "vicartech_local_test_company")
            self.assertEqual(company_values["DB_PASSWORD"], "a" * 64)
            self.assertEqual(company_values["AUTH_SIGNING_KEY_FILE"], str(provisioner.KEY_ROOT / "company/auth-v1-company.key"))
            for key_name, source_path in key_sources.items():
                self.assertEqual((company_key_directory / key_name).read_bytes(), source_path.read_bytes())
                for peer_service in ("auth", "clients", "appointments", "interventions", "inventory", "billing", "accounting"):
                    peer_key_path = keys_directory / peer_service / key_name
                    if peer_key_path.exists():
                        self.assertEqual((company_key_directory / key_name).read_bytes(), peer_key_path.read_bytes())
            self.assertEqual(
                existing_hashes,
                {
                    path: hashlib.sha256(path.read_bytes()).hexdigest()
                    for path in [*existing_environment_paths, *existing_peer_key_paths]
                },
            )
            self.assertEqual(
                first_company_hashes,
                {
                    path: hashlib.sha256(path.read_bytes()).hexdigest()
                    for path in [company_environment, *company_key_directory.iterdir()]
                },
            )
            self.assertEqual(len(list(company_key_directory.iterdir())), len(key_sources))

    def test_company_addition_remains_explicit_in_database_and_pki_provisioners(self):
        database_provisioner = (
            BACKEND_ROOT / "infrastructure/local-test/scripts/create-local-databases.sh"
        ).read_text(encoding="utf-8")
        pki_provisioner = PKI_GENERATOR.read_text(encoding="utf-8")

        self.assertIn('if [[ "${1:-}" == "--add-company" ]]', database_provisioner)
        self.assertIn('if [[ "${1:-}" == "--add-company" ]]', pki_provisioner)
        self.assertIn("services_to_create=(company)", database_provisioner)
        self.assertIn('[[ "$company_file_count" -eq 0 ]] || fail', pki_provisioner)
        self.assertIn('"$pki_root/ca.key"', pki_provisioner)


@unittest.skipUnless(os.geteuid() == 0, "The ACL integration regression requires root.")
class BuildAclRegressionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        required_commands = ("setfacl", "getfacl", "runuser")
        if any(shutil.which(command) is None for command in required_commands):
            raise unittest.SkipTest("The acl package and runuser are required.")
        for account_name in ("www-data", *SERVICE_ACCOUNTS):
            try:
                pwd.getpwnam(account_name)
            except KeyError as error:
                raise unittest.SkipTest(f"Required LOCAL-TEST account is missing: {account_name}") from error

    def run_as(self, account_name, *command):
        return subprocess.run(
            ["runuser", "-u", account_name, "--", *map(str, command)],
            check=False,
            capture_output=True,
            text=True,
        )

    def path_diagnostics(self, path):
        diagnostic_sections = []
        namei_result = subprocess.run(
            ["namei", "-l", str(path)], check=False, capture_output=True, text=True
        )
        diagnostic_sections.append(f"namei -l {path}:\n{namei_result.stdout}{namei_result.stderr}")

        current_path = pathlib.Path(path)
        while True:
            if current_path.exists() or current_path.is_symlink():
                stat_result = subprocess.run(
                    ["stat", "-c", "%A %U:%G %a %n", str(current_path)],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                acl_result = subprocess.run(
                    ["getfacl", "-p", str(current_path)], check=False, capture_output=True, text=True
                )
                diagnostic_sections.append(
                    f"parent metadata {current_path}:\n{stat_result.stdout}{acl_result.stdout}{acl_result.stderr}"
                )
            if current_path.parent == current_path:
                break
            current_path = current_path.parent

        return "\n".join(diagnostic_sections)

    def assert_access(self, account_name, access_mode, path, allowed):
        result = self.run_as(account_name, "test", access_mode, path)
        access_granted = result.returncode == 0
        if access_granted != allowed:
            self.fail(
                f"{account_name} test {access_mode} {path}: expected allowed={allowed}, "
                f"got return code {result.returncode}. {result.stderr}\n{self.path_diagnostics(path)}"
            )

    def test_acl_grants_minimum_traversal_through_restricted_build_parent(self):
        with tempfile.TemporaryDirectory(prefix="vct-local-test-acl-") as temporary_directory:
            temporary_root = pathlib.Path(temporary_directory)
            application_root = temporary_root / "garagetech-local-test"
            releases_root = application_root / "releases"
            build_root = releases_root / ".build.regression"
            release_stage = build_root / "release"
            composer_root = build_root / "composer"
            services_root = release_stage / "services"
            frontend_root = release_stage / "frontend"

            application_root.mkdir(mode=0o755)
            releases_root.mkdir(mode=0o755)
            build_root.mkdir(mode=0o700)
            release_stage.mkdir(mode=0o710)
            services_root.mkdir(mode=0o710)
            frontend_root.mkdir(mode=0o700)
            composer_root.mkdir(mode=0o710)

            old_umask = os.umask(0o077)
            try:
                for service_name, account_name in zip(SERVICE_NAMES, SERVICE_ACCOUNTS):
                    service_path = services_root / f"{service_name}-service"
                    composer_home = composer_root / service_name
                    service_path.mkdir(mode=0o750)
                    composer_home.mkdir(mode=0o750)
                    account = pwd.getpwnam(account_name)
                    os.chown(service_path, account.pw_uid, account.pw_gid)
                    os.chown(composer_home, account.pw_uid, account.pw_gid)
            finally:
                os.umask(old_umask)

            subprocess.run(
                ["setfacl", "-m", "u:www-data:x", str(temporary_root), str(release_stage), str(services_root)],
                check=True,
            )
            baseline = self.run_as("www-data", "test", "-x", release_stage)
            self.assertNotEqual(baseline.returncode, 0, "The fixture must reproduce the denied build-parent traversal.")

            subprocess.run(
                [
                    "bash",
                    str(ACL_PREPARER),
                    str(application_root),
                    str(releases_root),
                    str(build_root),
                    str(release_stage),
                    *SERVICE_ACCOUNTS,
                ],
                check=True,
            )

            for directory in (application_root, releases_root, build_root, release_stage, services_root, frontend_root):
                self.assert_access("www-data", "-x", directory, allowed=True)

            for service_name, account_name in zip(SERVICE_NAMES, SERVICE_ACCOUNTS):
                service_path = services_root / f"{service_name}-service"
                composer_home = composer_root / service_name
                account = pwd.getpwnam(account_name)
                for directory in (
                    application_root,
                    releases_root,
                    build_root,
                    release_stage,
                    services_root,
                    service_path,
                    composer_root,
                    composer_home,
                ):
                    self.assert_access(account_name, "-x", directory, allowed=True)

                environment_file = service_path / ".env"
                environment_file.write_text("APP_KEY=synthetic-test-secret", encoding="utf-8")
                environment_file.chmod(0o640)
                os.chown(environment_file, 0, account.pw_gid)
                bootstrap_directory = service_path / "bootstrap"
                bootstrap_directory.mkdir(mode=0o750)
                os.chown(bootstrap_directory, account.pw_uid, account.pw_gid)
                cache_directory = bootstrap_directory / "cache"
                cache_directory.mkdir(mode=0o750)
                os.chown(cache_directory, 0, account.pw_gid)
                cache_file = cache_directory / "config.php"
                cache_file.write_text("<?php return ['key' => 'synthetic-test-secret'];", encoding="utf-8")
                cache_file.chmod(0o640)
                os.chown(cache_file, 0, account.pw_gid)

                composer_secret = composer_home / "auth.json"
                composer_creation = self.run_as(
                    account_name,
                    "python3",
                    "-c",
                    "import os, pathlib, sys; os.umask(0o077); "
                    "pathlib.Path(sys.argv[1]).write_text('synthetic-test-credential', encoding='utf-8')",
                    composer_secret,
                )
                self.assertEqual(
                    composer_creation.returncode,
                    0,
                    f"{account_name} could not create its Composer auth file\n"
                    f"{composer_creation.stderr}{self.path_diagnostics(composer_secret)}",
                )
                composer_metadata = subprocess.run(
                    ["stat", "-c", "%U:%G:%a", str(composer_secret)],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout.strip()
                self.assertEqual(
                    composer_metadata,
                    f"{account_name}:{account_name}:600",
                    f"Composer auth ownership/mode mismatch for {composer_secret}: {composer_metadata}",
                )
                for private_file in (environment_file, cache_file, composer_secret):
                    service_read = self.run_as(account_name, "test", "-r", private_file)
                    nginx_denied = self.run_as("www-data", "test", "-r", private_file)
                    self.assertEqual(
                        service_read.returncode,
                        0,
                        f"{account_name} cannot read {private_file}\n{self.path_diagnostics(private_file)}",
                    )
                    self.assertNotEqual(
                        nginx_denied.returncode,
                        0,
                        f"www-data can read {private_file}\n{self.path_diagnostics(private_file)}",
                    )

            for service_name, account_name in zip(SERVICE_NAMES, SERVICE_ACCOUNTS):
                own_composer_home = composer_root / service_name
                self.assert_access(account_name, "-x", own_composer_home, allowed=True)
                self.assert_access(account_name, "-r", own_composer_home / "auth.json", allowed=True)
                for other_service_name in SERVICE_NAMES:
                    if other_service_name == service_name:
                        continue
                    other_composer_home = composer_root / other_service_name
                    self.assert_access(account_name, "-x", other_composer_home, allowed=False)
                    self.assert_access(
                        account_name,
                        "-r",
                        other_composer_home / "auth.json",
                        allowed=False,
                    )
            self.assert_access("www-data", "-x", composer_root, allowed=False)
            for service_name in SERVICE_NAMES:
                self.assert_access(
                    "www-data", "-r", composer_root / service_name / "auth.json", allowed=False
                )

            for service_name, account_name in zip(SERVICE_NAMES, SERVICE_ACCOUNTS):
                service_path = services_root / f"{service_name}-service"
                account = pwd.getpwnam(account_name)
                bootstrap_directory = service_path / "bootstrap"
                cache_directory = bootstrap_directory / "cache"
                vendor_directory = service_path / "vendor"
                public_directory = service_path / "public"
                private_directory = service_path / "private"
                for directory in (vendor_directory, public_directory, private_directory):
                    directory.mkdir(mode=0o755 if directory != private_directory else 0o750)
                for relative_path, file_mode in (
                    ("artisan", 0o755),
                    ("bootstrap/app.php", 0o644),
                    ("vendor/autoload.php", 0o644),
                    ("public/index.php", 0o644),
                    ("private/client.key", 0o640),
                ):
                    file_path = service_path / relative_path
                    file_path.parent.mkdir(parents=True, exist_ok=True)
                    file_path.write_text("synthetic-release-file", encoding="utf-8")
                    file_path.chmod(file_mode)
                    if relative_path == "private/client.key":
                        os.chown(file_path, 0, account.pw_gid)
                    else:
                        os.chown(file_path, 0, 0)
                for protected_directory in (bootstrap_directory, vendor_directory, public_directory):
                    os.chown(protected_directory, 0, 0)
                    protected_directory.chmod(0o755)
                os.chown(cache_directory, 0, account.pw_gid)
                cache_directory.chmod(0o750)
                os.chown(private_directory, 0, account.pw_gid)
                private_directory.chmod(0o750)
                os.chown(service_path, 0, 0)
                service_path.chmod(0o755)

            final_release = releases_root / ("a" * 64)
            os.rename(release_stage, final_release)
            for service_name, account_name in zip(SERVICE_NAMES, SERVICE_ACCOUNTS):
                service_path = final_release / "services" / f"{service_name}-service"
                for relative_path in (
                    "artisan",
                    "vendor/autoload.php",
                    "bootstrap/app.php",
                    "public/index.php",
                    ".env",
                    "bootstrap/cache/config.php",
                    "private/client.key",
                ):
                    self.assert_access(account_name, "-r", service_path / relative_path, allowed=True)
                self.assert_access("www-data", "-r", service_path / "public/index.php", allowed=True)
                for relative_path in (
                    ".env",
                    "bootstrap/cache/config.php",
                    "private/client.key",
                ):
                    self.assert_access("www-data", "-r", service_path / relative_path, allowed=False)
                self.assert_access(account_name, "-w", service_path / "artisan", allowed=False)
                for other_service_name in SERVICE_NAMES:
                    if other_service_name == service_name:
                        continue
                    other_service_path = final_release / "services" / f"{other_service_name}-service"
                    self.assert_access(account_name, "-r", other_service_path / ".env", allowed=False)
                    self.assert_access(
                        account_name,
                        "-r",
                        other_service_path / "bootstrap/cache/config.php",
                        allowed=False,
                    )

            frontend_index = final_release / "frontend" / "index.html"
            frontend_index.write_text("synthetic public frontend", encoding="utf-8")
            frontend_index.chmod(0o644)
            subprocess.run(
                ["setfacl", "-R", "-m", "u:www-data:r-X", str(final_release / "frontend")],
                check=True,
            )
            public_read = self.run_as("www-data", "test", "-r", frontend_index)
            self.assertEqual(public_read.returncode, 0, "www-data cannot read the public frontend fixture")

            gateway_key = temporary_root / "gateway-client.key"
            gateway_key.write_text("synthetic-private-key", encoding="utf-8")
            gateway_key.chmod(0o600)
            nginx_key_denied = self.run_as("www-data", "test", "-r", gateway_key)
            self.assertNotEqual(nginx_key_denied.returncode, 0, "www-data can read the root-only Gateway key")

            for protected_directory in (build_root, final_release, final_release / "services", composer_root):
                acl_text = subprocess.run(
                    ["getfacl", "-cp", str(protected_directory)],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout
                self.assertRegex(acl_text, r"(?m)^mask::[rwx-]*x[rwx-]*$")

    def test_hmac_key_copies_are_readable_only_by_their_service_identity(self):
        with tempfile.TemporaryDirectory(prefix="vct-local-test-hmac-") as temporary_directory:
            temporary_root = pathlib.Path(temporary_directory)
            temporary_root.chmod(0o711)
            key_root = temporary_root / "keys"
            key_root.mkdir(mode=0o711)

            for service_name in SERVICE_NAMES:
                service_account = pwd.getpwnam(f"vct-local-test-{service_name}")
                service_directory = key_root / service_name
                service_directory.mkdir(mode=0o750)
                os.chown(service_directory, 0, service_account.pw_gid)

            key_copies = []
            for key_name, references in AUTH_KEY_SPECS:
                copy_paths = []
                synthetic_key = (key_name.encode("ascii").hex()[:64].ljust(64, "0") + "\n").encode("ascii")
                for service_name, _environment_variable in references:
                    service_account = pwd.getpwnam(f"vct-local-test-{service_name}")
                    key_path = key_root / service_name / key_name
                    key_path.write_bytes(synthetic_key)
                    key_path.chmod(0o640)
                    os.chown(key_path, 0, service_account.pw_gid)
                    copy_paths.append((service_name, key_path))
                self.assertEqual(copy_paths[0][1].read_bytes(), copy_paths[1][1].read_bytes())
                key_copies.extend(copy_paths)

            for owner_service, key_path in key_copies:
                for service_name in SERVICE_NAMES:
                    can_read = service_name == owner_service
                    self.assert_access(
                        f"vct-local-test-{service_name}", "-r", key_path, allowed=can_read
                    )
                self.assert_access("www-data", "-r", key_path, allowed=False)


if __name__ == "__main__":
    unittest.main()
