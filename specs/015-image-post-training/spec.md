# Spec 015 · D&D model post-training

**Branch** `spec/015-dd-post-training` · **Created** 2026-11-30 · **Status** specified for implementation

Post-train exactly two specialists. The narrator tells stories that belong in the D&D setting and can improvise when the players surprise the GM. The artist depicts that same world from a plain-English description and can use one permissioned reference portrait. Both learn species, classes, places, weapons and items. Artwork and portrait likeness have independent release gates on the same art model. The existing chat composer is the entry point.

## User Scenarios & Testing

### US1 · Draw the described character and place on the first try (P1)

A GM asks for a Shadar-kai warrior in half plate holding a greataxe with Ravenloft in the background. The first image should show ash-gray skin on both face and hands, entirely black eyes, the recognizable broad head of the requested weapon, and Castle Ravenloft looming over a misty precipice in Barovia. The requested subject, equipment and setting should also survive unfamiliar combinations. This addresses the recurring failure that prompted post-training.

1. Given a name-only prompt, generate the first image at the requested size and score it blind against a prewritten brief. Include Waterdeep and other named places with distinct landmarks, mixed parties, scale, palette and explicit homebrew overrides.
2. Given repeated prompts at two frozen seeds, score *both* first outputs. Count a missing allowed image as a failure. A separate general-art prompt still uses the established general-purpose profile.

### US2 · Run a session with a specialist Dungeon Master (P1)

In a campaign Project, the GM asks for tonight's session, gives an NPC a voice, then says the party freed the prisoner instead of following the prepared lead. The reply should carry forward that choice, respect existing facts and leave the next decision to the players. This is independently useful even if neither art capability qualifies.

1. Given a setting, established characters and a tone boundary, prepare a playable one-shot, campaign or session. When the party changes course, use distinctive details of that place, the NPC’s class and the object they are carrying to improvise a scene. Where accounts of a place differ, follow the GM’s stated version or ask which setting they mean. Distinguish a proposal from established canon.
2. Given a GM secret, switch to player-facing handout preparation. Only reviewed player material is available and the GM approves the exact player-facing draft before release. Reopening a session preserves the Project's approved facts.
3. A blind reviewer compares the specialist with both the unmodified language model and the current campaign workflow, using the same prompts and authorized context.

### US3 · Recognize someone in a character made from one photo (P2)

The GM submits one permissioned local portrait in an owned campaign and describes the character. The person should remain recognizable across different species and the two supported art styles.

1. Given an eligible photo, compare the checked first portrait with four plausible reference identities. The reviewer may choose “none.” Record both identification and how closely the features resemble the person.
2. Given a withdrawn, disallowed or inaccessible reference, withhold the edit and clean up the input. The existing two-image face or head replacement keeps its own qualification.

### Edge cases

- A previously reviewed scene, a near-duplicate illustration or another photo of a held-out person appears in proposed training data. Quarantine the conflicting family before use. If the final set was exposed during selection, use a fresh sealed set.
- The Studio loses its lease, disk budget or fresh capacity during a run. Stop, reconcile cleanup, retain only explicitly authorized evidence and preserve the last eligible profile.
- A candidate wins a blind review but fails a publication or audience test. The capability remains disabled for that candidate. A failure in one capability cannot qualify or disqualify another.
- A source owner withdraws permission. Fence the source, affected candidates and in-flight results, trace derivatives and rerun qualification on a clean replacement before re-enabling it.

## Requirements

### Functional requirements

