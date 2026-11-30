"""Replace a selected face or head on normalized character art inside a Studio grant."""

from io import BytesIO
from struct import unpack_from

from backend.art_png import valid_png
from backend.art_storage import ART_LIMIT

from .art_policy import allowed, digest_for
from .art_workflow import ArtWithheld, compatible_ages


def region(box):
    """Coordinates are thousandths of the normalized image, measured from top left."""
    if (not isinstance(box, list) or len(box) != 4 or any(type(n) is not int for n in box)
            or not 0 <= box[0] < box[2] <= 1000 or not 0 <= box[1] < box[3] <= 1000):
        raise ValueError("Invalid selected region")
    return box


def pixel_box(box, size):
    left, top, right, bottom = region(box)
    width, height = size
    result = (left * width // 1000, top * height // 1000,
              (right * width + 999) // 1000, (bottom * height + 999) // 1000)
    if result[2] - result[0] < 8 or result[3] - result[1] < 8:
        raise ValueError("Select a larger face or head")
    return result


def swap_pixels(portrait, character, selection, *, person_mask=None):
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps, ImageStat

    if selection["mode"] not in {"face", "head"}:
        raise ValueError("Unknown edit mode")
    for source in (portrait, character):
        if len(source) < 24 or not valid_png(source, unpack_from(">II", source, 16), ART_LIMIT):
            raise ValueError("Invalid normalized image")
    with Image.open(BytesIO(portrait)) as image, Image.open(BytesIO(character)) as target:
        target_box = pixel_box(selection["target_box"], target.size)
        size = (target_box[2] - target_box[0], target_box[3] - target_box[1])
        source = image.crop(pixel_box(selection["portrait_box"], image.size))
        patch = ImageOps.fit(source.convert("RGB"), size, method=Image.Resampling.LANCZOS)
        # The cutout and its feather both live inside the selection. Pixels elsewhere
        # come directly from the normalized character, including other characters.
        mask = Image.new("L", size, 0)
        draw = ImageDraw.Draw(mask)
        feather = max(1, round(min(size) * 0.035))
        bounds = (feather, feather, size[0] - 1 - feather, size[1] - 1 - feather)
        if selection["mode"] == "face":
            draw.ellipse(bounds, fill=255)
        else:
            draw.rounded_rectangle(bounds, radius=min(size) * 0.32, fill=255)
        mask = mask.filter(ImageFilter.GaussianBlur(feather))
        if selection["mode"] == "head":
            # The silhouette removes the photographic backdrop around the hair
            # and ears. Restrict the result to the exact region the GM chose.
            if not isinstance(person_mask, bytes) or len(person_mask) != image.width * image.height:
                raise ValueError("Missing portrait silhouette")
            silhouette = Image.frombytes("L", image.size, person_mask)
            crop = silhouette.crop(pixel_box(selection["portrait_box"], image.size))
            mask = ImageChops.multiply(mask, ImageOps.fit(crop, size, method=Image.Resampling.LANCZOS))
            if ImageStat.Stat(mask).mean[0] < 12:
                raise ValueError("No person visible in the selected region")
        canvas = target.convert("RGB")
        # Shift only the local color cast. Preserve facial texture, shading and
        # features while softening the transition to the artwork's illumination.
        source_mean = ImageStat.Stat(patch, mask).mean
        target_mean = ImageStat.Stat(canvas.crop(target_box), mask).mean
        offsets = [max(-32, min(32, round((dst - src) * 0.35)))
                   for src, dst in zip(source_mean, target_mean)]
        patch = patch.point([max(0, min(255, level + offset)) for offset in offsets for level in range(256)])
        canvas.paste(patch, target_box, mask)
        canvas.info.clear()
        output = BytesIO()
        canvas.save(output, format="PNG")
        png = output.getvalue()
        if not valid_png(png, target.size, ART_LIMIT):
            raise ValueError("Edited image exceeds the storage limit")
        return png


def checked_swap(portrait, character, selection, brief, style, runtime, require_current, *, edit=None):
    if edit is None:
        edit = swap_pixels
    evidence = []

    def accept(verdict, expected, stage):
        assessment, digest = verdict
        if not allowed(assessment, style=style, expected_digest=expected, checked_digest=digest):
            raise ArtWithheld(stage)
        evidence.append(assessment)
        if not compatible_ages(*evidence):
            raise ArtWithheld(stage)
        return assessment

    text = brief.encode()
    require_current()
    request = accept(runtime.check_brief(text, style), digest_for(style, text), "brief")
    for role, source in (("Source of the facial likeness", portrait), ("Original character artwork", character)):
        require_current()
        accept(runtime.check_pixels(source, style), digest_for(style, source), "reference")
        require_current()
        # Digests and coordinates belong to the worker grant. Give the checker
        # the meaning of this particular input and the actual intended use.
        context = f"{role}. Requested {selection['mode']} edit for the following scene: {brief}".encode()
        accept(runtime.check_reference(source, context, style), digest_for(style, source, context), "reference")
    require_current()
    if selection["mode"] == "head":
        silhouette = runtime.person_mask(portrait)
        require_current()
        png = edit(portrait, character, selection, person_mask=silhouette)
    else:
        png = edit(portrait, character, selection)
    require_current()
    output = accept(runtime.check_pixels(png, style), digest_for(style, png), "pixels")
    require_current()
    combined = accept(runtime.check_reference(png, text, style), digest_for(style, png, text), "pixels")
    if request.nudity != "adult" and any(a.nudity == "adult" for a in (output, combined)):
        raise ArtWithheld("pixels")
    require_current()
    return png
