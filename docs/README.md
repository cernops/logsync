# logsync

`logsync` drains append-only log files whose path below the source user directory encodes their absolute destination:

```text
/logsync/<user>/share/users/<user>/test.log
```

maps to:

```text
/share/users/<user>/test.log
```

Source user dirs are always unsharded.
With `--user-dir-sharding first-letter`, the source must encode the sharded destination instead:

```text
/logsync/<user>/share/users/<first-letter-of-user>/<user>/test.log
```

Logsync drains active files under their normal names while producers may
continue to open and append to them. After complete records are durably copied,
logsync punches their source byte ranges. Only when an active file is fully
drained and a Linux write lease proves that no producer has it open does
logsync atomically rename it, for example from `app.log` to
`logsync-gc-app.log`. The quarantine remains until a later synchronization
pass leases and unlinks it. Parent directories are retained.

## Durability model

Logsync copies only complete records ending in `...\n`.
It leaves an incomplete tail in place for a later pass.

For each active or quarantined source file with complete records, it:

1. appends all complete ranges to the destination;
2. `fsync()`s the destination file once;
3. punches the source prefix through the final copied boundary with `FALLOC_FL_PUNCH_HOLE | FALLOC_FL_KEEP_SIZE`;
4. `fsync()`s the source file once.

`SIGINT` is deferred while this sequence is in progress and is handled after
the source sync completes. `SIGTERM` may still stop an in-progress transfer.

Destination paths are opened only when a source file has at least one complete
record. Empty and fully drained files can therefore be leased and collected
without destination access. Incomplete-only files remain for a later pass.

Physical quarantine names never affect mapping: `logsync-gc-app.log` maps to
destination `app.log`. Destination files are always opened with `O_APPEND`.
The punched source prefix is the only record of consumed bytes.

Only one quarantine generation exists per logical pathname. If both `app.log`
and `logsync-gc-app.log` exist, the quarantine is processed first and the
active generation is then appended after it.
Successfully opening the quarantine suppresses collection of the active
generation for that logical-file attempt, even when the quarantine is removed;
a later outer pass may quarantine the active file. Missing physical
counterparts and files that disappear between scanning and opening are ignored
as normal races.

Collection requires a granted `F_WRLCK` Linux file lease. `EAGAIN` means another descriptor remains open, so collection is retried normally.
Other lease errors are handled like ordinary per-user synchronization errors.
While holding the lease, logsync re-scans the inode through EOF and verifies that the lease remained unbroken.
Collection uses one pathname operation per outer pass.
After verifying the lease remained unbroken, logsync renames a drained active file to quarantine or unlinks a drained quarantine.
During source scanning, logsync also removes subdirectories that are already empty.
Removal is not recursive, so a nested empty hierarchy is pruned by one level per pass.
Empty per-user top-level source directories are also removed unless `--keep-user-top-dirs` is set.

The normal no-error path is lossless and duplicate-free. Failure recovery is
at least once because destination append and source punching are separate
durable operations. A partial write can leave a fragment before the complete
range appended by a retry. A destination `fsync()` that commits but reports
failure, a punch failure, or a crash after destination durability but before
durable punching can duplicate the complete range. Logsync never truncates,
overwrites, compares, or repairs destination contents, and it never punches
source bytes until destination `fsync()` succeeds.

## Requirements

- Modern Linux with Python 3.11 or newer
- A single source mount containing only regular files and directories and supporting atomic `RENAME_NOREPLACE`, sparse punching, and Linux file leases
- Source-file ownership matching logsync's filesystem identity, or `CAP_LEASE`
- Only one instance of Logsync is invoked and through its CLI only
- Producers append complete atomic records ending with `...\n` through the normal pathname opened with `O_CREAT | O_WRONLY | O_APPEND`
- Producers do not rename, unlink, move, or replace source files
- Source records do not contain NUL bytes
- Source filenames leave room for the `logsync-gc-` prefix and do not use the reserved `logsync-` prefix
- Each destination directory anchor already exists and is trusted; under `user` validation this includes the per-user directory
- Without `--no-chown`: privilege to assign newly created destination objects to the user's UID and primary GID
- With `--use-effective-identity`: root or EUID/EGID-changing capability and full access by users to their source trees,
  including permission to delete their top-level source dir if `--keep-user-top-dirs` is not specified
- With `--htcondor-keyring`: access to root's keyring and operation alongside the htcondor schedd

## Usage

`--source-prefix` and `--dest-prefix` are required absolute prefixes ending in `/`, `-`, or `_`.
`--dest-prefix` may append an optional `:<sharding>` after that ending, as described below.
The source prefix identifies per-user source trees.
Removing `<source-prefix><user>/` from a source file gives its absolute destination path.
For example, `/logsync/alice/share/users/alice/test.log` maps to `/share/users/alice/test.log`.

Destination prefixes do not construct or modify that path.
Pass `--dest-prefix` multiple times to allow multiple destination trees; prefixes are checked in command-line order and the first match is used.

