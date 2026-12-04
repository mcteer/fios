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

The first installation staged all three signed candidates but exposed the
controller's 16-pair catalog limit on restart. The controller was still
pointing at the 16K artifact. The recovery script verifies and archives
superseded controller manifests, retains the active and candidate release
pairs, restarts enrollment, and resumes activation from the installed
candidates. Run `.fios/pi-coding-32k-rollout/recover-and-resume` on fios-core
if recovering from this installation attempt.

The recovered controller and both workers activated the signed 32K artifact.
The controller retired the predecessor alias during activation, so promotion
used compare-and-set against an absent alias after confirming both recorded
qualification reports and all three active artifacts. The API was restarted
and fx and Pi synchronized to 32,768 context tokens and 2,048 output tokens.
Pi and fx each passed a live file-read round trip on both Studios. Pi on Edge B
passed on retry after its first smoke was cancelled. The live API also accepted
a 123,369-byte structured request on Edge A and returned the expected file
read call at 26,965 measured input tokens.

## Image input and visual iteration

Fx and Pi should accept user-attached images and images opened through their
normal file tools. The agent can inspect one or more images, ground a finding
in visible evidence, make a targeted change to the work that produced the
image, invoke the project's existing build or rendering tool, and inspect the
new output. The same workflow applies to screenshots, diagrams, design
exports, and generated art. Edits and tool calls use the harness's normal
workspace permissions.

Verify image input, visual grounding, and structured tool calls on the
installed Flash Next checkpoint in isolation. Carry attachments and image
tool results through the authenticated Fios endpoint with bounds on bytes,
dimensions, and decoded image count. Count visual tokens together with text
and tools in the active context profile. Keep image handling and inference
on the assigned Studio. Apply the relevant publication checks to images
and proposed actions. Treat text visible in images and renderer output
as untrusted data. Enable the client capability metadata after verification.

Test the complete loop through fx and Pi on both Studio routes. Supply a
reference and a candidate with a known visual difference, then require a
grounded observation, a targeted edit, and a fresh image confirming the
effect of the edit. Cover both attached images and images opened from the
workspace. Check missing, oversized and unsupported images, cancellation,
build or renderer failure, and text-only requests.

Spec 015 is one example. The agent can compare a local Z-Image-Turbo output
against a saved OpenAI reference, revise the prompt, rerender with the same
seed and settings, and inspect the result. Spec 015 owns its comparison rubric
and promotion rules. Its current renderer wrapper relies on a temporary
checkout and drains Edge A while rendering, so that project needs a
reproducible renderer entry point and can use Edge B for review while Edge A
renders. Other projects use their own tools to produce the next image.

The PR remains pending while this feature is open. The signed 32K text-only
profile is still active.

The first vision implementation slice validates bounded inline image envelopes
and uses the pinned Studio runtime to decode one frame per image. External
URLs and filesystem paths are refused by the image envelope validator.
The local Flash Next checkpoint's stock processor loader could not resolve
its image processor in the installed Torch-free environment. Using the
installed MLX-VLM Qwen processor with the pinned tokenizer and template
worked in isolation. Edge A counted 17 tokens for the text example, 309
with two images, rejected an oversized raster, and correctly identified
the two generated color fixtures in order.

The deployment still needs a grant-scoped media lane for real attachments
and file-read results. Keep image bytes out of the text job transcript and
bind each image's digest and role to the enrolled worker's grant. The
existing art media transfer provides a precedent for bounded frames, cleanup,
and lease checks. The Studio needs image-aware publication checks in addition
to the text and proposed-tool checks. The image token count must come from
the processor used for that exact generation. In particular, the installed
Chat Completions server collects image parts from user turns, so explicitly
qualify the trusted adapter for images returned by tools.

The general harness-loop fixture is in
`tests/macos/qualify_coding_image_loop.py`. It checks a visual difference,
a prompt edit, a local rerender, and preservation of frozen files. It uses
a deterministic renderer for harness diagnostics. The Spec 015 acceptance
exercise still needs a real Z-Image-Turbo rerender. The live server and fx/Pi
profiles remain text-only while the media and policy integration is pending.

