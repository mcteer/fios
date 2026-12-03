# Future work

The [original roadmap](001-platform-foundation/tasks.md#following-milestones) records the earlier milestones. New milestones are tracked here until their own Spec Kit work begins.

## Large MoE on the Studio pair

[Spec 006](006-large-moe-qualification/spec.md) qualified Qwen3.5-397B-A17B 4-bit for private chat and coding on the Studio pair after the comparable-model hardware release of [Spec 005](005-paired-studio-inference/spec.md). The GLM-5.3 conversion remains deferred pending a reviewed native loader. The [qualification record](006-large-moe-qualification/tasks.md#completed-qualification) captures the model and browser measurements. The [candidate comparison](005-paired-studio-inference/research.md#large-moe-candidates-after-spec-005) records pinned packs, size estimates, runtime dependencies and the 4-bit GLM quality comparison.

Use the approved trial path. Check two-rank support for the exact pack, license, expected partition sizes, replicated allocations and available disk before staging. Start at one active generation and the 004 workload of 8,192 total tokens including up to 1,024 output. Proposed comfort target is at least 32 GiB of measured available headroom on **each** Studio throughout load, full-context prefill and decode, with normal memory pressure and no increase in swap use attributable to the trial. Stop on a floor violation or missing telemetry. Record peak memory per rank, time to first answer, decode rate and the tested context/concurrency. Qualify longer contexts separately.

Reuse the verified 005 paired path and its matched reference workload. Run all large-MoE trials and serving only on the two Studios together. The Mini coordinates the work. Record the estimated single-host fit or refusal without a one-host load, even for a candidate that could fit. Judge the large profile on independent coding fixtures and a blinded campaign-writing rubric with thresholds fixed before the trial. Require correct publication, verified transport, cancellation, rank-loss recovery and clean release of both hosts. Promote only the exact passing configuration. Live web search and the research workflow retain their own milestone.

## Cluster operations

[Spec 007](007-cluster-operations/spec.md) takes up T009 after paired inference and large-MoE qualification. It covers the admin dashboard, dependency recovery, token and cost accounting, maintenance, and managed updates for the management container, native fios services and native MLX runtime. The Mini rehearsal precedes Studio rollout. [Implementation tasks](007-cluster-operations/tasks.md)

## AI harness adoption

Use Pydantic AI for all fios-owned AI harnesses, including chat, coding, campaign authoring and Deep Research. Spec 007 starts by replacing the existing custom orchestration for all serving and policy-checker paths. Complete tasks T001–T006, remove the old harness and verify the Mini and Studio paths before beginning any cluster operations implementation. Pin the dependency and verify cancellation, usage deduplication, answer-only publication and denial of tool calls before switching the live path. Reuse that integration for typed search and source-reading tools as those milestones land.

Use explicit workflow modes for chat and D&D text, and a dedicated image workflow with its own output and publication checks. Evaluate Agent Skills for optional, reusable procedures once the corresponding model profile and typed tool path are qualified. Use the same Pydantic AI orchestration across workflows. Consider a bounded research specialist only if an eval shows a measurable improvement over the single-agent workflow. Add opt-in Logfire tracing after reviewing destination and retention, with content capture disabled and redaction tested against synthetic fixtures. [Harness development guidance](../src/agent/AGENTS.md)

## Project library and narration

[Spec 008](008-project-library/spec.md) takes up T010. It covers owner-scoped campaign and coding Projects, selective copying from chat, canon and session history, narration presets, and player-safe text handouts. Its [implementation plan](008-project-library/plan.md) and [tasks](008-project-library/tasks.md) precede the later image handout and scoped MCP work.

## Live web search

[Spec 009](009-live-web-search/spec.md) takes up T011. It plans private chat and coding searches with per-query consent, bounded provider access and cited answers. Its [implementation tasks](009-live-web-search/tasks.md) include a Mini-first rollout.

## Deep Research

[Spec 010](010-deep-research/spec.md) follows live search (T011) and Studio operations (T009). Starting Deep Research in the Mini web UI authorizes the harness to search, read public results and pass evidence to the Studio thinking model. The final cited report appears in the same private chat. The feature passed isolated qualification with Qwen3-32B on Studio B and a live page citation in the Mini's browser. [Implementation plan](010-deep-research/plan.md) · [Tasks and verification](010-deep-research/tasks.md)

Reuse the live search provider. Let the model propose bounded searches and source reads through typed tools. Apply consent, egress restrictions, and time, token and request limits outside the model. Treat retrieved material as untrusted. Show progress, cancellation and explicit errors for unavailable search or Studio capacity.

Publish reports with claim-level sources, available publication dates, retrieval times, conflicting evidence and open questions. Use held-out fixtures to measure citation support, recency, coverage, latency and memory. Include search outages, cancellation and injected page instructions in qualification.

## Local defensive code review and Studio sandbox tests

[Spec 011](011-local-code-review/spec.md) takes up foundation milestone T012. Qualify defensive review of Python and JavaScript against labeled code and clean controls entirely on the cluster, starting with Flash Next. Offer ordinary tests as a separate, explicit action in a coding Project after per-Studio isolation qualification. [Implementation plan](011-local-code-review/plan.md) · [Tasks and release checks](011-local-code-review/tasks.md)

## Remaining milestones for v1

| Spec | Deliverable |
| --- | --- |
| 012 | [Campaign art and digital PNG handouts](012-campaign-art/spec.md). Evaluate Z-Image-Turbo, species anatomy and palettes, player publication and screen-ready PNG export under T013. [Plan](012-campaign-art/plan.md) · [Tasks](012-campaign-art/tasks.md) |
| 013 | [Chat workspace](013-chat-workspace/spec.md). A chat-first private UI on the Mini with a single composer, contextual tools and persistent navigation. |
| 014 | Inline diagrams in chat for technical architecture and general workflows. |
| 015 | [D&D model post-training](015-image-post-training/spec.md) for first-pass artwork, single-photo character likeness, and expert narration and Dungeon Master support. |
| 016 | Google sign-in, admin and user roles, scoped API keys, and private API and MCP access for coding harnesses. |
| 017 | [Public HTTPS ingress and v1 release](017-public-https-ingress/spec.md). Serve `fios.mcteer.dev` through Caddy with Cloudflare DNS-01 certificate renewal after private authentication qualifies. |

### Spec 013 · Private web UI

Make chat the main entry point on the Mini. Give users persistent navigation between conversations, coding and campaign Projects, and their handouts. Keep cluster operations easy for the admin to reach. Present search and Deep Research in the composer, code review and test runs alongside the selected source, and image generation and export in the campaign workspace.

Design the conversation, Project and operations screens together. Use a consistent type hierarchy, spacing, form controls and focus states. Check a long conversation, a dense operations view and a narrow phone layout in a real browser. Keep the composer and the current task’s primary action reachable by keyboard.

Accept the milestone on the persistent OrbStack installation. From its landing page, send a message to the Mini’s native small model and reopen the reply from history after a UI restart. Exercise Studio-backed research with citations, code review and an explicit sandbox run, and campaign handout generation and download. With the Mini worker stopped, verify that chat identifies the unavailable service and the admin view distinguishes a reporting Mac from an inference worker with fresh capacity. Restore the worker and send another message through the same UI.

### Spec 014 · Diagrams in chat

Generate a labeled diagram inline from a plain-language request. Prioritize technical architecture, network topology and data flows. Also support general flowcharts with decisions, branches and loops. A follow-up in the same chat can revise the diagram.

Use the supplied Vault architecture example as an acceptance case. The reader should be able to trace the internal load balancer to three Vault nodes across availability zones, identify the Auto Scaling group and VPC boundaries, distinguish per-node Raft storage from the KMS auto-unseal dependency, and see that leadership can move. Check labels, arrow direction and group membership against the requested architecture. For a general flowchart, verify both outcomes of a decision and the return path of a revision loop. Both examples must remain legible in the dark chat theme and on a narrow screen.

### Spec 015 · D&D artwork and Dungeon Master post-training

[Spec 015](015-image-post-training/spec.md) follows diagrams in the milestone numbering. Its [implementation plan](015-image-post-training/plan.md) and [task list](015-image-post-training/tasks.md) cover both quality improvements deferred from 012. First-pass D&D artwork matched four of eight fresh prompts. Single-photo character likeness scored five of twelve in blind recognition, with eleven required. The spec covers model post-training, separate blind retests and keeping Z-Image-Turbo for general artwork.

Post-train a narrator for D&D storytelling and an artist for D&D scenes and permissioned character portraits. Both learn species, classes, places, weapons and items. Evaluate setting fidelity, continuity and player agency on held-out adventures, and evaluate both specialists against the same lore briefs. Game rules, edition mechanics and adjudication are outside this milestone.

## Coding-harness access via API and MCP

Deliver in Spec 016 as the private identity and integration portion of [foundation milestone T014](001-platform-foundation/tasks.md#following-milestones). Qualify clients on private ingress. Spec 017 completes the public release.

- **Inference API.** Provide an OpenAI-compatible endpoint for model discovery and streaming chat completions. Route approved model aliases through the existing scheduler and publication controls. Verify cancellation on disconnect, token usage reporting and errors for unavailable capacity or exceeded limits.
- **MCP server.** Expose an initial set of read-only, user-scoped tools and resources for retrieving authorized Project context once T010 is available and checking owned job status. Check role, credential scope and resource ownership on every request. Verify that MCP credentials cannot invoke administrative actions or access another user's data.
- **Client qualification.** Run a real coding session using fios inference from Pi, fx.sh and a named VS Code extension. Record the tested versions, setup and supported API and MCP capabilities for each client. Exercise model selection, streaming, cancellation and, where the client supports MCP, the authorized tools. Verify revocation, access denial and quotas on both surfaces before public release.

## Model post-training framework

[Spec 018](018-post-training-framework/spec.md) turns the 015 D&D work into a supported Admin workflow for fitting, evaluating and managing local specialists. Prove reuse with unrelated text and image tasks. Carry forward early base capability checks, bounded Studio runs, disjoint data cohorts, first-attempt comparisons, independent promotion, withdrawal and rollback.
