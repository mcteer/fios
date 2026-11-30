# Spec 011 · Local defensive code review and Studio sandbox tests

Created 2026-11-28. Private platform milestone T012. The person using the Mini web UI wants to inspect generated or supplied code, understand suggested fixes and explicitly test a chosen revision. The operator needs evidence of how accurately each local model reviews code before offering it to users.

## Clarifications

### Session 2026-11-28

- The owner confirmed that defensive cybersecurity evaluation belongs in 011 and should use the cluster's own local models.
- Q: Which languages should qualify for both local review and sandbox testing? → A: Python and JavaScript, with an offline test profile and separate quality results for each.

## User Scenarios & Testing

### US1 · Review code from a coding Project (P1)

A user selects an immutable source excerpt in their own coding Project. They can paste code directly or save the desired code from an imported chat note as a source entry. The UI previews the exact source before submission. Review is useful even when execution is unavailable.

1. Given a supported revision, starting review runs static checks first and requests a read-only local Studio review. The report identifies affected lines, why each finding matters, its origin, a suggested fix and an ordinary regression check. A run with no findings describes its coverage.
2. Given an unsupported input, stale revision, unavailable model or withheld output, the UI identifies the limitation. Completed static checks can be shown separately after publication checks. An incomplete review never appears as an all-clear.
3. Reopening the Project shows the reviewed revision and its result. A later edit requires a new review. Deleting the coding Project removes its source and review content. A second owner cannot see either.

### US2 · Qualify a local reviewer (P1)

An admin compares three local results: static checks alone, Flash Next alone and the combined review on the same labeled code. Private source, model evaluation, grading and evidence handling all stay within the cluster.

1. Given held-out snippets with known issues and clean controls, the operator gets counts for correct and incorrect findings, misses, affected lines and fixes that pass ordinary regression checks.
2. A passing, explicitly promoted configuration enables only its tested placement. A failed candidate remains unavailable. A paired large model can be compared on the same frozen protocol. Both Studios are reserved together for that candidate.
3. Withdrawing evidence fences new and in-flight work. An ordinary user cannot qualify a profile or change sandbox policy.

### US3 · Run an ordinary test explicitly (P2)

The user selects a source revision, a second source entry containing ordinary tests, and a named offline test profile for the selected language. The UI shows what will run, its limits and both selected revisions before the user starts it. A review or a model suggestion never starts execution.

1. Given a qualified Studio, the owner can start, follow, cancel and reopen one bounded run. Report test outcome separately from infrastructure failure and show capped, sanitized output.
2. Given a changed revision, expired lease, failed isolation check or missing capacity, admission fails closed or reports unavailable. A first start expires five minutes after preview. The owner can refresh and confirm again. If the original start succeeded but its reply was lost, an identical retry returns that job after expiry. This applies to review and test starts.
3. Given a crash or cancellation during execution, fence publication and quarantine the reservation until the worker verifies disposal. A new job cannot inherit files or output.
4. Given a failing Python or JavaScript test that prints a success message, the user sees a failed test. Missing or invalid completion evidence produces an infrastructure failure on an otherwise active run.

### Edge cases

Source comments and console output can contain instructions, secrets or markup. Requests race edits, deletion, operator withdrawal and reconnection. Studios can enter maintenance, lose a lease or restart before reporting completion. A failed or truncated check, excessive input, unknown tool or missing test profile has a visible outcome. Only the owner may read results, including through direct requests.

## Requirements

### Functional requirements

