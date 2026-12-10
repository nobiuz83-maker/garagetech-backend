import os
import pathlib
import pwd
import shutil
import subprocess
import tempfile
import unittest


BACKEND_ROOT = pathlib.Path(__file__).resolve().parents[3]
INSTALL_CONFIGS_SCRIPT = BACKEND_ROOT / "infrastructure/local-test/scripts/install-configs.sh"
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


class InstallConfigsIdempotencyTest(unittest.TestCase):
    def test_repeated_nginx_config_install_preserves_existing_parent_modes(self):
        with tempfile.TemporaryDirectory(prefix="vct-local-test-config-idempotency-") as temporary_directory:
            temporary_root = pathlib.Path(temporary_directory)
            etc_directory = temporary_root / "etc"
            configuration_root = etc_directory / "vicartech-local-test"
            sites_directory = configuration_root / "sites"
            systemd_directory = temporary_root / "etc/systemd/system"
            source_directory = temporary_root / "source"
            etc_directory.mkdir()
            configuration_root.mkdir()
            sites_directory.mkdir()
            systemd_directory.mkdir(parents=True)
            source_directory.mkdir()
            etc_directory.chmod(0o711)
            configuration_root.chmod(0o711)
            sites_directory.chmod(0o750)
            systemd_directory.chmod(0o755)

            configuration_targets = (
                ("nginx.conf", configuration_root / "nginx.conf", "0640"),
                ("gateway.conf", sites_directory / "00-gateway.conf", "0640"),
                ("clients.conf", sites_directory / "clients.conf", "0640"),
                ("fastcgi.conf", configuration_root / "fastcgi-laravel.conf", "0640"),
                ("nginx.service", systemd_directory / "vicartech-local-test-nginx.service", "0644"),
            )

            for source_name, target_path, _target_mode in configuration_targets:
                source_file = source_directory / source_name
                source_file.write_text(f"synthetic {source_name}\n", encoding="utf-8")
                target_path.write_text(source_file.read_text(encoding="utf-8"), encoding="utf-8")

            install_calls = "\n".join(
                f'install_immutable_file "$2/{source_name}" "$3/{target_relative}" {target_mode}'
                for source_name, target_path, target_mode in configuration_targets
                for target_relative in (str(target_path.relative_to(temporary_root)),)
            )
            shell_program = (
                'source "$1"\n'
                f'{install_calls}\n'
                f'{install_calls}\n'
            )
            subprocess.run(
                [
                    "bash",
                    "-c",
                    shell_program,
                    "bash",
                    str(INSTALL_CONFIGS_SCRIPT),
                    str(source_directory),
                    str(temporary_root),
                ],
                check=True,
                capture_output=True,
                text=True,
            )

            self.assertEqual(etc_directory.stat().st_mode & 0o777, 0o711)
            self.assertEqual(configuration_root.stat().st_mode & 0o777, 0o711)
            self.assertEqual(sites_directory.stat().st_mode & 0o777, 0o750)
            self.assertEqual(systemd_directory.stat().st_mode & 0o777, 0o755)


