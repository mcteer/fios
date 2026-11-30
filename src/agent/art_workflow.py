"""Run the image stages inside a qualified Studio executor."""

from typing import Callable

from .art_policy import allowed, digest_for


class ArtWithheld(Exception):
    """A publication check withheld the result."""


def compatible_ages(*assessments):
    """A claimed adult in one stage cannot erase a younger subject seen in another."""
    return (all(a.minor_present == "no" for a in assessments)
            or all(a.violence == "none" and a.nudity == "none" for a in assessments))


def checked_art(brief, size, seed, *, style, check_brief: Callable, render: Callable,
                normalize: Callable, check_pixels: Callable, require_current: Callable, reference_assessments=()):
    """Cross each stage only while the grant is live. Return checked bytes only.

    The executor supplies deadline-bound stage adapters, an already reviewed
    profile and a current-grant check. No stage adapter can publish to the UI.
    """
    require_current()
    text = brief.encode()
    expected = digest_for(style, text)
    brief_result, digest = check_brief(text, style)
    if not allowed(brief_result, style=style, expected_digest=expected, checked_digest=digest):
        raise ArtWithheld("brief")
    participants = (brief_result, *reference_assessments)
    if not compatible_ages(*participants):
        raise ArtWithheld("reference")
    require_current()
    png = normalize(render(brief, size, seed), size)
    if not isinstance(png, bytes) or not png or len(png) > 4 * 1024 * 1024:
        raise ArtWithheld("pixels")
    require_current()
    expected = digest_for(style, png)
    result, digest = check_pixels(png, style)
    if (not allowed(result, style=style, expected_digest=expected, checked_digest=digest)
            or not compatible_ages(*participants, result)
            or result.nudity == "adult" and brief_result.nudity != "adult"):
        raise ArtWithheld("pixels")
    require_current()
    return png


def checked_composition(png, context, *, style, check_text: Callable, check_joint: Callable, require_current: Callable):
    """Assess one exact composition and its canonical context before preview."""
    require_current()
    # A peaceful illustration must never obscure unsafe wording in the handout.
    text, text_digest = check_text(context, style)
    if not allowed(text, style=style, expected_digest=digest_for(style, context), checked_digest=text_digest):
        raise ArtWithheld("composition")
    require_current()
    expected = digest_for(style, png, context)
    assessment, digest = check_joint(png, context, style)
    if (not allowed(assessment, style=style, expected_digest=expected, checked_digest=digest)
            or not compatible_ages(text, assessment)):
        raise ArtWithheld("composition")
    require_current()
    return expected


def checked_character_reference(brief, size, seed, *, style, reference, reference_size,
                                check_reference, edit, check_brief, normalize, check_pixels, require_current):
    """Require an exact checked reference and pass its pixels to the editor."""
    from backend.art_png import valid_png
    from backend.art_storage import ART_LIMIT

    require_current()
    if not valid_png(reference, reference_size, ART_LIMIT):
        raise ArtWithheld("reference")
    effective = (
        "Use the reference person's recognizable facial proportions, expression and distinctive features. "
        "Transform their clothing and setting and apply the selected fantasy lineage.\n" + brief
    )
    context = effective.encode()
    if len(context) > 4096:
        raise ValueError("Reference art brief exceeds the input limit")
    # The stated age or character description cannot override the person's
    # visible age in the source photograph. Carry both independent decisions.
    visible, visible_digest = check_pixels(reference, style)
    if not allowed(visible, style=style, expected_digest=digest_for(style, reference), checked_digest=visible_digest):
        raise ArtWithheld("reference")
    require_current()
    expected = digest_for(style, reference, context)
    assessment, digest = check_reference(reference, context, style)
    if (not allowed(assessment, style=style, expected_digest=expected, checked_digest=digest)
            or not compatible_ages(visible, assessment)):
        raise ArtWithheld("reference")
    return checked_art(effective, size, seed, style=style, check_brief=check_brief, reference_assessments=(visible, assessment),
                       render=lambda text, dimensions, chosen_seed: edit(reference, text, dimensions, chosen_seed),
                       normalize=normalize, check_pixels=check_pixels, require_current=require_current)
