# Feature specification · Deep Research

**Spec 010 · 2026-11-28 · Private web UI.** A user can investigate a question across multiple current public sources with a Studio thinking model, inspect the evidence and return to the finished report in private chat.

## Clarifications

### Session 2026-11-28

- The owner selected Deep Research on the Studios as the milestone immediately following live search. Defensive code review and sandbox execution retain their own roadmap item.

- The owner wants live web research built into the harness. Starting a research run authorizes bounded automatic search and source reading for that question. The Studio model judges relevance, requests follow-ups as needed and returns a cited answer. The user can watch or stop the run without having to approve individual operations.

- During qualification, the owner kept the existing ordinary-search release gate and requested a replacement for the Mini's outbound query checker after it withheld a benign public question.

## User scenarios and testing

### US1 · Ask once and get a researched answer (P1)

A user chooses Deep Research for a question in private chat. The Start research control names the provider and upstream, describes the public pages fios may read, and shows the run limits. It identifies the submitted question as the public research topic from which search terms may be drawn. Submitting once starts the investigation. Opening the mode sends nothing.

- Given web search is turned off, explain how to enable it. Never override the saved preference. Ordinary chat keeps its existing search default.
- Given a newly discovered page or a gap in evidence, the harness retrieves eligible sources and passes their contents to the thinking model. The model decides what is useful, what to discard and whether another bounded search or read is needed.
- If the provider, reader rules or configured limits change after the UI displays them, the old Start is refused and the UI shows the new terms. If they change mid-run, stop before the next outbound handoff and show the stale outcome. Replaying an accepted Start returns that run.
- If the current question contains a recognizable credential, email address or separately identified private account name, ask for a public rephrasing locally. Admit only the edited question. A safe public question proceeds from one Start.

**Independent test.** Start once in a chat containing a synthetic secret in an earlier turn. A recording provider and two origins see only in-scope searches and page requests. Repeat with synthetic private data directly in the current question and observe zero external requests for the rejected input. The edited public question runs automatically and neither canary appears at any recipient. The model discards an irrelevant hit and uses the useful evidence without user intervention.

### US2 · Inspect a report and its sources (P1)

The final report appears in the existing private chat in the Mini's web UI. It connects material factual claims to the passages or search excerpts used. It distinguishes source statements from deductions, dates from retrieval times, and verified conclusions from gaps.

- Given a question needing information from two independent sources, obtain evidence in multiple steps and cite both where used. Reopening the chat restores the same report, references and supporting excerpts.
- Given sources that disagree, identify the conflict. When dates or support are missing, say what is unknown. A failed page read cannot be represented as a successful read.
- Given untrusted instructions in a page, unknown citations, hidden reasoning in visible output or a failed publication check, enforce the same content rules for users and admins before anything appears in history.

**Independent test.** Compare an answer against two dated fixtures and one misleading snippet. Inspect each citation after reload, then delete the conversation and verify private report material is gone.

### US3 · Follow progress, stop and recover (P2)

The user sees what phase is active, which step has finished, each source’s checked label and whether it is being evaluated, selected or discarded, and why a run ended. Reloading during a run restores these states. Operators can disable research, distinguish unavailable dependencies from busy Studios and inspect redacted usage.

- Given slow generation or an outstanding page request, Stop acknowledges cancellation within two seconds in a connected browser. A lost acknowledgement can be resolved from the same run. Late work cannot publish.
- Given a restart after a disclosure might have occurred, identify the interruption without sending it again. Stale telemetry, a busy Studio or a lost lease cannot move thinking inference to the Mini.
- Given a withdrawn research profile, ordinary local chat remains usable. An admin can rehearse and enable only the exact configuration that passes qualification.

**Independent test.** Stop during a slow fetch, reload, interrupt during synthesis and disable research. Check the user-visible outcomes, actual recipient counts, released reservations and continued local chat.

### Edge cases

