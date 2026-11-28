# Operations data model

| Field | Meaning and invariant |
| --- | --- |
| Observation.host | One configured inventory ID bound to its authenticated source. |
| Observation.freshness | Current only for the active session within ten seconds of controller receipt. Missing or expired capacity grants zero. |
| Dependency.policy | Host-owned mapping of service ID to required upstreams, desired state, readiness probe and fixed recovery action. Detect cycles before enabling. |
| Dependency.budget | Durable per-service attempt history, maximum three automatic attempts in a rolling ten minutes with at least 60 seconds between starts. Exhaustion latches failure until admin retry after repair. |
| Operation.key | Unique within controller incarnation and actor. Exact retry returns prior operation, conflicting payload fails. |
| Operation.target | Bound host, component, typed verb and expected state generation. Reject mismatches before effects. |
| Operation.state | Requested, waiting, executing, verifying, succeeded, reverted or failed-held. Persist phase before side effects. Hold exclusivity until reconciliation. |
| Release.identity | Signed catalog entry binds component, host class, artifact digest, architecture, dependency and state compatibility, allowed predecessor and a health window in whole seconds within the independent host ceiling (1–180 inclusive). |
| Release.deadline | Host-owned activation journal records boot identity and absolute elapsed-time expiry before service interruption. Immutable for this activation. An expired or unverifiable clock triggers immediate fallback reconciliation. |
| Release.previous | Locally present verified fallback for this component, retained across restart and tested for readability before activation. |
| Usage.attempt | Existing ledger attempt with one authoritative reporter. Input and output keep independent quality labels. |
| Usage.tariff | Immutable pricing snapshot at first accepted authoritative receipt, or explicit unpriced. Select the latest applicable UTC start for the exact profile. Store version, currency and exact decimal input/output rates per token. Aggregate only like currency/basis and avoid repricing history. |
| Tariff.schedule | Admin-provisioned append-only versions per exact profile with strictly increasing unique UTC starts, unique version IDs per profile, currency and finite nonnegative decimal input/output prices per token. |
| Event.reason | Bounded allowlisted outcome associated with actor, operation, transition, target, revisions and controller time. Excludes free-form output. |

Persist operations, release selections and events centrally. Persist activation position and last verified identity locally before acknowledging a switch. Keep the latest host/dependency snapshot per host. Derive dashboard aggregates from canonical receipts and events.
