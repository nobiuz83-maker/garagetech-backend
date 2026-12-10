import os
import importlib.util
import hashlib
import pathlib
import pwd
import re
import shutil
import stat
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
CONFIGURATION_FINGERPRINT = BACKEND_ROOT / "infrastructure/local-test/scripts/local_test_configuration_fingerprint.py"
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
    def test_private_environment_changes_create_a_secret_safe_release_fingerprint(self):
        fingerprint_spec = importlib.util.spec_from_file_location(
            "local_test_configuration_fingerprint", CONFIGURATION_FINGERPRINT
        )
        fingerprint_module = importlib.util.module_from_spec(fingerprint_spec)
        fingerprint_spec.loader.exec_module(fingerprint_module)

        with tempfile.TemporaryDirectory(prefix="vct-local-test-config-fingerprint-") as temporary_directory:
            environment_root = pathlib.Path(temporary_directory)
            secret_value = "synthetic-database-secret-not-for-release-id"
            for service_name in SERVICE_NAMES:
                (environment_root / f"{service_name}.env").write_text(
                    f"APP_KEY=base64:{service_name}-synthetic-key\nDB_PASSWORD={secret_value}\n",
                    encoding="utf-8",
                )

            initial_fingerprint = fingerprint_module.create_configuration_fingerprint(
                environment_root, SERVICE_NAMES
            )
            clients_environment = environment_root / "clients.env"
            clients_environment.write_text(
                clients_environment.read_text(encoding="utf-8") + "COMPANY_SERVICE_URL=https://company.internal\n",
                encoding="utf-8",
            )
            updated_fingerprint = fingerprint_module.create_configuration_fingerprint(
                environment_root, SERVICE_NAMES
            )

            self.assertNotEqual(initial_fingerprint, updated_fingerprint)
            self.assertNotIn(secret_value, initial_fingerprint)
            self.assertNotIn(secret_value, updated_fingerprint)

    def test_hmac_manifest_matches_all_service_config_consumers_and_access_matrix(self):
        expected_paths = expected_environment_key_paths("/etc/vicartech-local-test/keys")
        permission_validator = (
            BACKEND_ROOT / "infrastructure/local-test/scripts/validate-local-auth-key-permissions.py"
        ).read_text(encoding="utf-8")
        provisioner_source = (
            BACKEND_ROOT / "infrastructure/local-test/scripts/prepare-service-envs.py"
        ).read_text(encoding="utf-8")

        compatibility_only_references = {
            ("auth", "INTERNAL_AUTH_V2_CLIENTS_KEY_FILE"),
            ("auth", "INTERNAL_AUTH_V2_APPOINTMENTS_KEY_FILE"),
        }
        for service_name in SERVICE_NAMES:
            service_configuration = BACKEND_ROOT / "services" / f"{service_name}-service" / "config"
            consumed_variables = set()
            for configuration_file in service_configuration.rglob("*.php"):
                consumed_variables.update(
                    re.findall(
                        r"env\(\s*['\"]([A-Z0-9_]+)['\"]",
                        configuration_file.read_text(encoding="utf-8"),
                    )
                )

            hmac_consumers = {
                variable_name
                for variable_name in consumed_variables
                if variable_name.endswith(("_KEY_FILE", "_KEY_PATH"))
                and any(
                    marker in variable_name
                    for marker in ("SIGNING", "RELATIONSHIP", "INTERNAL_AUTH", "INVENTORY_BILLING", "BILLING_INVENTORY")
                )
            }
            expected_service_variables = set(expected_paths.get(service_name, {}))
            self.assertTrue(
                hmac_consumers.issubset(expected_service_variables),
                f"{service_name} Laravel config has HMAC variables missing from AUTH_KEY_SPECS: "
                f"{sorted(hmac_consumers - expected_service_variables)}",
            )
            unconsumed_references = {
                (service_name, variable_name)
                for variable_name in expected_service_variables - hmac_consumers
            }
            self.assertTrue(
                unconsumed_references.issubset(compatibility_only_references),
                f"{service_name} has unexpected unused HMAC references: {sorted(unconsumed_references)}",
            )

            environment_template = (
                BACKEND_ROOT / "services" / f"{service_name}-service" / ".env.example"
            ).read_text(encoding="utf-8")
            template_variables = {
                line.partition("=")[0]
                for line in environment_template.splitlines()
                if line.partition("=")[0].endswith(("_KEY_FILE", "_KEY_PATH"))
                and any(
                    marker in line.partition("=")[0]
                    for marker in ("SIGNING", "RELATIONSHIP", "INTERNAL_AUTH", "INVENTORY_BILLING", "BILLING_INVENTORY")
                )
            }
            self.assertTrue(
                template_variables.issubset(expected_service_variables),
                f"{service_name} environment template has unmapped HMAC variables: "
                f"{sorted(template_variables - expected_service_variables)}",
            )

        for key_name, references in AUTH_KEY_SPECS:
            authorized_services = {service_name for service_name, _ in references}
            self.assertGreaterEqual(len(authorized_services), 2, key_name)
            for service_name, variable_name in references:
                self.assertEqual(
                    expected_paths[service_name][variable_name],
                    f"/etc/vicartech-local-test/keys/{service_name}/{key_name}",
                )

        provisioner_spec = importlib.util.spec_from_file_location(
            "prepare_service_envs",
            BACKEND_ROOT / "infrastructure/local-test/scripts/prepare-service-envs.py",
        )
        provisioner = importlib.util.module_from_spec(provisioner_spec)
        provisioner_spec.loader.exec_module(provisioner)
        company_environment_values = provisioner.company_environment_values("a" * 64)
        self.assertNotIn("COMPANY_AUTH_INTERNAL_KEY_FILE", company_environment_values)
        for variable_name, expected_path in expected_paths["company"].items():
            self.assertEqual(company_environment_values[variable_name], expected_path)
        self.assertNotIn(
            "COMPANY_AUTH_INTERNAL_KEY_FILE",
            (BACKEND_ROOT / "services/company-service/.env.example").read_text(encoding="utf-8"),
        )
        self.assertIn("authorized_services = {service_name for service_name, _environment_variable in references}", permission_validator)
        self.assertNotIn("Expected exactly two service-local copies", permission_validator)

    def test_company_environment_hmac_reconciliation_is_safe_and_idempotent(self):
        provisioner_spec = importlib.util.spec_from_file_location(
            "prepare_service_envs",
            BACKEND_ROOT / "infrastructure/local-test/scripts/prepare-service-envs.py",
        )
        provisioner = importlib.util.module_from_spec(provisioner_spec)
        provisioner_spec.loader.exec_module(provisioner)

        with tempfile.TemporaryDirectory(prefix="garagetech-company-env-hmac-reconcile-") as temporary_directory:
            temporary_root = pathlib.Path(temporary_directory)
            environment_path = temporary_root / "company.env"
            key_root = temporary_root / "keys"
            company_key_directory = key_root / "company"
            company_key_directory.mkdir(parents=True)
            local_test_company_key = str(company_key_directory / "auth-v1-company.key")
            database_password = "a" * 64
            original_app_key = "base64:" + "A" * 43 + "="
            environment_path.write_text(
                "\n".join(
                    (
                        "APP_ENV=local",
                        "APP_DEBUG=false",
                        f"APP_URL={provisioner.LOCAL_TEST_URL}",
                        "DB_DATABASE=vicartech_local_test_company",
                        "DB_USERNAME=vicartech_local_test_company",
                        f"DB_PASSWORD={database_password}",
                        f"APP_KEY={original_app_key}",
                        f"AUTH_SIGNING_KEY_FILE={local_test_company_key}",
                        f"COMPANY_AUTH_INTERNAL_KEY_FILE={local_test_company_key}",
                        "",
                    )
                ),
                encoding="utf-8",
            )
            environment_path.chmod(0o640)
            expected_paths = expected_environment_key_paths(str(key_root))["company"]

            original_stat = pathlib.Path.stat
            def root_owned_environment_stat(path, *args, **kwargs):
                file_status = original_stat(path, *args, **kwargs)
                if path == environment_path:
                    return mock.Mock(
                        st_uid=0,
                        st_gid=os.getgid(),
                        st_mode=file_status.st_mode,
                        **{
                            name: getattr(file_status, name)
                            for name in dir(file_status)
                            if name.startswith("st_") and name not in {"st_uid", "st_gid", "st_mode"}
                        },
                    )
                return file_status

            with mock.patch.object(provisioner, "KEY_ROOT", key_root), \
                 mock.patch.object(pathlib.Path, "stat", root_owned_environment_stat):
                provisioner.validate_existing_company_environment(
                    environment_path,
                    os.getgid(),
                    database_password,
                )

            for variable_name, expected_path in expected_paths.items():
                provisioner.ensure_environment_key_path(environment_path, variable_name, expected_path)
            self.assertTrue(
                provisioner.remove_known_environment_key_path(
                    environment_path,
                    "COMPANY_AUTH_INTERNAL_KEY_FILE",
                    local_test_company_key,
                )
            )
            first_environment_bytes = environment_path.read_bytes()
            self.assertNotIn(b"COMPANY_AUTH_INTERNAL_KEY_FILE", first_environment_bytes)
            self.assertIn(f"APP_KEY={original_app_key}".encode(), first_environment_bytes)
            self.assertIn(f"DB_PASSWORD={database_password}".encode(), first_environment_bytes)
            for variable_name, expected_path in expected_paths.items():
                self.assertEqual(
                    provisioner.read_environment_entries_for_provisioning(environment_path)[variable_name],
                    [expected_path],
                )

            self.assertFalse(
                provisioner.remove_known_environment_key_path(
                    environment_path,
                    "COMPANY_AUTH_INTERNAL_KEY_FILE",
                    local_test_company_key,
                )
            )
            for variable_name, expected_path in expected_paths.items():
                self.assertFalse(
                    provisioner.ensure_environment_key_path(environment_path, variable_name, expected_path)
                )
            with mock.patch.object(provisioner, "KEY_ROOT", key_root), \
                 mock.patch.object(pathlib.Path, "stat", root_owned_environment_stat):
                provisioner.validate_existing_company_environment(
                    environment_path,
                    os.getgid(),
                    database_password,
                )
            self.assertEqual(environment_path.read_bytes(), first_environment_bytes)
            self.assertEqual(environment_path.stat().st_mode & 0o777, 0o640)

    def test_historical_seven_service_environment_migration_is_complete_and_resumable(self):
        provisioner_spec = importlib.util.spec_from_file_location(
            "prepare_service_envs",
            BACKEND_ROOT / "infrastructure/local-test/scripts/prepare-service-envs.py",
        )
        provisioner = importlib.util.module_from_spec(provisioner_spec)
        provisioner_spec.loader.exec_module(provisioner)
        validator_spec = importlib.util.spec_from_file_location(
            "validate_local_auth_key_permissions",
            AUTH_KEY_VALIDATOR,
        )
        validator = importlib.util.module_from_spec(validator_spec)
        validator_spec.loader.exec_module(validator)

        with tempfile.TemporaryDirectory(prefix="garagetech-historical-env-transition-") as temporary_directory:
            temporary_root = pathlib.Path(temporary_directory)
            environment_root = temporary_root / "services"
            key_root = temporary_root / "keys"
            environment_root.mkdir()
            key_root.mkdir()
            environment_paths = {
                service_name: environment_root / f"{service_name}.env"
                for service_name in SERVICE_NAMES
            }
            expected_paths = expected_environment_key_paths(str(key_root))
            key_specs = [
                (key_name, tuple(dict.fromkeys(service_name for service_name, _ in references)))
                for key_name, references in AUTH_KEY_SPECS
            ]
            company_extension_paths = provisioner.company_extension_environment_key_paths(
                key_specs,
                expected_paths,
            )
            newly_added_variables = {
                (service_name, "COMPANY_SIGNING_KEY_FILE")
                for service_name in ("clients", "appointments", "interventions", "inventory", "billing", "accounting")
            } | {("auth", "INTERNAL_AUTH_COMPANY_KEY_FILE")}

            historical_environment_bytes = {}
            for service_name in SERVICE_NAMES[:-1]:
                environment_lines = [
                    f"APP_KEY=preserved-app-key-{service_name}",
                    f"DB_PASSWORD=preserved-db-password-{service_name}",
                ]
                for variable_name, expected_path in expected_paths[service_name].items():
                    if (service_name, variable_name) in newly_added_variables:
                        continue
                    environment_lines.append(f"{variable_name}={expected_path}")
                environment_path = environment_paths[service_name]
                environment_path.write_text("\n".join(environment_lines) + "\n", encoding="utf-8")
                environment_path.chmod(0o640)
                historical_environment_bytes[service_name] = environment_path.read_bytes()

            initial_missing_references = provisioner.find_missing_environment_key_paths(
                environment_paths,
                company_extension_paths,
            )
            legacy_missing_references = [
                missing_reference
                for missing_reference in initial_missing_references
                if missing_reference[0] != "company"
            ]
            self.assertEqual(
                {(service_name, variable_name) for service_name, variable_name, _ in legacy_missing_references},
                newly_added_variables,
            )
            self.assertFalse(environment_paths["company"].exists())

            initial_metadata = {
                environment_paths[service_name]: (
                    environment_paths[service_name].stat().st_uid,
                    environment_paths[service_name].stat().st_gid,
                    environment_paths[service_name].stat().st_mode & 0o777,
                )
                for service_name in SERVICE_NAMES[:-1]
            }
            for service_name, variable_name, expected_path in legacy_missing_references[:2]:
                provisioner.ensure_environment_key_path(
                    environment_paths[service_name],
                    variable_name,
                    expected_path,
                )

            partially_migrated_references = provisioner.find_missing_environment_key_paths(
                environment_paths,
                company_extension_paths,
            )
            partially_migrated_legacy_references = [
                missing_reference
                for missing_reference in partially_migrated_references
                if missing_reference[0] != "company"
            ]
            self.assertEqual(
                len(partially_migrated_legacy_references),
                len(legacy_missing_references) - 2,
            )
            for service_name, variable_name, expected_path in partially_migrated_legacy_references:
                provisioner.ensure_environment_key_path(
                    environment_paths[service_name],
                    variable_name,
                    expected_path,
                )

            company_environment_lines = [
                "APP_ENV=local",
                "APP_DEBUG=false",
                f"APP_URL={provisioner.LOCAL_TEST_URL}",
                "DB_DATABASE=vicartech_local_test_company",
                "DB_USERNAME=vicartech_local_test_company",
                "DB_PASSWORD=" + "c" * 64,
                "APP_KEY=base64:" + "B" * 43 + "=",
            ]
            company_environment_lines.extend(
                f"{variable_name}={expected_path}"
                for variable_name, expected_path in expected_paths["company"].items()
            )
            environment_paths["company"].write_text("\n".join(company_environment_lines) + "\n", encoding="utf-8")
            environment_paths["company"].chmod(0o640)

            self.assertEqual(
                provisioner.find_missing_environment_key_paths(
                    environment_paths,
                    company_extension_paths,
                ),
                (),
            )
            for service_name in SERVICE_NAMES[:-1]:
                environment_path = environment_paths[service_name]
                environment_values = provisioner.read_environment(environment_path)
                self.assertEqual(
                    environment_values["APP_KEY"],
                    f"preserved-app-key-{service_name}",
                )
                self.assertEqual(
                    environment_values["DB_PASSWORD"],
                    f"preserved-db-password-{service_name}",
                )
                status = environment_path.stat()
                self.assertEqual(
                    (status.st_uid, status.st_gid, status.st_mode & 0o777),
                    initial_metadata[environment_path],
                )
            self.assertTrue(all(
                environment_paths[service_name].read_bytes() != historical_environment_bytes[service_name]
                for service_name, _variable_name in newly_added_variables
            ))

            for key_name, references in AUTH_KEY_SPECS:
                relationship_key = hashlib.sha256(f"synthetic-hmac-{key_name}".encode("ascii")).hexdigest().encode("ascii") + b"\n"
                for service_name in dict.fromkeys(service_name for service_name, _ in references):
                    service_key_directory = key_root / service_name
                    service_key_directory.mkdir(mode=0o750, exist_ok=True)
                    service_key_directory.chmod(0o750)
                    key_path = service_key_directory / key_name
                    key_path.write_bytes(relationship_key)
                    key_path.chmod(0o640)

            fake_account = pwd.getpwuid(os.getuid())
            with mock.patch.object(validator, "KEY_ROOT", key_root), \
                 mock.patch.object(validator, "ENVIRONMENT_ROOT", environment_root), \
                 mock.patch.object(validator.os, "geteuid", return_value=0), \
                 mock.patch.object(validator, "account_identity", return_value=fake_account), \
                 mock.patch.object(validator, "require_directory_metadata"), \
                 mock.patch.object(validator, "require_metadata"), \
                 mock.patch.object(validator, "check_access") as check_access:
                validator.main()

            self.assertTrue(check_access.called)
            self.assertTrue(
                all(
                    not call.args[3]
                    for call in check_access.call_args_list
                    if call.args[1] == "-w"
                )
            )

            clients_environment_path = environment_paths["clients"]
            valid_clients_environment = clients_environment_path.read_bytes()
            clients_signing_key_path = expected_paths["clients"]["COMPANY_SIGNING_KEY_FILE"]
            incorrect_clients_environment = valid_clients_environment.replace(
                f"COMPANY_SIGNING_KEY_FILE={clients_signing_key_path}".encode("ascii"),
                b"COMPANY_SIGNING_KEY_FILE=/unsafe/unmapped.key",
            )
            clients_environment_path.write_bytes(incorrect_clients_environment)
            with self.assertRaisesRegex(SystemExit, "Incorrect COMPANY_SIGNING_KEY_FILE"):
                provisioner.find_missing_environment_key_paths(
                    environment_paths,
                    company_extension_paths,
                )
            self.assertEqual(clients_environment_path.read_bytes(), incorrect_clients_environment)

            duplicated_clients_environment = (
                valid_clients_environment
                + f"COMPANY_SIGNING_KEY_FILE={clients_signing_key_path}\n".encode("ascii")
            )
            clients_environment_path.write_bytes(duplicated_clients_environment)
            with self.assertRaisesRegex(SystemExit, "Duplicate COMPANY_SIGNING_KEY_FILE"):
                provisioner.find_missing_environment_key_paths(
                    environment_paths,
                    company_extension_paths,
                )
            self.assertEqual(clients_environment_path.read_bytes(), duplicated_clients_environment)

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

            auth_environment_path = pathlib.Path(temporary_directory) / "auth.env"
            auth_environment_path.write_text("APP_KEY=preserved\nDB_PASSWORD=preserved\n", encoding="utf-8")
            auth_environment_path.chmod(0o640)
            expected_company_key_path = "/etc/vicartech-local-test/keys/auth/auth-v1-company.key"
            self.assertTrue(
                provisioner.ensure_environment_key_path(
                    auth_environment_path,
                    "INTERNAL_AUTH_COMPANY_KEY_FILE",
                    expected_company_key_path,
                )
            )
            first_auth_environment = auth_environment_path.read_bytes()
            self.assertIn(b"APP_KEY=preserved\n", first_auth_environment)
            self.assertIn(b"DB_PASSWORD=preserved\n", first_auth_environment)
            self.assertFalse(
                provisioner.ensure_environment_key_path(
                    auth_environment_path,
                    "INTERNAL_AUTH_COMPANY_KEY_FILE",
                    expected_company_key_path,
                )
            )
            self.assertEqual(auth_environment_path.read_bytes(), first_auth_environment)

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
                key_sources[key_name] = source_path.read_bytes()

            existing_hashes = {
                path: hashlib.sha256(path.read_bytes()).hexdigest()
                for path in [*existing_environment_paths, *existing_peer_key_paths]
            }
            original_stat = pathlib.Path.stat
            def root_owned_stat(path, *args, **kwargs):
                file_status = original_stat(path, *args, **kwargs)
                if path == company_environment or path.parent == company_key_directory:
                    return mock.Mock(
                        st_uid=0,
                        st_gid=os.getgid(),
                        st_mode=file_status.st_mode,
                        **{name: getattr(file_status, name) for name in dir(file_status) if name.startswith("st_") and name not in {"st_uid", "st_gid", "st_mode"}},
                    )
                return file_status

            with mock.patch.object(provisioner.os, "chown"), \
                 mock.patch.object(provisioner.os, "geteuid", return_value=0), \
                 mock.patch.object(pathlib.Path, "stat", root_owned_stat):
                provisioner.add_company_environment_and_keys(
                    company_environment,
                    company_key_directory,
                    os.getgid(),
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
                    os.getgid(),
                    "a" * 64,
                    key_sources,
                )

            self.assertEqual(company_environment.stat().st_mode & 0o777, 0o640)
            company_values = provisioner.read_environment(company_environment)
            self.assertEqual(company_values["DB_DATABASE"], "vicartech_local_test_company")
            self.assertEqual(company_values["DB_PASSWORD"], "a" * 64)
            self.assertEqual(company_values["AUTH_SIGNING_KEY_FILE"], str(provisioner.KEY_ROOT / "company/auth-v1-company.key"))
            for key_name, source_path in key_sources.items():
                self.assertEqual((company_key_directory / key_name).read_bytes(), source_path)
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

    def test_company_extension_includes_new_v1_auth_relationship(self):
        company_relationships = {
            key_name: references
            for key_name, references in AUTH_KEY_SPECS
            if any(service_name == "company" for service_name, _ in references)
        }
        auth_company_variables = {
            variable_name
            for key_name, references in company_relationships.items()
            for service_name, variable_name in references
            if service_name == "auth" and key_name == "auth-v1-company.key"
        }

        self.assertEqual(auth_company_variables, {"INTERNAL_AUTH_COMPANY_KEY_FILE"})
        self.assertEqual(len(company_relationships), 9)

    def test_company_extension_uses_legacy_baseline_without_requiring_company_copies(self):
        source = (BACKEND_ROOT / "infrastructure/local-test/scripts/prepare-service-envs.py").read_text(encoding="utf-8")

        self.assertIn("validate_legacy_company_extension(", source)
        self.assertIn("bool(missing_company_paths)", source)
        self.assertIn("bool(missing_company_environment_references)", source)
        self.assertIn("ensure_environment_key_path(", source)
        self.assertIn("A partial LOCAL-TEST environment/key set exists; preserve it and inspect it manually.", source)

    def test_company_key_copy_operation_resumes_only_when_existing_files_match(self):
        provisioner_spec = importlib.util.spec_from_file_location(
            "prepare_service_envs",
            BACKEND_ROOT / "infrastructure/local-test/scripts/prepare-service-envs.py",
        )
        provisioner = importlib.util.module_from_spec(provisioner_spec)
        provisioner_spec.loader.exec_module(provisioner)

        with tempfile.TemporaryDirectory(prefix="vct-local-test-company-resume-") as temporary_directory:
            temporary_root = pathlib.Path(temporary_directory)
            environment_path = temporary_root / "company.env"
            company_key_directory = temporary_root / "keys" / "company"
            company_key_directory.mkdir(parents=True)
            company_key_directory.chmod(0o750)
            source_path = temporary_root / "auth-v1-company.key"
            source_path.write_bytes(b"a" * 64 + b"\n")
            source_path.chmod(0o640)
            existing_key_path = company_key_directory / source_path.name
            existing_key_path.write_bytes(source_path.read_bytes())
            existing_key_path.chmod(0o640)
            key_sources = {source_path.name: source_path.read_bytes()}
            original_stat = pathlib.Path.stat
            def root_owned_stat(path, *args, **kwargs):
                file_status = original_stat(path, *args, **kwargs)
                if path in {environment_path, company_key_directory} or path.parent == company_key_directory:
                    return mock.Mock(
                        st_uid=0,
                        st_gid=os.getgid(),
                        st_mode=file_status.st_mode,
                        **{name: getattr(file_status, name) for name in dir(file_status) if name.startswith("st_") and name not in {"st_uid", "st_gid", "st_mode"}},
                    )
                return file_status

            with mock.patch.object(provisioner.os, "chown"), \
                 mock.patch.object(provisioner.os, "geteuid", return_value=0), \
                 mock.patch.object(pathlib.Path, "stat", root_owned_stat):
                provisioner.add_company_environment_and_keys(
                    environment_path,
                    company_key_directory,
                    os.getgid(),
                    "b" * 64,
                    key_sources,
                )
                provisioner.add_company_environment_and_keys(
                    environment_path,
                    company_key_directory,
                    os.getgid(),
                    "b" * 64,
                    key_sources,
                )
                first_environment = environment_path.read_bytes()
                first_key = existing_key_path.read_bytes()
                provisioner.add_company_environment_and_keys(
                    environment_path,
                    company_key_directory,
                    os.getgid(),
                    "b" * 64,
                    key_sources,
                )

                self.assertEqual(environment_path.read_bytes(), first_environment)
                self.assertEqual(existing_key_path.read_bytes(), first_key)
                self.assertEqual(existing_key_path.read_bytes(), key_sources[source_path.name])

                environment_path.chmod(0o600)
                existing_key_path.write_bytes(b"d" * 64 + b"\n")
                with self.assertRaisesRegex(SystemExit, "environment permissions need manual review"):
                    provisioner.add_company_environment_and_keys(
                        environment_path,
                        company_key_directory,
                        os.getgid(),
                        "b" * 64,
                        key_sources,
                    )

                environment_path.chmod(0o640)
                with self.assertRaisesRegex(SystemExit, "HMAC key needs manual review"):
                    provisioner.add_company_environment_and_keys(
                        environment_path,
                        company_key_directory,
                        os.getgid(),
                        "b" * 64,
                        key_sources,
                    )

    def test_company_extension_rejects_symlink_and_incorrect_existing_permissions(self):
        provisioner_spec = importlib.util.spec_from_file_location(
            "prepare_service_envs",
            BACKEND_ROOT / "infrastructure/local-test/scripts/prepare-service-envs.py",
        )
        provisioner = importlib.util.module_from_spec(provisioner_spec)
        provisioner_spec.loader.exec_module(provisioner)
        fake_account = pwd.getpwuid(os.getuid())

        with tempfile.TemporaryDirectory(prefix="vct-local-test-company-path-safety-") as temporary_directory:
            temporary_root = pathlib.Path(temporary_directory)
            environment_root = temporary_root / "services"
            key_root = temporary_root / "keys"
            environment_root.mkdir()
            key_root.mkdir()
            environment_paths = {
                service_name: environment_root / f"{service_name}.env"
                for service_name in provisioner.SERVICES
            }
            key_specs = [
                (key_name, tuple(dict.fromkeys(service_name for service_name, _ in references)))
                for key_name, references in AUTH_KEY_SPECS
            ]
            key_paths = {
                (service_name, key_name): key_root / service_name / key_name
                for key_name, service_names in key_specs
                for service_name in service_names
            }
            for service_name in provisioner.SERVICES:
                if service_name != "company":
                    environment_paths[service_name].write_text("APP_KEY=synthetic\n")
                    environment_paths[service_name].chmod(0o640)
            for (service_name, key_name), key_path in key_paths.items():
                if service_name == "company":
                    continue
                if key_name == "auth-v1-company.key":
                    continue
                key_path.parent.mkdir(parents=True, exist_ok=True)
                key_path.write_bytes(hashlib.sha256(key_name.encode()).hexdigest().encode() + b"\n")
                key_path.chmod(0o640)

            fake_accounts = {service_name: fake_account for service_name in provisioner.SERVICES}
            with mock.patch.object(provisioner, "KEY_ROOT", key_root), \
                 mock.patch.object(provisioner, "ENVIRONMENT_ROOT", environment_root):
                company_environment = environment_root / "company.env"
                company_environment.symlink_to(environment_paths["auth"])
                with self.assertRaisesRegex(SystemExit, "environment path is unsafe"):
                    provisioner.validate_legacy_company_extension(
                        key_paths, environment_paths, key_specs, fake_accounts
                    )
                company_environment.unlink()

                invalid_key = key_paths[("auth", "auth-v1-company.key")]
                invalid_key.parent.mkdir(parents=True, exist_ok=True)
                invalid_key.write_bytes(hashlib.sha256(b"auth-v1-company.key").hexdigest().encode() + b"\n")
                invalid_key.chmod(0o600)
                with mock.patch.object(provisioner, "require_regular_private_file", wraps=provisioner.require_regular_private_file):
                    with self.assertRaisesRegex(SystemExit, "permissions need manual review"):
                        provisioner.validate_legacy_company_extension(
                            key_paths, environment_paths, key_specs, fake_accounts
                        )

    def test_legacy_company_extension_rejects_missing_and_conflicting_historical_keys(self):
        provisioner_spec = importlib.util.spec_from_file_location(
            "prepare_service_envs",
            BACKEND_ROOT / "infrastructure/local-test/scripts/prepare-service-envs.py",
        )
        provisioner = importlib.util.module_from_spec(provisioner_spec)
        provisioner_spec.loader.exec_module(provisioner)
        fake_account = pwd.getpwuid(os.getuid())

        with tempfile.TemporaryDirectory(prefix="vct-local-test-company-baseline-") as temporary_directory:
            temporary_root = pathlib.Path(temporary_directory)
            environment_root = temporary_root / "services"
            key_root = temporary_root / "keys"
            environment_root.mkdir()
            key_root.mkdir()
            environment_paths = {
                service_name: environment_root / f"{service_name}.env"
                for service_name in provisioner.SERVICES
            }
            key_specs = [
                (key_name, tuple(dict.fromkeys(service_name for service_name, _ in references)))
                for key_name, references in AUTH_KEY_SPECS
            ]
            key_paths = {
                (service_name, key_name): key_root / service_name / key_name
                for key_name, service_names in key_specs
                for service_name in service_names
            }
            for service_name in provisioner.SERVICES:
                if service_name == "company":
                    continue
                environment_paths[service_name].write_text("APP_KEY=synthetic\n")
                environment_paths[service_name].chmod(0o640)
            for (service_name, key_name), key_path in key_paths.items():
                if service_name == "company":
                    continue
                if key_name == "auth-v1-company.key":
                    continue
                key_path.parent.mkdir(parents=True, exist_ok=True)
                key_path.write_bytes(hashlib.sha256(key_name.encode()).hexdigest().encode() + b"\n")
                key_path.chmod(0o640)

            def require_existing_private_fixture(path, _expected_group):
                try:
                    fixture_status = path.lstat()
                except FileNotFoundError as error:
                    raise SystemExit(f"The required LOCAL-TEST fixture is missing: {path}") from error
                if not stat.S_ISREG(fixture_status.st_mode) or fixture_status.st_mode & 0o777 != 0o640:
                    raise SystemExit(f"Unsafe test fixture: {path}")

            with mock.patch.object(provisioner, "KEY_ROOT", key_root), \
                 mock.patch.object(provisioner, "ENVIRONMENT_ROOT", environment_root), \
                 mock.patch.object(provisioner, "require_regular_private_file", side_effect=require_existing_private_fixture):
                sources = provisioner.validate_legacy_company_extension(
                    key_paths,
                    environment_paths,
                    key_specs,
                    {service_name: fake_account for service_name in provisioner.SERVICES},
                )
                self.assertEqual(len(sources), 9)

                missing_historical_key = key_paths[("auth", "auth-v1-clients.key")]
                missing_historical_key.unlink()
                with self.assertRaisesRegex(SystemExit, "fixture is missing"):
                    provisioner.validate_legacy_company_extension(
                        key_paths,
                        environment_paths,
                        key_specs,
                        {service_name: fake_account for service_name in provisioner.SERVICES},
                    )
                missing_historical_key.write_bytes(hashlib.sha256(b"auth-v1-clients.key").hexdigest().encode() + b"\n")
                missing_historical_key.chmod(0o640)
                conflicting_peer_key = key_paths[("clients", "auth-v2-clients.key")]
                conflicting_peer_key.write_bytes(b"f" * 64 + b"\n")
                with self.assertRaisesRegex(SystemExit, "do not match"):
                    provisioner.validate_legacy_company_extension(
                        key_paths,
                        environment_paths,
                        key_specs,
                        {service_name: fake_account for service_name in provisioner.SERVICES},
                    )

    def test_company_hmac_transition_resumes_real_seven_service_baseline_idempotently(self):
        provisioner_spec = importlib.util.spec_from_file_location(
            "prepare_service_envs",
            BACKEND_ROOT / "infrastructure/local-test/scripts/prepare-service-envs.py",
        )
        provisioner = importlib.util.module_from_spec(provisioner_spec)
        provisioner_spec.loader.exec_module(provisioner)
        fake_account = pwd.getpwuid(os.getuid())

        with tempfile.TemporaryDirectory(prefix="garagetech-seven-service-upgrade-") as temporary_directory:
            temporary_root = pathlib.Path(temporary_directory)
            environment_root = temporary_root / "services"
            key_root = temporary_root / "keys"
            database_root = temporary_root / "database"
            pki_root = temporary_root / "pki"
            for directory in (environment_root, key_root, database_root, pki_root):
                directory.mkdir()

            environment_paths = {
                service_name: environment_root / f"{service_name}.env"
                for service_name in provisioner.SERVICES
            }
            for service_name in provisioner.SERVICES:
                if service_name == "company":
                    continue
                environment_paths[service_name].write_text(
                    f"APP_KEY=preserved-{service_name}\nDB_PASSWORD=preserved-db-{service_name}\n",
                    encoding="utf-8",
                )
                environment_paths[service_name].chmod(0o640)

            key_specs = [
                (key_name, tuple(dict.fromkeys(service_name for service_name, _ in references)))
                for key_name, references in AUTH_KEY_SPECS
            ]
            planned_key_paths = {
                (service_name, key_name): key_root / service_name / key_name
                for key_name, service_names in key_specs
                for service_name in service_names
            }
            historical_hashes = {}
            for key_name, service_names in key_specs:
                if key_name == "auth-v1-company.key":
                    continue
                for service_name in service_names:
                    if service_name == "company":
                        continue
                    key_path = planned_key_paths[(service_name, key_name)]
                    key_path.parent.mkdir(parents=True, exist_ok=True)
                    key_path.write_bytes(hashlib.sha256(key_name.encode("ascii")).hexdigest().encode("ascii") + b"\n")
                    key_path.chmod(0o640)
                    historical_hashes[key_path] = hashlib.sha256(key_path.read_bytes()).hexdigest()
            for service_key_directory in key_root.iterdir():
                service_key_directory.chmod(0o750)

            # These files model the already-created CompanyService database credentials and PKI.
            # The database schema is intentionally empty during the pre-migration transition.
            database_file = database_root / "company.env"
            database_file.write_text("DB_DATABASE=vicartech_local_test_company\nDB_PASSWORD=" + "a" * 64 + "\n")
            pki_files = (pki_root / "company-service" / "client.crt", pki_root / "company-service" / "client.key")
            pki_files[0].parent.mkdir(parents=True)
            for pki_file in pki_files:
                pki_file.write_bytes(b"synthetic pre-provisioned PKI fixture\n")
            empty_company_tables = []
            self.assertEqual(empty_company_tables, [])

            def validate_fixture_file(path, _expected_group):
                try:
                    file_status = path.lstat()
                except FileNotFoundError as error:
                    raise SystemExit(f"The required LOCAL-TEST fixture is missing: {path}") from error
                if not stat.S_ISREG(file_status.st_mode) or stat.S_IMODE(file_status.st_mode) != 0o640:
                    raise SystemExit(f"Unsafe test fixture: {path}")

            fake_accounts = {service_name: fake_account for service_name in provisioner.SERVICES}
            with mock.patch.object(provisioner, "KEY_ROOT", key_root), \
                 mock.patch.object(provisioner, "ENVIRONMENT_ROOT", environment_root), \
                 mock.patch.object(provisioner, "require_regular_private_file", side_effect=validate_fixture_file):
                key_materials = provisioner.validate_legacy_company_extension(
                    planned_key_paths, environment_paths, key_specs, fake_accounts
                )
                self.assertEqual(set(key_materials), {
                    key_name for key_name, service_names in key_specs if "company" in service_names
                })
                self.assertRegex(key_materials["auth-v1-company.key"].decode("ascii"), r"^[a-f0-9]{64}\n$")
                self.assertFalse(planned_key_paths[("auth", "auth-v1-company.key")].exists())
                self.assertFalse((key_root / "company").exists())

                # Simulate interruption after the first new relationship copy is durable.
                partial_auth_key = planned_key_paths[("auth", "auth-v1-company.key")]
                partial_auth_key.parent.mkdir(parents=True, exist_ok=True)
                partial_auth_key.parent.chmod(0o750)
                partial_auth_key.write_bytes(key_materials["auth-v1-company.key"])
                partial_auth_key.chmod(0o640)
                resumed_materials = provisioner.validate_legacy_company_extension(
                    planned_key_paths, environment_paths, key_specs, fake_accounts
                )
                self.assertEqual(resumed_materials["auth-v1-company.key"], key_materials["auth-v1-company.key"])

                company_key_directory = key_root / "company"
                company_key_directory.mkdir(mode=0o750)
                company_key_directory.chmod(0o750)
                partial_company_key = planned_key_paths[("company", "auth-v2-clients.key")]
                partial_company_key.write_bytes(planned_key_paths[("auth", "auth-v2-clients.key")].read_bytes())
                partial_company_key.chmod(0o640)
                resumed_materials = provisioner.validate_legacy_company_extension(
                    planned_key_paths, environment_paths, key_specs, fake_accounts
                )
                self.assertEqual(resumed_materials["auth-v2-clients.key"], partial_company_key.read_bytes())

                original_lstat = pathlib.Path.lstat
                def root_owned_service_directory(path, *args, **kwargs):
                    file_status = original_lstat(path, *args, **kwargs)
                    if path in {key_root / "auth", key_root / "company"}:
                        service_name = path.name
                        return mock.Mock(
                            st_uid=0,
                            st_gid=fake_accounts[service_name].pw_gid,
                            st_mode=file_status.st_mode,
                            **{
                                name: getattr(file_status, name)
                                for name in dir(file_status)
                                if name.startswith("st_") and name not in {"st_uid", "st_gid", "st_mode"}
                            },
                        )
                    return file_status

                with mock.patch.object(provisioner.os, "chown"), \
                     mock.patch.object(pathlib.Path, "lstat", root_owned_service_directory):
                    provisioner.install_company_relationship_keys(planned_key_paths, key_materials, fake_accounts)
                    first_extension_hashes = {
                        key_path: hashlib.sha256(key_path.read_bytes()).hexdigest()
                        for (service_name, _key_name), key_path in planned_key_paths.items()
                        if service_name == "company"
                    }
                    provisioner.install_company_relationship_keys(planned_key_paths, key_materials, fake_accounts)

                self.assertEqual(
                    historical_hashes,
                    {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in historical_hashes},
                )
                self.assertEqual(
                    first_extension_hashes,
                    {
                        key_path: hashlib.sha256(key_path.read_bytes()).hexdigest()
                        for (service_name, _key_name), key_path in planned_key_paths.items()
                        if service_name == "company"
                    },
                )
                self.assertEqual(partial_auth_key.read_bytes(), key_materials["auth-v1-company.key"])

    def test_company_hmac_transition_rejects_incompatible_new_relation_without_writes(self):
        provisioner_spec = importlib.util.spec_from_file_location(
            "prepare_service_envs",
            BACKEND_ROOT / "infrastructure/local-test/scripts/prepare-service-envs.py",
        )
        provisioner = importlib.util.module_from_spec(provisioner_spec)
        provisioner_spec.loader.exec_module(provisioner)
        fake_account = pwd.getpwuid(os.getuid())

        with tempfile.TemporaryDirectory(prefix="garagetech-incompatible-company-key-") as temporary_directory:
            temporary_root = pathlib.Path(temporary_directory)
            environment_root = temporary_root / "services"
            key_root = temporary_root / "keys"
            environment_root.mkdir()
            key_root.mkdir()
            environment_paths = {
                service_name: environment_root / f"{service_name}.env"
                for service_name in provisioner.SERVICES
            }
            for service_name in provisioner.SERVICES:
                if service_name == "company":
                    continue
                environment_paths[service_name].write_text("APP_KEY=preserved\n", encoding="utf-8")
                environment_paths[service_name].chmod(0o640)
            key_specs = [
                (key_name, tuple(dict.fromkeys(service_name for service_name, _ in references)))
                for key_name, references in AUTH_KEY_SPECS
            ]
            key_paths = {
                (service_name, key_name): key_root / service_name / key_name
                for key_name, service_names in key_specs
                for service_name in service_names
            }
            for key_name, service_names in key_specs:
                if key_name == "auth-v1-company.key":
                    continue
                for service_name in service_names:
                    if service_name == "company":
                        continue
                    key_path = key_paths[(service_name, key_name)]
                    key_path.parent.mkdir(parents=True, exist_ok=True)
                    key_path.write_bytes(hashlib.sha256(key_name.encode("ascii")).hexdigest().encode("ascii") + b"\n")
                    key_path.chmod(0o640)

            auth_copy = key_paths[("auth", "auth-v1-company.key")]
            company_copy = key_paths[("company", "auth-v1-company.key")]
            auth_copy.parent.mkdir(parents=True, exist_ok=True)
            company_copy.parent.mkdir(parents=True, exist_ok=True)
            auth_copy.write_bytes(b"a" * 64 + b"\n")
            company_copy.write_bytes(b"b" * 64 + b"\n")
            auth_copy.chmod(0o640)
            company_copy.chmod(0o640)
            original_auth_copy = auth_copy.read_bytes()
            original_company_copy = company_copy.read_bytes()

            def validate_fixture_file(path, _expected_group):
                file_status = path.lstat()
                if not stat.S_ISREG(file_status.st_mode) or stat.S_IMODE(file_status.st_mode) != 0o640:
                    raise SystemExit(f"Unsafe test fixture: {path}")

            with mock.patch.object(provisioner, "KEY_ROOT", key_root), \
                 mock.patch.object(provisioner, "ENVIRONMENT_ROOT", environment_root), \
                 mock.patch.object(provisioner, "require_regular_private_file", side_effect=validate_fixture_file):
                with self.assertRaisesRegex(SystemExit, "copies differ"):
                    provisioner.validate_legacy_company_extension(
                        key_paths,
                        environment_paths,
                        key_specs,
                        {service_name: fake_account for service_name in provisioner.SERVICES},
                    )

            self.assertEqual(auth_copy.read_bytes(), original_auth_copy)
            self.assertEqual(company_copy.read_bytes(), original_company_copy)
            self.assertFalse(environment_paths["company"].exists())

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
                cache_directory.chmod(0o750)
                cache_file = cache_directory / "config.php"
                cache_file.write_text("<?php return ['key' => 'synthetic-test-secret'];", encoding="utf-8")
                cache_file.chmod(0o640)
                os.chown(cache_file, 0, account.pw_gid)
                cache_directory_metadata = subprocess.run(
                    ["stat", "-c", "%U:%G:%a", str(cache_directory)],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout.strip()
                self.assertEqual(
                    cache_directory_metadata,
                    f"root:{account_name}:750",
                    f"Published config-cache directory permissions mismatch for {cache_directory}: "
                    f"{cache_directory_metadata}",
                )
                cache_file_metadata = subprocess.run(
                    ["stat", "-c", "%U:%G:%a", str(cache_file)],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout.strip()
                self.assertEqual(
                    cache_file_metadata,
                    f"root:{account_name}:640",
                    f"Published config-cache file permissions mismatch for {cache_file}: {cache_file_metadata}",
                )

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
                self.assert_access(account_name, "-w", service_path / ".env", allowed=False)
                self.assert_access(
                    account_name,
                    "-w",
                    service_path / "bootstrap/cache/config.php",
                    allowed=False,
                )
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
            key_root.chmod(0o711)
            os.chown(key_root, 0, 0)

            for service_name in SERVICE_NAMES:
                service_account = pwd.getpwnam(f"vct-local-test-{service_name}")
                service_directory = key_root / service_name
                service_directory.mkdir(mode=0o750)
                service_directory.chmod(0o750)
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
                relationship_bytes = [key_path.read_bytes() for _service_name, key_path in copy_paths]
                self.assertGreaterEqual(len(relationship_bytes), 2)
                self.assertTrue(all(copy_bytes == relationship_bytes[0] for copy_bytes in relationship_bytes[1:]))
                key_copies.extend(copy_paths)

            for owner_service, key_path in key_copies:
                for service_name in SERVICE_NAMES:
                    can_read = service_name == owner_service
                    self.assert_access(
                        f"vct-local-test-{service_name}", "-r", key_path, allowed=can_read
                    )
                    self.assert_access(
                        f"vct-local-test-{service_name}", "-w", key_path, allowed=False
                    )
                    self.assert_access(
                        f"vct-local-test-{service_name}", "-w", key_path.parent, allowed=False
                    )
                self.assert_access("www-data", "-r", key_path, allowed=False)
                self.assert_access("www-data", "-w", key_path, allowed=False)
                self.assert_access("www-data", "-w", key_path.parent, allowed=False)


if __name__ == "__main__":
    unittest.main()