`--dest-validation` controls how resolved destinations are checked:

- `user` confines each source user to the corresponding destination user directory.
  A trailing slash places the username below that directory; `-` or `_` makes the final component a username prefix.
  For example, `/share/users/` permits Alice only below `/share/users/alice`, while `/share/u-` permits her only below `/share/u-alice`.
- `prefix` permits any resolved destination beginning with a configured prefix, including component prefixes such as `/archive/u-`.
  This permits cross-user routing, with filesystem permissions enforced under the selected process identity.
- `none` permits any absolute encoded destination and emits a prominent startup warning. `--dest-prefix` remains required but is ignored for validation.

The default is `prefix` with `--use-effective-identity` and `user` otherwise.
Explicit `prefix` without effective-identity switching is allowed but warns that writes use daemon permissions.

Run once/repeatedly:

```sh
logsync --source-prefix /logsync/ --dest-prefix /share/users/
logsync --source-prefix /logsync/ --dest-prefix /share/users/ --interval 5
```

Allow multiple destinations:

```sh
logsync --source-prefix /logsync/ --dest-prefix /share/users/ --dest-prefix /archive/users/
```

Use the target user's effective UID and GID for the complete user synchronization pass, and rely on creation identity instead of post-creation chown:

```sh
logsync --source-prefix /logsync/ --dest-prefix /share/users/ --use-effective-identity --no-chown
```

If the destination groups the user directories by first letters:

```sh
logsync --source-prefix /logsync/ --dest-prefix /share/users/ --user-dir-sharding first-letter
```

