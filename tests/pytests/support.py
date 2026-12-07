"""Typed synchronization helpers shared by pytest modules."""

import os
from pathlib import Path

from logsync.destination import DestinationPrefix
from logsync.sync import SyncStats, sync_user as confined_sync_path


def encoded_source_file(source: Path, destination: Path) -> Path:
    """Return a source path that encodes the absolute destination path."""
    path = source.joinpath(*destination.parts[1:])
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def sync_path(source: Path, destination: Path, *, delete_older_than: int | None = None) -> SyncStats:
    """Synchronize into a temporary destination per-user directory."""
    destination.mkdir(parents=True, exist_ok=True)
    return confined_sync_path(
        str(source),
        [DestinationPrefix(str(destination.parent) + "/")],
        destination.name,
        owner_uid=os.getuid(),
        owner_gid=os.getgid(),
        delete_older_than=delete_older_than,
    )
