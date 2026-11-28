# Search records and lifecycle

The native Mini owns all private records. Add search tables to the versioned conversation content store. Keep only redacted accounting and qualification decisions in the operational ledger. Every private mutation resolves the conversation under trusted owner identity first. The following fields define the cross-service contract.

| Canonical field | Constraint |
| --- | --- |
| Consent.scope | Immutable owner, conversation, expected parent, incarnation, request key and selected model profile. Bind the private prompt and exact query to a keyed intent digest. Duplicate keys require identical intent. |
| Consent.query | Exact previewed plain UTF-8, 1–512 bytes, with controls and provider routing directives rejected. Never silently rewrite between preview and dispatch. |
| Consent.destination | Immutable provider configuration digest covering the actual downstream recipient set, endpoint, allowed settings and applicable attribution/retention rules. |
| Consent.expires | Five minutes from issue, single use. Recheck at dispatch. Invalidate outstanding consents on rollback, restore and configuration change. |
| Attempt.state | Previewed → claimed → retrieved → answering → published. Terminal alternatives are cancelled, expired, stale, empty, quota, unavailable, indeterminate and withheld. A confirmed attempt cannot return to previewed. |
| Attempt.charge | One pre-dispatch debit per claimed request. One active per owner, two cluster-wide, at most 10 per owner and 30 cluster-wide per rolling hour, tightened by upstream limits. No automatic retry or refund after uncertain delivery. |
| Attempt.job | Optional unique inference job, created only after eligible evidence exists. A single durable transaction binds its intent to the search. Ordinary worker reservation, attachment and usage rules apply. |
| Source.evidence | Per-attempt IDs S1–S5, deduplicated, with bounded plain title (256 UTF-8 bytes), public HTTPS link (2,048 bytes), excerpt (1,024 bytes), UTC retrieval instant and nullable supplied publication date. Drop malformed entries, preserve date precision. |
| Publication.sources | Ordered subset of exact fitted source IDs cited in approved answer, bound to job, transcript, current policy and checked display metadata. Private until the same commit makes both answer and references readable. |
| Trial.scope | Local admin grant for one isolated Mini canary receipt. Bind to current incarnation, approved public fixture query and preview digest, reviewed Mini profile/workflow, exact provider configuration and its single upstream. Expires with the five-minute preview. Consume once with the dispatch debit. Disable or withdrawal revokes outstanding grants. Restart or restore invalidates unused grants and cannot rearm spent grants. |
| Qualification.key | Exact alias/profile and placement, search instruction/assembler digest, checker policy, provider configuration, suite revision and passing evidence digest. Evidence binds both the profile-specific offline report for the intended configuration and the Mini live-canary receipt for that exact provider configuration. Only the provider evidence may be reused across independently passing model profiles. A newer withdrawal, config change or stale profile disables admission. |

A cancellation commits the terminal receipt and revokes publication authority together. If publication already committed, return its recorded outcome. Finish transport and worker cleanup under the existing holds.

A claim is durable before external I/O begins. Restart with a claim and no conclusive response settles indeterminate and spends its debit. Restored snapshots get a fresh incarnation and cannot resurrect consent, holds or publication grants. On deletion fence first, discard private query, prompt, source metadata, receipts and excerpts, then retain only opaque replay and accounting data. Delete unselected evidence and ephemeral raw provider data as soon as publication/terminal cleanup permits. Respect the existing private content quota for every retained byte. Backups follow existing private retention and restore rules.
