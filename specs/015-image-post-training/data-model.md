# Post-training records

The private operator store keeps source evidence and content outside Git. There are two specialist identities, narrator and artist. Scene and one-photo serving receipts may differ in preprocessing and permissions, but any simultaneously enabled art modes must point to the same base, adapter digest and scale. The following are proposed domain records. Existing scheduler, identity, Project, policy and release records remain authoritative for their own lifecycles.

| Canonical field | Meaning and constraint |
| --- | --- |
| `Source.rights` | Approved evidence for specific purposes (training, validation or final evaluation), including provenance, required attribution, consent where applicable, expiry and withdrawal. Unknown or expired purposes are ineligible. |
| `Source.lore` | A shared lore reference identifies one or more of species, classes, places, weapons and items, its setting, source-attributed facts, visual cues and permissible variants. Examples used by either specialist must be descriptive. |
| `Source.family` | Stable opaque group for related works, campaign/session derivatives or the same person, including all source/target pairs and review distractors. One connected family belongs to one split. |
| `Source.split` | Exactly one of train, validation or final per dataset revision. A previously exposed final family becomes development material permanently. |
| `Trial.freeze` | Immutable digest binding capability, sources and split commitments, base/comparators, tokenizer or processors, config, trainer/serving versions, seeds, development baseline results, rubric and stopping rule. |
| `Trial.budget` | Positive ceilings for time, bytes and attempts; minimum free memory/disk, allowed placement and checks for fresh telemetry fixed before admission. Cumulative use carries across retries. |
| `Trial.state` | Planned → ready → running → completed, failed or cancelled. Enter ready after preflight. Unknown cleanup fences the lease. Terminal trials never restart under the same execution identity. |
| `Candidate.identity` | Content digest of an allowlisted adapter plus config, exact base and effective inference profile. Only finalized artifacts can be candidates. |
| `Review.result` | Immutable per-capability counts, per-slice scores, comparator identities, denominator, rubric and suite hashes, reviewer attestation, placement evidence and disposition. Missing results remain in the denominator. |
| `Decision.scope` | One capability, candidate, policy, preset and exact host; tied to an eligible evidence revision and the authenticated operator. |
| `Decision.state` | Held, enabled or withdrawn. Default held. Enabling requires a passing current review and operator action. Withdrawal invalidates in-flight uses and prevents replay of the former decision. |

A source ledger maps sources to trial freezes and derived candidates. The release ledger references reviews without copying content. A withdrawal walks the dependency chain, fences further use and records deletion or disposal of rights-limited copies. Keep only permitted non-content evidence. Trainer scratch, preprocessed caches, thumbnails, logs and checkpoints inherit source restrictions. The trainer identity cannot mount final references, prompts, answer keys or release credentials.