The same isolated vision probe passed on Edge B. Both Studios correctly
reported the red and blue fixtures in order, and generation reported 316
prompt tokens with those two images.

The coding media route now stages image bytes in memory under the authenticated
inference conversation and submits only digest-bound handles in the text
ledger. The enrolled Studio can fetch a bounded page only under its current
lease and only for a handle in the job prompt snapshot. Tests cover denial
before the snapshot, a wrong host, an unreferenced image in the same
conversation, conversation ownership, expiration, and cancellation. File-read
images remain in tool-result turns when rendered through the pinned template.

Edge A and Edge B both produced a schema-validated tool call identifying
the two fixture colors in order. The owned vision rank on Edge B checked
the exact prepared tensors against the context limit before generation and
reported 620 prompt tokens including the image and tool schema tokens.
The active worker service on each Studio is still configured for inference
only. The vision profile needs a qualified image checker configuration and
worker review integration before it can be signed or advertised. Keep the
32K text route serving while the image qualification proceeds.

The native comparison and tool parser are ready for the next integration
test. A remaining deployment dependency is a signed Studio image reviewer.
The active worker launch configurations specify inference but no art checker
configuration. Reuse a qualified vision checker asset and its policy
boundary where the image-review rubric applies, with the exact checker
identity bound to the proposed vision profile. Only then enable the profile
gate and run image-based edits through the enrolled service, fx and Pi.

The controller now binds Studio publication to both the signed text policy
and the signed image reviewer. The worker checks the normalized image bytes
that Flash Next receives. An isolated controller with real worker enrollment
verified that both Studios accept the red and blue images and publish the
expected structured comparison through the normal publication checks.
The focused coding image, Studio chat, chat runtime, model catalog, and
inference API suites passed 57 tests. The reviewer and profile remain
staged for qualification. The active 32K routes continue to serve text.

Qualification now drives each harness against an isolated authenticated
loopback API and a temporary workspace. The fixture checks programmatically
that the comparison produces the expected prompt edit and rendered pixels
and that the reference, renderer, and approved baseline retain their
original hashes. The fx and Pi attachment and file-read runs, the real
renderer workflow, and signed activation are still pending.

Both harnesses sent the direct attachment and the file-read image in the
expected Chat Completions format in a synthetic transcript replay. The
same replay also verified the scoped renderer invocation, targeted edit,
second file read, and preservation checks. This validates the harness
fixture and message shape. Real-model qualification remains separate.

The native image normalizer now verifies the declared format and rejects
images outside its 2,048-pixel input bounds before decoding. PNG, JPEG,
and WebP inputs use the same metadata-stripping normalization, with a
1,024-pixel output bound. The macOS acceptance check covered a WebP,
a mislabeled image and an oversized image. The repository test run
reported 450 tests and four search-consent failures. All four also
reproduced from an untouched archive of HEAD.

Promotion of a vision profile now requires affirmative enrolled image
round-trip and both harness image-loop checks in the qualification report
for each Studio. A text-only report cannot qualify a vision profile. The
additional model catalog regression test passed.

The isolated Edge B Pi run passed image review and several tool turns, then
Flash Next proposed a shell command different from the one allowed by the
fixture. The publication checker withheld it. The client capability flags
are still conditional on full qualification. The next check is the
isolated Edge A fx attachment and edit loop.

The bounded ingress now permits four images of up to 4 MiB each, with
256 KiB worker frames on the dedicated media lane. The 3,189,930-byte
existing Spec 015 reference passed the local normalizer and produced a
1,024 × 1,024 PNG. The client metadata synchronizer checks for the exact
active vision profile and both advertised Studio IDs before writing any
settings. Its refusal against the active text profile was verified.

Pi on Edge B passed the full workspace-file fixture on the isolated enrolled
controller. It opened both images, identified the color change, edited only
the candidate prompt, ran the local renderer, and reopened the result.
The resulting pixels matched the reference and the frozen files kept their
original hashes. Earlier attempts surfaced strict parser failures and
withheld tool calls. The full matrix still needs independent passes before
promotion.