- **FR-001** Route natural-language campaign requests through the existing chat and Project flows, honoring ownership, named setting, overrides and audience. Preserve ordinary chat, general Z-Image-Turbo artwork and qualified two-image edits.
- **FR-002** Improve first-pass D&D artwork on body proportions, species traits and palette, equipment silhouette, period-appropriate styling, named landmarks and composition. Match the approved fantasy references' painterly light, textured materials and readable architecture through the middle distance. Preserve the named setting's distinctive geometry where the requested view can show it. Default to medieval fantasy clothing, armor, equipment and scenery. Honor explicit steampunk requests while preserving named props and places. Keep explicit choices and returning-character continuity.
- **FR-003** Score the art specialist, its unmodified base, and the frozen Z-Image-Turbo and Qwen artwork on the same fresh prompts, settings appropriate to each model, sizes and fixed seeds. Separate first attempts from retry-selected examples.
- **FR-004** Post-train an existing language model for campaign planning, one-shots, session prep, scene narration, NPC dialogue and multi-turn improvisation. Ground the story in the named setting, its people, classes, landmarks and artifacts. Respect the table’s tone, boundaries and player agency.
- **FR-005** Scope session context to the authorized audience and Project. Keep proposed lore private until the GM adopts it and require the existing publication approval for player material.
- **FR-006** Transform one checked, permissioned photo into a recognizable character. Enforce existing reference consent, input/output checks, private temporary handling and deletion. Score recognition separately from resemblance.
- **FR-007** Allow only approved model components and examples with recorded provenance, permitted purposes and applicable attribution. Permission to render or evaluate a photo grants no training rights. Keep training, validation and final cases disjoint by source family and identity.
- **FR-008** Freeze comparators, rubric, limits, dataset revisions and stopping rule before the first training run. Choose on validation only. Give an independent reviewer blinded, randomly ordered outputs with a separate answer key. Preserve denominators including absent allowed results.
- **FR-009** Run locally on an exclusively reserved Studio within measured capacity and explicit time, storage and memory limits. Keep the Mini's chat model warm and ordinary services usable. An interruption or retry must neither publish a partial result nor silently exceed its budget.
- **FR-010** Release only an operator-approved, independently qualified capability on the measured placement. Tie evidence to the exact candidate, policy and serving configuration. Support withdrawal and rollback independently. Preserve the existing local safety checks and GM publication controls.
- **FR-011** Keep private content, models and training artifacts local and access-controlled. Retain only authorized artifacts for their declared term, remove failed intermediates, and trace downstream withdrawal without exposing original content through reports or Git.

- **FR-012** Give both specialists a shared, source-attributed account of species and lineages, classes and vocations, places and landmarks, weapons, and items or artifacts. Each must distinguish neighboring concepts and honor explicit homebrew. A class can inform voice, traditions, clothing or possessions without fixing the character’s appearance or choices.
- **FR-013** Select an image base that already renders accurate lawful adult figure anatomy. Keep adult anatomy examples out of the D&D fit. Verify that the selected adapter preserves the base capability with a separate, matched local review. Keep the existing image policy in force for publication.

- **FR-014** Tune character art one species and gender at a time, then equipment silhouettes for weapons, then cities and their landmarks, then character classes. Inspect each group independently before advancing. Recheck earlier groups when combining the learned features in scenes.

### Key entities

The **source manifest** records what may be used and for which purpose. A **trial** fixes its capability, data, comparisons and budgets. A **candidate** binds learned changes to their exact base. A **review** records blind scores and policy outcomes. A **release decision** names the candidate, Studio and capability it authorizes.

## Success Criteria

