# Implementation plan · Chat workspace

**Milestone** 013 · **Date** 2026-11-30 · [Feature specification](spec.md) · [Visual design](design.md) · [Contract](contracts/workspace.md)

## Summary

Deliver an end-to-end text chat slice first. Run the first design review against an isolated frontend on the Mini. Use fixture data to judge the empty screen, typing, reading and reopening. Extend that shell with inline research, private images and Project work. Keep privileged operations in a dedicated destination reached from the same navigation. The last rehearsal must use the persistent installation, its native Mini model and qualified Studio services.

## Technical context

- Keep the existing static HTML/CSS/JavaScript frontend in its OrbStack container and the Python standard-library HTTP/bridge boundary. Use system fonts or existing locally available Inter; load no external fonts, trackers or UI kits.
- The native Mini controller owns the existing matched SQLite content and job stores. Model processes remain native to their respective Macs. No service relocation, new model or frontend toolchain is required.
- Apply the existing Pydantic AI harness only to existing model workflows. Routing the UI does not require a new model agent. Use explicit choices first, bounded deterministic routing for clear requests, then a clarification for ambiguous consequential actions. Never infer an executable action from a filename, attached content, retrieved page or model response.
- Initial targets are 390 px and 1440 px plus 320 px reflow. The design defines the main visual states and the spec sets interaction latency and acceptance criteria. Validate on the Mini with desktop WebKit, keyboard, VoiceOver and touch/mobile viewport coverage.

## Constitution check

| Principle | Design and acceptance consequence |
| --- | --- |
| Capacity and reservations | Read live catalog and scheduler states. Track reporting, stale measurement, queued work and unavailable inference independently. Prove the distinction with a controlled worker outage. |
| Authority and publication | Native owner, role, qualification, expected revision, audience and consent determine each result. Cross-owner, stale, withheld and replay cases must pass before release. |
| Trusted Mini and network | Keep the installed entry point loopback-only. Images and source attachments stay local. Existing ordinary-search and research gateways remain the only intended external reads. |
| Mini before Studios | Rehearse migration, UI and services on the Mini with synthetic workers. Use qualified, unchanged Studio services after the Mini passes. If a worker source must change, stop promotion and qualify its new fingerprint. |
| Cleanup | Record task-owned resources, restore the preview, remove only disposable images/containers, fixtures and user-approved rehearsal data. Verify health again. |

The same checks apply after design review and at installation. Keep capability and safety constraints from 007–012.

## Project structure

| Location | Planned change |
| --- | --- |
| src/frontend/chat.html, chat.js, style.css | Shared shell, transcript, sticky composer, plus menu and sidebar. Split focused browser modules where lifecycle is shared across entry routes. |
| src/frontend/projects.html, projects.js, overview.html, operations.js, dashboard.py | Reuse the domain forms and their existing approvals in Project and Cluster views. Retain direct-route behavior and overview-only support. |
| src/backend/core.py, chat_bridge.py, native_chat.py | Bounded workspace routes, CSRF/CSP on all aliases, owner-derived requests, availability reporting and checked binary reads. |
| src/backend/conversations.py, projects.py, project_art.py, art_storage.py, project_backup.py | Persist scoped timelines and receipts. Introduce conversation-private media and explicit lifecycle rules while keeping existing IDs and matched recovery. |
| tests/test_chat_web.py, tests/test_foundation.py, tests/macos/ and domain suites | Verify route compatibility, data transitions, real-browser input and the installed service. Keep portable coverage in GitHub CI and hardware-specific checks on the Mini. |

## Delivery slices