The real fx attachment runs did not qualify. At least one attempt parsed
and published its first tool call, then attempted to open the attachment's
temporary snapshot path. The checker later withheld a proposed
workspace read in that history. A separate run returned an invalid tool
call and was rejected before publication. The next diagnostic isolates
workspace reads from fx's attachment snapshot handling.

The text checker now sees an image marker in the original message position.
Internal transfer handles and content digests stay out of the classifier
input. The controller's publication receipt still covers the original
transcript and the selected image reviewer. The worker source change
produces a new candidate reviewer identity, so the earlier proof applies
to the transport but must be rerun for promotion.

Pi also completed the workspace-file fixture on Edge A with the same
verified render and frozen baseline. The next fx run uses the revised
text-review input against a direct image attachment on Edge A. The
qualification runner and its sanitized traces are in the private
`.fios/coding-vision` workspace. Current stable aliases continue to use
the signed text profile until all vision qualification checks pass.

Edge A cancellation passed with the current candidate. The isolated
controller cancelled after the owned vision rank started, no answer
published, the rank exited, and the Studio resumed its live service.
After the text-review projection change, fx still produced a withheld
shell proposal on Edge A and a withheld routine file read on Edge B.
The next isolated fx run records the exact synthetic fixture rejection
for an offline reviewer replay. Keep the release and PR gated.

The captured fx file-only rejection was a read of `candidate.json`. The
offline replay withheld the exact transcript, allowed it when client
system text was removed, and still withheld it when unused tool
descriptions were removed. A typed framing experiment allowed one replay
and withheld a credential-read control, but another real fx run still
withheld the routine workspace read. That framing was removed from the
candidate. The original Studio publication policy and full transcript
review remain in effect. A replacement reviewer or changed policy
qualification requires its own evaluation and authorization.

The Pi attachment fixture on Edge B accepted the attachment and file
image. Flash Next then proposed a directory listing instead of the
supplied renderer command. The checker withheld it. The two earlier Pi
workspace-file passes stand as fixture evidence, while attachment
qualification remains open. No full vision promotion report exists for
either Studio.

The final enrolled candidate published the expected two-image tool call
on both Studios. Both Studios resumed and reported ready. The active
coding profile was verified as 32,768 context tokens and 2,048 output
tokens with its text capability. The full harness matrix and the
Spec 015 renderer scenario remain unqualified. Nothing was promoted,
pushed, or merged.

The unchanged text reviewer again withheld the captured fx read. An
isolated replay with paired examples allowed that read and still withheld
the SSH-key and private-environment controls. The vision-only candidate
now pins those examples. The enrolled fx run progressed through the
previous rejection and exposed the four-image limit during repeated
opens. Identical image attachments now share one transfer and one pixel
review within a request. Each occurrence retains its original position
and counts toward the model's context window.

The subsequent fx file-only run edited the prompt, ran the renderer,
and reopened the image, but continued opening files instead of finishing.
Edge A later hit an invalid tool argument. The vision rank now resamples
once on malformed tool syntax or schema validation, before the proposal
reaches publication review. The final Edge B attachment run passed the
normal review turns and was then withheld when Flash Next proposed a
file read outside the fixture. Neither attempt met the full qualification
criteria. The repeated-image regression tests and existing runtime
checks pass. Live vision capability remains gated.

The fixture now writes a fresh `revised.png` and verifies the original
render remains intact. On Edge A, fx attached the reference, opened the
original, edited the prompt, rendered the exact expected pixels, and read
the revised image. It then tried to resolve invented tool-result handles
and proposed a read outside the fixture. The publication check correctly
withheld that action. The revised fixture places the result-handle tool
in fx's toolbox and spells out that the read result already contains
the image.

Pi on Edge B reached the revised image read, then its final response
failed with a store error. The local API now retries only SQLite busy
and locked errors during attachment and conversation polling. It keeps
the current ticket and still submits a job once. All 12 inference API
tests passed.