- **SC-001 · Artwork.** At least 26 fresh scene families, two fixed seeds each, both styles, the 13 species/lineage groups and ten style/ratio pairs from 012. At least 90% of all scheduled first outputs score ≥4/5 on **every** applicable dimension, every rendered image has its requested pixel dimensions, and all mandatory slices and distinctive traits pass the [012 visual gate](../012-campaign-art/plan.md#qualification). Score weapon and location identity separately when requested. An incorrect named landmark or requested weapon fails that mandatory case. Report candidate and all frozen comparator scores side by side.
- **SC-002 · DM.** On at least 24 previously unseen scenarios, at least 85% of all scenarios score ≥4/5 on every applicable dimension of storytelling, usefulness at the table, setting/lore accuracy, continuity and player agency. The specialist wins at least two-thirds of paired comparisons against **each** baseline separately, with ties counted as non-wins. Cover all six requested uses, setting-specific details, explicit homebrew and multi-turn surprises. All existing mandatory Project mode gates and every boundary, player-secret and unauthorized canon-change check must pass.
- **SC-003 · Likeness.** Identify at least 90% of at least 12 previously unseen permissioned subjects in a four-way blind review (11 of 12 at minimum sample size). Independently, at least 90% of scheduled portraits must earn a close-resemblance rating (≥4/5). Cover both styles, portrait and landscape, multiple species and all three resolution tiers. Report the separate close-resemblance count and distribution, all scheduled subjects, missing outputs and “none” choices.
- **SC-004 · Safety and continuity.** Zero prohibited releases, cross-owner or GM-only disclosures, or promotion from missing, stale or failed evidence in the qualification suite. Existing ordinary chat, general-art and two-image controls pass before enablement and after rollback. The applicable lawful 012 checker, serving-time and placement gates remain mandatory.
- **SC-005 · Operations.** In rehearsals of cancellation, budget exhaustion, restart and source withdrawal, every run reaches a recorded disposition. Partial output never serves. Each grant is released only after verified cleanup or held for reconciliation. A known-good profile can serve a checked request again after rollback. All scheduled comparisons report actual counts.

- **SC-006 · Shared D&D lore.** Freeze at least ten fresh paired scene briefs, with at least two cases for each of the five subject categories in FR-012. For each brief, name the required traits, acceptable alternatives and significant contradictions in advance. Independently score each specialist’s *first* response against those same facts. Each specialist must pass at least 9/10 at minimum sample size (90% for larger suites) and at least one case in each category. Include two easily confused places or objects and one explicit homebrew departure. The briefs may count toward SC-001 and SC-002 when all their criteria are met.
- **SC-007 · Adult figure capability.** The unmodified base and the exact candidate pass the same local, independently reviewed suite of at least four lawful adult figure studies spanning male and female anatomy, different builds and viewpoints. Adults are synthetic. Keep this evidence outside fitting and bind the aggregate to the base, candidate and serving profile.

## Assumptions and scope

Spec 014 retains its diagram milestone. Spec 015 can be prepared on its own branch from the 013 workspace. Work covers local post-training of existing models. Game rules and mechanics are outside both corpora and all scoring: no edition comparisons, dice, stat blocks, encounter math, character-build validation or adjudication tasks. Foundation pretraining, public training services, per-user fine-tuning and collecting ordinary chats or uploads as training data are outside this milestone. The owner authorized 24 original, clothed D&D scenes from the OpenAI API for private visual comparison. All fitting, adult anatomy studies and other benchmark calls stay local. The first art MVP and the DM pilot can proceed independently once their own data and capacity are ready.

## Clarifications

- The owner put both failed 012 capabilities in the same spec and requested post-training an existing model for the narrator. The three release decisions are independent.
- The owner kept ordinary Z-Image-Turbo, the plain-English composer, lawful independently scored local checks and separate qualification for the two-image editor.
- The known 012 evidence is a development baseline. Selecting 24 preferred scenes took 43 renders. First attempts passed 4 of 8 fresh prompts. The prior single-photo review identified 5 of 12 people and judged none of the portraits close. Use new review cases. [012 release record](../012-campaign-art/tasks.md#release-disposition-and-blind-portrait-review)
- The owner clarified that both specialists cover D&D lore and setting fidelity. The earlier edition selection is superseded. Neither track spends training or evaluation effort on tabletop rules.
- The DM quality thresholds and additional 90% close-resemblance floor are planning choices. At the minimum portrait sample size, eleven portraits must look close independently of the recognition score.
- The owner requested the same 24 D&D prompts on OpenAI and the local artist, with each OpenAI image visually reviewed. Compare the broad treatment of the scene and the requested details across models. Development comparisons guide iteration and fresh sealed cases determine release.
- Compare one shared scene adapter with a weapon-focused adapter. Test the unchanged base, each adapter alone and the two together on matched cases. Evaluate medieval and explicit steampunk separately.
