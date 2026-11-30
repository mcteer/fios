# Spec 011 data model

Extend the private Project content transaction and native job ledger. Foreign keys cascade Project content deletion. Redacted operational evidence lives outside the content store. Reuse existing owner, immutable entry revision, job, claim, incarnation and request-key types.

| Field | Canonical constraints |
| --- | --- |
| Review.source | One server-resolved current head of a source entry in the actor's coding Project, selected as Python or JavaScript, within the existing 16,384-byte entry limit and the exact reviewer/checker context. Reject overflow before model submission. |
| Review.findings | Up to 16 findings within a 16 KiB checked report. Each carries static, model or both as origin, issue class, severity (low, medium, high), inclusive valid one-based lines, risk, suggested correction and ordinary regression advice. Deduplicate by normalized class and overlapping location, retaining both attributions. Cap overflow yields partial coverage. |
| Review.outcome | Pending, running, complete, partial, withheld, failed, cancelled or stale. Bind results to exact revision and qualified configuration. Only checked content is durably visible. |
| SandboxRun.intent | Owner and Project bound to source head, distinct test head in the same Project, one language, fixed profile digest, admission generation, incarnation and request key. Identical replay returns the original run. Altered reuse conflicts. |
| SandboxRun.state | Queued, running, passed, tests_failed, no_tests, timed_out, cancelled, stale or infrastructure_failed. Only a valid supervisor record for the active guest and lease can settle a test result. Normal runner completion with at least one reported test and no failures permits passed. Assertion failure or a test error yields tests_failed. Valid empty discovery yields no_tests. Missing or invalid completion on an otherwise active run yields infrastructure_failed. Console text and a bare zero exit cannot establish passed. Test results describe untrusted program behavior. |
| SandboxRun.cleanup | Pending, confirmed or uncertain. Record the run and guest identities before launch. Only confirmed absence of the guest, scratch and processes releases the reservation. |
| SandboxRun.output | Maximum 16 KiB combined stdout/stderr including truncation marking. Plain text only. Remove terminal controls and redact known secret patterns before publication check. Withhold on failed checks. |
| Qualification.key | Digest of capability, language, host placement, OS/runtime, model or guest image, scanner/rules, prompts, policy, limits and suite as applicable. Review and execution have distinct keys. |
| Qualification.decision | Admin append-only pass, fail, promotion or withdrawal with redacted evidence digest, sequence and current incarnation. Only the current matching promotion admits user work. |

The ledger reserves the worst-case content footprint against the existing owner quota before accepting work. Each terminal settlement releases that reservation once. Keep tombstones for replay without private bytes. Restore rotates incarnation, disables previous promotions and quarantines unresolved holds. Recover checked history only from a matched ledger/Project snapshot under existing deletion and restore procedures.