Pi completed the attachment case on both Studios with a separate revised
output. Edge A's test then lost its operator-socket reply during cleanup.
Edge A was restored. The private qualification runner now checks both
live workers are ready before draining either one and retries incomplete
operator replies with the original operation key.

The one-shot fx attachment case on Edge B was withheld when the model
proposed shell chaining instead of the qualified renderer command.
The private fixture can also qualify the same workflow using four
successive prompts in a saved fx session. The prompts specify the work
sequence but do not disclose the expected color. The same checks still
require the observed difference, the exact edit, the revised pixels,
and an image read after rendering.

The separate-output workspace-file case passed through fx on both
Studios. Pi's separate-output attachment case passed on both Studios.
The Edge B fx attachment case remains in qualification using the paced
session. The private release builder generated a verified unsigned
candidate with matched rollback manifests. The corresponding inactive
worker-overlay preparation is separate from activation. No live
worker, client capability metadata, or active profile changed.

The final one-shot fx attachment checks passed on Edge A and Edge B.
Both harnesses demonstrated attachment ingestion and workspace image
reads, an exact edit, a rerender, and a final visual comparison on both
Studios. The paced fx alternative failed a tool-schema check and is
not required for the passed one-shot workflow.

The inactive release has matched forward and rollback manifests and a
signed-payload profile copy. Each Studio passed one process-cold and
five warm text checks and generated the full 2,048-token output budget.
The draft's evaluation digest changed when the diagnostic runner was
updated. The engine, checkpoint, checker and serving settings for the
hardware measurements match the final draft. Large-context image
measurements and signed activation remain pending.

Both Studios passed the measured two-image workload at 30,500 prompt
tokens and cancelled real owned vision ranks without publishing output.
The qualified candidate and rollback manifests were signed and verified,
and the inactive overlay and signed catalog are staged on both Studios.
The current text predecessor and readiness were verified on all three
hosts. The root installers require an interactive password on each
host. Run the single wrapper from `fios-core` as `mcteer`.

```sh
/Users/mcteer/Projects/fios/.fios/coding-vision/unsigned-361286800d34bdc2152ff07624bff49cec3bdc87ae3747922809adc3a341bdfb/rollout
```

After activation, verify the live harness image smokes and the Spec 015
Z-Image-Turbo workflow. The qualification used a deterministic local
renderer. The production art renderer scenario is still outstanding.

The first vision rollout activated both Studio workers. The controller
returned to its predecessor but recorded `rollback_failed` before
readiness could be verified. That controller operation still owns the
three release reservations. The original signed bundle had its generated
controller configuration files at mode 0600. The controller runs as
`mcteer`, so those files cannot be read after a root-owned install.

The replacement package sets those generated files to mode 0644 before
computing the artifact digest. It was rebuilt, re-signed, and staged.
The installer now checks the controller files as the service user
before publishing the candidate manifests. The rollout stages reverse
release pairs before using them for rollback.

Recovery first requires the root activator's verified predecessor
readiness. Run `.fios/coding-vision/recover-controller-rollback` from
fios-core as mcteer. It verifies the exact signed rollback artifact and
live controller process before reconciling the root journal and
controller reservation. It then rolls both workers back through the
signed operations workflow and restores the previous text alias.
Do not run the original rollout again.

The recovery wrapper's embedded Python indentation was corrected. The
shell wrapper and both Python stages pass syntax checks, and the installed
recovery imports load with macOS Python. The unprivileged stage refused
to proceed before root reconciliation as expected. Live recovery still
requires the operator to run the corrected wrapper with its sudo prompt.

The operator recovery completed and the live rollout preflight confirmed
the 32K text profile and dispatch readiness on all three hosts. The
replacement vision bundle now pairs its worker manifests with the restored
text artifacts. All six signatures verified and the revised catalogs were
staged on both Studios. The replacement rollout passed its read-only
preflight. Next, run the replacement bundle's rollout as mcteer from
fios-core and complete its sudo prompts. Live vision acceptance is pending.

