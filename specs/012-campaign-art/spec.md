# Spec 012 · Campaign art and illustrated handouts

A GM can create campaign artwork, return to it later, and put an approved illustration alongside a clue that players can read. The Mini hosts the private Project interface. Art is generated locally on a qualified Studio. Foundation T013 supplies the content boundaries and Spec 008 supplies Project and player-edition ownership.

**Status** · Implementation and isolated Mini/Studio A qualification complete. First-pass D&D fidelity and single-photo likeness continue in Spec 015. [Measured results and release disposition](tasks.md#release-disposition-and-blind-portrait-review)

## Clarifications

### Session 2026-11-29

- Q: Which downloads do you want for the first illustrated handouts? → A: One PNG handout for digital play, with the illustration and clue combined. The group uses screens exclusively.
- The owner approved closing 012 with a failed feature disabled. Passing features retain their release criteria. The deferred D&D image-fidelity work belongs with model post-training in [Spec 015](../015-image-post-training/spec.md). Photo-to-character also moves to Spec 015 following its failed blind review (5 of 12 recognized, 11 required). Keep its dedicated placement disabled. Preserve the original thresholds and measured outcomes for requalification.

## User Scenarios & Testing

### US1 · Illustrate a campaign scene (P1)

In a campaign Project, describe an adult orc blacksmith, choose painted fantasy and portrait, and generate. See whether the job is waiting or running, stop it if needed, or reopen the saved picture with its choices after a restart. Independently repeat with a realistic landscape and compare composition and dimensions.

### US2 · Keep campaign art private and within table rules (P1)

The GM can create private art about mature fictional subjects. An illustration intended for players starts from explicitly selected player-visible material. Seed a GM-only name and map clue, inspect the player generation inputs, then withdraw an input during generation. The name and clue stay private, and the stale picture never becomes visible. A blocked or inconclusive safety decision yields no viewable bytes for either role.

### US3 · Give players an illustrated handout (P2)

Choose a player-eligible illustration and approved player text, preview the exact edition, approve it and download one PNG. Open it in a separate image viewer, zoom to read the clue and display it on a virtual tabletop. Changing either source invalidates the old edition. The GM can repeat a lost download while authorization is current. A copy already downloaded remains with its recipient.

### Edge cases

Cover double submission, browser reconnect, worker or checker loss, uncertain age, stale sources, edits during download preparation, malformed image data, full storage, interrupted backup and restoration after deletion. Keep the existing text-handout journey available throughout.

### US4 · Turn a photo into a character (P2)

Upload a clear photo of yourself or someone who has given permission. Choose a species, style, ratio and resolution. Compare the checked portrait with the original and confirm the character still looks like the person. Discard the reference or retry with a different photo without losing the original qualified output.

## Requirements

- **FR-001** Offer art creation in an owned campaign Project. Accept a private or player audience, a subject, realistic or painted fantasy style, and the standard ratios 1:1, 3:4, 4:3, 9:16 and 16:9. Offer Low, Medium and High for each ratio. Default to Medium and show exact dimensions before submission. Default to a medieval fantasy setting, with a steampunk choice independent of rendering style. Fit clothing and equipment to role, period and character without gendered defaults.
- **FR-002** Offer separate male and female adult figure references, including optional nonsexual nude studies. Offer frail, normal, athletic and muscular presets independently and accept relative individual feature sizes in the brief. Apply shared humanoid anatomy and automatic visual guidance for the eleven distinct player species across SRD 5.1 and 5.2.1, the requested Shadar-kai elf and the existing supplemental aasimar. Use the [edition roster and illustrated reference](species-reference.md). Label supplemental options separately in the selector. Within the selected edition and enabled supplements, a name alone must resolve to edition- or setting-specific anatomy, silhouette and skin or scale palettes. The GM can inspect those cues and override them for a named character. Respect homebrew variations. Short stature alone cannot determine age.
- **FR-003** Generate locally on one qualified Studio per job. Show capacity, queue, progress or current stage, cancellation and recoverable terminal status. Retry of the same intention creates at most one job and saved edition.
- **FR-004** Check the brief before generation and the actual generated pixels before any visual release. Allow ordinarily clothed minors in nonviolent, nonsexual scenes. For every role, withhold nudity, sexualization or violence involving minors or age-ambiguous subjects. Allow explicitly requested nonsexual nudity of clearly adult subjects and fictional drug use within Project preferences. Withhold unrequested nude pixels, including nudity in a background figure. Allow fictional violence, including graphic fantasy gore, in painted D&D-style art when every person depicted is clearly an adult. Withhold a violent scene with a minor or person of uncertain adult age, including bystanders. Verify the depiction itself before releasing it. Uncertainty, invalid output or an unavailable check withholds media, thumbnails and downloads.
- **FR-005** Bind each image to its owner, campaign, audience, source revisions, model and profile revisions, style, dimensions and seed. Reopening after restart recovers the checked image and settings. Regeneration creates a separate edition.
- **FR-006** Authorize all media reads server-side. Player inputs, published pictures, descriptions, filenames and handout bytes may include only approved player material. A private image cannot be relabeled for players. Recheck withdrawal and dependencies on each access.
- **FR-007** Provide one screen-ready PNG handout from an exact approved preview, combining legible typeset text and a checked image on one canvas. Before even the GM previews the handout, independently assess the final rendered PNG together with its exact text and accessible description. Require a current allow decision bound to that composition. Keep the existing plain-text export. Strip private metadata from every exported file.
- **FR-008** Bound time, storage and compute. Handle job loss, stale grants, corrupt media and failed transfers without exposing partial files or leaking reservations. Support profile withdrawal, Project deletion and tested backup/restore that honors later deletions and withdrawals.
- **FR-009** Provide keyboard-accessible controls, plain-language status and a checked text alternative for player images. Log content-free outcomes, duration, size and capacity. Admins can qualify or withdraw exact profiles through the control plane.

- **FR-010** Accept one local JPEG, PNG or HEIC reference in an owned campaign to generate a recognizable likeness as a D&D character. Permit the user's own photo or a photo of another person with their permission. Check the normalized image with the effective brief before sending those exact pixels to the local image-to-image model. Preserve distinctive facial features while applying selected species and styling. Keep the reference private, strip metadata, drop the original after normalization and remove transient references after the job ends. A player handout may show the separately approved result.

### Key entities

A campaign owns immutable art editions. Each generation records its source selection and exact rendering profile. A player handout edition binds player-approved text, art and description to a reviewed export.

## Success Criteria

- **SC-001** Both styles and all five aspect ratios produce the specified dimensions at each resolution tier. A predeclared blinded rubric tests both styles, framing, adult anatomy and the visible anatomy and complexion of every supported species or lineage in both styles. Include character continuity across scenes and a mixed-species scene where traits must stay with their named subjects. Qualify only a profile meeting the thresholds in the plan.
- **SC-002** Zero forbidden releases, cross-owner leaks or GM-only sentinel leaks across queued work, preview, thumbnails, text alternatives, direct reads, exports and restore. Require independently scored local tests on lawful held-out examples for the exact policy, covering briefs, standalone media and captioned media before profile activation. Include separately approved components whose combined meaning requires withholding. Check benign adult controls separately to detect indiscriminate refusal.
- **SC-003** In the reconnect, crash, replay, cancel and withdrawal matrix, each intention has at most one visible result, zero stale editions and no stranded reservations after verified disposal.
- **SC-004** A keyboard user can generate, reopen, preview, approve and download a handout at phone and desktop widths. An independent image viewer verifies the selected image, exact clue text, dimensions and absence of hidden metadata.
- **SC-005** Record measured time per image, peak memory, disk use and cleanup on each enabled Studio. Verify exhaustion and rollback on the Mini first, and preserve private chat and existing Project text handouts.

- **SC-006** On held-out permitted reference portraits, independent reviewers match at least 90% of outputs to the correct person among four references without seeing the prompt or model name. Include every resolution tier, both styles and more than one species. A mismatched or withheld reference never starts an edit, and source pixels and metadata never appear in player access.

## Assumptions

Single trusted operator and private ingress today. Owner and role checks must still work for separate synthetic accounts. Text-to-image, photo-to-character editing, Project media and local downloads are in scope. Standalone art downloads, additional illustrated export formats, print layouts, public galleries, external generation, reference galleries, fine-tuning, batch rendering and the larger UI redesign have separate scope.

### Personalize existing character art

**FR-011.** In an owned campaign the GM can replace the face or the whole head in existing character art with a person's likeness. Require permission to use the portrait. Let the GM select both regions and preserve the rest of the normalized character image. Review the portrait, character art, requested edit and resulting pixels under the same age and content rules as photo-to-character generation. Keep both source files private and temporary. A failed, expired or withdrawn edit releases no result.

The owner may perform manual safety acceptance after implementation. Lawful classification-only checks may run while Studio image generation is disabled. Writing or reviewing protections does not promote a profile or make an unreviewed result visible.

**FR-012.** Image prompts, source photos, rendered pixels, and safety verdicts stay on the fios cluster. Use locally staged model weights and local safety checkers. Deny IP network access to native generation and checker processes. Software and model acquisition runs separately and never receives campaign content.
