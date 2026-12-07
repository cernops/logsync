"""Destination confinement and replacement races."""

import os
from pathlib import Path

from logsync.destination import DestinationPrefix, DestinationValidation, UserDirSharding
from logsync.sync import sync_user
from tests.pytests.support import encoded_source_file


def test_syncs_files_to_different_destination_prefix_styles(tmp_path: Path) -> None:
    """Sync separate source files to directory and username-prefixed destinations."""
    source = tmp_path / "source"
    primary_user_dir = tmp_path / "primary" / "alice"
    archive_user_dir = tmp_path / "archive" / "u-alice"
    source.mkdir()
    primary_user_dir.mkdir(parents=True)
    archive_user_dir.mkdir(parents=True)
    encoded_source_file(source, primary_user_dir / "current.log").write_bytes(b"current...\n")
    encoded_source_file(source, archive_user_dir / "history.log").write_bytes(b"history...\n")

    stats = sync_user(
        str(source),
        [DestinationPrefix(str(tmp_path / "primary") + "/"), DestinationPrefix(str(tmp_path / "archive") + "/u-")],
        "alice",
        owner_uid=os.getuid(),
        owner_gid=os.getgid(),
    )

    assert stats.errors == 0
    assert (primary_user_dir / "current.log").read_bytes() == b"current...\n"
    assert (archive_user_dir / "history.log").read_bytes() == b"history...\n"


def test_validates_each_destination_prefix_with_its_own_sharding(tmp_path: Path) -> None:
    """Sync to user directories laid out by each prefix's sharding and reject the other prefix's layout."""
    sharded = tmp_path / "sharded"
    flat = tmp_path / "flat"
    prefixes = [DestinationPrefix(str(sharded) + "/", UserDirSharding.FIRST_LETTER), DestinationPrefix(str(flat) + "/", UserDirSharding.NONE)]
    for user_dir in (sharded / "a" / "alice", flat / "alice", sharded / "alice", flat / "a" / "alice"):
        user_dir.mkdir(parents=True)

    accepted_source = tmp_path / "accepted-source"
    accepted_source.mkdir()
    encoded_source_file(accepted_source, sharded / "a" / "alice" / "accepted.log").write_bytes(b"sharded...\n")
    encoded_source_file(accepted_source, flat / "alice" / "accepted.log").write_bytes(b"flat...\n")
    stats = sync_user(str(accepted_source), prefixes, "alice", owner_uid=os.getuid(), owner_gid=os.getgid())

    assert stats.errors == 0
    assert (sharded / "a" / "alice" / "accepted.log").read_bytes() == b"sharded...\n"
    assert (flat / "alice" / "accepted.log").read_bytes() == b"flat...\n"

    for name, rejected in (("unsharded", sharded / "alice" / "rejected.log"), ("sharded", flat / "a" / "alice" / "rejected.log")):
        rejected_source = tmp_path / f"{name}-source"
        rejected_source.mkdir()
        encoded_source_file(rejected_source, rejected).write_bytes(b"rejected...\n")
        stats = sync_user(str(rejected_source), prefixes, "alice", owner_uid=os.getuid(), owner_gid=os.getgid())

        assert stats.errors == 1
        assert not rejected.exists()


def test_rejects_path_outside_every_destination_prefix(tmp_path: Path) -> None:
    """Reject a source-encoded destination that matches none of the configured user directories."""
    source = tmp_path / "source"
    first_prefix = tmp_path / "first"
    second_prefix = tmp_path / "second"
    outside = tmp_path / "outside" / "alice"
    (first_prefix / "alice").mkdir(parents=True)
    (second_prefix / "alice").mkdir(parents=True)
    encoded_source_file(source, outside / "app.log").write_bytes(b"one...\n")

    stats = sync_user(
        str(source),
        [DestinationPrefix(str(first_prefix) + "/"), DestinationPrefix(str(second_prefix) + "/")],
        "alice",
        owner_uid=os.getuid(),
        owner_gid=os.getgid(),
    )

    assert stats.errors == 1
    assert not outside.exists()


def test_symlink_race_cannot_escape_user_dir(tmp_path: Path, monkeypatch) -> None:
    """Prevent a post-canonicalization symlink replacement from escaping the user directory."""
    source = tmp_path / "source"
    homes = tmp_path / "homes"
    service = homes / "alice" / "service"
    outside = tmp_path / "outside"
    source.mkdir()
    service.mkdir(parents=True)
    outside.mkdir()
    (homes / "alice" / "app.log").symlink_to("service/main")
    encoded_source_file(source, homes / "alice" / "app.log").write_bytes(b"one...\n")
    real_realpath = os.path.realpath
    replaced = False

    def replace_after_realpath(path: os.PathLike[str], *, strict: bool = False) -> str:
        nonlocal replaced
        result = real_realpath(path, strict=strict)
        if not replaced and Path(path).name == "app.log":
            replaced = True
            service.rmdir()
            service.symlink_to(outside, target_is_directory=True)
        return result

    monkeypatch.setattr("logsync.destination.os.path.realpath", replace_after_realpath)

    stats = sync_user(
        str(source),
        [DestinationPrefix(str(homes) + "/")],
        "alice",
        owner_uid=os.getuid(),
        owner_gid=os.getgid(),
    )

    assert replaced
    assert stats.errors == 1
    assert list(outside.iterdir()) == []


