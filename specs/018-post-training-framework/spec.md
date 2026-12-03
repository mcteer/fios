# Feature Specification · Model post-training framework

**Planned branch** `spec/018-post-training-framework` · **Created** 2026-12-01 · **Status** Draft

An authorized operator can post-train an existing local model for a new purpose through fios. The operator can prepare data, check the base, fit a candidate on a Studio, compare results and approve a release from one workflow. Spec 015's narrator and artist become recipes using the same workflow.

## User Scenarios & Testing

### US1 · Fit a new specialist from an approved dataset (P1)

An operator wants a text model to answer questions about a shipped product. They select an approved base and task recipe, import original examples and define what should get better and what the base must preserve. The operator can see feasibility and expected resource bounds before a full run.

**Independent test.** Train a text adapter for a non-D&D purpose on a physical Studio using the documented workflow. Show the dataset and base checks, a successful short fit and a validated reload into a fresh process. Run a bounded fit, then retrieve its candidate and sanitized run record. Repeat a cancelled run and verify that ordinary chat remains available and the Studio is released after cleanup.

### US2 · Compare a candidate with the unchanged base (P1)

An operator trains a visual model on a new illustration style. The operator first checks the base's required capabilities, then compares the fitted candidate with the same cases, settings and seeds where supported. A reviewer sees first attempts in blinded order and scores visual fidelity, prompt adherence and retained capabilities.

**Independent test.** Run a non-D&D image recipe through preflight, fitting and matched comparison. Discard a candidate that loses a required base capability even when it improves the target score. Verify that examples, generation settings and weights have distinct version records. Exercise a missing render and a case that is withdrawn during review.

### US3 · Enable, withdraw and audit a specialist (P2)

A reviewer submits a decision on a qualified candidate and an operator selects where it can serve. Operators can see the active and rollback revisions in Admin. A supported workflow can call the approved capability without requiring people to select training configurations in chat.

**Independent test.** Activate a reviewed candidate on a qualified Studio, run a request from an intended entry point, then withdraw a training source. Verify that its derivatives and pending releases are fenced. Switch to a still-eligible prior revision, restart the controller and confirm the decision survives. Check that a regular user cannot access datasets, ballots or activation controls.

### Edge Cases

- A test example resembles a training image or belongs to the same conversation, source or person. Quarantine the overlap and renew the holdout if it was exposed during selection.
- A model loads but misses a required capability before fitting. Record the failed base check and keep the candidate ineligible for that purpose.
- A worker loses its reservation, restarts, exceeds its budget or cannot confirm disposal. Record the disposition and hold the Studio for reconciliation while cleanup is uncertain.
- An upstream model or recipe changes after evaluation. Invalidate the affected qualification and require evidence for the exact replacement.
- An operator cancels after weights are saved. The saved artifact has no serving authority, and retention follows the cancelled run's disposition.

## Requirements

### Functional Requirements

- **FR-001** Provide a role-gated workflow in Admin and an authenticated operator interface for the same operations. Support approved text and image adapter recipes that can be reused for different domains. Each recipe states compatible base models, accepted data, output form and required evaluations. Onboard a new domain through recipe configuration and examples.
- **FR-002** Establish a base-model capability check before expensive training. Record compatible components, terms, provenance, estimated resource bounds and a measured smoke run that fits, exports and reloads a small adapter. Compare target and retained capabilities before and after fitting. Verify the resulting adapter actually contributes at inference.
- **FR-003** Store privately versioned datasets with purpose, permitted use, source attribution, retention and derivatives. Require separate training, validation and sealed final cohorts. Verify family and identity separation and check for duplicate or substantially similar examples before fitting.
- **FR-004** Freeze the recipe, approvals, data revision, comparators, evaluation rubric, resource and attempt caps and stopping conditions before a run. Allow exploration on development data. A fresh final suite is required when final outputs inform tuning. Keep external reference assets in evaluation under their allowed terms, outside the fit unless specific permission covers training.
- **FR-005** Run fitting and private inference locally with only the declared inputs available. Use exclusive Studio reservations and explicit time, memory, disk and attempt limits. Provide progress, cancellation, cleanup and restart reconciliation. Preserve ordinary capacity while a Studio is reserved and keep general-purpose serving weights available.
- **FR-006** Show per-case first-attempt evidence and comparable aggregates. Record failures and missing outputs in the denominator. Record any retry, cherry-picked example or best-seed result separately as development evidence. Where recipes combine adapters, compare each adapter alone and the combination against the unchanged base. Require independent score submission for release and bind it to exact data, recipe, adapter combination and scales, model, sampler and policy identities.
- **FR-007** Require separate authority to promote a candidate. Scope promotion to the intended capability, serving profile, policy and qualified placement. Support a previous eligible revision for rollback. A failed quality, privacy, safety or retention requirement blocks the affected capability.
- **FR-008** Respect withdrawal and retention across raw sources, review images, working files, checkpoints, adapters and decisions. Fence affected in-flight output before disposal. Preserve a content-free audit trail. Training artifacts and raw review data are private and excluded from shared tests and logs.
- **FR-009** Use the same workflow contracts for Spec 015's narrator and scene pilot. Retain their domain-specific visual, lore and consent requirements as recipe evaluations. Keep one-photo likeness subject to its own serving and evaluation evidence.
- **FR-010** Keep training and evaluation local by default. If an operator uses an external benchmark, require an explicit destination and a bounded approved comparison set. Record the permitted downstream uses and retain provenance with the results.

### Key Entities

- **Recipe** describes a model family, intended capability, data contract and evaluation requirements.
- **Dataset revision** records approved examples, splits, provenance, terms and expiration.
- **Run** records the frozen inputs, reservation, progress, budget usage and disposition.
- **Candidate** identifies the learned weights and base model they change. It tracks source lineage and where it has run.
- **Evidence** binds evaluation and operational measurements to an exact configuration.
- **Release decision** authorizes a measured capability and placement or withdraws that authority.

## Success Criteria

### Measurable Outcomes

- **SC-001** One non-D&D text task and one non-D&D visual task each complete preflight, native fit, fresh-process load and matched local comparison through the same operator workflow. Both tasks are configured without changes to the serving application.
- **SC-002** Every scheduled evaluation case has one first-attempt outcome or a recorded failure. Every qualified result has exact comparator provenance and independent scores. Detect and reject all deliberately introduced split overlaps and mismatched evaluation revisions in acceptance tests.
- **SC-003** Exercise cancellation, timeout, worker restart and controller restart. Every run reaches a recorded terminal state or an explicit cleanup hold. A compatible ordinary job can still run during each single-Studio training case.
- **SC-004** The release rehearsal refuses unsigned, failed, stale and withdrawn evidence. A verified rollback restores an eligible serving revision. The access tests show zero unauthorized dataset reads, launches, review changes or promotions.
- **SC-005** Re-run the 015 narration and scene pilot workflows through the framework with their existing rights and evaluations intact. All temporary files from cancelled or failed rehearsals are removed after verified cleanup. The operator can identify the disposition and storage class of each retained artifact.

## Assumptions

The first version serves trusted fios operators using the role and identity foundation in Spec 016. It reuses the Studio capacity and maintenance controls, native trainers and evidence from Spec 015. Approved adapters are the initial training method. Arbitrary user-supplied training code, shared ingestion of chats and uploads, and foundation-model pretraining are outside this milestone.
