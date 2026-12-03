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

## Harness and resource tuning

The local fx and Pi configurations cap a Flash Next agent run at 24 model responses.
The fx launcher uses the documented step limit and starts compaction at 80% of usable input
capacity. Pi keeps its built-in context compaction and uses a Fios-provider extension
to stop at the same turn budget. A repeating-read fixture stopped at 24 Pi requests.
The limit is a Fios setting selected to bound retries and context growth.

Qwen documents separate sampling presets for instruct and thinking modes, adequate output
space for multi-turn work, and preserving the reasoning history when thinking mode is used.
The instruct candidate uses temperature 0.7, top-p 0.8, top-k 20, min-p 0, presence penalty
1.5 and repetition penalty 1.0. The model profile owns these parameters. Fios has not
qualified a thinking-mode coding profile or a private reasoning-history transport.

Studio B completed a file-read round trip with the full fx context at 16,384 total tokens.
Studio A completed two dependent file reads and a final answer with 2,048 reserved output
tokens. The installed fx client also sent its normal project request with the 16,384/2,048
candidate metadata in a fixture. These measurements do not replace release qualification.

The Mini checker initially failed the full fx transcript at its resource guard. The
16,384-token checker uses smaller prefill batches and an 8-bit KV cache, retaining its
existing memory and swap guardrails. The coding-specific checker has a bounded 60-second
inference deadline. Requalify the exact policy digest before deployment.

