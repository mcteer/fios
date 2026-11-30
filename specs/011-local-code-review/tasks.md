# Spec 011 implementation tasks

All boxes are implementation or release work. Planning does not establish hardware, containment or quality results.

## Phase 1 · Setup

- [x] T001 Record signed/pinned scanner, rules, guest, kernel, launcher and language runtime provenance, licenses, advisories, artifact sizes and reversal in ops/sandbox/manifest.md and ops/review/manifest.md. Verify arm64 and service-identity entitlement feasibility on the Mini with a harmless boot. Stop if feasibility or supply-chain review fails. FR-007, FR-010.
- [x] T002 [P] Freeze separate development, validation and holdout partitions, paired clean controls, class/line labels, review rubric, repeat and fix-scoring procedure in tests/fixtures/code_review/manifest.json. Keep independent final keys out of model prompts and dev tuning. FR-005, SC-001.

## Phase 2 · Shared storage and authority

- [x] T003 Write owner, role, old-database migration, receipt replay, quota and two-head race cases in tests/test_code_review_contracts.py using isolated Projects. For review and test starts, use an injected clock just before, at and after expiry. Assert no side effects on expired first starts, original job on accepted replay, conflict on changed payload and denial after owner or incarnation changes. Cover status/stop and operator actions in tests/test_chat_studio.py. FR-001, FR-006, FR-009, SC-002.
- [x] T004 Add additive private records, request reservations, transaction and cascading deletion in src/backend/projects.py and src/backend/conversations.py. Implement the owner and head binding of data-model.md `Review.source` and data-model.md `SandboxRun.intent`. Implement the contract’s 300-second server expiry and atomic receipt-first replay for both actions. FR-001, FR-006, FR-009.
- [x] T005 Extend src/backend/project_backup.py and reuse src/backend/job_ledger.py for matched snapshot, legacy schema, restore quarantine, fencing pending publication, opaque tombstones and quota reconciliation. Exercise an older snapshot and later deletion in tests/test_code_review_contracts.py. FR-008, FR-009, SC-004.
- [x] T006 Add closed-by-default capability, host placement and non-retryable uncertain-delivery grants in src/backend/scheduler.py and src/agent/inference_worker.py. Wire actual worker reconciliation and management readiness. Test stale measurements, maintenance and conflicts with paired holds in tests/test_chat_studio.py. FR-005, FR-007, FR-008.

## Phase 3 · US1 · Review a Project source

**Independent check.** The private browser obtains attributed findings from a controlled reviewer with test execution disabled.

- [x] T007 [P] [US1] Add failing scanner and report tests for both languages, actual source lines, one finding from both stages, empty results, malformed source, oversized output, prompt-like comments and unavailable checkers in tests/test_code_review_results.py. FR-002, FR-003, FR-004, SC-002.
- [x] T008 [P] [US1] Add private Project bridge/UI contract fixtures for source created directly or saved from a copied chat note, checked partial reports, stale results, no execution side effects and no player projection in tests/test_chat_web.py and tests/test_chat_studio.py. FR-001, FR-004, FR-006, SC-004.
- [x] T009 [US1] Implement reviewed Python/JavaScript rules, an offline resource-limited scanner image and one-shot trusted launcher in ops/review/ and src/backend/code_scanner.py. Pin configuration and verify bounded parser failure, local rules only, no writable host mount or external peers. FR-002, FR-003, SC-002.
- [x] T010 [US1] Implement versioned tool-free local Studio review and bounded report parsing in src/agent/code_review.py using src/agent/harness.py and src/agent/native_executor.py. Implement data-model.md `Review.findings`, including correction text for local assessment, with matched token checks, origin attribution and location validation. FR-002, FR-003, FR-004.
- [x] T011 [US1] Implement scan-first orchestration, usage and final publication with the existing checker in src/backend/code_service.py. Implement data-model.md `Review.outcome`. Compare active grant, source, owner and policy at commit. Verify external provider, search and trace exports are unreachable. FR-002, FR-003, FR-004, FR-009, SC-002.
- [x] T012 [US1] Wire authorized preview/start/status/stop and capabilities through src/backend/chat_bridge.py and src/backend/core.py. Render selection, language, revisions, progress, errors and reopenable findings in src/frontend/projects.html and src/frontend/projects.js. Show expired previews and allow refresh with explicit reconfirmation for both actions. Demonstrate the independent browser check. FR-001, FR-002, FR-004, FR-006, SC-004.

## Phase 4 · US2 · Qualify the local reviewer

**Independent check.** Import an offline trial report, inspect both languages' scores and demonstrate synthetic promotion, wrong-fingerprint rejection and withdrawal with user execution closed.