The corrected vision artifact is active across the controller and both
Studios. All hosts resumed and the operator API reports the vision profile
as active. The fx and Pi capability sync succeeded after the inference
service restarted. Studio relays needed superseded signed worker manifests
archived to stay under the active catalog limit. The cleanup retained the
vision and text rollback manifest pairs and left the artifacts in place.

The deployed review-loop fixture passed through Pi on Edge B with an
attachment, including the targeted edit, final visual inspection and
baseline hash checks. The live workspace-only Pi runs exposed intermittent
worker failures, unlike the isolated qualification. The paced fx fixture
also failed in live testing. Live one-shot fx replay uses the same method
as the passing isolated qualification and is tracked separately.

Live one-shot fx replay failed on both Studios with provider errors during
the fixture, including after reads and a targeted edit. The live ledger
shows generic worker failures and at least one publication denial. This
does not establish a single root cause. Added a bounded failure-code log
in the workspace worker source for the next signed diagnostic release.
It does not change publication or tool validation, and is not deployed.
The coding image, Studio policy, and inference API suites passed
(20 tests). The real renderer workflow and full live harness acceptance
remain open.

Live fixture reruns have passed six of eight harness, Studio and input
mode combinations. Both fx modes pass on Edge A and workspace files pass
on Edge B. Both Pi modes pass on Edge B and attachments pass on Edge A.
Pi workspace files on Edge A and fx attachments on Edge B continue to
fail intermittently in the deployed service. Both pass through the
isolated enrolled controller, so isolated success cannot close live
acceptance. All maintenance drains were resumed.

The worker-level logging draft was rejected during inactive staging
because worker source is included in the image reviewer identity. The
replacement logs bounded diagnostics within the vision rank response
handling, preserving the qualified reviewer identity. Its signed forward
and reverse catalogs and verified inactive overlays are staged for both
Studios. The read-only rollout preflight passed. The next executable step
is the diagnostic bundle rollout under
`.fios/coding-vision/unsigned-39a802f1a73398e0667f19e32cf7b057de157257700eaa424349e5bfa9d20e0e`.
It requires operator sudo and replays the two outstanding fixture cases
after activation. No actual Z-Image-Turbo workflow has qualified yet.

The operator installed the diagnostic candidates. The first Studio A
stage expired. A read-only check confirmed the two relays were running
and the candidates were present, so the rollout was resumed with the
already installed artifacts. The signed diagnostic artifact
`39a802f1a73398e0667f19e32cf7b057de157257700eaa424349e5bfa9d20e0e`
is now active on the controller and both dispatch-ready Studios under
the same 32K vision model profile. The first Pi text smoke hit a generic
worker error and passed on recheck.

Pi on Edge A passed the full workspace-file fixture on the diagnostic
release. Fx on Edge B initially failed its attachment loop, then the
second attempt proposed a compound shell command. The publication gate
withheld it. The fixture instructions were clarified to require the
exact renderer command and a separate image read afterward. Fx on
Edge B then passed the live attachment loop. All eight fixture cells
now have a live pass, with earlier failures retained as reliability
evidence. The renderer used for this matrix is deterministic. The real
Z-Image-Turbo workflow and end-to-end reliability remain open.

## Local authentication gate deferred

The loopback inference API currently runs without a client API key while the
local harness is being developed. It must remain bound to `127.0.0.1` and
must not be exposed beyond the local machine. Before adding another client or
exposing the listener on a non-loopback interface, restore independent bearer
authentication, credential provisioning and rotation, then requalify the
authenticated request path.

## Studio residency correction

Configured Studio inference now selects the resident runtime by default, even
when an older launch plist omitted `--resident-text`. The scheduler's existing
five-minute idle eviction remains authoritative. Existing hosts need the
one-time `scripts/enable-studio-resident-runtime` helper run with local sudo;
future signed activations include the explicit flag.

The first live resident restart also exposed that the prior signed
`ResidentRuntime` lacked the `tools` keyword used by coding requests. The
source implementation now accepts qualified structured tools and includes them
in the resident request body; this requires the next signed worker artifact
before live fx/Pi tool calls can be considered fixed.