1. **Navigation and the first reply.** Use the existing text workflow for a working new-chat screen first. Serve chat at / when configured. Keep /cluster and the base overview functional. On basic Mini outage preserve the draft and name the affected service. Use a new small URL/selection controller shared by desktop and mobile with a per-selection generation token to discard late responses. Prototype the two screenshot states as actual UI on the feature branch. Review the empty and active states before elaborating panels.
2. **History and tools.** Build owner-scoped workspace reads over existing checked sources. The previous eight-turn read is insufficient for history. Import legacy turn positions once, keep existing native turns authoritative, and join research reports to their existing turn. Use a stable per-thread sequence for other tool items. Cap each page, deduplicate admission retries and check result visibility every time. Reconcile lost acknowledgements against existing native keys. Keep the browser's one active stream attachment alive across view changes where possible. Respect its real expiry, stop and reconnect rules. Private image-first chats get a safe generic title until a title passes the existing check.
3. **Standalone art.** Introduce an explicit media-scope record with exactly one conversation or campaign owner. Backfill every legacy campaign media scope using its existing Project ID. Migrate the requests' scope foreign key in a verified transaction, retaining edition IDs, approval tokens, fingerprints and checked bytes. Recompute quota from scope ownership; verify same limits when an owner has both kinds of images. Expose private text-to-image in a new chat when the library is empty. Two-image editing remains in its qualified campaign flow, discoverable in context. Avoid opening a photo picker for the deferred single-photo operation.
4. **Projects and uploads.** A project-scoped thread uses the existing ownership, revision and context selectors. Persist memory scope in the existing Project settings. Filter completed exchanges by owner, source and destination scope, deletion and current publication policy before ranking for relevance. The shared folder tree reads paginated chat titles when expanded. Include only applicable scoped material on model calls. Library selection shows exactly which note or source revision will be used. An ordinary attachment is local, previewable text. Keep its user instruction and data separate through submission; include a readable representation in the checked turn. Check the model context budget in addition to the transport size. Pasted excerpts and attached code never initiate code execution. Canon, run and publication controls use their existing independent approvals.
5. **Administration and validation.** Follow the [dashboard design](design.md#cluster-dashboard) for the host comparison, incident drill-down, usage and maintenance views. Apply the chat typography, navigation and focus system throughout. Cluster writes stay on the operations bridge with expected generation and explicit confirmation. Finish access, outage, assistive-technology and installed end-to-end checks before defaulting the full installation to the new shell.

## Data, threat review and recovery

Introduce the next content schema version with serialized migration, backup validation and mixed-history fixtures. Empty stores, version 7 stores and all supported older upgrades must reach the same schema. Verify row counts, digests, foreign keys, legacy shares, tombstones and owner quotas before and after restore. Keep native receipts and links atomically consistent or recoverable by exact key. Cap retained timeline metadata within the owner budget. Never mirror artifact bytes or publication verdicts in the timeline. [Data model](data-model.md)

The browser, markup, uploads and model results are untrusted. Render text safely, encode code literally, allowlist source links and bind action controls only to native metadata. Revoke old image blob URLs on selection change or withdrawal; recheck the source on download. Reject malformed or foreign references, absent CSRF, wrong roles, stale grants, unsupported files and over-limit frames at the native boundary as applicable. Stage real-person photos only after explicit permission. Exclude all attachments and private Project entries from automatically generated public queries. Offline research fixtures must capture outgoing requests to verify this boundary. External search approval does not authorize transmitting a private attachment.

Record the currently installed frontend digest and controller version and take a validated matched backup before migration. A frontend-only rollback can restore the previous frontend against the compatible upgraded controller while preserving post-upgrade data. The 012 controller and verifier reject schema versions above 7. Controller rollback requires a tested compatible forward repair or a separately authorized matched restore with a documented cutoff and reconciliation of later writes. Restore in isolation first. Freeze writes before any destructive recovery. Recheck disabled grants, content gates and worker health before reopening. [Validation and recovery walkthrough](quickstart.md)

## Complexity tracking

Two changes cross UI boundaries. Durable mixed history needs an owned native timeline to survive restarts and honor revocation. Standalone images need an explicit owner outside a campaign. Browser-only storage and silently picking a campaign cannot satisfy either invariant. Keep existing routes, domain actors, publication services and model runtimes as the implementation seams.
