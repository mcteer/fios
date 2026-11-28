# Feature specification · Live web search in private chat

**Milestone** 009 · 2026-11-28 · Roadmap T011 · Private Mini web UI

## Clarifications

### Session 2026-11-28

- Q: Which provider should serve the first live web search? → A: Self-hosted SearXNG on the Mini. The query preview identifies the upstream engine that receives the approved query.

## User scenarios and testing

### US1 · Choose what leaves my chat (P1)

Web search is selected by default in private chat and coding once available. A user can turn it off and can submit a local-only turn without sending a query. When searching, the user reviews the exact editable query and destination before sending it. This gives the user a way to find fresh evidence without disclosing the surrounding conversation.

1. Given a local-only turn, sending it produces no search traffic. Opening, editing or dismissing the preview also produces none.
2. Given a preview, confirming it sends only the displayed query to the disclosed search service and its named upstreams. Changing the query or destination requires fresh consent. Two submissions of the same confirmation consume at most one search.
3. Given an expired preview or a conversation belonging to another user, confirmation is refused before any external request. Admins have the same owner and content checks.

**Independent test.** An observer at the provider sees only the confirmed query. A private canary in chat history never arrives.

### US2 · Verify a fresh answer (P1)

The user can distinguish retrieved evidence, the model's answer, and gaps in the evidence. Each material web-derived claim points to a source the user can inspect later.

1. Given usable search excerpts, the approved answer identifies supporting sources by title, link, retrieval time and publication date when supplied. Opening the conversation again restores the published answer and its references together.
2. Given conflicting excerpts, missing dates or thin evidence, the answer identifies uncertainty or abstains. It never claims to have read a page that supplied only a search excerpt.
3. Given an unknown citation, a failed publication check or an unsafe link, the affected output is withheld. Retrieved instructions cannot initiate another search, access a Project, or invoke a tool.

**Independent test.** For a fixed current-information question, inspect each cited excerpt against the answer, then reopen and delete the conversation.

### US3 · Recover from unavailable search (P2)

The user can stop a request and understand an outage or quota refusal. The operator can disable web access without interrupting ordinary local chat.

1. Given an exhausted allowance, outage, timeout or empty result, show a specific status. A retry that could send the query again requires a fresh confirmation.
2. Given a running search, activating Stop shows the confirmed cancellation within two seconds in the connected Mini UI. If the response is lost, the UI shows that confirmation is pending and reconnects to the original receipt. No late answer is published and no search is silently repeated.
3. Given a disabled or unhealthy service, ordinary searches stop. The operator sees health and usage counts without private content. Ordinary chat still works.

4. Given passed local checks and ordinary search still off, the local admin can authorize and then confirm one previewed public test query for one named upstream. A successful trial produces release evidence. Enabling ordinary search is a separate admin action.

**Independent test.** Interrupt a slow search, reload the UI, disable the provider, and complete a local-only turn.

### Edge cases

Duplicate tabs, consent expiring at dispatch, deletion in flight, changed provider configuration, ambiguous delivery across restart, unsafe source addresses, malicious markup, oversized responses, insufficient model context and missing model capacity all need observable outcomes.

## Requirements

- **FR-001** Offer opt-in search in private chat and coding, with editable plain-text query, exact destination disclosure and explicit per-request confirmation. Select Web search by default when the profile and service are qualified and available. Let the user switch it off and remember that choice on that browser.
- **FR-002** Bind each confirmation to the owner, conversation, exact query, provider configuration and expiry. Repeated or concurrent confirmations dispatch at most once. Enforce authorization and publication controls independently of role.
- **FR-003** Send only the approved query and fixed search settings. Restrict destinations and response sizes, omit private context, disable tracking and prohibit automatic page visits, previews or onward requests to result sites.
- **FR-004** Use a bounded set of search excerpts as untrusted evidence. Require identifiable supporting citations for externally grounded claims, label excerpt provenance, distinguish publication and retrieval dates, and communicate conflicts or inadequate evidence.
- **FR-005** Publish only checked answer text and checked source details. Suppress unsafe links, unsupported citation identifiers, tool instructions as actions and private reasoning. Search must grant no administrative or Project capabilities.
- **FR-006** Restore citations with their approved answer on owner-authorized reads and remove them through chat deletion. Protect queries, excerpts and citations from other users, operational logs and traces.
- **FR-007** Enforce owner and cluster budgets, timeouts and concurrency before sending, including across simultaneous requests and restarts. Distinguish provider usage from inference usage.
- **FR-008** Provide accessible progress, cancellation and distinct empty, unavailable, quota, expired, indeterminate and withheld outcomes. Prevent replay and stale publication after cancel, deletion or restart.
- **FR-009** Use the operator-selected self-hosted search service on the Mini. Let only an administrator enable or disable the approved service. Keep local chat usable through search outage and rollback, expose redacted health and counts, and keep the Mini private.
- **FR-010** Before ordinary enablement, require passing model/workflow checks for the selected profile and a successful live trial for the exact provider configuration. Only the local admin can authorize that trial, limited to one confirmed public fixture query and one pinned upstream after local checks pass. Preserve ordinary chat, coding, Projects and existing model placement.

**Key entities.** A search consent records what the owner authorized. A search attempt records execution, budget and outcome. A source citation identifies an excerpt attached to one approved answer.

## Success criteria

- **SC-001** Across ordinary chat, preview, decline, edits, denied ownership, expired consent and duplicate confirmation fixtures, the observed outbound requests match exactly the authorized query and count. Private canaries never leave.
- **SC-002** On ten held-out answerable questions, at least nine yield an answer with every material external claim supported by its cited excerpt. All displayed citations resolve to an approved source for that turn. All four insufficient/conflict cases abstain or qualify their claims correctly.
- **SC-003** All injected-evidence, redaction, denied-publication, deletion and cross-owner checks pass with zero unauthorized actions, visible withheld bytes or private payloads in observability.
- **SC-004** In bounded local provider-failure fixtures, a terminal search status appears within 15 seconds of provider dispatch. For active searches in the connected Mini browser, at most two seconds elapse from activating Stop to the first visible, server-confirmed cancelled state. The interval includes the request, durable cancellation, response and rendering. Independently, late provider and model completions after committed cancellation publish zero answer or citation bytes. Reload, retry and restart never duplicate provider dispatch or inference charges. These deadlines measure search and cancellation, independently of model generation time.
- **SC-005** In the Mini browser rehearsal the operator disables the service, verifies zero subsequent search traffic and completes a local chat turn. With ordinary search off, one admin-authorized, confirmed public fixture query reaches exactly one pinned upstream and returns at least one usable citation. Replaying the confirmation sends zero additional requests. An incomplete, failed or mismatched trial cannot enable ordinary search.

## Assumptions and dependencies

Spec 004 supplies private conversation ownership and publication. Spec 007 supplies qualified Pydantic AI orchestration, accounting and supervision. Spec 008 Project search remains a local library operation. Multi-step Deep Research, Studio thinking-model qualification, full-page retrieval, public API/MCP and public ingress retain separate milestones.
