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

- Implemented: Pi's structured requests pass through a separate private conversation owner, existing
  scheduler grants, input checker, pinned template, worker protocol and publication check. The controller
  validates tool names, argument shapes and call/result IDs. The model profile carries a distinct
  `structured_tools` setting and production qualification requires a passing `tool_roundtrip` check.
- Verified: 82 portable tests ran with six opt-in skips. The enrolled Studio fixture completed a tool call
  and returned a final answer after consuming the tool result. Installed Pi 1.7.0 also completed a two-turn
  file read with its default tool declarations against the HTTP facade and a fixture bridge. These checks
  used synthetic model output.
- Live rollout: the controller needs the updated native code and the permanent Studio worker needs a
  signed release and an exact tool-capable profile. Studio A has the verified Flash Next weights and a
  tool-aware template. The permanent release directory is root-owned and unavailable to the current SSH
  account. No noninteractive sudo authorization is available. Archived text and paired rehearsal evidence
  belongs to separate controllers and cannot attest this tool-capable release.
- After the signed release is available, exercise a real Pi tool round-trip, context refusal, cancellation
  and publication through the permanent worker and policy. Record the exact passing qualification, promote
  `coding`, then enable the authenticated loopback service and Pi provider. Paired reasoning remains
  text-only until the paired runtime has its own structured tool support and qualification.

The installed controller and both Studio workers have fresh heartbeats. Both Studios are configured
with the same pinned Flash Next runtime. Isolated Flash Next tool generation and two SQL publication
controls passed. The live publication checker withheld the benign tool request. The alias remains
inactive. The default Pi project prompt measured 8,083 input tokens against the profile's 7,168-token
input allowance. Before publication, qualify a longer context and structured-tool publication.
The proposed API IDs are `flash-next-edge-a` and `flash-next-edge-b`. Each restricts admission and
worker grants to its qualified Studio and requires that worker to report the exact active revision.

## Longer-context candidate

The controller can bind a dedicated coding checker using `--coding-policy-port` and
`--coding-policy-revision`. Start the independently pinned checker with
`--variant structured-coding --input-limit 12288`. The ordinary chat checker keeps its
existing policy binding. The coding checker reviews tool declarations as context and assesses
requested actions and arguments under the same publication criteria as ordinary chat.

The `flash-next-instruct` sampling setting pins Qwen's documented instruct preset on
MLX-VLM. A candidate with 12,288 total tokens and 1,024 output tokens needs fresh end-to-end
qualification. Before promoting it, verify the unmodified Fios harness startup context and
tool history, fail-closed publication, cancellation, memory bounds and both Studios'
runtime identities. Update the fx and Pi context limits after the serving profile passes.

The 12,288-token candidate fit the normal Pi startup request and completed an isolated Flash Next
tool round trip. Its separate checker passed five structured controls, the normal Pi input and
publication controls, and the twelve existing release controls. A shorter diagnostic without the
harness's workspace metadata produced an incorrect absolute path. The full request resolved the
workspace-relative file correctly.

Fx emits several leading instruction messages. The API folds them into the single leading system
message required by the Flash Next template, preserving the blocks' order and content. The normalized
fx startup request measured 11,519 input tokens, exceeding the 12,288-token profile's 11,264-token
input budget. The next candidate uses 16,384 total model tokens with a 16,384-token structured checker.
Both caps require fresh verification and are not advertised in the live client configurations yet.
