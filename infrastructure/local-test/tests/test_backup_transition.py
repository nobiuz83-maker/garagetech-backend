import importlib.util
import io
import json
import pathlib
import sys
import tarfile
import tempfile
import unittest


BACKUP_VALIDATOR_PATH = pathlib.Path(__file__).resolve().parents[1] / "scripts/validate_local_test_backup.py"
VALIDATOR_SPEC = importlib.util.spec_from_file_location("validate_local_test_backup", BACKUP_VALIDATOR_PATH)
BACKUP_VALIDATOR = importlib.util.module_from_spec(VALIDATOR_SPEC)
sys.modules[VALIDATOR_SPEC.name] = BACKUP_VALIDATOR
VALIDATOR_SPEC.loader.exec_module(BACKUP_VALIDATOR)


class BackupTransitionValidationTest(unittest.TestCase):
    def create_nested_archive(self, file_paths):
        nested_archive_buffer = io.BytesIO()
        with tarfile.open(fileobj=nested_archive_buffer, mode="w:gz") as archive:
            for file_path in file_paths:
                archive_info = tarfile.TarInfo(file_path)
                archive_info.size = 1
                archive.addfile(archive_info, io.BytesIO(b"x"))
        return nested_archive_buffer.getvalue()

    def create_backup_archive(
        self,
        directory_path,
        database_services,
        environment_services=None,
        duplicate_service=None,
        empty_services=("company",),
    ):
        if environment_services is None:
            environment_services = database_services
        archive_path = directory_path / "backup.tar.gz"
        configuration_files = [
            f"etc/vicartech-local-test/services/{service_name}.env"
            for service_name in environment_services
        ]
        payloads = {
            "manifest.json": json.dumps({"environment": "local-test"}).encode(),
            "local-test-storage.tar.gz": self.create_nested_archive(["storage/auth/.keep"]),
            "local-test-configuration.tar.gz": self.create_nested_archive(configuration_files),
        }
        with tarfile.open(archive_path, mode="w:gz") as archive:
            for directory_name in ("./", "./databases/"):
                directory_member = tarfile.TarInfo(directory_name)
                directory_member.type = tarfile.DIRTYPE
                archive.addfile(directory_member)
            for member_name, payload in payloads.items():
                member = tarfile.TarInfo(member_name)
                member.size = len(payload)
                archive.addfile(member, io.BytesIO(payload))
            services_to_write = list(database_services)
            if duplicate_service is not None:
                services_to_write.append(duplicate_service)
            for service_name in services_to_write:
                if service_name in empty_services:
                    dump = b"-- MariaDB dump 10.6\n-- Database: vicartech_local_test_company\n"
                else:
                    dump = b"-- MariaDB dump 10.6\nCREATE TABLE sample (id INT);\n"
                member = tarfile.TarInfo(f"./databases/vicartech_local_test_{service_name}.sql")
                member.size = len(dump)
                archive.addfile(member, io.BytesIO(dump))
        return archive_path

    def test_accepts_exact_historical_seven_database_backup(self):
        with tempfile.TemporaryDirectory(prefix="garage-backup-seven-") as temporary_directory:
            backup_path = self.create_backup_archive(
                pathlib.Path(temporary_directory), BACKUP_VALIDATOR.LEGACY_SERVICES
            )

            inventory = BACKUP_VALIDATOR.validate_backup_archive(backup_path, "historical")

            self.assertEqual(inventory.service_names, tuple(sorted(BACKUP_VALIDATOR.LEGACY_SERVICES)))

    def test_accepts_exact_eight_database_backup_as_complete(self):
        with tempfile.TemporaryDirectory(prefix="garage-backup-eight-") as temporary_directory:
            backup_path = self.create_backup_archive(
                pathlib.Path(temporary_directory), BACKUP_VALIDATOR.CURRENT_SERVICES
            )

            inventory = BACKUP_VALIDATOR.validate_backup_archive(backup_path, "complete")

            self.assertEqual(inventory.service_names, tuple(sorted(BACKUP_VALIDATOR.CURRENT_SERVICES)))

    def test_rejects_seven_database_backup_when_complete_set_is_required(self):
        with tempfile.TemporaryDirectory(prefix="garage-backup-incomplete-") as temporary_directory:
            backup_path = self.create_backup_archive(
                pathlib.Path(temporary_directory), BACKUP_VALIDATOR.LEGACY_SERVICES
            )

            with self.assertRaisesRegex(ValueError, "all eight exact"):
                BACKUP_VALIDATOR.validate_backup_archive(backup_path, "complete")

    def test_rejects_missing_middle_service_even_when_database_count_is_seven(self):
        database_services = tuple(
            service_name
            for service_name in BACKUP_VALIDATOR.LEGACY_SERVICES
            if service_name != "accounting"
        ) + ("company",)
        with tempfile.TemporaryDirectory(prefix="garage-backup-wrong-seven-") as temporary_directory:
            backup_path = self.create_backup_archive(pathlib.Path(temporary_directory), database_services)

            with self.assertRaisesRegex(ValueError, "exact seven- or eight-service"):
                BACKUP_VALIDATOR.validate_backup_archive(backup_path, "historical")

    def test_rejects_unknown_database_even_when_count_is_eight(self):
        database_services = BACKUP_VALIDATOR.LEGACY_SERVICES + ("unknown",)
        with tempfile.TemporaryDirectory(prefix="garage-backup-unknown-") as temporary_directory:
            backup_path = self.create_backup_archive(pathlib.Path(temporary_directory), database_services)

            with self.assertRaisesRegex(ValueError, "exact seven- or eight-service"):
                BACKUP_VALIDATOR.validate_backup_archive(backup_path, "historical")

    def test_rejects_duplicate_database_dump(self):
        with tempfile.TemporaryDirectory(prefix="garage-backup-duplicate-") as temporary_directory:
            backup_path = self.create_backup_archive(
                pathlib.Path(temporary_directory),
                BACKUP_VALIDATOR.LEGACY_SERVICES,
                duplicate_service="auth",
            )

            with self.assertRaisesRegex(ValueError, "duplicate archive paths"):
                BACKUP_VALIDATOR.validate_backup_archive(backup_path, "historical")

    def test_rejects_unsafe_nested_configuration_path(self):
        with tempfile.TemporaryDirectory(prefix="garage-backup-traversal-") as temporary_directory:
            backup_path = pathlib.Path(temporary_directory) / "backup.tar.gz"
            payloads = {
                "manifest.json": json.dumps({"environment": "local-test"}).encode(),
                "local-test-storage.tar.gz": self.create_nested_archive(["storage/auth/.keep"]),
                "local-test-configuration.tar.gz": self.create_nested_archive(
                    ["etc/vicartech-local-test/services/../auth.env"]
                ),
            }
            with tarfile.open(backup_path, mode="w:gz") as archive:
                for directory_name in ("./", "./databases/"):
                    directory_member = tarfile.TarInfo(directory_name)
                    directory_member.type = tarfile.DIRTYPE
                    archive.addfile(directory_member)
                for member_name, payload in payloads.items():
                    member = tarfile.TarInfo(member_name)
                    member.size = len(payload)
                    archive.addfile(member, io.BytesIO(payload))
                for service_name in BACKUP_VALIDATOR.LEGACY_SERVICES:
                    dump = b"-- MariaDB dump 10.6\nCREATE TABLE sample (id INT);\n"
                    member = tarfile.TarInfo(f"./databases/vicartech_local_test_{service_name}.sql")
                    member.size = len(dump)
                    archive.addfile(member, io.BytesIO(dump))

            with self.assertRaisesRegex(ValueError, "unsafe archive path"):
                BACKUP_VALIDATOR.validate_backup_archive(backup_path, "historical")


    def test_rejects_duplicate_nested_configuration_paths(self):
        with tempfile.TemporaryDirectory(prefix="garage-backup-duplicate-config-") as temporary_directory:
            backup_path = self.create_backup_archive(
                pathlib.Path(temporary_directory),
                BACKUP_VALIDATOR.LEGACY_SERVICES,
                environment_services=BACKUP_VALIDATOR.LEGACY_SERVICES + ("auth",),
            )

            with self.assertRaisesRegex(ValueError, "duplicate archive paths"):
                BACKUP_VALIDATOR.validate_backup_archive(backup_path, "historical")

    def test_restore_rehearsal_uses_validated_database_inventory_and_checksum(self):
        restore_script = (BACKUP_VALIDATOR_PATH.parent / "restore-rehearsal-local.sh").read_text()

        self.assertIn('sha256sum --check --status', restore_script)
        self.assertIn('--mode historical --print-databases', restore_script)
        self.assertIn('done < "$temporary_directory/database-names.txt"', restore_script)
        self.assertNotIn('for service_name in auth clients appointments interventions inventory billing accounting company', restore_script)


    def test_rejects_unexpected_top_level_backup_payload(self):
        with tempfile.TemporaryDirectory(prefix="garage-backup-extra-payload-") as temporary_directory:
            backup_path = self.create_backup_archive(
                pathlib.Path(temporary_directory), BACKUP_VALIDATOR.LEGACY_SERVICES
            )
            rewritten_path = pathlib.Path(temporary_directory) / "rewritten.tar.gz"
            with tarfile.open(backup_path, "r:gz") as source_archive, tarfile.open(rewritten_path, "w:gz") as target_archive:
                for member in source_archive.getmembers():
                    payload = source_archive.extractfile(member) if member.isfile() else None
                    target_archive.addfile(member, payload)
                unexpected_payload = b"unexpected"
                unexpected_member = tarfile.TarInfo("unreviewed.txt")
                unexpected_member.size = len(unexpected_payload)
                target_archive.addfile(unexpected_member, io.BytesIO(unexpected_payload))

            with self.assertRaisesRegex(ValueError, "unexpected top-level"):
                BACKUP_VALIDATOR.validate_backup_archive(rewritten_path, "historical")


    def test_accepts_backup_local_tar_layout_with_empty_company_database(self):
        with tempfile.TemporaryDirectory(prefix="garage-backup-local-layout-") as temporary_directory:
            backup_path = self.create_backup_archive(
                pathlib.Path(temporary_directory), BACKUP_VALIDATOR.CURRENT_SERVICES
            )

            inventory = BACKUP_VALIDATOR.validate_backup_archive(backup_path, "complete")

            self.assertEqual(inventory.service_names, tuple(sorted(BACKUP_VALIDATOR.CURRENT_SERVICES)))
            with tarfile.open(backup_path, "r:gz") as archive:
                archive_names = {
                    member.name.removeprefix("./").rstrip("/")
                    for member in archive.getmembers()
                }
            self.assertIn(".", archive_names)
            self.assertIn("databases", archive_names)
            self.assertIn("databases/vicartech_local_test_company.sql", archive_names)

    def test_restore_allows_empty_company_schema_but_keeps_other_services_strict(self):
        restore_script = (BACKUP_VALIDATOR_PATH.parent / "restore-rehearsal-local.sh").read_text()

        self.assertIn('if [[ "$service_name" == company && "$table_count" -eq 0 ]]; then', restore_script)
        self.assertIn('[[ "$table_count" -gt 0 ]] || fail', restore_script)


    def test_rejects_an_empty_dump_for_any_service_other_than_company(self):
        with tempfile.TemporaryDirectory(prefix="garage-backup-empty-legacy-") as temporary_directory:
            backup_path = self.create_backup_archive(
                pathlib.Path(temporary_directory),
                BACKUP_VALIDATOR.CURRENT_SERVICES,
                empty_services=("company", "auth"),
            )

            with self.assertRaisesRegex(ValueError, "Only the pre-migration CompanyService"):
                BACKUP_VALIDATOR.validate_backup_archive(backup_path, "complete")


    def test_backup_validator_rejects_symbolic_links_in_outer_archives(self):
        with tempfile.TemporaryDirectory(prefix="garage-backup-link-") as temporary_directory:
            backup_path = self.create_backup_archive(
                pathlib.Path(temporary_directory), BACKUP_VALIDATOR.LEGACY_SERVICES
            )
            rewritten_path = pathlib.Path(temporary_directory) / "linked.tar.gz"
            with tarfile.open(backup_path, "r:gz") as source_archive, tarfile.open(rewritten_path, "w:gz") as target_archive:
                for member in source_archive.getmembers():
                    payload = source_archive.extractfile(member) if member.isfile() else None
                    target_archive.addfile(member, payload)
                symbolic_link = tarfile.TarInfo("./databases/unauthorized.sql")
                symbolic_link.type = tarfile.SYMTYPE
                symbolic_link.linkname = "../outside.sql"
                target_archive.addfile(symbolic_link)

            with self.assertRaisesRegex(ValueError, "link or special archive entry"):
                BACKUP_VALIDATOR.validate_backup_archive(rewritten_path, "historical")

    def test_resume_diagnostics_and_git_path_sorting_are_preserved(self):
        resume_script = (BACKUP_VALIDATOR_PATH.parent / "resume-garagetech-local-test.sh").read_text()

        self.assertIn("status_paths=\"$(git -C \"$backend_root\" status --porcelain=v1 --untracked-files=all | sed 's/^...//' | LC_ALL=C sort)\"", resume_script)
        self.assertIn("printf '%s\\n' \"$expected_paths\" | LC_ALL=C sort", resume_script)
        self.assertIn("infrastructure/local-test/scripts/rehearse-garagetech-local-test-migrations.py", resume_script)
        self.assertIn("infrastructure/local-test/tests/test_migration_rehearsal.py", resume_script)
        self.assertIn('Rejected backup %s: SHA256 verification failed.', resume_script)
        self.assertIn('Rejected backup %s: AGE decryption failed', resume_script)
        self.assertIn('validation_output', resume_script)
        self.assertIn('no new backup was created.', resume_script)
        self.assertNotIn('scripts/backup-local.sh', resume_script)
        self.assertNotIn('create-local-databases.sh', resume_script)
        self.assertIn('No active database was modified.', resume_script)


if __name__ == "__main__":
    unittest.main()