def test_user_dir_is_opened_after_destination_validation(tmp_path: Path, monkeypatch) -> None:
    """Open the user directory after validation so replacement cannot redirect writes."""
    source = tmp_path / "source"
    homes = tmp_path / "homes"
    user_dir = homes / "alice"
    relocated = tmp_path / "relocated-alice"
    source.mkdir()
    user_dir.mkdir(parents=True)
    encoded_source_file(source, user_dir / "app.log").write_bytes(b"one...\n")
    real_realpath = os.path.realpath
    replaced = False

    def replace_after_realpath(path: os.PathLike[str], *, strict: bool = False) -> str:
        nonlocal replaced
        result = real_realpath(path, strict=strict)
        if not replaced and Path(path).name == "app.log":
            replaced = True
            user_dir.rename(relocated)
            user_dir.mkdir()
        return result

    monkeypatch.setattr("logsync.destination.os.path.realpath", replace_after_realpath)

    stats = sync_user(
        str(source),
        [DestinationPrefix(str(homes) + "/")],
        "alice",
        owner_uid=os.getuid(),
        owner_gid=os.getgid(),
    )

    assert replaced
    assert stats.errors == 0
    assert (user_dir / "app.log").read_bytes() == b"one...\n"
    assert list(relocated.iterdir()) == []


def test_rejects_source_encoded_path_outside_user_dir(tmp_path: Path) -> None:
    """Reject a source path encoding a destination outside the selected user directory."""
    source = tmp_path / "source"
    destination_prefix = tmp_path / "share" / "users"
    (destination_prefix / "alice").mkdir(parents=True)
    encoded_source_file(source, destination_prefix / "bob" / "test.log").write_bytes(
        b"one...\n"
    )

    stats = sync_user(
        str(source),
        [DestinationPrefix(str(destination_prefix) + "/")],
        "alice",
        owner_uid=os.getuid(),
        owner_gid=os.getgid(),
    )

    assert stats.errors == 1
    assert not (destination_prefix / "bob").exists()


def test_prefix_validation_allows_cross_user_destination(tmp_path: Path) -> None:
    """Allow a source user to route logs anywhere below a directory destination prefix."""
    source = tmp_path / "source"
    homes = tmp_path / "homes"
    destination = homes / "bob" / "example.log"
    source.mkdir()
    (homes / "bob").mkdir(parents=True)
    encoded_source_file(source, destination).write_bytes(b"one...\n")

    stats = sync_user(
        str(source),
        [DestinationPrefix(str(homes) + "/")],
        "alice",
        owner_uid=os.getuid(),
        owner_gid=os.getgid(),
        dest_validation=DestinationValidation.PREFIX,
    )

    assert stats.errors == 0
    assert destination.read_bytes() == b"one...\n"


def test_component_prefix_validation_allows_cross_user_destination(tmp_path: Path) -> None:
    """Match a trusted destination prefix ending within its final path component."""
    source = tmp_path / "source"
    archive = tmp_path / "archive"
    destination = archive / "u-bob" / "example.log"
    source.mkdir()
    (archive / "u-bob").mkdir(parents=True)
    encoded_source_file(source, destination).write_bytes(b"one...\n")

    stats = sync_user(
        str(source),
        [DestinationPrefix(str(archive) + "/u-")],
        "alice",
        owner_uid=os.getuid(),
        owner_gid=os.getgid(),
        dest_validation=DestinationValidation.PREFIX,
    )

    assert stats.errors == 0
    assert destination.read_bytes() == b"one...\n"


def test_prefix_validation_rejects_destination_outside_prefix(tmp_path: Path) -> None:
    """Reject a cross-user destination outside every configured destination prefix."""
    source = tmp_path / "source"
    archive = tmp_path / "archive"
    outside = tmp_path / "other" / "u-bob" / "example.log"
    source.mkdir()
    archive.mkdir()
    encoded_source_file(source, outside).write_bytes(b"one...\n")

    stats = sync_user(
        str(source),
        [DestinationPrefix(str(archive) + "/u-")],
        "alice",
        owner_uid=os.getuid(),
        owner_gid=os.getgid(),
        dest_validation=DestinationValidation.PREFIX,
    )

    assert stats.errors == 1
    assert not outside.exists()


def test_disabled_validation_allows_destination_outside_prefix(tmp_path: Path) -> None:
    """Allow any absolute encoded destination when destination validation is disabled."""
    source = tmp_path / "source"
    configured = tmp_path / "configured"
    destination = tmp_path / "other" / "example.log"
    source.mkdir()
    configured.mkdir()
    destination.parent.mkdir()
    encoded_source_file(source, destination).write_bytes(b"one...\n")

    stats = sync_user(
        str(source),
        [DestinationPrefix(str(configured) + "/")],
        "alice",
        owner_uid=os.getuid(),
        owner_gid=os.getgid(),
        dest_validation=DestinationValidation.NONE,
    )

    assert stats.errors == 0
    assert destination.read_bytes() == b"one...\n"
