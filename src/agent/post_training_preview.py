"""Load a frozen post-training candidate for isolated native review."""

from contextlib import redirect_stdout
from io import BytesIO
import json
import os
from pathlib import Path
import sys

from backend.art_storage import ART_LIMIT

from .art_runtime import ArtRuntime
from .native_executor import watch_parent
from .post_training import verify_candidate


KLEIN = "flux2-klein-base-4b"
Z_IMAGE = "z-image-turbo"
SAMPLING = {KLEIN: (28, 3.5), Z_IMAGE: (9, 0.0)}
Z_IMAGE_REFERENCE_STRENGTH = 0.45


class SpecialistArtRuntime(ArtRuntime):
    """Reuse the approved art checks for a frozen native image candidate."""

    def __init__(self, checker, state, *, engine, model, engine_receipt, base, candidate=None, variant=KLEIN):
        if variant not in SAMPLING:
            raise ValueError("Unsupported specialist image model")
        super().__init__(checker, state)
        from .post_training import artifact_receipts

        self.engine = Path(engine).absolute()
        self.model_path = Path(model).resolve(strict=True)
        if artifact_receipts(self.engine, self.model_path) != {"base": base, "runtime": engine_receipt}:
            raise ValueError("Staged art review runtime changed")
        self.adapter = Path(candidate).absolute() if candidate is not None else None
        self.variant = variant
        self.base, self.engine_receipt, self.checker = base, engine_receipt, self.revision
        self.candidate = verify_candidate(self.adapter, "artist", base) if self.adapter else None
        from .native_runtime import digest_file, manifest_digest

        steps, guidance = SAMPLING[variant]
        self.revision = manifest_digest(dict(candidate=self.candidate, base=base, scale=1.0, engine=engine_receipt,
                                             checker=self.checker, variant=variant, steps=steps, guidance=guidance,
                                             reference_strength=Z_IMAGE_REFERENCE_STRENGTH if variant == Z_IMAGE else None,
                                             source=digest_file(Path(__file__))))

    def stage(self, operation, request, media=b""):
        if operation not in ("render", "edit"):
            return super().stage(operation, request, media)
        if self.adapter is not None:
            verify_candidate(self.adapter, "artist", self.base)
        with self.lock:
            if self.stopped:
                raise ValueError("Art runtime is stopped")
            scratch = self.scratch.name
        encoded = json.dumps(request, ensure_ascii=True).encode()
        process = self.spawn([self.engine, "-B", "-m", "agent.post_training_preview",
                              str(os.getpid()), operation, self.variant, self.model_path, scratch,
                              str(self.adapter / "adapter.safetensors") if self.adapter else ""], pipes=True)
        try:
            pixels, _ = process.communicate(len(encoded).to_bytes(4, "big") + encoded + media, timeout=150)
            if process.returncode or len(pixels) > ART_LIMIT:
                raise ValueError("Specialist image rendering failed")
            return pixels
        finally:
            self.terminate(process)
            with self.lock:
                self.processes.discard(process)


def render(operation, variant, model_path, state, adapter, request, media):
    from mflux.models.common.config.model_config import AVAILABLE_MODELS

    if variant == Z_IMAGE:
        from mflux.models.z_image.variants.z_image import ZImage

        model_cls = ZImage
    else:
        from mflux.models.flux2.variants import Flux2Klein, Flux2KleinEdit

        model_cls = Flux2Klein if operation == "render" else Flux2KleinEdit
    weights = {"lora_paths": [adapter], "lora_scales": [1.0]} if adapter else {}
    model = model_cls(model_config=AVAILABLE_MODELS[variant],
                      model_path=model_path, **weights)
    width, height = request["size"]
    steps, guidance = SAMPLING[variant]
    if operation == "edit" and variant == Z_IMAGE:
        from .z_image_edit import edit_character

        return edit_character(model, Path(state), media, request["brief"], request["size"],
                              request["seed"], strength=Z_IMAGE_REFERENCE_STRENGTH, steps=steps)
    condition = {}
    if operation == "edit":
        if not 1 <= len(media) <= ART_LIMIT:
            raise ValueError("Invalid reference image")
        reference = Path(state) / "review-reference.png"
        reference.write_bytes(media)
        condition["image_paths"] = [reference]
    result = model.generate_image(seed=request["seed"], prompt=request["brief"], width=width,
                                  height=height, guidance=guidance, num_inference_steps=steps, **condition)
    image = result.image.convert("RGB")
    image.info.clear()
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def main():
    parent, operation, variant, model, scratch, adapter = sys.argv[1:]
    if (os.getppid() != int(parent) or os.getpgrp() != os.getpid() or operation not in ("render", "edit")
            or variant not in SAMPLING):
        raise SystemExit(1)
    watch_parent(int(parent))
    source = sys.stdin.buffer
    length = int.from_bytes(source.read(4), "big")
    if not 1 <= length <= 32 * 1024:
        raise ValueError("Image request exceeds its bound")
    request = json.loads(source.read(length))
    with redirect_stdout(sys.stderr):
        pixels = render(operation, variant, model, scratch, adapter, request, source.read(ART_LIMIT + 1))
    sys.stdout.buffer.write(pixels)


if __name__ == "__main__":
    main()
