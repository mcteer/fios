# Project data model

The Mini's native service stores Project content and approval receipts in its private content database. Mode qualifications live beside model qualifications in its job ledger. Use the existing opaque identifier, request-key and owner conventions. The jobs ledger stores operational metadata, including qualification decisions and evidence digests. Foreign keys and ownership checks resolve all nested objects within one Project.

| Canonical field | Constraint and meaning |
| --- | --- |
| Project.owner | Immutable, derived from trusted local identity. |
| Project.kind | Campaign or coding, fixed at creation. |
| Project.title | Nonblank UTF-8, at most 320 bytes. Private owner-facing metadata. |
| Project.settings | Pinned authoring preset revision and owner-editable table preferences, at most 4 KiB. Preferences are private by default. |
| Project.version | Positive monotonically increasing edit version. Compare before mutations that affect Project settings or lifecycle. |
| Entry.kind | Canon, character, faction, place, recap, source, review, note or handout. Recaps have an owner-supplied session sequence for chronological ordering, independent of edit time. |
| Revision.content | Immutable UTF-8 title (up to 320 bytes) and body (1–16,384 bytes). |
| Revision.parent | Previous revision of this entry, empty only for its first revision. Append using expected head and a single transaction. |
| Revision.state | Proposal, accepted or dismissed. Review decisions are append-only events. The accepted head continues to serve while proposals await review. |
| Revision.audience | Private by default. The player designation requires review of the exact title and body. Supersession, withdrawal or editing invalidates the old player edition. |
| Revision.sources | Ordered references to exact input revisions, or an owned chat turn plus user/assistant message side. Manual originals carry owner provenance. Source captions and back-links are private. |
| Generation.context | Immutable private snapshot of owner, Project, audience, mode, preset, source lineage, exact transcript, profile, policy revision and mode qualification decision sequence. Only release while context authority is still current. |
| Generation.mode | Campaign, one-shot, session or handout. Only handout mode prepares a player edition. |
| ModeQualification.key | Exact writing mode, immutable model profile revision (including runtime and placement), application preset digest and active publication policy revision. Derive these from trusted manifests. |
| ModeQualification.decision | Append-only catalog sequence for a pass, fail or withdrawal against the key. A pass references the digest of the validated real evaluation report and its frozen suite version. Only the latest decision for the key in the current ledger incarnation can enable serving, and its evidence must match the required suite. |
| ApprovalReceipt.request | Opaque receipt ID plus a unique owner, Project, ledger incarnation and request key. Bind to the preview token, edition and reviewed rendering by a digest of the request. Contains no handout text. |
| ApprovalReceipt.state | Starts pending. One conditional settlement sets approved, denied, stale or failed. A successful settlement and the matching Handout.approval commit together. The receipt records the historical outcome. Current download eligibility is checked separately. |
| Handout.approval | Binds exact rendered bytes, entry revision, current policy, reviewed player edition and dependencies. Withdraw or invalidate before any further preview or download on change. |

Pin proposals to the accepted revision they were based on. Keep source revisions backward-only within the Project to avoid cycles. A copied chat message is an independent owner-authored import with a private source reference. Deleting its original chat invalidates the link only. Project deletion clears content, review history, snapshots, titles and related receipts containing private data. Retain only opaque replay fences and existing redacted job accounting.