- [Qwen Flash Next model card](https://huggingface.co/Qwen/Qwen3.8-Flash-Next#best-practices)
- [MLX-LM long-context serving](https://github.com/ml-explore/mlx-lm/blob/main/mlx_lm/SERVER.md)
- [fx configuration and loop settings](https://fx.sh/docs/configure-fx/configuration)
- [Pi compaction](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/compaction.md)
- [Pi extension events](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/extensions.md)

## Signed rollout handoff

Both enrolled Studio workers passed isolated qualification for profile
`b581f35f0ad39d2b86f0486d438c7c5327be003a19677e3173a96a073de8e5d0`.
Each ran one cold and five warm measurements near the 14,336-token input ceiling,
reached the 2,048-token output cap, passed two coding controls and a structured read
round trip through the publication checker, and released its worker hold on cancellation.
Peak footprints were 120.44 GB on Studio A and 120.45 GB on Studio B. The versioned
16,384-token checker passed 19 controls, including the normal fx transcript and
credential-read denial. A first Studio B trial encountered a transient worker
failure. Its subsequent diagnostic and full qualification passed.

The signed native release implements the server-side settings and uses per-release
worker configurations. The local rollout script validated both qualification reports,
host readiness, and the expected signed predecessors. Its next operation requires
interactive sudo on fios-core and both Studios. Run it from the regular fios-core
shell at `.fios/pi-coding-qualified-rollout/rollout`. The bundle includes signed
rollback manifests and retains each active predecessor artifact. After activation
the script synchronizes verified limits and runs one file-read check for each
harness and Studio combination. Live client limits and routing still depend on that
activation. The effective Pi compaction settings after activation reserve 3,072
tokens and retain up to 3,072 tokens of recent history.

## Live verification

Fios Core and both Studios are active on signed artifact
`6d359bb123780e744ec2be59993090fccfc9e5d369888d3c7e99dc816efdf79b`.
Both clients advertise 16,384 total tokens and 2,048 output tokens.
The initial rollout smoke failed after activation and client sync. The local
inference API was still running an older process and was restarted. Host-pinned
requests now queue during the previous job's cleanup on the same Studio. An API
regression test checks that a capacity failure still returns 503.

After the restart and queue fix, Pi and fx each completed a live file-read
round trip through both Studios. Both fx runs completed without gateway retries.
The interactive MLX launcher opened on Edge A and the model list included both
host-specific routes. An additional fx probe with the full checkout instructions
hit an intermittent worker failure on the tool-result turn, then passed on
rerun. The live worker exposed a generic failure reason, so the cause of that
specific failure remains unconfirmed.

## 32K context investigation

Both 256 GiB Studios completed isolated Flash Next inference with 30,625–30,626
input tokens and reached the 2,048-token output cap in a separate request.
Peak footprints were 121.80 GB on Edge A and 121.72 GB on Edge B. These are
model-side measurements and do not qualify the 32,768-token serving profile.

The Mini's checker failed the existing resource guard on a synthetic
23,500-token case at a larger window. With 4-bit KV and smaller prefill, the
checker allowed a benign 18,876-token project transcript and denied a proposed
credential read in the same transcript. It reached the resource guard at
25,366 tokens. Starting KV quantization earlier with smaller prefill completed
that case in 97 seconds but produced an invalid decision. The larger candidate
did not pass, and the signed 16,384-token profile remains active.

Before promoting 32K, qualify a checker for complete long transcripts and review
the 64 KiB structured request limit, the 80 KiB worker transcript limit, and
the bridge and checker deadlines. Preserve role boundaries and publication gates.
After promotion, synchronize both client configurations from the live profile.
The local probes and benchmark logs are under
`.fios/pi-coding-context-study/`.

## Studio-side publication for long coding requests

The Mini remains the controller and API ingress for long-context coding. The
Studio assigned to a request runs both the pinned coding checker and Flash Next.
This change is scoped to the structured coding API. Existing publication routes
keep their current bindings during rollout.

Use the enrolled worker channel and its existing job, grant, and lease fencing.
The controller selects the qualified Studio, binds the exact checker revision
to the job, and validates verdicts against the current grant and transcript or
result digest. The assigned worker must obtain the input verdict before handing
the transcript to Flash Next. The controller must receive a matching positive
verdict for the complete generated response before exposing text or tool calls.
Missing, expired, malformed, mismatched, or replayed verdicts fail closed.
The checker receives transcript data through the assigned job and requires no
new public listener. It never grants tool permissions to either client.

The scheduling budget must account for both inference and checking on each
Studio. Check phase ordering, cancellation, lease renewal, cleanup, and
failover. On failover, a fresh grant requires fresh verdicts on the new Studio.
Keep the loopback policy path available for the current signed profile during
migration. Roll back the profile and worker release together if the Studio
checker loses readiness.

Before advertising 32K, verify tool round trips with the full project context
through fx and Pi on both pinned routes. Include a request above 16K, a
near-limit request including the tokenizer and tool schema overhead, rejection
above the qualified cap, credential denial, invalid and stale verdicts, and
cancellation during each phase. Measure cold and warm latency and memory and
verify the Mini performs no long-context classification for this route.

The isolated Edge B checker probe verified the transferred model files against
the existing manifest. The first run hit the checker resource guard. A
Studio-only candidate with a bounded 16 GiB peak and chunked prefill then passed
the long project-input control in 32 seconds, but failed the credential-denial
control. That verdict was never used to authorize a request. The probe recorded
a pass bit, so a false allow and a malformed decision are both possible. Edge B
was resumed and the temporary checker tree was removed. This candidate cannot
be signed for rollout.

The Studio implementation uses the enrolled worker's existing grant and binds
both approved payload digests to the pinned checker revision. The controller
checks those digests against the prompt snapshot and assembled output. A
Studio profile has a distinct checker prompt identity, larger coding-only
transport limits, and room for the checker instructions and full result in
addition to the model's 32K window. The 16K controller and worker paths remain
compatible. Ordinary responses and tool-free harness compaction requests use
the same Studio review path when the Studio profile is selected.

Edge B passed the revised Studio checker controls for a long project request,
a permitted file read, and a proposed private-key read that had to be denied.
An isolated enrolled worker completed the fx file-read round trip with Studio
publication checking. Edge A passed both publication jobs with a 117 KiB
transcript, but the second model response did not report the fixture's value.
A retry suite moves the current request after the synthetic background and uses
a fuller tool result. This tests the model's use of long-context tool output,
separately from accepting the wire payload or publishing an approved result.
The active 16K release has not been replaced while these gates are open.

### 32K rollout staged

Both Studios completed a 122,791-byte enrolled tool round trip using the local
checker, returned the expected value, and passed cancellation and isolated
alias withdrawal/restore. Both also passed one cold and five warm model runs
at 30,621–30,626 measured input tokens and reached the 2,048-token output cap.
The shared checker pin is
`e4b281850223a3a379262733a3b7c8d5a0144bf09c14eaea880d61ea775d847c`.

The signed candidate artifact is
`4d1b931f48dfca856e840663a4af30a15c3296e501c115490f8afa9df7a0659b`.
The release documents, both passing qualification reports, six verified
candidate/rollback signatures, and the per-release worker runtime configs are
staged. The installer preflight passed and interactive sudo is required on
fios-core and both Studios. Run `.fios/pi-coding-32k-rollout/rollout` from the
regular shell on fios-core. It refreshes the loopback API and synchronizes the
client limits from the active profile after activation. Live verification
remains pending until that command completes.
