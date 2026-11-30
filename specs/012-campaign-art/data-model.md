# Campaign art data model

New private content tables live with Project content. Operational decisions and holds use the existing ledger. Opaque references below resolve within one owner, campaign and active ledger incarnation. Counts and media handles have the same visibility as the objects they refer to.

| Field | Canonical rule |
| --- | --- |
| ArtRequest.scope | Derived actor and owned campaign, current incarnation and an owner-scoped idempotency key. An identical normalized request replays its receipt. A changed payload conflicts. |
| ArtRequest.audience | gm or player. Default gm. Player requests resolve current approved player revisions and a separately reviewed player brief. Exclude private settings and history. |
| ArtRequest.brief | At most 4 KiB UTF-8 after normalization. Keep the submitted and effective inputs privately within quota, with ordered source revisions and approval identities. |
| ArtRequest.preset | Versioned realistic or fantasy style and one of the five authoring ratios and a low, medium or high resolution tier. Missing tiers on older briefs resolve to medium. Bind exact dimensions and selected SRD edition or supplemental source and per-subject species/lineage catalog revision, inherited anatomical traits, resolved skin or scale palette, character overrides and their provenance, subject to the same audience check as the brief. |
| ArtRequest.seed | Server-generated or user-specified unsigned 32-bit integer. A new intention may reuse a seed. Retain actual sampling configuration and version. |
| ArtRequest.state | queued → running → checking → ready. withheld, cancelled, failed or stale terminate without release. Commit exactly one ready edition and terminal receipt atomically. Worker loss holds capacity until cleanup is proven. |
| ArtRequest.reference | Optional private opaque reference ID, SHA-256 of its normalized PNG, exact dimensions and expiry. Binds the reference to its owner, Project, checked edit and lease. Keep source bytes in bounded controller memory before the edit and dispose them after claim, expiry, deletion or restart. |
| ArtEdition.media | Immutable canonical single-frame RGB PNG and digest, at most 4 MiB. Validate exact preset dimensions, byte length and digest before storage. Key by owned edition. |
| ArtEdition.approval | Bind audience, input approvals, edition digest, profile, pixel-check receipt, text-check receipt for description and policy sequence. Owner review required for player use. Withdrawal fences descendants. |
| ArtEdition.description | Plain text of at most 512 UTF-8 bytes, checked independently. Changes create a new reviewed edition. |
| HandoutEdition.binding | Current player text, approved player art and description, source approvals, renderer/version, policy sequence, selected style and SHA-256 of exact encoded PNG, digest of canonical title/clue/description and a joint checker allow receipt covering those inputs under the current incarnation. Owner approval is specific to those bytes. |
| HandoutEdition.file | One static 1600 × 1200 RGB PNG of at most 8 MiB. Exceeding the text layout or size budget fails before preview approval. Regeneration produces a new binding. |
| ArtDecision.identity | Admin decision sequence and evidence digest for host, runtime and model pack manifests, sampler, preset, brief/pixel/joint checker configurations, processors and thresholds, renderer, frozen suites and the verified independently scored local report specified in the plan. A changed component requires qualification. |

Keep opaque revocation tombstones through restore. An older compatible checkpoint can restore checked bytes while leaving them inaccessible pending current authority. Reserve storage for media before accepting work and convert that reservation to actual usage at commit. Count saved files, private metadata and outstanding reservations without charging a replay twice. Cascade Project deletion, fence access first and discard all partial bytes. Retain content-free usage counts.


The Studio declaration can include an independently scored single-photo recognition result. The controller requires its exact profile, sealed trial digest, twelve completed cases and at least eleven correct choices for photo-to-character admission. Head replacement has a separate receipt. For illustrated publication, version 3 local safety reports identify the Mini compositor by digest; only Studios evaluated with that exact executable can accept its composite PNGs.