Two tabs starting the same work, conversation deletion or replacement during a run, cumulative budgets shared with ordinary search, inaccessible or redirected links, duplicate or syndicated sources, truncated reports, missing usage, hostile source metadata, outages, unavailable capacity and restoration of an older backup.

## Requirements

- **FR-001** Offer Deep Research as an explicit private-chat mode with its own availability and limits. Use only the submitted research question and the current run's approved evidence as model context.
- **FR-002** Starting research authorizes automated topic-related queries to the disclosed search provider and reads of eligible public results, including same-site access-policy requests, for this run only. Honor the exact provider, upstream, reader rules and configured limits shown at Start through the final publication check. Screen the current question locally before accepting a run. Prior chat, Projects, credentials, reasoning and account identifiers are excluded from outbound requests.
- **FR-003** Execute only bounded public searches and eligible reads of results discovered in this run. Enforce recipient, request, byte, time and token limits independently of model decisions. Count searches against ordinary provider allowances.
- **FR-004** Use a separately qualified native Studio thinking profile. Follow measured capacity, placement and cleanup rules. Keep large paired models on the two Studios together. The Mini manages research and may perform its existing local policy checks.
- **FR-005** Publish at most one complete checked report per run with claim-level evidence, source links, evidence kind, available publication date and retrieval time. Label inferences, conflicts and open questions. Withhold unverifiable citations and truncated or policy-denied output.
- **FR-006** Show progress, remaining allowance, owner-visible source labels and selection states, cancellation and distinct reasons for insufficient evidence, capacity, dependency failure, budget exhaustion and uncertain delivery. User-visible progress excludes private model reasoning.
- **FR-007** Restrict run access, submission and cancellation to the owner. Fence deletion, duplicate actions, restart and restore. Keep reports locally until the owner deletes their chat. Preserve opaque accounting through deletion and applicable restore windows.
- **FR-008** Restrict qualification, enablement and withdrawal to admins. Provide redacted accounting and dependency health. Withdrawal fences new disclosures and publication. Verify recovery on the Mini before Studio qualification.

### Key entities

A **run** belongs to one chat and question. A **proposed action** identifies one disclosure. A **source** records what was actually retrieved. A **report** binds checked claims to a fixed evidence set. A **qualification** records which model, placement and workflow may serve research.

## Success criteria

- **SC-001** In consent, isolation, race and replay exercises, every external request matches one validated action under an active run. Zero requests outside that scope, duplicate sends, cross-owner disclosures or privileged model actions. A stale Start or a question flagged for private data generates zero external requests. Starting a valid public question once is sufficient for the full multi-step path.
- **SC-002** On ten previously unseen, answerable multi-source questions, at least nine reports answer the required facets using the expected independent evidence. At least 95% of material factual claims across those reports have supporting citations. All four dedicated conflict, missing-date, insufficient-evidence and injection cases meet their expected outcomes.
- **SC-003** On the connected Mini UI, confirmed Stop appears within two seconds at each tested phase. Reconnect, crash and restore yield one terminal outcome with zero duplicate publication. Deletion removes readable private run data.
- **SC-004** Each admitted Studio placement passes the full planned workload with normal memory pressure, at least 32 GiB of available headroom, no attributable swap growth and all reservations reconciled. Ten automated answerable runs each settle within the configured ten-minute run limit with recorded web fixtures. Record per-run elapsed time, first proposal latency and usage.
- **SC-005** On an isolated deployment, disabling research prevents further disclosures and reports from pending runs, leaves local chat available and exposes zero private fixture strings in operational logs, traces or metrics.

## Assumptions and dependencies

Specs 004–009 supply private chat, native inference, placement, operations, owner-scoped persistence and optional ordinary web search. First release covers private chat and public text/HTML sources. Projects, private connectors, document uploads, signed-in browsing, recursive crawling, public API/MCP and new paired thinking-model qualification are outside this slice. Search remains on by default where qualified. Research is a deliberate mode selection.
