"""Command-line interface for logsync."""

import argparse
import logging
import os
import sys
from typing import Protocol, cast

from .common import DEFAULT_CHUNK_SIZE, safe_user
from .config import Config
from .destination import DestinationPrefix, DestinationValidation, UserDirSharding
from .runtime import run
from .signals import ShutdownRequested, install_shutdown_handlers


class _Args(Protocol):
    source_prefix: str
    dest_prefixes: list[tuple[str, UserDirSharding | None]]
    dest_validation: DestinationValidation | None
    user: str | None
    interval: float
    max_user_time: float
    max_filename_len: int | None
    chunk_size: int
    delete_older_than: int | None
    verbose: bool
    htcondor_keyring: bool
    no_chown: bool
    use_effective_identity: bool
    keep_user_top_dirs: bool
    user_dir_sharding: UserDirSharding
    metrics_file: str | None
    metrics_interval: float
    no_user_metrics: bool
    full_op_metrics: bool


def absolute_path_prefix(value: str) -> str:
    """Parse an absolute path prefix ending in '/', '-' or '_'."""
    if not value or value[-1] not in "/-_":
        raise argparse.ArgumentTypeError("must end with '/', '-' or '_'")
    if not os.path.isabs(value):
        raise argparse.ArgumentTypeError("must be an absolute path")
    return value


def dest_prefix_spec(value: str) -> tuple[str, UserDirSharding | None]:
    """Parse a destination prefix with an optional ':<sharding>' suffix after its last ':'."""
    path, separator, sharding_name = value.rpartition(":")
    if not separator:
        return absolute_path_prefix(value), None
    try:
        sharding = UserDirSharding(sharding_name)
    except ValueError:
        choices = ", ".join(tuple(UserDirSharding))
        raise argparse.ArgumentTypeError(f"unsupported user dir sharding {sharding_name!r} after the last ':'; choose from {choices}") from None
    return absolute_path_prefix(path), sharding


