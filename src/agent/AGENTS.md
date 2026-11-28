# AI harness development

Follow the repository's root engineering instructions. Use Pydantic AI for model orchestration and install the locked slim distribution. Keep deployment authorization, job admission, resource checks and publication decisions in the control plane or native runtime boundaries that own them. Keep runtime prompts in versioned code or configuration. This file guides repository work.

## General chat and coding

Preserve conversation roles, model selection, validated context limits, cancellation and ledger usage across changes. Use deterministic fixtures for prompt assembly, denied tools and failed publication. Run the private browser and native acceptance cases when changing serving behavior. Keep coding review scoped to defensive findings and remediation.

## D&D content

Use the versioned [authoring profile](authoring.toml) as the starting point. Test campaign, one-shot, session and handout behavior independently. Keep player-facing material scoped to visible canon. Treat newly proposed lore and edits to canonical Project facts as separate actions.

## Image generation

Keep aspect ratios, styles and species cues in the versioned authoring profile. Validate image requests and publication through the image workflow's own policy. Include fixture checks for aspect ratio, audience and policy outcomes when the image workflow is implemented.

## Tracing

Keep Logfire integration opt-in and scoped to an approved destination. Use model alias, timings and outcome for routine traces. Disable raw prompt, answer, tool payload and binary capture by default. Verify redaction with synthetic fixtures before enabling any exporter. [Pydantic AI testing](https://pydantic.dev/docs/ai/guides/testing/) · [Logfire instrumentation](https://pydantic.dev/docs/ai/integrations/logfire/)

## Choosing a workflow or skill

Share model orchestration across workflows. Give a workflow a distinct entry point when its output schema, model modality, permissions, or publication checks differ. Chat and D&D text can share the text path with explicit server-selected modes. Image generation has its own artifact and publication lifecycle. Keep the checker isolated from generation.

Use explicit instructions or a typed Pydantic AI capability for behavior required by a workflow. Consider Agent Skills for optional, reusable procedures the user or model can select, such as a one-shot planning method. When tool-enabled workflows are introduced, load reviewed skills from a dedicated application-owned library. Keep repository development instructions outside that library and enforce all permissions in code. [Pydantic AI capabilities](https://pydantic.dev/docs/ai/capabilities/overview/) · [Pydantic AI Skills](https://pydantic.dev/docs/ai/harness/skills/)

Consider subagents when a task benefits from an independently evaluated specialist with its own model, context, or output schema. Prefer application-controlled handoffs for required steps. For model-selected delegation, authorize each named delegate and pass only the context it needs. Share the parent deadline, cancellation, and request/token budget. Account for each model call under its own profile and compare quality and latency with the single-agent baseline before adoption. [Pydantic AI multi-agent guide](https://pydantic.dev/docs/ai/guides/multi-agent-applications/)
