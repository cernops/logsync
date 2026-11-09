"""Deletion of stale source files whose synchronization fails."""

import logging
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest

from logsync.filenames import QUARANTINE_FILE_PREFIX
from logsync.metrics import metrics
from tests.pytests.support import encoded_source_file, sync_path

DAY = 86400


def _write(path: Path, data: bytes, age_days: float) -> Path:
    path.write_bytes(data)
    mtime = time.time() - age_days * DAY
    os.utime(path, (mtime, mtime))
    return path


@contextmanager
def _failing_destination() -> Iterator[None]:
    """Fail every destination open."""
    with patch("logsync.sync.open_dest_file", side_effect=OSError("injected destination failure")):
        yield


def test_stale_failing_files_are_deleted_and_processing_continues(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Delete every stale failing file in one pass, counting each error and deletion and logging a warning."""
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    first = _write(encoded_source_file(source, destination / "first.log"), b"one...\n", 10)
    second = _write(encoded_source_file(source, destination / "second.log"), b"two...\n", 10)

    with _failing_destination(), caplog.at_level(logging.WARNING, logger="logsync.sync"):
        stats = sync_path(source, destination, delete_older_than=7 * DAY)

    assert stats.errors == 2
    assert stats.deleted_on_error == 2
    assert not first.exists()
    assert not second.exists()
    warnings = [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]
    assert len(warnings) == 2
    assert all("deleted source" in message for message in warnings)


def test_recent_failing_file_is_retained_and_stops_the_user(tmp_path: Path) -> None:
    """Retain a failing file modified within the age limit and stop the user pass as without the option."""
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    recent = _write(encoded_source_file(source, destination / "first.log"), b"one...\n", 6)
    other = _write(encoded_source_file(source, destination / "second.log"), b"two...\n", 6)

    with _failing_destination():
        stats = sync_path(source, destination, delete_older_than=7 * DAY)

    assert stats.errors == 1
    assert stats.deleted_on_error == 0
    assert recent.read_bytes() == b"one...\n"
    assert other.read_bytes() == b"two...\n"


def test_stale_failing_file_is_retained_without_the_option(tmp_path: Path) -> None:
    """Never delete a failing source file when no age limit is configured."""
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    stale = _write(encoded_source_file(source, destination / "app.log"), b"one...\n", 1000)

    with _failing_destination():
        stats = sync_path(source, destination)

    assert stats.errors == 1
    assert stats.deleted_on_error == 0
    assert stale.read_bytes() == b"one...\n"


def test_each_generation_is_judged_by_its_own_modification_time(tmp_path: Path) -> None:
    """Delete only the stale quarantine generation and retain a recent active generation of the same logical file."""
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    active = _write(encoded_source_file(source, destination / "app.log"), b"new...\n", 1)
    quarantine = _write(active.parent / f"{QUARANTINE_FILE_PREFIX}app.log", b"old...\n", 10)

    with _failing_destination():
        stats = sync_path(source, destination, delete_older_than=7 * DAY)

    assert stats.errors == 1
    assert stats.deleted_on_error == 1
    assert not quarantine.exists()
    assert active.read_bytes() == b"new...\n"


def test_stale_file_with_overlong_name_is_deleted(tmp_path: Path) -> None:
    """Delete a stale active file whose name leaves no room for a quarantine name and therefore always fails."""
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    name = "x" * (os.pathconf(source, "PC_NAME_MAX") - 1)
    stale = _write(encoded_source_file(source, destination / name), b"one...\n", 10)

    stats = sync_path(source, destination, delete_older_than=7 * DAY)

    assert stats.errors == 1
    assert stats.deleted_on_error == 1
    assert not stale.exists()


def test_deletion_failure_is_logged_and_stops_the_user(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Log a failed deletion, retain the file, and stop the user pass without counting a second error."""
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    stale = _write(encoded_source_file(source, destination / "first.log"), b"one...\n", 10)
    _write(encoded_source_file(source, destination / "second.log"), b"two...\n", 10)

    with (
        _failing_destination(),
        patch("logsync.sync.os.unlink", side_effect=OSError("injected unlink failure")),
        caplog.at_level(logging.ERROR, logger="logsync.sync"),
    ):
        stats = sync_path(source, destination, delete_older_than=7 * DAY)

    assert stats.errors == 1
    assert stats.deleted_on_error == 0
    assert stale.exists()
    assert any("delete on error" in record.getMessage() for record in caplog.records)
    samples = {(sample.name, tuple(sample.labels.items())): sample.value for sample in metrics.samples()}
    assert samples[("logsync_operation_count_total", (("filesystem", "source"), ("operation", "unlink"), ("outcome", "error")))] >= 1