def main(argv: list[str] | None = None) -> int:
    """Run the command-line interface and return its exit status."""
    parser = argparse.ArgumentParser(
        prog="logsync",
        description=(
            "Copy complete log records from recursive source user trees to "
            "source-encoded absolute destinations, validate each destination "
            "at the configured scope, and punch copied source ranges."
        ),
    )
    _ = parser.add_argument(
        "--source-prefix",
        type=absolute_path_prefix,
        required=True,
        help="absolute source path prefix, for example '/logsync/' or '/logsync/u-'",
    )
    _ = parser.add_argument(
        "--dest-prefix",
        dest="dest_prefixes",
        metavar="PREFIX[:SHARDING]",
        type=dest_prefix_spec,
        action="append",
        required=True,
        help=(
            "absolute prefix used to validate destination paths, "
            "for example '/share/users/' or '/share/home-:first-letter', "
            "with an optional SHARDING after the last ':' to override --user-dir-sharding; "
            "repeat for multiple destinations"
        ),
    )
    _ = parser.add_argument(
        "--user-dir-sharding",
        type=UserDirSharding,
        choices=tuple(UserDirSharding),
        default=UserDirSharding.NONE,
        help="layout used to validate destination per-user directories of prefixes without their own SHARDING; default is none",
    )
    _ = parser.add_argument(
        "--dest-validation",
        type=DestinationValidation,
        choices=tuple(DestinationValidation),
        help="destination validation scope; default is prefix with --use-effective-identity, otherwise user",
    )
    _ = parser.add_argument(
        "--user",
        help="process only this user; default processes every source user",
    )
    _ = parser.add_argument(
        "--interval",
        metavar="SECONDS",
        type=float,
        default=-1.0,
        help="start a pass every SECONDS; default runs once",
    )
    _arg = parser.add_argument(
        "--max-user-time",
        metavar="SECONDS",
        type=positive_float,
        default=1.0,
        help="soft limit on seconds spent synchronizing one user; default is 1",
    )
    _add_deprecated_alias(parser, _arg, "--max-user-seconds")
    _ = parser.add_argument(
        "--htcondor-keyring",
        action="store_true",
        help="use the user's HTCondor-managed AFS credentials",
    )
    _ = parser.add_argument(
        "--no-chown",
        action="store_true",
        help="do not assign newly created destination files and directories to the user",
    )
    _ = parser.add_argument(
        "--use-effective-identity",
        action="store_true",
        help="use the target user's effective UID, GID, and groups for the complete user synchronization pass",
    )
    _ = parser.add_argument(
        "--keep-user-top-dirs",
        action="store_true",
        help="retain empty per-user top-level source directories",
    )
    _arg = parser.add_argument(
        "--max-filename-len",
        metavar="BYTES",
        type=int,
        help="reject source filenames longer than BYTES",
    )
    _add_deprecated_alias(parser, _arg, "--max-filename-bytes")
    _arg = parser.add_argument(
        "--chunk-size",
        metavar="BYTES",
        type=positive_int,
        default=DEFAULT_CHUNK_SIZE,
        help=f"source read and destination write size; default is {DEFAULT_CHUNK_SIZE}",
    )
    _add_deprecated_alias(parser, _arg, "--chunk-size-bytes")
    _ = parser.add_argument(
        "--delete-older-than",
        type=positive_int,
        metavar="SECONDS",
        help="upon error, delete source files modified more than SECONDS ago",
    )
    _ = parser.add_argument(
        "--metrics-file",
        metavar="PATH",
        help="atomically publish Prometheus metrics to this file",
    )
    _ = parser.add_argument(
        "--metrics-interval",
        metavar="SECONDS",
        type=positive_float,
        default=15.0,
        help="minimum seconds between metrics file updates; default is 15",
    )
    _ = parser.add_argument(
        "--no-user-metrics",
        action="store_true",
        help="omit all per-user metrics (logsync_user_*)",
    )
    _ = parser.add_argument(
        "--full-op-metrics",
        action="store_true",
        help="record every filesystem operation separately; default groups less informative operations as 'other'",
    )
    _ = parser.add_argument("-v", "--verbose", action="store_true")
    args = cast(_Args, cast(object, parser.parse_args(argv)))

    try:
        if args.user is not None:
            _ = safe_user(args.user)
    except ValueError as exc:
        parser.error(str(exc))

    if args.dest_validation is None:
        if args.use_effective_identity:
            dest_validation = DestinationValidation.PREFIX
        else:
            dest_validation = DestinationValidation.USER
    else:
        dest_validation = args.dest_validation

    dest_prefixes: list[DestinationPrefix] = []
    for path, sharding in args.dest_prefixes:
        if sharding is None:
            sharding = args.user_dir_sharding
        dest_prefixes.append(DestinationPrefix(path, sharding))

    config = Config(
        source_prefix=args.source_prefix,
        dest_prefixes=dest_prefixes,
        dest_validation=dest_validation,
        user=args.user,
        interval=args.interval,
        max_user_time=args.max_user_time,
        htcondor_keyring=args.htcondor_keyring,
        no_chown=args.no_chown,
        use_effective_identity=args.use_effective_identity,
        keep_user_top_dirs=args.keep_user_top_dirs,
        max_filename_len=args.max_filename_len,
        chunk_size=args.chunk_size,
        delete_older_than=args.delete_older_than,
        metrics_file=args.metrics_file,
        metrics_interval=args.metrics_interval,
        no_user_metrics=args.no_user_metrics,
        full_op_metrics=args.full_op_metrics,
        verbose=args.verbose,
    )
    try:
        install_shutdown_handlers()
        return run(config)
    except ShutdownRequested as exc:
        logging.info(f"received {exc.received.name}, exiting")
        return 0


def _add_deprecated_alias(parser: argparse.ArgumentParser, action: argparse.Action, alias: str) -> None:
    """Accept a former option name for `action`, listed in help as a deprecated alias."""
    assert action.type is not None, "aliases are only supported for typed value options"
    _ = parser.add_argument(
        alias,
        dest=action.dest,
        type=action.type,
        metavar=action.metavar,
        default=argparse.SUPPRESS,
        help=f"deprecated alias for {action.option_strings[0]}",
    )


def positive_int(value: str) -> int:
    """Parse a positive command-line integer."""
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return parsed


def positive_float(value: str) -> float:
    """Parse a positive finite command-line number."""
    parsed = float(value)
    if parsed <= 0 or not float("-inf") < parsed < float("inf"):
        raise argparse.ArgumentTypeError("must be a positive finite number")
    return parsed


if __name__ == "__main__":
    sys.exit(main())
