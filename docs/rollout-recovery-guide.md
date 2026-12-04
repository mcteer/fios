# Signed Studio rollout recovery guide

This is a durable checklist for building and running a native-controller/
native-worker rollout. Read it before creating a new bundle.

## Failure log and guardrails

- **Mixed predecessors:** a worker can report an old `FIOS_ACTIVE_ARTIFACT`
  after its active symlink was restored. Build only when all hosts report the
  same verified predecessor; do not guess or silently rewrite a manifest pair.
- **Stale remote bundle:** editing a local bundle does not update copies on
  the Studios. Always transfer the complete bundle immediately before each
  remote installer invocation, then verify the remote path.
- **Profile partial promotion:** model promotion can succeed before host
  activation fails. Rollouts must accept the exact candidate (or a known
  compatible image-policy revision) as an idempotent starting state and use
  an expected-revision compare-and-promote.
- **Split status reads:** readiness and predecessor identity can change between
  API calls. Use one coherent status predicate and wait for fresh, non-draining,
  dispatch-ready hosts with the expected artifact.
- **MLX readiness timeout:** resident VLM loading exceeds the old 10/30/120
  second windows. Keep bounded limits, but align manifest health, mailbox
  expiry, dispatch expiry, and readiness polling (currently 180 seconds).
- **Controller catalog reload race:** kickstarting enrollment removes its Unix
  socket briefly. The recovery script must wait for the socket/service to
  return before rollout queries `operations-releases`.
- **Controller absent at startup:** the socket may still be absent when the
  rollout first calls `model-status`, especially after a prior failed restart.
  Every controller RPC must use bounded retry until the socket returns, then
  fail with an explicit timeout rather than leaking `FileNotFoundError`.
- **Retry without recovery:** waiting on an absent socket does not start a
  stopped controller. The rollout must perform one authorized `launchctl
  kickstart` of the signed enrollment service before waiting, and must still
  time out if the service cannot return.
- **Unloaded controller job:** `kickstart` is not a bootstrap operation. If
  launchd has unloaded the enrollment job, install the signed controller
  candidate first, bootstrap its known plist (idempotently), then kickstart;
  never attempt the first model/status RPC before this recovery path.
- **Bootstrap I/O failure:** `launchctl bootstrap` can return status 5 when a
  stale job registration or malformed/unavailable plist blocks loading. Do
  not wait blindly for the socket; inspect/boot out the exact job, retry the
  bootstrap once, and report launchd state if the socket still does not return.
- **Daemon exits after bootstrap:** a loaded enrollment job can still crash
  repeatedly (`last exit code = 1`) and never create the socket. Treat this as
  an artifact/runtime startup failure, not a socket timeout; include the
  enrollment stderr tail and launchd state in the diagnostic before changing
  release state.
- **Hard-coded diagnostic path:** launchd log paths are installation-specific;
  a guessed stderr filename can itself fail and hide the crash. Parse the
  `stderr path` emitted by `launchctl print` and tail only that discovered,
  validated path.
- **Missing launchd log metadata:** `launchctl print` may omit stdout/stderr
  paths for a repeatedly crashing job. Fall back to the exact enrolled plist's
  `StandardErrorPath` (and report if neither source exists); never claim a
  useful crash diagnostic without checking both sources.
- **No configured stderr path:** if neither launchd nor the plist provides a
  log path, include the enrolled plist's sanitized contents (program,
  arguments, environment, and service paths) in the report. This is required
  to diagnose an early process crash without inventing a log location.
- **Truncated plist diagnostics:** retaining only the tail of a large plist
  can omit `Program` and the first arguments. Preserve a bounded head and tail
  so executable identity and failure-related paths remain visible.
- **Generic enrollment exception:** the enrollment CLI intentionally collapses
  startup `ValueError`/runtime failures to `Enrollment operation failed`. When
  the launch contract is present but the job exits with code 1, classify this
  as an artifact/configuration startup failure and do not keep retrying the
  socket; preserve the complete sanitized launch contract for remediation.
- **Terminal startup failure:** once launchd reports repeated exit code 1 with
  a complete launch contract, rerunning the same bundle is not recovery. Mark
  the rollout blocked on the controller artifact/configuration and stop before
  stage/apply; a new signed controller artifact or corrected configuration is
  required.
- **Blocked rerun mutation:** a blocked bundle must check the existing launchd
  crash state before reinstalling or prompting for another release operation.
  Repeatedly reinstalling the same signed candidate adds noise without changing
  the failing executable/configuration.
- **Blocked guard confirmation:** an immediate `Controller startup is blocked`
  error on a rerun is expected once repeated exit code 1 has been observed. It
  proves the bundle stopped before mutation; do not weaken or bypass this guard.
- **Catalog pair limit:** repeated failed bundles can leave more than the
  controller's 16 signed release-pair limit. Cleanup must preserve only the
  exact active↔candidate forward/rollback pair; preserving every historical
  pair that merely touches the active artifact still prevents enrollment from
  starting.
- **Opaque cleanup failure:** catalog recovery must preserve bounded stdout and
  stderr and report them when archiving fails; otherwise the next action cannot
  distinguish a pointer, signature, permission, or archive collision problem.
- **Recovery subprocess output loss:** callers must capture and report bounded
  stdout/stderr from catalog recovery. A nonzero helper exit without its reason
  collapses a precise socket-recovery failure into an unhelpful exit status.
- **No-op cleanup with dead controller:** archiving zero manifests cannot
  restore an enrollment daemon that still exits. The helper must stop
  immediately after a zero-change cleanup and classify the remaining blocker
  as controller artifact/configuration startup failure, not wait for another
  impossible socket recovery.
- **Late controller preflight:** controller catalog recovery must run before
  any Studio worker installation. Discovering a controller blocker after worker
  candidates are installed creates unnecessary partial state.
- **Host-bound manifest revisions:** controller and worker manifests are
  intentionally different signed revisions because their `host` and
  `component` fields differ. Compare their shared artifact and predecessor
  pair, not the manifest revision strings, when checking consistency.
- **Shared catalog scope:** the controller's native relay can expose worker
  and runtime pairs from the shared catalog. Cleaning only
  `native-controller` entries can leave the catalog over the 16-pair limit;
  cleanup must verify and archive every host-bound manifest except the exact
  active↔candidate artifact pair.
- **Rollback safety:** never bypass signed predecessor checks. On partial
  activation, stage/apply the signed rollback pair and verify all hosts resume.
- **Generated-script drift:** rebuilding from an older template can discard
  fixes. Run syntax checks and inspect the generated rollout for bundle copy,
  profile idempotency, coherent preflight, retries, and recovery behavior.

## Required preflight

1. Read this guide and inspect `git status`/diffs.
2. Confirm all live predecessors agree and hosts are fresh, ready, and idle.
3. Build the artifact and six signed manifests from that observed predecessor.
4. Verify every manifest hash/signature, qualification report, and rollback pair.
5. Transfer the bundle to each Studio before invoking any remote script.
6. Stage, drain, apply, and resume in bounded order; record every operation.
7. Run text and image smoke tests through both harnesses on both Studios.
8. Leave the exact bundle path, artifact, manifest IDs, checks, and any
   unresolved recovery state here or in the handoff.
