# Qualification guide

This procedure is for implementation. Run disposable trials alongside the existing preview. Record exact revisions, OS builds, fixture hashes, counts, observed limits and named cleanup in tasks.md. Keep source, model replies and console output out of the evidence log.

1. **Portable.** From the repo root run `make spec-check` and `make test`. During implementation add `make code-review-test` for both languages, cross-owner cases, stale revisions, malformed findings, duplicate starts, withheld publication, restore, cleanup and separate promotion. Ubuntu CI uses fixtures and synthetic workers.
2. **Mini first.** Run the planned `make code-review-acceptance` in an isolated Project namespace with the actual scanner and native VM launcher, temporary content/ledger pair, WebKit and two synthetic workers. Confirm signatures, locked dependencies, starting health and inventory. Boot each runner with a harmless success, a failing assertion that prints a success record, and a zero-test case. Expect passed, tests_failed and no_tests respectively. Verify the workload cannot access the control port. Interrupt that channel before completion and expect infrastructure_failed on an active run, even with success text on its console. Repeat these cases on each Studio. Measure caps using finite test inputs. Cancel, interrupt controller and worker, reconcile and repeat. Inspect effective devices and denied network, mounts, peer access and secret-canary access using harmless probes. Check the actual console, truncation, timeouts, management recovery and cleanup. Failure stops Studio staging.
3. **Studio isolation.** Stage verified artifacts on edge-a, then edge-b. Repeat the physical containment and lifecycle matrix on each, including lease expiry and disappearance. Verify single-host reservations and paired inference exclusion. Confirm no job residue and zero stale holds before recording a sandbox pass.
4. **Local reviewer trial.** With user admission closed, select a real staged Flash Next placement. Run the frozen Python and JavaScript sets offline under isolated operator grants, scoring static-only, model-only and combined reports separately. Verify exact outgoing peers, disabled external tracing, separate local grading and ordinary test results for fixes inside a qualified guest. Hold the cleanup and publication checks to 100% even if average quality is high. If comparing the paired MoE, repeat the same protocol reserving both Studios. Release the pair before running corrective tests. Remove only ephemeral artifacts.
5. **Browser.** As owner, open a coding Project, save a source entry and separate test entry, inspect the preview and choose Review code. Check attributed lines, partial and empty reports, and failure after model withdrawal. Start Run tests separately, reload, cancel or watch completion. For both start actions use a controlled server clock. Accept a fresh request just before five minutes, drop its reply and retry after expiry to recover the same job. Use a separate unused preview and key for a first submission at exactly five minutes and confirm preview_expired with no new job or hold. Refresh and explicitly confirm to proceed. Exercise a changed test head and an unowned ID. Run the keyboard flow on desktop and mobile widths. Verify Project deletion fences late output and removes private history.
6. **Promote, withdraw and recover.** Admin records redacted evidence and promotes exact passing fingerprints in the isolated namespace. Withdraw each capability during a job, verify continued access to the independent qualified capability, reconcile and restore matched content with admission closed. Check ordinary Project, chat/search, resource inventory, permanent weights and Mini preview health before and after teardown. A failed or unmeasured gate stays open in the implementation task list.

## Disposable workload guest trial

Build the guest only with reviewed artifacts. Use the pinned Kata archive in
[the sandbox manifest](../../ops/sandbox/manifest.md). Extract its exact kernel
member into a private temporary directory after verifying the archive digest.
Build the read-only root image into that same directory.

```sh
docker --context orbstack build --output "type=local,dest=$trial/root" ops/sandbox
PYTHONPATH=src python3 -B tests/macos/verify_code_sandbox.py "$trial/kernel" "$trial/root/guest.ext4"
```

The trial builds and signs its own launcher. Each ordinary test, cancellation
and deadline fixture gets a separate input disk and VM. The supervisor's
dedicated channel supplies the outcome. The broker drains guest console text
with a fixed byte cap. Withdraw any recorded deployment before replacing a
qualified guest image. Remove the exported image and extracted kernel after
the disposable trial.

## Native enrollment and withdrawal

The private Mini controller accepts `--sandbox-deployment PATH`. The
service-owned JSON file contains `slot`, `artifact` and `minimum_bytes`.
The artifact is the canonical SHA-256 digest of the Studio manifest's pinned
binary, kernel and guest digests. An optional `review` object contains the
qualified active coding `model` revision and local scanner `sha256:` image ID.
The controller binds review to the deployed prompt, policy, model and scanner.
Neither capability admits work until its exact deployment has a promotion.

Use `--sandbox-config PATH` on the enrolled native Studio worker. Its
service-owned JSON mentions only the three absolute artifact paths under
`binary`, `kernel` and `guest`, plus a `digests` object with their reviewed
SHA-256 hashes. Preserve the dedicated worker's existing runtime and management
supervision. A trial may use a disposable authenticator and loopback SSH
tunnel as in `tests/macos/verify_code_studio_canary.py`.

Run `backend.enroll --socket PATH sandbox-operator-status` to discover the
current exact profile IDs for each language and the fresh worker readiness
for the configured Studio. The Studio's native worker reports its verified
artifact revision and reconciles its launch journal on recovery. The Mini's
existing management supervision recovers OrbStack, and each static scan
starts a fresh, offline container from its checked image.
`sandbox-operator-decide REPORT.json` accepts a
reviewed decision for one capability and language, with the expected latest
sequence. Record evidence first, then promote. Use a separate withdrawal
decision against the current sequence to fence admissions. Check worker
cleanup holds and fresh capacity before disposing artifacts or changing the
deployment. A lost worker can recover its journal only after the old
launcher's inherited lifetime lock is released.
