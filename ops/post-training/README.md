# Local D&D post-training rehearsal

A staged training worker accepts one frozen trial on one enrolled Studio. The Mini controller uses the ordinary job ledger for placement, cancellation and cleanup. An adapter in the worker's private evaluation directory has no serving authority. The report contains its digest after authenticated disposal.

## Prepare a trial

1. Create a private source directory and a configuration file with mode 0600. Use rights-cleared training and validation examples and retain the associated permission evidence privately. Keep the final prompts, portraits, case identities and answer key in a separate evaluator account. The training declaration accepts the final suite digest and hashed opaque family IDs. Keep the underlying final materials and family register with the evaluator.
2. Stage an offline, locked native Python environment and the base weights on the trial Studio. MLX-LM 0.32.2 and MFLUX 0.24.0 are the candidate versions. Validate runtime installation against the package lock before computing its artifact digest. Use the existing [MFLUX lock](../campaign-art/mflux-macos-arm64.lock) in a separate environment. Check the additional text training dependencies before treating the Studio inference lock as ready for training. Record model terms, attribution, wheel checks and disk footprint.
3. Run `PYTHONPATH=src python -B -m agent.post_training fingerprint ENGINE MODEL` to obtain the local base and runtime hashes. The configuration has `trial`, `sources`, `engine` and `model` keys. Use absolute local paths. The trial fields and a synthetic fixture are in [the portable tests](../../tests/test_post_training.py). Sources are flat files, with SHA-256 for each. Only approved lore categories are accepted.
4. Run `PYTHONPATH=src python -B -m agent.post_training preflight CONFIG` on the assigned host. Record the output revision and resource limits. Scene rows supply caption and target, while portrait rows also supply one reference. A text dialogue alternates user and assistant messages. Parent campaigns and linked source identities must share one partition. Visual fitting runs complete single-image epochs. A one-step image smoke test uses one training image and a separate validation example.
5. For the Z-Image-Turbo scene recipe, put the SHA-256 of the approved training assistant in the trial's `z_image_assistant` field. Put the file's private absolute path in the configuration's field of the same name. The runner copies only the verified file into the offline fit. Keep adult figure studies in the separate prefit and postfit evaluator suites.

## Isolated execution

Rehearse with disposable ledger and worker identities before configuring the physical Studio. Attach the configuration with `--training-config CONFIG` on that isolated Studio worker. From the authenticated controller operator socket read `job-context`, then invoke `training-submit` with `--incarnation`, `--trial`, `--slot`, `--seconds` and `--headroom` from the approved rehearsal. The reported slot and hash must match. The worker checks the requested time and memory against its declaration.

Use `training-status JOB` or `training-cancel JOB` on the same authenticated operator interface. The existing Studio hold remains until authenticated cleanup, including after an expired lease or controller restart. The runner consumes a single attempt per frozen manifest, even after restore. Keep the small attempt marker until the release or trial is retired. A deliberately revised trial should record why the previous attempt failed and how much of its planned budget it used.

Successful adapters reside in `RUNTIME_STATE/post-training/CANDIDATE_DIGEST` as private files. The only export contains adapter weights and the scoped manifest, plus MLX-LM's adapter configuration for text. Preserve a candidate needed for its private evaluation term. Remove failed or withdrawn candidates and expired source material from that controlled directory under the operator's retention terms. Inspect abandoned `trial-*` scratch after a worker crash only when the executor is confirmed stopped. Never copy weights, subjects, logs or review keys into Git.

The specialist image declaration uses `variant: z-image-turbo` to load the scene adapter for review. Configure it separately from ordinary art. The checked scene and reference flows can load the same adapter. Each flow still needs its corresponding independent review. Keep the vetted adult anatomy outcome bound to the exact base, candidate and serving profile.

Run the portable tests with `make post-training-test`. The Studio evidence and human review are separate acceptance steps. [Spec 015 verification guide](../../specs/015-image-post-training/quickstart.md)

## Iterate against development references

Use `PYTHONPATH=src python -B ops/post-training/iterate-art.py RUN init CASES.json` to start a private run. Put the case manifest in a mode-0600 file keyed by case ID, with `species` and an existing `reference` path in each entry. Include all catalog species. Use development references outside the frozen fitting and final evaluation sets.

Run the checked macOS renderer with `--iteration RUN --case-id CASE_ID` in place of `--output`. It records the actual brief and renderer revision before generating. For an isolated experimental renderer, reserve the attempt with `start CASE_ID REQUEST.json` and import the normalized result with `publish ATTEMPT IMAGE.png` using the same iteration CLI. Remove the renderer's temporary copy after importing it. Keep any comparison preview at the path the checkpoint supplies.

Inspect the image and pinned reference together. Record every aspect in `ASPECTS` from `src/backend/art_iteration.py` as a `close` boolean and a concrete `note`, then submit `compare ATTEMPT OBSERVATIONS.json`. An `iterate` result includes the rejected brief and observations. Apply that feedback to the same case and continue rendering immediately. A `render` or `compare` result from `next` resumes the saved attempt. Rejected pixels and previews are removed while prompts and observations remain. Share a gallery only when the CLI returns `review_gallery`.
