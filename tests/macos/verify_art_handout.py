"""Exercise the native digital compositor using original synthetic pixels."""
import base64
from hashlib import sha256
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import unicodedata
import zlib

ROOT = Path(__file__).resolve().parents[2]
SIGNATURE = b"\x89PNG\r\n\x1a\n"


def chunk(kind, value):
    return (struct.pack(">I", len(value)) + kind + value
            + struct.pack(">I", zlib.crc32(kind + value)))


def sample(width, height):
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    pixels = (b"\0" + b"\x12\x34\x56" * width) * height
    return (SIGNATURE + chunk(b"IHDR", header)
            + chunk(b"tEXt", b"Comment\x00Private GM sentinel")
            + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


def verify_png(data):
    assert data.startswith(SIGNATURE)
    offset = 8
    chunks = []
    compressed = bytearray()
    while offset < len(data):
        length, kind = struct.unpack_from(">I4s", data, offset)
        start = offset + 8
        value = data[start:start + length]
        assert zlib.crc32(kind + value) == struct.unpack_from(">I", data, start + length)[0]
        chunks.append(kind)
        if kind == b"IHDR":
            assert struct.unpack(">IIBBBBB", value) == (1600, 1200, 8, 2, 0, 0, 0)
        if kind == b"IDAT":
            compressed.extend(value)
        offset += length + 12
    assert offset == len(data) and chunks[0] == b"IHDR" and chunks[-1] == b"IEND"
    assert all(kind == b"IDAT" for kind in chunks[1:-1])
    assert len(zlib.decompress(compressed)) == 1200 * (1600 * 3 + 1)
    assert b"Private GM sentinel" not in data


def main():
    with tempfile.TemporaryDirectory(prefix="fios-012-handout-") as staging:
        tool = Path(staging) / "render"
        subprocess.run(["/usr/bin/swiftc", "-O", "-o", tool, ROOT / "ops/campaign-art/RenderHandout.swift"],
                       check=True, timeout=60)

        reader = Path(staging) / "read-handout"
        subprocess.run(["/usr/bin/swiftc", "-O", "-o", reader, ROOT / "tests/macos/read_art_handout.swift"],
                       check=True, timeout=60)

        def render(art, clue):
            request = json.dumps({"title": "Écho du quai", "clue": clue,
                                  "artwork": base64.b64encode(art).decode()}).encode()
            return subprocess.run([tool], input=request, capture_output=True, timeout=10)

        reference = subprocess.run([tool, "--normalize-reference"], input=sample(1600, 800),
                                   capture_output=True, timeout=10)
        assert reference.returncode == 0, reference.stderr
        from backend.art_png import valid_png
        assert valid_png(reference.stdout, (1024, 512), 4 * 1024 * 1024)
        assert b"Private GM sentinel" not in reference.stdout
        for invalid in (b"<svg/>", sample(8193, 1)):
            result = subprocess.run([tool, "--normalize-reference"], input=invalid,
                                    capture_output=True, timeout=10)
            assert result.returncode == 1 and not result.stdout

        from agent.z_image_edit import edit_character

        class FixtureImage:
            size = (512, 512)
            info = {"comment": "private data"}

            def convert(self, mode):
                assert mode == "RGB"
                return self

            def save(self, output, *, format):
                assert format == "PNG" and self.info == {}
                header = struct.pack(">IIBBBBB", 512, 512, 8, 2, 0, 0, 0)
                scanline = b"\0" + b"\x12\x34\x56" * 512
                output.write(SIGNATURE + chunk(b"IHDR", header)
                             + chunk(b"IDAT", zlib.compress(scanline * 512)) + chunk(b"IEND", b""))

        class FixtureModel:
            def generate_image(self, *, image_path, **recipe):
                assert image_path.read_bytes() == reference.stdout
                assert recipe == dict(prompt="painted elf portrait", seed=7, width=512, height=512,
                                      num_inference_steps=9, image_strength=0.45)
                from types import SimpleNamespace

                return SimpleNamespace(image=FixtureImage())

        png = edit_character(FixtureModel(), Path(staging), reference.stdout, "painted elf portrait",
                             (512, 512), 7, strength=0.45, steps=9)
        assert valid_png(png, (512, 512), 4 * 1024 * 1024)
        assert not list(Path(staging).glob("portrait-*"))

        from backend.art_handout_renderer import HandoutRenderer
        from backend.enrollment import Rejected

        revision = sha256(tool.read_bytes()).hexdigest()
        renderer = HandoutRenderer(tool, revision)
        normalized, size = renderer.normalize_reference(sample(1600, 800), coding_format="PNG")
        assert valid_png(normalized, (1024, 512), 1024 * 1024) and size == (1024, 512)
        assert b"Private GM sentinel" not in normalized
        webp = base64.b64decode("UklGRiIAAABXRUJQVlA4IBYAAAAwAQCdASoBAAEADsD+JaQAA3AAAAAA")
        normalized, size = renderer.normalize_reference(webp, coding_format="WEBP")
        assert valid_png(normalized, (1, 1), 1024 * 1024) and size == (1, 1)
        for raw, format_name in ((sample(2049, 1), "PNG"), (webp, "JPEG")):
            try:
                renderer.normalize_reference(raw, coding_format=format_name)
            except Rejected as error:
                assert error.reason == "invalid_media"
            else:
                raise AssertionError("Coding image bounds or declared format were not enforced")

        header = struct.pack(">IIBBBBB", 2, 1, 8, 2, 0, 0, 0)
        valid_art = SIGNATURE + chunk(b"IHDR", header) + chunk(
            b"IDAT", zlib.compress(b"\0" + b"\x12\x34\x56" * 2)) + chunk(b"IEND", b"")
        candidate, context = renderer.render("Écho du quai", "Rendez-vous à minuit.", "A blue quay.",
                                             valid_art, (2, 1))
        verify_png(candidate)
        assert json.loads(context) == {
            "title": "Écho du quai", "clue": "Rendez-vous à minuit.", "description": "A blue quay.",
            "renderer": revision,
        }
        try:
            renderer.render("Title", "Clue", "Description", valid_art, (1, 2))
        except Rejected as error:
            assert error.reason == "invalid_media"
        else:
            raise AssertionError("Renderer accepted dimensions that differ from the reviewed art")

        for width, height in ((64, 32), (24, 160), (1536, 864)):
            art = sample(width, height)
            first = render(art, "Rendez-vous au marché à minuit.")
            assert first.returncode == 0, first.stderr
            verify_png(first.stdout)
            seen = subprocess.run([reader], input=first.stdout, capture_output=True, check=True, timeout=70)
            lines = unicodedata.normalize("NFC", seen.stdout.decode()).splitlines()
            assert "Écho du quai" in lines and "Rendez-vous au marché à minuit." in lines, lines
            assert render(art, "Rendez-vous au marché à minuit.").stdout == first.stdout
            changed = render(art, "Rendez-vous au marché demain.")
            assert changed.returncode == 0 and changed.stdout != first.stdout
        for art, clue in [(b"broken", "clue"), (sample(1537, 1), "clue"),
                          (sample(64, 32), "One more line.\n" * 500),
                          (sample(64, 32), "W" * 8000), (sample(64, 32), "\u0378")]:
            result = render(art, clue)
            assert result.returncode == 1 and not result.stdout
    print("Campaign handout checks passed")


if __name__ == "__main__":
    main()
