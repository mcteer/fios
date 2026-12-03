# Studio coding inference

Pi must complete a coding turn against an operator-qualified Studio profile, request a tool that Pi offers,
consume Pi's matching response, and return a final answer. A reasoning model must preserve the separation
between private reasoning and public results. Admission, model selection, cancellation, usage and publication
remain under the native scheduler. Pi owns tool execution and its permissions.

Use structured OpenAI messages and tool definitions from API ingress to the verified native template.
Count the exact template with tools against the qualified context and reject oversized transcripts.
Store the structured request and checked result under the private job owner. Tools supplied by the client are
untrusted declarations. Bind native calls to those declarations and validate their arguments against the
supported schema. Reject malformed call deltas, duplicate IDs, unmatched results, undeclared calls,
unavailable profiles and withheld publication. Return tool calls only after publication succeeds.
Bearer authentication restricts this interface to the local Pi client. The controller has no tool executor.

- Complete in this increment: the native MLX adapter accepts structured definitions and history, checks the
  template with tools included, and reconstructs bounded, named calls from a completed native stream.
  The normal text path keeps its existing tool-call rejection. Portable tests cover native HTTP wire roles,
  fragmented calls, undeclared calls, invalid arguments, incomplete streams and measured usage.
- Next implementation: add a structured request and result contract to the controller and private job store.
  Carry it over the fenced worker protocol, validate tool argument schemas before publication, and expose
  the checked result through Chat Completions. Extend the existing API tests through the worker with a
  synthetic read result, then repeat with Pi and the pinned Studio release.
- Activation dependency: the live catalog has no coding or large-MoE qualification. Studio A has the verified
  Flash Next weights and a tool-aware template. Archived text and paired rehearsal evidence belongs to
  separate controllers. Verify the permanent runtime and policy identities, run the tool round-trip and
  profile qualification, then promote using the operator protocol. A paired reasoning profile also needs
  a tool-capable paired runtime. The local Pi service is not installed or enabled at this checkpoint.
