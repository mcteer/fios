# Verify Spec 015

## Verify the portable and native rehearsal

From the repository root, run:

```sh
SPECIFY_FEATURE_DIRECTORY=specs/015-image-post-training make spec-check
make post-training-test
PYTHONPATH=src python -B tests/macos/verify_post_training.py
```

These commands check the documents, manifest and scheduler contracts, scoring and native sandbox. The last command requires macOS and uses a disposable optimizer substitute.

## Compare images before sharing

For each generated image, inspect the complete render side by side with its corresponding OpenAI reference. Use the same scene brief for fidelity comparisons. Check the subject's species and identity, face and small anatomical features at native resolution, complexion, body shape, relative scale, pose, expression, hands, clothing, equipment, setting, composition, lighting, color, and material rendering. Judge each visible aspect and the image as a whole.

Compare the painting treatment explicitly. Check that natural light models the figure, edges and contrast soften with distance, and brushwork varies between the near face, hands and equipment and broader areas such as fabric, landscape and sky. Check that skin, cloth, stone and metal each have their own surface treatment. Compare the setting's large-scale geometry and the detail of middle-distance buildings against the reference. Look for distinct landmarks and silhouettes in the background, with atmosphere separating the farther layers.

Share a render only when the reviewer judges it close to the reference across every applicable aspect. For a failed attempt, save the prompt, seed, model, and observations. Delete its image and any previews that contain it after recording the comparison. Keep the reference and accepted images. The owner should only see images that already meet the whole-image standard.

Use the [private iteration checkpoint](../../ops/post-training/README.md#iterate-against-development-references) for this cycle. Resume the current case after an interruption. A failed comparison returns that case for revision. The checkpoint provides the review gallery after every registered case passes.

## Rehearse the implementation

Use the [operator runbook](../../ops/post-training/README.md) to stage an isolated worker. Fit and serve qualification are separate decisions.

1. Use portable fixtures on the Mini and a simulated Studio. Prepare one authorized trial and one example with missing rights or an overlapping family. Only the first may obtain a lease. Replay, cancel, reboot and restore the simulated controller. Verify one terminal outcome, no released partial artifacts and a usable ordinary chat.
2. Stage a verified base, locked trainer and rights-cleared train/validation material on one isolated Studio. Store the sealed final suite under a separate evaluator identity. From the local operator preflight, inspect the physical placement, disk/memory floors, time/step limits, workspace quota and release identity. Check that ordinary capacity remains available.
3. Run one optimizer step, save the adapter and load it into a fresh offline inference process. Verify changed adapter weights, expected tensor names and a valid checked sample. Record peak footprint, remaining space, time and disposal. Stop the trial if any prerequisite fails.
4. Run the bounded fit(s). Select on validation and freeze one candidate per specialist. For art, verify identical visual weights and scale for generation and single-reference edits. Score the paired lore briefs for each specialist alongside its own rubric. Have an independent reviewer score masked first outputs against frozen comparators. Use `tests/macos/review_post_training_art.py` for checked visual samples and `tests/macos/review_post_training_text.py` for private text comparisons. Aggregate the reviewer’s sealed ballots with `tests/macos/score_post_training.py` and the likeness scorer. Validate thresholds, slices and operational evidence. Keep private galleries out of logs and Git and apply source retention terms after review. [Plan](plan.md)

   For `orc-tusks` and `half-orc-tusks`, inspect the mouth at native resolution. Record `{"left": true, "right": true, "clean_below": true}` when the lower lip visibly crosses the base of each upturned tusk and the skin beneath both corners is continuous. Left and right refer to the viewer. A second ivory tip, dangling pink fleck or doubled lip rim fails the surface check. A natural chin crease is acceptable. A hidden root fails that side. Older ballots need a new surface review. Score `orc-complexion` and `half-orc-complexion` separately against the specified reference or explicit custom palette, including any visible ears, neck and hands in the scene lighting.

   For Goliath reviews, inspect the ears where the brief makes them visible. Look for small rounded rims close to the head. Check the shared build guidance against the brief, including shoulder, chest, arm and thigh volume when visible. In a full-body height comparison verify both adults stand on the same plane and that the larger frame and slate complexion belong to the intended subject.

5. In the isolated browser and native services, generate a D&D scene, run a private DM session and test a one-photo portrait for whichever capability passed. Exercise a failed candidate, player access, a stale result after withdrawal and a permitted ordinary request. A rejected candidate should leave the prior profile usable.
6. On each intended Studio, validate native operating limits and export a content-free report. Rehearse reverting the candidate and reopening ordinary chat and the existing image tools. Live activation is a separate operator decision.

An absent corpus, failed native load, absent reviewer or unavailable Studio produces a recorded hold for that capability. Each independent capability can continue with its own evidence. [Operator contract](contracts/operator.md)
