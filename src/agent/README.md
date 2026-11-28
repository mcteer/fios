# AI agent harness

Use **Pydantic AI** for every fios-owned AI agent or harness. Define model instructions, typed tool inputs and structured results at that layer. Route model requests through fios admission and check model-proposed actions against the caller’s authority before execution. [Pydantic AI agent documentation](https://pydantic.dev/docs/ai/core-concepts/agent/)

Spec 007 schedules replacement and qualification of the custom harness as its first delivery. [Cutover tasks](../../specs/007-cluster-operations/tasks.md)

Pydantic AI orchestrates chat, coding, and checker model calls in the 007 cutover. Native adapters handle MLX transport, token bounds, and process lifecycle. The authoring profile contains the campaign and image presets. [Harness](harness.py) · [Inference adapter](inference.py) · [Authoring profile](authoring.toml) · [Development guidance](AGENTS.md)

The backend owns identity, authorization, job admission and the native host telemetry service. Future model-proposed actions go through those backend checks. The developer's Spec Kit skills live in the repository's `.agents/skills/` directory.
