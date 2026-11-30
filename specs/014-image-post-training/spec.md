# Spec 014 · D&D image fidelity and model post-training

**Status** · Roadmap draft for v1. Begins after the Spec 013 private web UI meets its acceptance criteria.

A GM should be able to describe a D&D character and setting in ordinary language and get a usable first image. When a GM supplies a permissioned portrait, the person should recognize themselves in the resulting character. Both quality improvements deferred from Spec 012 belong here. The two-image face/head edit has separate qualification in 012.

## First-pass D&D artwork

On 24 previously reviewed scenes, selecting close matches took 43 renders. The candidate matched four of eight fresh prompts on its first attempt. The recurring errors included species anatomy, weapon shape and framing. Use named locations and distinctive landmarks in evaluation as well. Reuse the [012 visual rubric](../012-campaign-art/plan.md#qualification) and [26-scene fixture](../../tests/fixtures/campaign_art/visual_holdout.json). Keep final prompts out of training and selection. If a scene informs tuning, replace it in the final holdout.

Have a blinded reviewer score the first image for each seed. Require at least 90% of outputs to score 4/5 or better on each applicable criterion, plus the existing per-species, style, ratio and distinctive-trait requirements. Record first-pass quality separately from images selected after retries.

## Photo-to-character likeness

The Spec 012 blind review recognized 5 of 12 people (41.7%). The reviewer judged that none of the paintings closely resembled the source. Eleven correct choices were required. Keep single-photo generation disabled until a replacement passes.

Use a fresh set of at least twelve permissioned subjects with four plausible reference choices per painting. Include both styles, portrait and landscape framing, multiple species and all three resolution tiers. Record recognition and the reviewer’s judgment about resemblance separately. Retain the 90% recognition threshold and report withheld outputs in the denominator. Keep training subjects and review subjects disjoint.

## Model evaluation and release

Compare a small trained adapter against frozen Z-Image-Turbo and Qwen baselines before committing to broader post-training. Use owned or licensed data with documented rights for training. Permission to generate a character from an uploaded photo does not grant permission to train on that photo.

Qualify each capability independently on a Studio. Preserve the prompt-only UI, local content checks, resource limits, operator approval and rollback. Keep the general-purpose Z-Image-Turbo profile available for ordinary artwork. [Spec 012 release evidence](../012-campaign-art/tasks.md#release-disposition-and-blind-portrait-review)