- [x] T013 [P] [US2] Cover unknown labels, duplicates, clean controls, abstention, failed fixes, missing cases, selective averaging and denied promotion in tests/test_code_review_qualification.py. Verify a high average cannot override a critical case. FR-005, SC-001, SC-002.
- [x] T014 [US2] Implement separate static-only, model-only and combined arms with local blinded grading in tests/macos/qualify_code_review.py and tests/macos/grade_code_review.py. Isolate independent references, require ordinary regression results and semantic correction, compute counts per language/class and per repetition, measure memory/latency/tokens, emit a redacted evidence digest. Hold out a new release set after tuning. FR-003, FR-005, SC-001.
- [x] T015 [US2] Implement admin record/status/promote/withdraw over the native operator socket in src/backend/enroll.py and src/backend/code_qualification.py. Enforce data-model.md `Qualification.key` and data-model.md `Qualification.decision` for both capabilities, require matching complete evidence, and fence revoked in-flight work. FR-005, FR-006, SC-002, SC-005.
- [x] T016 [US2] Exercise placement-specific trial support with the existing model catalog and tests/macos/verify_code_studio_review.py for permanently staged Flash Next. Demonstrate with synthetic workers on the Mini without staging new weights. A paired challenger is an optional comparison using the existing dual reservations. FR-003, FR-005, FR-010.

## Phase 5 · US3 · Explicit Studio sandbox

**Independent check.** A user can run, inspect, cancel and delete an ordinary two-file Project test on a qualified Studio even when model review is withdrawn.

- [x] T017 [P] [US3] Verify fixed-runner, deadline, zero-test, unauthorized option, duplicate launch, hard output cap and unconfirmed disposal using tests/test_code_sandbox.py, tests/test_chat_studio.py and the native matrix. Include absent, malformed, duplicate and wrong-lease completion frames, late frames after cancellation or timeout, and console text resembling a success frame. Exercise withdrawal and deletion during settlement. FR-006, FR-007, FR-008, SC-002, SC-003.
- [x] T018 [P] [US3] Specify and automate the harmless per-host matrix in tests/macos/verify_code_sandbox.py for guest devices, egress, mounts, cross-run sentinel, CPU/RAM/process/scratch/output limits, quota, wall time, restart and cleanup. For both languages run a harmless failing assertion that prints a success record, confirm tests_failed, and confirm the workload has no access to the supervisor control port. FR-007, FR-008, FR-010, SC-002, SC-003.
- [x] T019 [US3] Build the immutable Python unittest and Node test profiles and signed per-job VM launcher in ops/sandbox/. Confirm fixed device layout, read-only inputs, immutable boot, guest privilege drop and process bounds, host-enforced resource caps, and no network. Give only the supervisor the completion port. Collect runner exit and structured counts independently of console output, close workload descriptors before exec, and emit the terminal record defined in contracts/private-review.md. Implement pass/fail and no-test reporting. FR-006, FR-007, SC-003.
- [x] T020 [US3] Implement data-model.md `SandboxRun.state`, data-model.md `SandboxRun.cleanup` and data-model.md `SandboxRun.output` in src/backend/sandbox_broker.py and src/backend/worker.py. Validate one complete supervisor frame against the active guest and lease. Keep console bytes out of settlement. Authenticate grants, journal before boot, cap/redact streams, enforce deadlines, quarantine ambiguity and reconcile on lease loss/restart. FR-007, FR-008, FR-009, SC-003.
- [x] T021 [US3] Reuse the Studio worker's native service supervision and Mini OrbStack recovery. Publish fresh broker readiness to the protected operator endpoint. Test restart, quarantine, stale observations and named cleanup on the Mini before Studio trials. FR-008, FR-010, SC-003, SC-005.
- [x] T022 [US3] Implement exact two-revision test preview/start/status/cancel through src/backend/core.py and src/backend/chat_bridge.py. In src/frontend/projects.js and src/frontend/style.css render the separate Run tests control, limits, duplicate recovery, accessible outcome and checked output. Test both directions of independent withdrawal. FR-004, FR-006, FR-007, FR-008, SC-004, SC-005.

## Phase 6 · Integrated qualification and handoff

- [x] T023 Add portable and native targets from quickstart.md to Makefile. Include 011 artifacts and portable contract tests in .github/workflows/ci.yml. Run make check and regressions for Projects, private chat, search, scheduling and operations. Cover legacy restore and upgrade under realistic quotas. FR-009, FR-010, SC-004.
- [x] T024 On fios-core run the real offline scanner, VM and independent recovery, both guest runners, synthetic Studios and isolated WebKit flows in tests/macos/verify_code_browser.py and tests/macos/verify_code_sandbox.py. Check both viewport widths, keyboard access, cancellation, restart, blocked/withheld outputs and deleted data. Record health, cleanup and Mini evidence here before any Studio build, install or trial. FR-001–FR-010, SC-002–SC-005.
- [x] T025 After T024, use tests/macos/verify_code_sandbox.py on edge-a then edge-b under isolated grants. Record per-host effective configuration, finite containment probes, restart and disposal timings, reservations and evidence here. Require separate passes before exposure on each host. FR-006, FR-007, FR-008, FR-010, SC-002, SC-003, SC-005.
- [x] T026 Qualify staged Flash Next with tests/macos/verify_code_studio_review.py and tests/macos/grade_code_review.py. Run both frozen repetitions, both languages and local guest tests for each corrective edit. Record the three arms, exact passing placement and hard gates. FR-003, FR-004, FR-005, SC-001, SC-002.
- [x] T027 Run the real Mini browser to Studio review and Run tests paths with tests/macos/verify_code_studio_canary.py. Verify independent promotion and withdrawal in a disposable ledger, matched restore, cleanup, permanent model packs, zero holds and Mini preview health. FR-006, FR-008, FR-009, FR-010, SC-003, SC-004, SC-005.