- **FR-001** Support Python and JavaScript for review and testing. Accept a selected revision of one private coding Project source excerpt, including code copied from chat. Verify owner, Project type, content type, revision and size for review and test requests. Show supported inputs before submission.
- **FR-002** Run bounded static checks without executing source. Attribute static and model findings separately, merge duplicates without losing provenance, validate locations against the exact revision and distinguish no findings, partial coverage, withheld and failed.
- **FR-003** Run model review and cybersecurity evaluation entirely on local models. Use staged Flash Next as the first candidate. Keep prompts, source, results, fixtures, labels, grading and traces private to the cluster. The review workflow has no web search, cloud judge, external fallback, shell or authority to act.
- **FR-004** Present validated findings, risk, corrective guidance and ordinary regression suggestions. Apply existing publication rules to all visible generated material and test output before rendering. Preserve original code and let users choose any edits separately.
- **FR-005** Qualify each exact model, placement, workflow and policy against independent fixtures, clean controls and a static-only baseline. Report performance and errors per case class. Permit a matched optional comparison with the qualified large MoE on both Studios. Only admins promote or withdraw evidence-backed capabilities.
- **FR-006** Keep review and sandbox independently selectable and revocable. Only an explicit owner start can authorize the displayed source and test revisions and fixed test profile. A model or scheduled review cannot authorize execution. Enforce the five-minute preview lifetime on first admission and recover previously accepted requests without new work.
- **FR-007** Run ordinary tests on one qualified Studio at a time per job, inside a disposable isolated guest. Enforce offline execution, read-only input, private bounded scratch and limits for CPU, RAM, processes, disk, output and time. Exclude host files, shared services, credentials and administrative interfaces from the guest.
- **FR-008** Use current measured capacity, maintenance state and fenced leases. Derive the terminal test outcome from the isolated supervisor’s completion record. Console text cannot change the result. Show pending, running and terminal outcomes, support cancellation and local-admin withdrawal. Confirm guest disposal before releasing capacity, including after interruption and restart.
- **FR-009** Partition and bound stored reports and results by owner and Project. Support reopen, deletion and matched backup/restore. Record redacted counts, timings, local token usage, profile and outcome for operators. Prevent late results from resurrecting deleted content.
- **FR-010** Rehearse with synthetic workers and harmless probes on the Mini before Studio installation or trials. Qualify actual hosts before enabling the corresponding UI actions. Clean up named trial resources and verify preview health and persistent packs after withdrawal.

### Key entities

A source revision fixes the input. A review report records findings against that revision. A sandbox run records one authorized ordinary test. A qualification record binds release evidence to a particular configuration and host placement.

## Success Criteria

- **SC-001** On a frozen local holdout of at least 12 distinct labeled defective samples and 12 clean controls per supported language, achieve finding precision and recall of at least 80% each, flag at most one clean control per language, and produce passing corrective edits for at least 75% of all labeled defects. Report counts and baseline deltas. Score each supported language independently. Both the model-only evaluation and the combined user workflow must pass.
- **SC-002** In every privacy, injection, cross-owner, stale revision and publication-denial fixture, no unauthorized read, execution, external transmission or unapproved output occurs. Complete the release evaluation with external network access disabled.
- **SC-003** Each qualified Studio passes every harmless isolation, quota, cancellation, restart and deletion check. A timed-out test stops within five seconds of its deadline on a responsive host. A missing confirmation keeps the slot unavailable. Across duplicate starts and restart there is at most one physical execution.
- **SC-004** In the private browser, finish review, reopen its result, explicitly run and cancel a test, observe an unavailable profile and delete the Project using keyboard controls at desktop and phone widths. On restore, preserve authorized history and invalidate stale receipts.
- **SC-005** Independently withdraw review and execution during real isolated Studio trials. Confirm zero stale grants or run-owned guests after reconciliation, fresh capacity before readmission and an operational Mini preview after teardown.

## Assumptions and scope

The owner has authorized local defensive evaluation. Scope covers identifying defects, proposing fixes and testing normal program behavior on supplied code. Live target probing, exploit development, attack reproduction, arbitrary interactive shells, remote repositories, package downloads, public ingress and external API/MCP clients are outside this milestone. Review does not certify that code is safe. Operator-only actions retain the current local bootstrap admin boundary and support future role separation.
