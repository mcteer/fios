"""Adapt an already loaded native Z-Image-Turbo model to portrait editing."""

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.art_png import valid_png
from backend.art_storage import ART_LIMIT
from backend.enrollment import Rejected, private_path

from .campaign_art import RESOLUTIONS

_SIZES = {tuple(size) for tier in RESOLUTIONS.values() for size in tier.values()}


def edit_character(model, state, reference, prompt, size, seed, *, strength, steps):
    """Call the pinned native runtime with the checked input and fixed recipe.

    The caller owns the reviewed model, process lifetime and worker grant. The
    source file is local to the run and disappears before pixels can publish.
    """
    dimensions = tuple(size)
    if (dimensions not in _SIZES or type(seed) is not int or not 0 <= seed < 2**32
            or type(strength) not in (int, float) or not 0 < strength < 1
            or type(steps) is not int or not 2 <= steps <= 50
            or not isinstance(reference, bytes) or not 1 <= len(reference) <= ART_LIMIT
            or not isinstance(prompt, str) or not 1 <= len(prompt.encode()) <= 4096):
        raise Rejected("invalid_art_brief")
    private_path(state, directory=True)
    width, height = dimensions
    with TemporaryDirectory(prefix="portrait-", dir=state) as scratch:
        source = Path(scratch) / "source.png"
        with source.open("xb") as stream:
            stream.write(reference)
        result = model.generate_image(seed=seed, prompt=prompt, width=width, height=height,
                                      num_inference_steps=steps, image_path=source,
                                      image_strength=strength)
        if result.image.size != dimensions:
            raise Rejected("invalid_media")
        image = result.image.convert("RGB")
        # Ignore the generation object's metadata writer. Source attribution
        # stays in the private Project record and never enters a PNG chunk.
        image.info.clear()
        output = BytesIO()
        image.save(output, format="PNG")
    png = output.getvalue()
    if not valid_png(png, dimensions, ART_LIMIT):
        raise Rejected("invalid_media")
    return png
