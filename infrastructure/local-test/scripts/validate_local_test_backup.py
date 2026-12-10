"""Validate encrypted LOCAL-TEST backup payloads for the seven-to-eight service transition."""

from __future__ import annotations

import argparse
import json
import pathlib
import tarfile
from dataclasses import dataclass
from typing import BinaryIO


LEGACY_SERVICES = (
    "auth",
    "clients",
    "appointments",
    "interventions",
    "inventory",
    "billing",
    "accounting",
)
CURRENT_SERVICES = (*LEGACY_SERVICES, "company")
REQUIRED_PAYLOADS = {
    "manifest.json",
    "local-test-storage.tar.gz",
    "local-test-configuration.tar.gz",
}


@dataclass(frozen=True)
class BackupInventory:
    service_names: tuple[str, ...]
    empty_service_names: tuple[str, ...]
    environment_service_names: tuple[str, ...]


def normalized_archive_path(member: tarfile.TarInfo) -> pathlib.PurePosixPath:
    archive_path = pathlib.PurePosixPath(member.name.removeprefix("./"))
    if archive_path.is_absolute() or ".." in archive_path.parts:
        raise ValueError("Backup contains an unsafe archive path.")
    if not (member.isfile() or member.isdir()):
        raise ValueError("Backup contains a link or special archive entry.")
    return archive_path


def read_unique_members(archive: tarfile.TarFile) -> dict[str, tarfile.TarInfo]:
    members_by_name: dict[str, tarfile.TarInfo] = {}
    for member in archive.getmembers():
        archive_path = normalized_archive_path(member)
        normalized_name = archive_path.as_posix()
        if normalized_name in members_by_name:
            raise ValueError("Backup contains duplicate archive paths.")
        members_by_name[normalized_name] = member
    return members_by_name


def validate_nested_archive(archive_bytes: bytes) -> list[pathlib.PurePosixPath]:
    import io

    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as archive:
        members_by_name = read_unique_members(archive)
        return [pathlib.PurePosixPath(name) for name in members_by_name]



def has_table_definition(header: bytes, remaining_stream: BinaryIO) -> bool:
    if b"CREATE TABLE" in header:
        return True

    overlap = b""
    while chunk := remaining_stream.read(65536):
        searchable_chunk = overlap + chunk
        if b"CREATE TABLE" in searchable_chunk:
            return True
        overlap = searchable_chunk[-len(b"CREATE TABLE") + 1 :]
    return False