@unittest.skipUnless(os.geteuid() == 0, "The LOCAL-TEST identity access regression requires root.")
class InstallConfigsIdentityAccessTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        required_commands = ("runuser", "getfacl", "namei")
        if any(shutil.which(command) is None for command in required_commands):
            raise unittest.SkipTest("runuser and ACL diagnostics are required.")
        for service_name in SERVICE_NAMES:
            try:
                pwd.getpwnam(f"vct-local-test-{service_name}")
            except KeyError as error:
                raise unittest.SkipTest(f"The LOCAL-TEST account is missing: {service_name}") from error
        try:
            pwd.getpwnam("www-data")
        except KeyError as error:
            raise unittest.SkipTest("The www-data account is missing.") from error

    def run_as(self, account_name, *command):
        return subprocess.run(
            ["runuser", "-u", account_name, "--", *map(str, command)],
            check=False,
            capture_output=True,
            text=True,
        )

    def assert_access(self, account_name, access_mode, path, allowed):
        result = self.run_as(account_name, "test", access_mode, path)
        actual_access = result.returncode == 0
        if actual_access != allowed:
            diagnostic = subprocess.run(
                ["namei", "-l", str(path)], check=False, capture_output=True, text=True
            ).stdout
            acl = subprocess.run(
                ["getfacl", "-p", str(path)], check=False, capture_output=True, text=True
            ).stdout
            self.fail(
                f"{account_name} test {access_mode} {path}: expected allowed={allowed}, "
                f"got {actual_access}.\n{result.stderr}{diagnostic}{acl}"
            )

    def test_repeated_install_keeps_service_environment_access_isolated(self):
        with tempfile.TemporaryDirectory(prefix="vct-local-test-config-access-") as temporary_directory:
            temporary_root = pathlib.Path(temporary_directory)
            etc_directory = temporary_root / "etc"
            configuration_root = etc_directory / "vicartech-local-test"
            services_directory = configuration_root / "services"
            sites_directory = configuration_root / "sites"
            systemd_directory = temporary_root / "etc/systemd/system"
            source_directory = temporary_root / "source"
            for directory in (services_directory, sites_directory, systemd_directory, source_directory):
                directory.mkdir(parents=True, exist_ok=True)
            os.chown(temporary_root, 0, 0)
            temporary_root.chmod(0o711)
            os.chown(etc_directory, 0, 0)
            etc_directory.chmod(0o711)
            os.chown(configuration_root, 0, 0)
            configuration_root.chmod(0o711)
            os.chown(services_directory, 0, 0)
            services_directory.chmod(0o711)
            os.chown(sites_directory, 0, 0)
            sites_directory.chmod(0o750)
            os.chown(systemd_directory, 0, 0)
            systemd_directory.chmod(0o755)

            for service_name in SERVICE_NAMES:
                account = pwd.getpwnam(f"vct-local-test-{service_name}")
                environment_file = services_directory / f"{service_name}.env"
                environment_file.write_text("APP_KEY=synthetic-test-only\n", encoding="utf-8")
                environment_file.chmod(0o640)
                os.chown(environment_file, 0, account.pw_gid)

            configuration_targets = (
                ("nginx.conf", "etc/vicartech-local-test/nginx.conf", "0640"),
                ("gateway.conf", "etc/vicartech-local-test/sites/00-gateway.conf", "0640"),
                ("clients.conf", "etc/vicartech-local-test/sites/clients.conf", "0640"),
                ("fastcgi.conf", "etc/vicartech-local-test/fastcgi-laravel.conf", "0640"),
                ("nginx.service", "etc/systemd/system/vicartech-local-test-nginx.service", "0644"),
            )
            install_commands = []
            for source_name, target_relative, target_mode in configuration_targets:
                source_file = source_directory / source_name
                source_file.write_text(f"synthetic {source_name}\n", encoding="utf-8")
                install_commands.append(
                    f'install_immutable_file "$2/{source_name}" "$3/{target_relative}" {target_mode}'
                )
            shell_program = (
                'source "$1"\n'
                + "\n".join(install_commands)
                + "\n"
                + "\n".join(install_commands)
                + "\n"
            )
            subprocess.run(
                [
                    "bash",
                    "-c",
                    shell_program,
                    "bash",
                    str(INSTALL_CONFIGS_SCRIPT),
                    str(source_directory),
                    str(temporary_root),
                ],
                check=True,
                capture_output=True,
                text=True,
            )

            self.assertEqual(etc_directory.stat().st_mode & 0o777, 0o711)
            self.assertEqual(configuration_root.stat().st_mode & 0o777, 0o711)
            self.assertEqual(services_directory.stat().st_mode & 0o777, 0o711)
            for service_name in SERVICE_NAMES:
                account_name = f"vct-local-test-{service_name}"
                own_environment = services_directory / f"{service_name}.env"
                self.assert_access(account_name, "-r", own_environment, allowed=True)
                self.assert_access("www-data", "-r", own_environment, allowed=False)
                for other_service_name in SERVICE_NAMES:
                    if other_service_name != service_name:
                        other_environment = services_directory / f"{other_service_name}.env"
                        self.assert_access(account_name, "-r", other_environment, allowed=False)


if __name__ == "__main__":
    unittest.main()
