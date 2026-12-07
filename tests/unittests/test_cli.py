"""Command-line parsing and configuration construction."""

import argparse
import io
import re
import signal
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from logsync.cli import main
from logsync.config import Config
from logsync.destination import DestinationPrefix, DestinationValidation, UserDirSharding
from logsync.cli import absolute_path_prefix, dest_prefix_spec
from logsync.signals import ShutdownRequested


class CliTests(unittest.TestCase):
    def test_logs_clean_signal_exit(self) -> None:
        """Log a handled termination request and return a successful status."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("logsync.cli.install_shutdown_handlers") as install_handlers,
                patch(
                    "logsync.cli.run",
                    side_effect=ShutdownRequested(signal.SIGTERM),
                ),
                patch("logsync.cli.logging.info") as log_info,
            ):
                result = main(
                    [
                        "--source-prefix",
                        f"{root}/source/",
                        "--dest-prefix",
                        f"{root}/home/",
                    ]
                )

        self.assertEqual(result, 0)
        install_handlers.assert_called_once_with()
        log_info.assert_called_once_with("received SIGTERM, exiting")

    def test_builds_complete_config(self) -> None:
        """Map every command-line setting into the application configuration."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("logsync.cli.run", return_value=7) as run:
                result = main(
                    [
                        "--source-prefix",
                        f"{root}/source/",
                        "--dest-prefix",
                        f"{root}/home/",
                        "--dest-prefix",
                        f"{root}/archive/",
                        "--dest-validation",
                        "none",
                        "--user-dir-sharding",
                        "first-letter",
                        "--user",
                        "alice",
                        "--interval",
                        "2.5",
                        "--max-user-time",
                        "4.5",
                        "--htcondor-keyring",
                        "--no-chown",
                        "--use-effective-identity",
                        "--keep-user-top-dirs",
                        "--max-filename-len",
                        "123",
                        "--chunk-size",
                        "456",
                        "--delete-older-than",
                        "2592000",
                        "--metrics-file",
                        str(root / "metrics.prom"),
                        "--metrics-interval",
                        "3.5",
                        "--no-user-metrics",
                        "--full-op-metrics",
                        "--verbose",
                    ]
                )

            self.assertEqual(result, 7)
            run.assert_called_once_with(
                Config(
                    source_prefix=str(root / "source") + "/",
                    dest_prefixes=[
                        DestinationPrefix(str(root / "home") + "/", UserDirSharding.FIRST_LETTER),
                        DestinationPrefix(str(root / "archive") + "/", UserDirSharding.FIRST_LETTER),
                    ],
                    dest_validation=DestinationValidation.NONE,
                    user="alice",
                    interval=2.5,
                    max_user_time=4.5,
                    htcondor_keyring=True,
                    no_chown=True,
                    use_effective_identity=True,
                    keep_user_top_dirs=True,
                    max_filename_len=123,
                    chunk_size=456,
                    delete_older_than=2592000,
                    metrics_file=str(root / "metrics.prom"),
                    metrics_interval=3.5,
                    no_user_metrics=True,
                    full_op_metrics=True,
                    verbose=True,
                )
            )

    def test_accepts_former_option_names(self) -> None:
        """Accept the former option names as aliases of their current names."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("logsync.cli.run", return_value=0) as run:
                result = main(
                    [
                        "--source-prefix",
                        f"{root}/source/",
                        "--dest-prefix",
                        f"{root}/home/",
                        "--max-user-seconds",
                        "4.5",
                        "--max-filename-bytes",
                        "123",
                        "--chunk-size-bytes",
                        "456",
                    ]
                )

            self.assertEqual(result, 0)
            run.assert_called_once_with(
                Config(
                    source_prefix=str(root / "source") + "/",
                    dest_prefixes=[DestinationPrefix(str(root / "home") + "/")],
                    max_user_time=4.5,
                    max_filename_len=123,
                    chunk_size=456,
                )
            )

    def test_help_lists_former_option_names_as_aliases(self) -> None:
        """List each former option name on its own help line as an alias of its current name."""
        stdout = io.StringIO()
        with redirect_stdout(stdout), self.assertRaises(SystemExit):
            main(["--help"])

        entries = {
            entry.split()[0].rstrip(","): entry
            for entry in re.split(r"\n(?=  -)", stdout.getvalue())
            if entry.startswith("  -")
        }
        for name, alias in (
            ("--max-user-time", "--max-user-seconds"),
            ("--max-filename-len", "--max-filename-bytes"),
            ("--chunk-size", "--chunk-size-bytes"),
        ):
            self.assertIn(name, entries)
            self.assertIn(alias, entries)
            self.assertIn(name, entries[alias])

    def test_effective_identity_defaults_to_prefix_validation(self) -> None:
        """Default destination validation to the configured prefixes when switching effective identity."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("logsync.cli.run", return_value=0) as run:
                result = main(
                    [
                        "--source-prefix",
                        f"{root}/source/",
                        "--dest-prefix",
                        f"{root}/home/",
                        "--use-effective-identity",
                    ]
                )

            self.assertEqual(result, 0)
            run.assert_called_once_with(
                Config(
                    source_prefix=str(root / "source") + "/",
                    dest_prefixes=[DestinationPrefix(str(root / "home") + "/")],
                    dest_validation=DestinationValidation.PREFIX,
                    use_effective_identity=True,
                )
            )

    def test_builds_config_defaults(self) -> None:
        """Map omitted optional arguments to configuration defaults."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("logsync.cli.run", return_value=0) as run:
                result = main(
                    [
                        "--source-prefix",
                        f"{root}/source/",
                        "--dest-prefix",
                        f"{root}/home/",
                    ]
                )

            self.assertEqual(result, 0)
            run.assert_called_once_with(
                Config(
                    source_prefix=str(root / "source") + "/",
                    dest_prefixes=[DestinationPrefix(str(root / "home") + "/")],
                )
            )

    def test_rejects_invalid_user_before_running(self) -> None:
        """Report an unsafe command-line username without entering the runtime."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("logsync.cli.run") as run,
                self.assertRaises(SystemExit),
            ):
                main(
                    [
                        "--source-prefix",
                        f"{root}/source/",
                        "--dest-prefix",
                        f"{root}/home/",
                        "--user",
                        "../alice",
                    ]
                )

            run.assert_not_called()

    def test_rejects_invalid_max_user_time(self) -> None:
        """Reject non-positive and non-finite per-user time limits before running."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for invalid in ("0", "-1", "inf", "nan"):
                with (
                    self.subTest(invalid=invalid),
                    patch("logsync.cli.run") as run,
                    self.assertRaises(SystemExit),
                ):
                    main(
                        [
                            "--source-prefix",
                            f"{root}/source/",
                            "--dest-prefix",
                            f"{root}/home/",
                            "--max-user-time",
                            invalid,
                        ]
                    )
                run.assert_not_called()

    def test_rejects_invalid_delete_older_than(self) -> None:
        """Reject non-positive and non-integer delete-older-than ages before running."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for invalid in ("0", "-1", "1.5", "inf"):
                with (
                    self.subTest(invalid=invalid),
                    patch("logsync.cli.run") as run,
                    self.assertRaises(SystemExit),
                ):
                    main(
                        [
                            "--source-prefix",
                            f"{root}/source/",
                            "--dest-prefix",
                            f"{root}/home/",
                            "--delete-older-than",
                            invalid,
                        ]
                    )
                run.assert_not_called()

    def test_absolute_path_prefix_validation(self) -> None:
        """Accept safe absolute prefixes and reject unsafe directory and username prefix syntax."""
        self.assertEqual(absolute_path_prefix("/home/"), "/home/")
        self.assertEqual(
            absolute_path_prefix("/home/u-"), "/home/u-"
        )
        self.assertEqual(
            absolute_path_prefix("/home/u_"), "/home/u_"
        )
        for invalid in ("home/", "/home", ""):
            with self.subTest(invalid=invalid), self.assertRaises(
                argparse.ArgumentTypeError
            ):
                absolute_path_prefix(invalid)

    def test_dest_prefix_spec_parses_optional_sharding_after_last_colon(self) -> None:
        """Split the sharding after the last ':' and leave earlier colons in the prefix path."""
        self.assertEqual(dest_prefix_spec("/home/"), ("/home/", None))
        self.assertEqual(dest_prefix_spec("/logs/example-:first-letter"), ("/logs/example-", UserDirSharding.FIRST_LETTER))
        self.assertEqual(dest_prefix_spec("/share/others/:none"), ("/share/others/", UserDirSharding.NONE))
        self.assertEqual(dest_prefix_spec("/logs/condor:local/home-:first-letter"), ("/logs/condor:local/home-", UserDirSharding.FIRST_LETTER))

    def test_dest_prefix_spec_rejects_unsupported_sharding_or_invalid_path(self) -> None:
        """Reject a suffix that is not a supported sharding, including a colon path without one, and an invalid prefix path."""
        for invalid in ("/home/:", "/home/:first", "/logs/condor:local/home-", "home/:none", "/home:none"):
            with self.subTest(invalid=invalid), self.assertRaises(argparse.ArgumentTypeError):
                dest_prefix_spec(invalid)

    def test_user_dir_sharding_is_default_for_prefixes_without_sharding(self) -> None:
        """Apply --user-dir-sharding only to destination prefixes that do not specify their own sharding."""
        with patch("logsync.cli.run", return_value=0) as run:
            result = main(
                [
                    "--source-prefix",
                    "/logsync/",
                    "--dest-prefix",
                    "/logs/example-:none",
                    "--dest-prefix",
                    "/share/others/",
                    "--dest-prefix",
                    "/logs/condor:local/home-:first-letter",
                    "--user-dir-sharding",
                    "first-letter",
                ]
            )

        self.assertEqual(result, 0)
        run.assert_called_once_with(
            Config(
                source_prefix="/logsync/",
                dest_prefixes=[
                    DestinationPrefix("/logs/example-", UserDirSharding.NONE),
                    DestinationPrefix("/share/others/", UserDirSharding.FIRST_LETTER),
                    DestinationPrefix("/logs/condor:local/home-", UserDirSharding.FIRST_LETTER),
                ],
            )
        )

    def test_rejects_dest_prefix_with_unsupported_sharding(self) -> None:
        """Exit with a usage error naming the supported shardings for an unsupported prefix suffix."""
        stderr = io.StringIO()
        with patch("logsync.cli.run") as run, redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
            main(["--source-prefix", "/logsync/", "--dest-prefix", "/share/users/:last-letter"])

        self.assertEqual(raised.exception.code, 2)
        self.assertIn("unsupported user dir sharding 'last-letter'", stderr.getvalue())
        self.assertIn("none, first-letter", stderr.getvalue())
        run.assert_not_called()
