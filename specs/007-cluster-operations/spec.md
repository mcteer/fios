# Spec 007 · Cluster operations

**Status** Planned · **Milestone** T009 · **Operator** The trusted local administrator of fios-core.

## Clarifications

- The operator chose to include native fios services and the native MLX runtime alongside the management-agent container in the initial update and rollback catalog.
- Prior decisions place one independent management container on each Mac and native inference on macOS. The Mini manages the cluster. Large MoEs run only on the Studio pair.
- Operations uses the existing local administrator and preserves the admin/user distinction across every command path. Public credentials, external coding harnesses, live search and Deep Research have separate milestones.

## User scenarios and testing

### US0 · Use private chat and coding through Pydantic AI (first delivery)

The operator opens an existing conversation and sends a turn through each supported placement. The selected profile answers through Pydantic AI, and the checker reviews the input and answer before publication. Cancelling a turn stops generation and releases capacity through normal cleanup. If the new harness fails, the turn fails closed.

### US1 · Inspect the cluster (P1)

From the private dashboard, the operator identifies which host can take work, why another is unavailable, and what recent jobs consumed. Given a busy pair and a disconnected Studio, refreshing the dashboard shows both reservations, last observation times and zero allocatable capacity on the disconnected host. A paired completion replay contributes a single usage entry.

### US2 · Recover dependencies (P1)

When OrbStack stops, the host detects the outage even though its agent container is down. When dependencies recover, the operator sees separate evidence for engine, container, native services and dispatch readiness. An intentionally unloaded model stays idle. A permanently broken dependency reaches a visible failure state with a reason and a retry action.

### US3 · Perform maintenance without losing work (P2)

When the operator drains one busy Studio, the active job can finish, further placements requiring that Studio wait, and eligible independent work continues. When it is idle, the operator can unload its resident model and resume admission after fresh measurements. A lost acknowledgement or repeated click has one effect.

### US4 · Replace or roll back approved software (P2)

On one idle drained host the operator selects a reviewed component and release, sees the current and proposed versions, and tracks verification, activation and health. A broken candidate restores the previous release even if the controller or managing agent exits. The operator can explicitly roll back a healthy update. A failed rollback leaves the target drained with recovery instructions.

## Requirements

- **FR-009** Replace the custom AI harness for every existing model-facing workflow with Pydantic AI before implementing cluster operations. Remove the old orchestration and fallback entry points. Preserve private chat, coding, campaign prompts, policy classification, native placement, usage and publication behavior.
- **FR-001** Show all three hosts, configured vs observed capacity, reservations, drain state, memory, loaded model, dependency health, queue depth, job errors, time to first token and decode throughput. Identify freshness, units, measurement window and missing values.
- **FR-002** Aggregate input and output tokens once per authoritative attempt. Distinguish measured, estimated and unknown. Show a cost only for measured units covered by an explicit versioned tariff, including currency and basis. Only the local admin can provision rates. Price each attempt at the controller’s first accepted authoritative usage receipt and preserve that decision, including an unpriced result, on replay.
- **FR-003** Monitor expected services per host according to their desired state. Recover OrbStack, the management container and allowlisted dependent services in dependency order with bounded retries, cooldown, persistent failure evidence and manual retry. Verify functional readiness before reopening capacity.
- **FR-004** Enforce persistent drain, resume and exclusive unload across single and paired admission, including Mini-local jobs. Preserve active leases and unresolved cleanup. Serialize scheduling, idle unloading and maintenance.
- **FR-005** Enforce admin authority at every operations entry point. Bind machine messages to the enrolled host and current operation. Reject forged roles, replay and model-initiated maintenance. Audit actor, target, revisions, time, reason and outcome without prompts, outputs or secrets.
- **FR-006** Stage, apply and roll back signed, digest-pinned releases for the management container, installed native fios services and native MLX runtime, one drained idle host at a time. Reject untrusted, incompatible, stale or modified releases before activation. Preserve configuration, conversations, ledgers and model weights.
- **FR-007** Reconcile interruption using locally durable activation state, a verified prior release and an independent recovery path. Reject release health windows outside 1–180 whole seconds. The host must start rollback when that window expires without verified success, including during controller loss. Keep affected model profiles unavailable across runtime identity changes until exact qualification evidence matches. Restore scheduling only after positive readiness and explicit resume.
- **FR-008** Build and demonstrate startup, recovery, telemetry, agent replacement and update failure on the Mini with synthetic workers before changing the Studios. Verify each Studio in turn, independent service lifecycles, and scoped cleanup.

**Entities** Host observation, dependency policy, maintenance operation, approved release, usage entry and audit event.

## Success criteria

- **SC-006** Before operations implementation starts, demonstrate the replacement through the normal browser and worker entry points for Mini, single-Studio and qualified paired profiles. Verify each model-driven checker path, cancellation, withheld output, token accounting and recovery against the existing acceptance criteria. A failed Pydantic AI run produces zero fallback generations. Record the cutover and removal evidence.
- **SC-001** In a three-host fixture a dropped report becomes visibly stale within 10 seconds of last acceptance plus one dashboard refresh (at most 5 seconds). All missing metrics show unknown. Across mixed usage and duplicate pair receipts totals and costs match the fixture exactly. An attempt before the first applicable rate stays unpriced. Attempts on opposite sides of a rate change retain their respective prices, including after restart and replay.
- **SC-002** After a real Mini OrbStack stop the native supervisor recovers the engine and management agent within 180 seconds in the healthy rehearsal. A persistent fault stops automatic restart after three attempts in ten minutes. A restart of the supervisor preserves the budget.
- **SC-003** Concurrent drain, placement, unload, duplicate requests and controller restart produce zero new placements on drained hosts, double effects or premature releases. User, model and cross-host attempts cause zero privileged side effects.
- **SC-004** For each release class, demonstrate a successful replacement, explicit rollback, unhealthy replacement and rollback after loss of controller contact. Reject a signed 181-second window before interruption. Withhold confirmation across an activator restart and verify rollback starts at the original deadline. Verify previous digest, host readiness and retained data. A tamper or rollback failure leaves zero unverified releases admitted.
- **SC-005** Record passing Mini evidence first, then readiness and an independent agent replacement on each Studio plus a failed update rehearsal on one idle Studio. Preserve unrelated services and retained data and inventory run-owned artifacts after teardown.

## Assumptions

Use the installed host-specific service inventory. The initial catalog covers fios-controlled deployments and the native MLX serving environment. OrbStack and macOS upgrades and model-weight changes are outside this catalog. Missing production tariff information yields an unpriced total.