def validate_backup_archive(archive_path: pathlib.Path, mode: str) -> BackupInventory:
    if mode not in {"historical", "complete"}:
        raise ValueError("Backup mode must be historical or complete.")

    with tarfile.open(archive_path, mode="r:gz") as archive:
        members = read_unique_members(archive)
        allowed_root_files = REQUIRED_PAYLOADS | {"current-release.json"}
        for member_name, member in members.items():
            member_path = pathlib.PurePosixPath(member_name)
            if not member_path.parts:
                if member.isdir():
                    continue
                raise ValueError("Backup contains an unexpected top-level entry.")
            if member_path.parts[0] == "databases":
                if len(member_path.parts) == 1 and member.isdir():
                    continue
                if len(member_path.parts) == 2 and member_path.suffix == ".sql" and member.isfile():
                    continue
                raise ValueError("Backup contains an unexpected database dump path.")
            if len(member_path.parts) != 1 or member_name not in allowed_root_files or not member.isfile():
                raise ValueError("Backup contains an unexpected top-level entry.")
        if not REQUIRED_PAYLOADS.issubset(members):
            raise ValueError("Backup is missing its manifest, storage, or configuration payload.")

        database_service_names: list[str] = []
        empty_database_services: list[str] = []
        for member_name, member in members.items():
            archive_path = pathlib.PurePosixPath(member_name)
            if not archive_path.parts or archive_path.parts[0] != "databases":
                continue
            if len(archive_path.parts) == 1 and member.isdir():
                continue
            if len(archive_path.parts) != 2 or archive_path.suffix != ".sql" or not member.isfile():
                raise ValueError("Backup contains an unexpected database dump path.")
            database_name = archive_path.stem
            expected_prefix = "vicartech_local_test_"
            if not database_name.startswith(expected_prefix):
                raise ValueError("Backup contains a database outside the LOCAL-TEST namespace.")
            database_service_names.append(database_name.removeprefix(expected_prefix))
            if member.size == 0:
                raise ValueError("Backup contains an empty database dump.")
            dump_stream = archive.extractfile(member)
            if dump_stream is None:
                raise ValueError("Backup database dump could not be read.")
            dump_header = dump_stream.read(4096)
            if not any(marker in dump_header for marker in (b"MariaDB dump", b"MySQL dump")):
                raise ValueError("Backup database dump does not contain a recognized MariaDB/MySQL dump header.")
            if not has_table_definition(dump_header, dump_stream):
                empty_database_services.append(database_name.removeprefix(expected_prefix))

        actual_services = tuple(sorted(database_service_names))
        empty_services = tuple(sorted(empty_database_services))
        if any(service_name != "company" for service_name in empty_services):
            raise ValueError("Only the pre-migration CompanyService database may have an empty dump.")
        legacy_services = tuple(sorted(LEGACY_SERVICES))
        current_services = tuple(sorted(CURRENT_SERVICES))
        if actual_services not in {legacy_services, current_services}:
            raise ValueError("Backup database names do not match the exact seven- or eight-service LOCAL-TEST set.")
        if mode == "complete" and actual_services != current_services:
            raise ValueError("A complete LOCAL-TEST backup must contain all eight exact database names.")

        manifest_stream = archive.extractfile(members["manifest.json"])
        if manifest_stream is None:
            raise ValueError("Backup manifest could not be read.")
        try:
            manifest = json.load(manifest_stream)
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise ValueError("Backup manifest is invalid.") from error
        if manifest.get("environment") != "local-test":
            raise ValueError("Backup manifest does not identify LOCAL-TEST.")

        storage_stream = archive.extractfile(members["local-test-storage.tar.gz"])
        configuration_stream = archive.extractfile(members["local-test-configuration.tar.gz"])
        if storage_stream is None or configuration_stream is None:
            raise ValueError("Backup storage or configuration archive could not be read.")
        validate_nested_archive(storage_stream.read())
        configuration_paths = validate_nested_archive(configuration_stream.read())

    environment_service_names = tuple(
        sorted(
            path.stem
            for path in configuration_paths
            if len(path.parts) == 4
            and path.parts[:3] == ("etc", "vicartech-local-test", "services")
            and path.suffix == ".env"
        )
    )
    legacy_environment_names = tuple(sorted(LEGACY_SERVICES))
    current_environment_names = tuple(sorted(CURRENT_SERVICES))
    if environment_service_names not in {legacy_environment_names, current_environment_names}:
        raise ValueError("Backup configuration does not contain exactly the seven or eight known service environments.")

    return BackupInventory(
        service_names=actual_services,
        empty_service_names=empty_services,
        environment_service_names=environment_service_names,
    )


def main() -> None:
    argument_parser = argparse.ArgumentParser()
    argument_parser.add_argument("archive", type=pathlib.Path)
    argument_parser.add_argument("--mode", choices=("historical", "complete"), required=True)
    argument_parser.add_argument("--print-databases", action="store_true")
    arguments = argument_parser.parse_args()

    try:
        inventory = validate_backup_archive(arguments.archive, arguments.mode)
    except (OSError, tarfile.TarError, ValueError) as error:
        raise SystemExit(f"LOCAL-TEST backup validation failed: {error}") from None

    if arguments.print_databases:
        for service_name in inventory.service_names:
            print(f"vicartech_local_test_{service_name}")
    else:
        print(
            f"Validated {len(inventory.service_names)} exact database names and "
            f"{len(inventory.environment_service_names)} service environments."
        )


if __name__ == "__main__":
    main()