## Dependencies and delivery

T001–T006 establish prerequisites. T007/T008, T013 and T017/T018 are independent test authoring opportunities in separate files. Within each story implement after its failing checks. T012 uses the closed catalog until T015 supplies qualified trial evidence. US2 scoring can use synthetic fix outcomes before a VM is qualified. US3 accepts synthetic authorization while developing the broker. T014/T016 and T019–T022 converge at T024. T024 → T025 → T026 → T027 is the physical release sequence. The first usable slice is read-only Project review with a qualified local Flash Next profile. A sandbox pass and explicit owner request are required before any user test runs.


## Qualification evidence

### Browser, authority and recovery

- The final `make check` ran 276 tests with four opt-in skips. The separate
  OrbStack WebKit run passed at 390px and 1100px with literal checked output,
  a separate explicit test start, cancellation, reopened history, an unavailable
  profile and deletion. It reviewed both directly saved and chat-imported code
  and rejected the review ID on the player handout route.
- Native mTLS checks rejected cross-owner status and stop, a wrong Studio,
  stale capacity and leases, maintenance and occupied Studio holds. The
  operator socket rejected a foreign UID, wrong fingerprint, incomplete
  evidence and stale sequence. An older matched restore kept allowed history
  and preserved a later Project deletion via its opaque tombstone.
- The exact-profile canary from Mini WebKit to edge-a published the checked
  finding on line 3, ran an ordinary offline test and reopened the result.
  Separate in-flight withdrawals fenced review and sandbox grants and
  released every hold after fresh cleanup. The same publication checker
  withheld reserved markers and prohibited intent in independent controls.

### Physical sandbox and artifacts

- The Mini passed an unprivileged system-domain virtualization probe before
  the workload trials on both Studios. The three hosts passed the patched
  guest's Python and JavaScript success, failure and zero-test cases, plus
  offline isolation, read-only inputs, guest privilege, resource bounds and
  cancellation. The Mini and edge-b measured 30.03 seconds from the test
  start marker to shutdown. Edge-a's full launch-to-shutdown run took 34.41
  seconds. Broker loss on each Studio fenced replay and removed the orphan
  launcher and media. The exact kernel, guest, scanner and package inventory
  pins are recorded in the two ops manifests.
- The dashboard container passed nine foundation checks without network
  access. The five CI Compose configurations validated. The Mini preview
  passed its post-trial health check, and both permanent 22-shard Flash Next
  packs remained present. Trial containers, images, credentials, environments,
  media and raw responses were removed.

### Flash Next review qualification

The first holdout missed precision and flagged too many clean samples.
The second prompt passed both JavaScript repetitions. Its Python recall was
4/12. A Python-specific prompt recovered all 12 findings on the retired
diagnostic set and advanced to a fresh Python holdout. The JavaScript prompt
and cases were repeated as a regression. All 24 independent references in the
fresh Python set passed the expected defect or control behavior checks.

Final v3 matched model and combined scores were identical across two separate
repetitions. Each language used 12 labeled defects and 12 clean controls.

| Language | True findings | False findings | Misses | Clean samples flagged | Passing fixes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Python | 10 | 0 | 2 | 0 | 10 |
| JavaScript | 10 | 1 | 2 | 1 | 10 |

The static baseline produced no findings on this holdout. The collector made
96 native requests for 192 arm results. Within one repetition it shared a
native response only when the scanner returned no observations and the model
transcripts for both arms were byte-identical. Each repeat called the model
independently. All 20 unique candidate edits passed their prewritten tests in
the offline guest.

- Placement `studio-a` and model profile
  `b4ccbeb3f8b85be7040ca85480a785ca65df692aef0f1bd828148599e8b5779e`
- Frozen suite `1060275ff79c6b3cd3ef61975b3e22e9649e81583a32ff44e7b1628be319e5eb`
- Peak native footprint 114.78 GB and minimum free headroom 151.18 GB
- Python median 2.54 s and 18,218 input and 2,706 output tokens across 48 calls
- JavaScript median 3.46 s and 24,710 input and 3,596 output tokens across 48 calls
- Redacted score data `.fios/011-qualification/review-quality-v3.json` and SHA-256
  `ce0600aea0ad7b906da555218601b5f54c5baf560d8a356b31e8eda8a155d521`

Implementation and qualification passed in disposable native and browser
trials. Installed admission requires an explicit operator decision for the
exact profile and language.