`--user-dir-sharding` accepts `none` (the default) or `first-letter`.
It only affects destination validation when used with `--dest-validation user` (otherwise it's a no-op).
For example, with `--dest-prefix /share/users/ --user-dir-sharding first-letter` it will check that paths resolve below `/share/users/a/alice` for user `alice`.
Source paths remain below `<source-prefix><user>/` in both modes.

A destination prefix can set its own sharding with a `:<sharding>` suffix, which overrides `--user-dir-sharding` for that prefix only:

```sh
logsync --source-prefix /logsync/ --dest-prefix /share/users/:first-letter --dest-prefix /share/logs:none
```

Here `/share/users/` validates `alice` below `/share/users/a/alice/`, while the other prefix below `/share/logs/alice/`.
If paths contain literal `:` then the sharding suffix always needs to be specified.
For example `--dest-prefix /share/logs:local/:none` is valid (`/share/logs:local/alice/...`) but `--dest-prefix /share/logs:local/` is not.

A failure while setting up or syncing one user is logged and stops work for that user during the current pass.
Other users are still processed.

By default, each user's synchronization has a soft one-second limit. Set a different positive finite duration with `--max-user-time`:

```sh
logsync --source-prefix /logsync/ --dest-prefix /share/users/ --max-user-time 5
```

Source setup and the complete source scan count toward this limit.
Logical files are shuffled before each user pass so that one failing or continuously active file does not consistently starve the others.
Logsync checks the deadline before each logical file, so it finishes a file already in progress and then stops before starting another.
Deferring remaining files is reported as `deferred=true`, is not an error, and does not prevent later users from being processed.

By default, files that fail to synchronize will be retried on later passes.
Set `--delete-older-than` to instead delete those that have not been modified for that many seconds:

```sh
logsync --source-prefix /logsync/ --dest-prefix /share/users/ --delete-older-than 864000
```

## systemd deployment

[`examples/logsync.service`](../examples/logsync.service) is a starting point for a long-running installation.
Adjust its paths and install it as `/etc/systemd/system/logsync.service`.
`After=` orders logsync after `condor.service` when both units are started, but does not start Condor or tie the services' lifecycles together.

The RPM does not install, enable, or start `logsync.service`.
However, if a unit named `logsync.service` is running, updating the RPM restarts it so that it uses the updated logsync code.
An absent or inactive service is not started, and removing the RPM does not restart it.

The service runs as root to share `condor_master`'s Unix identity, link HTCondor-managed user keyrings, and assign destination ownership.
Check the `logsync` path on the target host.

With `--interval 5`, logsync aims to start a pass every five seconds in the same process.
A user-level failure marks that pass failed, but the interval loop continues with the next pass.
If any user's remaining files are deferred, logsync publishes due metrics but skips that pass's scheduled sleep so the next pass can continue the remaining work immediately.
Without `--interval`, it performs one pass and exits with status 0 or 1.

The example service restarts logsync after an error exit or unclean signal, but not after a clean exit or clean signal such as `SIGTERM`.
Logsync handles `SIGINT` and `SIGTERM`, logs the requested shutdown, and exits
successfully. A signal is briefly deferred while a new destination object is
assigned its final ownership and permissions or while the metrics file is
atomically published.

## AFS / HTCondor and authentication

For a destination on AFS, use the credentials already managed by HTCondor:

```sh
logsync --source-prefix /logsync/ --dest-prefix /share/users/ --user alice \
  --htcondor-keyring --use-effective-identity --no-chown
```

This requires `libkeyutils` and access to the process user's keyring.
The process must have the same real UID and user namespace as `condor_master`, normally root.
When a user pass first needs destination access, logsync creates or rejoins an isolated named session for that UID and links the `htcondor_uid<uid>` anchor.
Passes that only scan or collect source files do not select credentials.
With `--use-effective-identity`, the pass performs source access, lease handling, destination access, and collection with the target effective UID, primary GID, and supplementary groups;
keyring setup briefly restores the complete daemon identity so it can access root's user keyring, then returns to the target identity before destination or lease operations continue.
Logsync caches the selection within one `run()` invocation and refreshes it after a 15-minute soft TTL.
A failed refresh falls back to the stale session and is retried on the next pass that needs destination access.
Logsync neither renews nor removes HTCondor's anchor.

A missing anchor is logged as a warning, the pass continues without user credentials and the lookup is retried on the next pass.
This lets a run with several destination prefixes keep writing to non-AFS destinations.
Destination access is never retried without the selected credentials.

By default, newly created destination directories and files are assigned with `fchown()`.
This requires local ownership privileges and, on AFS, AFS administrator rights that local root does not imply.

For AFS, combine `--use-effective-identity --no-chown` when the complete synchronization pass should use the user's effective UID and primary GID and creation ownership should be left to the filesystem.
The selected AFS token remains the AFS identity, and logsync does not detect the filesystem.
Source files must be owned by the target UID for that user to acquire Linux file leases without `CAP_LEASE`.

Impose a lower source filename limit:

```sh
logsync --source-prefix /logsync/ --dest-prefix /share/users/ --user alice --max-filename-len 128
```

The configured byte limit must be positive and below the maximum that leaves room for `logsync-gc-` on the source filesystem.
It is validated at startup.

## Performance metrics

Logsync keeps in-memory metrics for global phases, users, source inventory, phases, and source and destination operations.
User attempts and per-user source-entry gauges include a username, while phase, operation, and entry-type metrics are aggregated across users. No series includes a path or filename.
Per-user (`logsync_user_*`) metrics can retain every user seen since process startup; use `--no-user-metrics` to remove them, so that no series includes a username.
Less informative filesystem operations are grouped under `operation="other"` by default; use `--full-op-metrics` to record each operation separately.
Measurements record cumulative counts and elapsed time.
Successes and failures use separate series.

Measurement counters and durations are cumulative from process startup.
The sum of the `user_discovery` and `user_processing` phase durations approximates active pass time.
User timers and aggregate phase timers are inclusive diagnostic observations and do not form exact partitions of user durations.
Metrics publication and scheduled sleep are recorded separately from active pass work.

Inventory gauges describe the latest complete CLI pass.
`logsync_entries` reports active files, GC files, and scanned directories summed across users, while `logsync_user_entries` reports their combined total for each user.
Completing a pass atomically replaces the gauge set and removes users that were not present in that pass.
The three aggregate `logsync_entries` series remain present with zero values when a pass has no corresponding entries.
Exact per-pass quarantined, collected, and removed-directory values remain in completion logs and returned synchronization statistics.
The related filesystem operation counters are cumulative diagnostics rather than exact replacements for those values.
The registry uses a monotonic clock, is reset when the process restarts, and is single-threaded.

See [METRICS.md](METRICS.md) for the complete metric, label, operation, and Prometheus series reference.

For a recurring run, publish Prometheus text to a file:

```sh
logsync --source-prefix /logsync/ --dest-prefix /share/users/ --interval 5 \
  --metrics-file /run/logsync/metrics.prom --metrics-interval 15
```

At startup, logsync atomically replaces the metrics file with an empty file.
This clears stale metrics and validates that the destination can be published before user discovery or synchronization begins; a failure is fatal.
After each active pass, logsync publishes when the configured minimum interval has elapsed.
The snapshot includes the completed pass but cannot include its own completed publication phase, which appears in a later publication.
A later publication failure is logged without changing the synchronization result and is retried during the next recurring pass.

One-shot runs publish their completed synchronization pass and user values. Their publication phase is not observable because there is no later snapshot.

The systemd example creates `/run/logsync` with `RuntimeDirectory=`.
This is normally memory-backed and is removed when the service stops, so the metrics file does not outlive the process.
It can be read directly or collected with node exporter's textfile collector.

For local testing with explicit roots:

```sh
python -m logsync.cli --source-prefix /tmp/logsync/ --dest-prefix /tmp/destination/ --user alice
```

This requires the pre-existing `/tmp/destination/alice` dir and source logs below `/tmp/logsync/alice/tmp/destination/alice/`.
The username must exactly match a system account.
With `--user-dir-sharding first-letter`, the permitted destination becomes `/tmp/destination/a/alice`, which must also be encoded in the source path.

## Development

For code changes, run the full local validation:

```sh
make check
```

This runs the unit tests, `pylint`, and `pyright`.
For documentation-only changes, `git diff --check` is enough.
