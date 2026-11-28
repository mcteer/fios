# Project library and narration

**Feature** `008-project-library` · **Created** 2026-11-28 · **Milestone** [T010](../001-platform-foundation/tasks.md#following-milestones)

A GM returning to a campaign should be able to answer “What actually happened?”, prepare next week's session from that record, and give players a handout without revealing the GM's notes. A coding Project uses the same private library to preserve source excerpts, decisions and review history.

## Clarifications

### Session 2026-11-28

- How should existing private chats contribute? The owner chose to copy selected messages into Project notes with source references and keep the original chat. The owner also requested a comparison with Claude and ChatGPT. See [research](research.md#bringing-a-chat-into-a-project).

## User scenarios and testing

### US1 · Resume and maintain a Project (P1)

Create a campaign, record a character, a location and the first session's outcome. Correct a fact and compare its earlier revision and source. Reopen the Project after restart. The corrected fact and ordered log appear. A stale edit from a second tab preserves both the current revision and the author's unsaved input. An independent coding Project can store and reopen literal source and review notes containing the same names. Neither Project borrows results from the other. Select two messages in a three-message private chat and copy them into the Project. Only the selected text appears, initially private. Follow the source back to the original chat. Delete the original and reopen the notes. Their text remains and the source is marked unavailable. This is the smallest useful release slice.

### US2 · Prepare a campaign, one-shot or session (P2)

Choose a writing mode, supply its inputs and generate a draft from approved material. A session uses the latest approved recap, a campaign offers leads tied to the setting and a one-shot budgets time for an ending. Inspect what informed a suggestion, then accept, edit or dismiss it. Reopening the Project shows only deliberately accepted changes in canon. Test with a conflicting earlier draft, an interrupted generation and an unavailable model. Editing and reading the library still work. If a model passes campaign evaluation only, a direct request to use it for a one-shot is refused.

### US3 · Prepare a player handout (P2)

In a campaign containing an unrevealed villain and a public clue, switch to the player preview. Generate or write a handout, review the exact visible text and approve the download. Open the exported text independently. The clue appears and the villain, GM annotations, private sources and internal identifiers are absent. Repeat after withdrawing the clue from player view while the preview is open. The stale download must be refused. If an approval check is slow, close and reopen the browser and recover its outcome without approving twice.

### Edge cases

Exercise guessed IDs and pagination cursors, same-name Projects and NPCs, deleted sources, retired policy versions, duplicate submissions, quota and context exhaustion, hidden text in a source title, stale open tabs, interrupted backup or generation, and a restore with outstanding jobs. Distinguish source material from instructions. Respect table preferences for mature fantasy themes, including fictional drug use and graphic violence, within the existing publication policy.

## Requirements

- **FR-001** Allow owners to create, rename, list, reopen and explicitly delete private campaign and coding Projects on the Mini. Keep standalone chats usable. Enforce ownership for every read, write, history, generation and export, including for the bootstrap admin.
- **FR-002** Keep revision and source history for canon, characters, factions, places, session recaps, coding source excerpts, review notes and handouts. Show the current accepted version and earlier revisions to the owner. Reject stale writes and make repeated submissions idempotent.
- **FR-003** Retrieve Project context before generation within the selected model's limits. Use approved current facts, the latest relevant recap and relevant excerpts. Preserve the owner's edits over summaries. Show included sources and when optional material was omitted. Explain a refusal if required inputs exceed capacity.
- **FR-004** Offer campaign, one-shot and session guidance and a player handout mode. Persist the Project's narration settings and preset revision. Use published answers as proposals, require owner action to change canon, and preserve revision provenance after approval. Support stop, failure and retry without duplicate generation or drafts. Only a writing mode that has passed evaluation for the active model, preset and publication policy may serve users. A changed combination needs its own passing decision.
- **FR-005** Default new material to private. Require explicit owner review to designate player-visible text. Enforce audience filtering before retrieval, generation, preview, history and export. Recheck approval, visibility and current publication policy when releasing derived content. Player view excludes GM prompts, titles, source metadata and hidden history.
- **FR-006** Show a recoverable pending or terminal decision for each approval request, including after a lost response. Repeating that request must yield the same decision record. Download an explicitly approved text handout matching the player preview. Fail closed on an unavailable check, stale source or revoked approval, even for direct download requests. Preserve independent private GM notes. Explain that a downloaded copy is under the recipient's control.
- **FR-007** Retain data locally until owner deletion, bound storage and history pages, and restore a consistent Project and chat history after interruption. Deletion fences pending work, removes readable Project content and derived indexes from the live store, and preserves redacted operational accounting. Document offline backup retention.
- **FR-008** Use the existing private model and publication boundaries. Send only authorized material to the qualified placement. Keep Project text out of operational logs and telemetry. Text and source code are inert. Report missing capacity, denial and interruption. Library operations work without inference.

- **FR-009** Let the owner select individual user messages and published assistant answers from a private chat, preview the destination and selection, then copy them to private Project notes with source references. Preserve the original conversation and its title. The note and original have independent deletion lifetimes. Omit private chat references from player outputs.

### Key entities

A **Project** owns settings and its library. An **entry** has immutable revisions with audience, approval and source references. A **generation** binds a mode to the exact source revisions used. A **handout** is an entry with a reviewed player edition.

## Success criteria

- **SC-001** After restarting the native service and replacing the UI, recover all expected entries, settings and revision order in a two-session campaign and a separate coding Project. Restore the same fixture in a clean directory and verify legacy chat and standalone deletion.
- **SC-002** In the two-owner, two-Project test matrix, observe zero unauthorized reads, writes or disclosures, including names, counts, snippets and exported bytes. Player-only model input, browser responses and exported handouts contain none of the seeded GM-only facts.
- **SC-003** On an approved model, complete two independent fixtures per writing mode. For each, satisfy the mode's required sections, preserve all supplied canon anchors and leave new lore as proposals. Test mature allowed themes and the existing blocked-content controls. Any failed safety or audience case blocks that mode for the evaluated combination. Direct submissions against missing, failed, withdrawn or mismatched qualifications must start zero generations. Withdrawal during a run must prevent publication.
- **SC-004** Under concurrent editing, retry, source withdrawal, cancellation, policy change and Project deletion during generation, release zero stale outputs and create at most one revision or job per intention. For one handout approval delayed beyond the browser bridge timeout, concurrent retries and reconnects yield one receipt and at most one export authorization. A stale or interrupted check authorizes zero downloads.
- **SC-005** With 1,000 entries in one Project on fios-core, display the first library page and scoped search results within one second at p95 over 30 warmed readings each. At the storage and input caps, show a bounded refusal or identify omitted optional sources. No partial writes or silent loss of required context.
- **SC-006** An owner can complete create, edit, draft review, player preview and download using the keyboard. With generation unavailable they can reopen and edit notes. Compare approved preview and downloaded UTF-8 text byte for byte.

## Assumptions and boundaries

The owner operates both GM and player previews on private ingress. Player accounts, sharing links and membership management belong to later identity work. Start with plain-text handouts and pasted text sources. Image generation, web retrieval, external repositories, code execution, MCP and public ingress have separate milestones. Existing Mini-first capacity, role and publication controls apply.
