# fios

A local workbench for a Mac-based model cluster. The first slice runs a read-only cluster dashboard in OrbStack and collects real telemetry with a native macOS agent.

## Run on the Mini

Use Python 3.11 or newer, Make, and OrbStack in Docker mode. The app uses the Python standard library. The first container build pulls the pinned official Python image.

Start the native sampler for this login session and the detached OrbStack service.

```sh
make dashboard
```

Open [the local dashboard](http://127.0.0.1:8741/). Select **Refresh status** to read the latest observations. The Mini publishes a sample every five seconds. A sample becomes stale after thirty seconds. The Studio cards show **Telemetry unavailable** until the native enrollment service is running. The two Studio names are inventory aliases.

The process binds to IPv4 loopback inside OrbStack host networking. This bootstrap assumes one trusted local operator and trusted processes on the Mini. Keep public ingress, port forwarding and reverse proxies off. The local admin can read inventory and manage worker trust through the native CLI.

In OrbStack, open the `fios` Compose project and select `fios-core-1`. Use `make dashboard-stop` to stop the sampler and remove the service. Observations remain under the Git-ignored `.fios/observations/` directory. The UI mounts only that directory, read-only. The supplied `.env.local` is excluded from Git and the Docker build. These commands do not load it.

## Chat workspace

With the chat overlay and native bridge enabled, the Mini opens directly into chat. **New Chat**, **Projects** and **Admin** are in the same order across the workspace. **Recents** reopens saved conversations from the chat sidebar. The composer's **+** button offers local text and source attachments, image generation, search and Deep Research. **Admin** opens reporting, capacity, usage and maintenance. The base installation opens Admin when the chat bridge is absent.

A plain `/image` link opens a private chat image composer. A saved `/image#PROJECT_ID` link opens the chosen campaign's image tools. Project source checks and player handout approval use the Project library. [Spec 013 verification and recovery](specs/013-chat-workspace/quickstart.md)

## Campaign images

In a qualified private deployment, use **Create image** in chat for private conversation art or open the campaign image tools from its Project. Enter a description, choose the size and aspect ratio, and select **Generate**. The Studio renders with local Z-Image-Turbo and checks the output. Approved private editions live in the campaign’s Mini database. Player access requires a separately checked and approved edition. An illustrated handout downloads as one PNG.

Spec 012 completed native qualification on Studio A for general Z-Image-Turbo generation, illustrated PNG handouts and the two-image region edit. Installed activation uses the local operator controls. Spec 015 carries forward first-pass D&D fidelity and single-photo character likeness. The blind portrait trial recognized 5 of 12 people, so the single-photo option stays disabled. A two-image head or face replacement has its own Studio qualification. The native operating checks and operator controls are in the [Spec 012 quickstart](specs/012-campaign-art/quickstart.md).

## Source layout

| Directory | Owns |
| --- | --- |
| [src/frontend](src/frontend/) | Server-rendered dashboard, HTML template and stylesheet |
| [src/backend](src/backend/) | HTTP routes, local operator checks, inventory contract and native Mac telemetry service |
| [src/agent](src/agent/) | AI harness configuration and authoring presets. Model and tool execution are covered in the roadmap. |

The backend serves the UI and its API from one origin. Its container copies only the backend server and frontend. The native telemetry process runs on macOS. Tests and development tooling live outside the application source. [Python Packaging User Guide on source layouts](https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/)

## Development

GitHub Spec Kit is initialized for Codex. On an Apple Silicon development Mac with Python 3.15, set up the locked developer tooling and verify the workspace.

```sh
make spec-tools
make check
```

`make check` checks the installed integration and feature prerequisites, runs the Python tests and validates Compose. Use `make test` for the standalone application tests. Pull requests and pushes to main run `make workspace-test` for the five chat workflows, Project membership and recall across browser sessions. These tests exercise the real composer in headless Playwright WebKit and the controller and workers with deterministic model, image and search fixtures. In the test environment, install the hash-locked `tests/requirements-browser.txt` with pip and run `python -m playwright install webkit`. Linux CI also installs WebKit’s system dependencies. To invoke Spec Kit skills in Codex, start it in the repository after activating `.venv`. See the [Spec Kit setup](.specify/README.md) for commands and feature selection.

For a native-only UI check, run `make sample` followed by `PYTHONPATH=src python3 -B -m backend.core` while the container is stopped. Both servers use the same loopback port. `GET /healthz` measures the UI process. `GET /api/v1/cluster` returns versioned observations and freshness.

## Enroll Studio workers

Run `make enrollment-test` for disposable SQLite and mutual TLS tests. Run `make enrollment-acceptance` on `fios-core` with OrbStack and the operator's macOS login session running. The acceptance runner uses a separate Compose project and disposable launchd jobs, and checks the existing preview after teardown. See the [qualification and rollout guide](specs/002-studio-enrollment/quickstart.md).

Before live rollout, approve the worker-to-slot mapping, the management route and the core SAN, and verify the approved root fingerprint independently. Use a dedicated offline CA. Generate the leaf key and CSR on each consuming host under the corresponding unprivileged service identity. Sign with the approved certificate profile, ignoring CSR-requested extensions. Configure `CA:FALSE`, `digitalSignature`, and an explicit EKU of `clientAuth` for workers or `serverAuth` for the core. The worker leaf has a single DNS SAN equal to its approved machine name. The core leaf has a DNS or IP SAN matching the worker's configured core name. Use 30-day leaves and rotate before expiry. Distribute the public root and signed leaf. Keep each key on its own host, mode 0600 in a service-owned mode-0700 directory. Keep the CA signing key offline. OpenSSL 3 or 4 is supported for issuance and public leaf verification.

On the Mini, run the following once as the trusted local operator, with `PYTHONPATH` pointing to the qualified native source. Create the private parent beforehand. The state directory itself must be new.

```sh
python3 -B -m backend.enroll init --state-dir '/Library/Application Support/fios/enrollment/state'
```

Render the [launchd templates](ops/launchd/) for each approved host using absolute paths and the approved management address. Set `UserName` to the local operator on the Mini and the designated unprivileged service identity on each Studio. Install the qualified source and each rendered plist with administrator-controlled ownership. Use `plutil -lint` before loading an authorized system job. The worker sends outbound reports only. The native service accepts reports on the configured management IP and serves the container's read-only snapshot over loopback. The dashboard continues to mount only the Mini's existing observation directory.

Use the local operator socket to approve, inspect, rotate or revoke. Use the current public leaf fingerprint with `--expected` for rotation, revocation and re-enrollment. For example, on the Mini:

```sh
python3 -B -m backend.enroll --socket '/Library/Application Support/fios/enrollment/state/operator.sock' \
  approve studio-a --machine edge-a --leaf /path/to/edge-a-public-leaf.pem
```

For planned root rotation, stage the verified new public root beside the old on both sides, restart with the dual bundle, replace the core leaf and rotate one worker at a time. After confirming both workers report with the new chain, remove the old root everywhere and restart the services. For a compromised root, stop the listener, remove the compromised root on all endpoints, issue new leaves offline and reapprove them via the independent provisioning channel. For a failed Studio rollout, revoke the affected binding, unload that worker's system job and remove its staged artifact. Preserve the verified current ledger and its retired pins. The other worker can keep reporting.

## Qualify the job scheduler

Run `make scheduling-test` for deterministic ledger and scheduler tests. On `fios-core`, run `make scheduling-acceptance` for the native operator CLI and two synthetic workers over mutual TLS. It uses disposable state and checks the existing preview before and after the run.

Synthetic scheduling requires `--test-loopback --synthetic-scheduling` on `backend.enroll serve` and a private ledger initialized with `backend.enroll job-init --state-dir PATH`. Use the existing `--socket PATH` operator interface. Read `job-context`, then pass its incarnation with the original key and request to `job-submit`. Reuse that complete envelope on retry and stop on `ledger_changed`. The per-operator waiting queue holds 16 jobs. A full queue returns a five-second retry hint.

Use `job-backup --state-dir PATH --target FILE` and `job-restore --state-dir PATH --snapshot FILE` with the native service stopped. Both paths must be private and owned by the operator. Restore rotates the ledger incarnation, quarantines both slots and invalidates snapshot jobs that may have already executed. Resume admission only after each worker authenticates, confirms cleanup and supplies fresh capacity. Review the history before explicitly scheduling replacement work. To disable scheduling, cancel or settle active jobs, confirm cleanup, and restart the enrollment service without the synthetic scheduling flag. [Spec 3 interfaces](specs/003-job-ledger-scheduling/contracts/dispatch.md)

## Service layout

| Service | Deployment | Owns |
| --- | --- | --- |
| Browser UI | Independent OrbStack container on fios-core | Chat and dashboard assets, browser checks, and the client for the native chat API |
| Persistence and scheduling | Separate native service on fios-core | Private SQLite job and conversation files, model catalog, and exclusive job leases |
| MLX runtime | Native Apple Silicon macOS process on the serving Mac | Metal and unified-memory inference with verified local weights |
| Management agent | One dedicated OrbStack container on each of fios-core, edge-a, and edge-b | Host telemetry and dependency readiness |
| Host supervisor | Native launchd service on each Mac | OrbStack and management-agent probes, bounded restarts, and host observations |
| Release activator | Independent native launchd service in the managed component's domain | Signed manifest verification, activation journal, readiness deadline, and rollback |

The opt-in [chat Compose overlay](compose.chat.yaml) mounts the UI-only bridge key and read-only observations. The UI image and container have no model runtime, database files, or host administration socket. The native storage service owns migration and backup. Rebuilding or replacing the UI container leaves the native conversation store in place.

Chat history stays on fios-core until the operator deletes the conversation. `job-backup` copies operational state in `jobs.sqlite`. With the native service stopped, preserve `conversations.sqlite` and its private digest key alongside the ledger snapshot to recover the matching history. Keep that set private and apply your retention policy to copies, since deleting a live conversation cannot erase an earlier offline copy. Restoring the ledger rotates its incarnation, fences executors and clears active model aliases.

The dedicated management Compose project serves read-only native telemetry at `/v1/host` on loopback port 8745. Point `FIOS_OBSERVATIONS_DIR` at the native sampler's output. Set `FIOS_INVENTORY_ID` to `fios-core`, `studio-a` for edge-a, or `studio-b` for edge-b. The same image can run on each host. The Studio SSH names are `fios-edge-a.local` and `fios-edge-b.local`. [Management Compose project](compose.management.yaml)

After a reboot, sign into the macOS desktop as the OrbStack owner to start the login-domain supervisor and management release watchdog. On the affected host, use `launchctl print gui/$(id -u)/local.fios.supervisor` and `launchctl print gui/$(id -u)/local.fios.management-activator` to verify those jobs. Check the management container with `docker --context orbstack ps`. A failed signed activation leaves the affected hosts drained. Use the dashboard to verify the restored release and fresh readiness before resuming them. [Cluster operations recovery and rollout](specs/007-cluster-operations/quickstart.md)

Native inference and checker workers use the Pydantic AI slim dependency set. Use a dedicated Python 3.15 environment for the worker and install the locked dependencies with `python -m pip --isolated install --only-binary=:all: --require-hashes -r src/agent/requirements-harness.txt`. Run `make check PYTHON=/path/to/worker-venv/bin/python` with that interpreter. MLX continues to run in its separately pinned native model environment. [Harness development guidance](src/agent/AGENTS.md)

Type a message and select **Send**. fios uses the request to choose chat, coding, image generation or research when the corresponding route is available. Before a standard web search, fios shows the exact query and its recipient for confirmation. Chat settings are in the composer's plus menu.

The native enrollment service enables chat only with a private inference key, a loopback policy port, and a pinned policy revision. The default staged chat model is `VisualInference/Qwen4-35B-A3B-MLX-2bit-24GB`; it must still be locally staged and independently qualified before promotion. The UI receives its separate bridge key. Record an operator-reviewed qualification report with `model-record`, then use `model-promote` with the expected current revision. Use `model-withdraw` to fence affected work. Compare the artifacts and reports against the qualification criteria before importing them. [Qualification and rollback procedure](specs/004-private-chat-coding/quickstart.md)

Run `make chat-test` for portable verification. On fios-core, `make chat-acceptance` exercises the browser API against an isolated OrbStack UI and native test service, replaces the UI container and verifies that chat history reopens. It cleans up the run-owned container and image. Runtime measurement and promotion have their own gates. [Spec 4 qualification guide](specs/004-private-chat-coding/quickstart.md)

## Projects

Use **+** beside **Projects** to create a project for any purpose. Enter a name and choose a memory setting. Expand its folder to reopen a chat, start a new one, or open the Project library. **Project-Only Memory** keeps recall within that project and is selected initially. Choosing **Default Memory** lets its ordinary local chats recall relevant exchanges from your other eligible chats and vice versa. Campaign Projects keep canon, characters, places and numbered recaps. Coding Projects keep literal source excerpts and review notes. To copy chat excerpts, select completed messages, open **Copy messages to a Project**, choose a destination and review the text before confirming. Each copy starts as a private note and keeps a private source link. The original chat and copied note have independent deletion lifetimes.

Open an entry's player-visible edition, review its saved text and request approval. The checker can outlast the browser request. Reopening the entry in the same browser recovers its status. Handouts support an approved player preview and plain-text download. Withdrawing an edition fences further access and dependent handouts. Saved downloads remain with their recipients.

Project narration is available only for modes with recorded evidence for the active model profile, preset and publication policy. The operator can import a reviewed report with `backend.enroll --socket PATH project-mode-record REPORT.json`. Manual editing, search and selective chat import work without inference.

Use `make projects-test` for portable checks. The isolated `make chat-acceptance` rehearsal also covers the Project browser flow. With the native writer stopped, use `backend.enroll project-backup --state-dir PATH --inference-key FILE --target NEW_DIRECTORY` to capture the matched ledger, content and digest key. Use `backend.enroll project-restore-stage --state-dir PATH --snapshot DIRECTORY --target NEW_DIRECTORY` to prepare a restore set. The staged set rotates the ledger incarnation and disables old grants, aliases and export approval. Verify it in isolation before replacing a live service's state. Keep backups private. Live deletion leaves earlier backup copies under the operator's retention policy.

## Defensive review and offline tests

Coding Projects offer **Code checks** for saved source excerpts when the
corresponding language and Studio are qualified. Review checks the source
statically on the Mini, then asks the qualified native coding model for
findings tied to source lines. **Run tests** previews a second source entry
containing ordinary Python or JavaScript tests. An explicit confirmation is
required before the scheduler can reserve an offline Studio VM.

The Mini controls both capabilities separately. Tests use an immutable guest,
read-only per-run input media, and a separate completion channel. Browser
history shows which source revision produced the result. Use the local
operator socket to inspect or withdraw admission. [Spec 011 qualification and recovery](specs/011-local-code-review/quickstart.md)

The first qualification passed with Flash Next on edge-a for both languages.
Both Studios passed the offline guest tests. Installed admission uses an
explicit per-language operator decision. [Qualification results](specs/011-local-code-review/tasks.md#qualification-evidence)

## Local model storage

Keep approved model packs on every Studio assigned to serve them. Reuse the verified local files in subsequent trials and native inference. The runtime loads model weights in offline mode. Flash Next is pinned on both Studios at `~/Library/Application Support/fios/verified/2b879488493abdbcdc5f80ee549e643669cfa61ad842db7df79eecf3d6be1bcc/model`. The parent directory contains its SHA-256 file manifest and source revision. The paired Qwen3.5-397B pack has its own verified directory on both Studios.

## Live web search

Qualified private chat and coding profiles show **Web search** selected by default. Turn it off to send directly to the local model. The browser remembers that preference. When searching, review the exact query and named recipient before confirming. Linked citations identify provider excerpts and include a retrieval time.

Run `make search-test` for portable consent, transport, policy and recovery checks. Run `make search-acceptance` on fios-core for the isolated pinned SearXNG fixture and WebKit controls. The search controller accepts an independent private gateway key and an optional separate trial bridge key. The local admin socket provides `search-operator-status`, `search-operator-approve`, `search-operator-enable` and `search-operator-disable`. Follow the [Spec 009 acceptance sequence](specs/009-live-web-search/quickstart.md) before enabling an alias.


## Development record

- [Feature specification](specs/001-platform-foundation/spec.md) defines the initial delivery and the product journeys.
- [Development plan and threat review](specs/001-platform-foundation/plan.md) covers agents, routing, storage, admin, models, sandboxes and public identity.
- [Research and qualification criteria](specs/001-platform-foundation/research.md) compare model sizes and licenses, single- and multi-host runtimes, isolation and search providers.
- [Tasks and verified handoff](specs/001-platform-foundation/tasks.md) track implementation and the next executable slice.
- [Future roadmap](specs/roadmap.md) tracks Deep Research and subsequent milestones.
- [Creative presets](src/agent/authoring.toml) define initial campaign, one-shot, session and art direction for future Projects.
- [Spec Kit workflow](.specify/README.md) describes the installed Codex skills, tooling and workflow.

## Paired Studio inference

Spec 005 uses a private JACCL link between the two Studios. Paired jobs acquire both reservations before starting. The reporter alone retrieves conversation text and submits an answer. The Mini commits the answer after both ranks complete and their transport records agree.

Use `make pair-test` for the portable suite and `make pair-acceptance` on fios-core for the disposable native services. The hardware guide covers the matched model workload, authenticated leases, failure tests and release checks. Disable a paired alias with `model-withdraw` and its expected revision. The workers fence and clean both rank processes before either slot is reused. [Spec 005 hardware validation](specs/005-paired-studio-inference/quickstart.md)

### Large MoE qualification

Spec 006 reserves both Studios for a large mixture-of-experts model. Fios-core coordinates requests and publication. The private **Large MoE** choice requires an approved hardware report for the exact weights, runtime, tokenizer, checker and Studio pair. Its limit is 8,192 total tokens, including up to 1,024 generated tokens.

Use `make moe-test` for placement, budget and evidence tests, and `make moe-acceptance` on fios-core for the disposable services and WebKit check. The hardware procedure covers the separate probe and full-pack approvals, rank and link interruptions, actual browser timings, withdrawal and cleanup. [Spec 006 qualification guide](specs/006-large-moe-qualification/quickstart.md)

### Deep Research

The Mini's private chat offers **Deep Research** when the search provider and a Studio thinking profile are qualified. Start runs a bounded search and reads eligible public results automatically. The Studio judges relevance and writes the synthesis. The Mini controls egress, checks the report, and displays the cited answer in the same chat. The owner can reopen the run, inspect source progress, or stop it.

The reader is an independent OrbStack service defined in `compose.research.yaml`. It accepts public IPv4 HTTPS result addresses with query-free paths, honors supported robots rules, and skips redirects. Give it a dedicated 32-byte key, mount that key with `FIOS_READER_KEY_FILE`, and pass the same key file to the native controller using `--research-reader-key`. Use `--research-reader-port` when changing the loopback port. The Mini supervisor can monitor it with `--research-compose`, `--research-port`, and the existing `--search-ledger`. An assigned Studio can add a verified native profile with `--research-config` on its worker.

The Mini's dedicated ordinary-search checker uses the verified native policy runtime for outbound queries and fitted excerpts. Configure these roles with `--search-input-policy-port`, `--search-input-policy-revision`, `--search-fitted-policy-port` and `--search-fitted-policy-revision`. The model profile's publication checker reviews the answer and citations.

`make research-test` runs portable gates. `make research-acceptance` rehearses the reader and browser separately in disposable OrbStack projects. The local operator can inspect admission with `research-operator-status` or revoke it with `research-operator-disable`. Follow the isolated trial procedure before running `research-operator-enable`. [Private research qualification](specs/010-deep-research/quickstart.md)

Spec 010 passed isolated qualification with Qwen3-32B on Studio B, including a live search, an approved page read, a checked citation rendered in WebKit, and operator enablement and withdrawal. The Mini and Studio A also passed the ordinary-search regression and its separate live provider trial. [Qualification results](specs/010-deep-research/tasks.md#release-verification)

### Local Studio inference API

The opt-in inference API listens on IPv4 loopback. It exposes qualified Studio aliases through
`GET /v1/models` and accepts text requests at `POST /v1/chat/completions`. Because it binds only
to loopback, the local harness uses the API without a separate credential. Do not expose this
listener beyond the local machine.

Start the API from the repository with the native chat bridge port and key file for this install.

```sh
PYTHONPATH=src python -m backend.inference_api --port 8751 \
  --bridge-port 8744 --bridge-key .fios/installed-chat/chat-bridge.key
```

Use `http://127.0.0.1:8751/v1` with Pi's `openai-completions` provider. The `coding` alias accepts
function tools when the active profile has passed the structured tool round-trip qualification.
Pi executes tools under its own permissions. Use `--no-tools` for text-only profiles.
Requests stream published text or validated tool calls and any measured usage. The scheduler and
publication policy govern each completion. The API uses its own private conversation owner and
deletes temporary conversations after completion or cancellation. An inactive or unavailable alias
returns HTTP 503.
