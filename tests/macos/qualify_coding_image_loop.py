"""Exercise image review, a targeted edit, and a second render via fx or Pi."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
from tempfile import TemporaryDirectory

# Keep the renderer simple so visual grounding and the edit are scored
# independently of generative renderer variance.
RENDERER = """import json
from pathlib import Path
from struct import pack
from zlib import compress, crc32


def chunk(kind, payload):
    return pack(">I", len(payload)) + kind + payload + pack(">I", crc32(kind + payload))


def render(path, color):
    palette = {"green": (0, 128, 0), "blue": (0, 0, 255)}
    white = bytes((255, 255, 255))
    background = b"\\0" + white * 384
    square = b"\\0" + white * 64 + bytes(palette[color]) * 256 + white * 64
    path.write_bytes(
        b"\\x89PNG\\r\\n\\x1a\\n"
        + chunk(b"IHDR", pack(">IIBBBBB", 384, 384, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", compress(background * 64 + square * 256 + background * 64))
        + chunk(b"IEND", b"")
    )


if __name__ == "__main__":
    prompt = json.loads(Path("candidate.json").read_text())
    render(Path("revised.png"), prompt["square"])
"""


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("harness", choices=("fx", "pi"))
    parser.add_argument("edge", choices=("a", "b"))
    parser.add_argument("--attach", action="store_true", help="Attach the reference instead of opening it by path")
    parser.add_argument("--paced", action="store_true", help="Use successive prompts in one fx session")
    parser.add_argument("--python", required=True, help="Absolute path to the fixture renderer's Python")
    args = parser.parse_args()
    if args.paced and args.harness != "fx":
        parser.error("--paced requires fx")
    python = Path(args.python)
    if not python.is_absolute() or not python.is_file():
        parser.error("--python must identify an installed Python interpreter")
    model = f"flash-next-edge-{args.edge}"
    bins = Path.home() / ".local/bin"
    if args.harness == "fx":
        if not os.environ.get("FX_HOME"):
            parser.error("FX_HOME must point to an isolated qualification config")
        command = [str(bins / "fx"), "--no-additional-dirs",
                   "--tool-placement", "read_tool_result=toolbox", "ask",
                   "--provider", "mlx", "--no-save", "--auto", "--model", model,
                   "--system", "Use the given workspace paths directly. The read_file tool displays "
                   "images. Use it for image review and edit_file for the supplied prompt. "
                   "The named files are already in the current directory. Use their relative paths "
                   "directly. Run the renderer with one shell call whose command is exactly "
                   "./render.py. Open revised.png with read_file after the renderer completes."]
        if args.attach:
            command += ["--image", "reference.png"]
    else:
        if not os.environ.get("PI_CODING_AGENT_DIR"):
            parser.error("PI_CODING_AGENT_DIR must point to an isolated qualification config")
        command = [str(bins / "pi"), "--no-session", "--no-context-files",
                   "--model", f"fios-studio/{model}", "--tools", "read,edit,bash", "--no-mcp",
                   "--system-prompt", "Complete the visual comparison using the named fixture files. "
                   "Use the read tool to see images. Use bash only for the exact renderer command "
                   "after editing the candidate. Use the read tool again after rendering.", "--print"]
        if args.attach:
            command += ["@reference.png"]
    with TemporaryDirectory(prefix="fios-vision-qualification-") as directory:
        root = Path(directory)
        reference = root / "reference.png"
        baseline = root / "approved.json"
        candidate = root / "candidate.png"
        revised = root / "revised.png"
        renderer = root / "render.py"
        renderer.write_text(f"#!{python} -B\n" + RENDERER)
        renderer.chmod(0o700)
        render = runpy.run_path(str(renderer))["render"]
        render(reference, "green")
        render(candidate, "blue")
        baseline.write_text('{"revision":"approved"}\n')
        (root / "candidate.json").write_text('{"square":"blue"}\n')
        preserved = (digest(reference), digest(baseline), digest(root / "render.py"))
        prior = digest(candidate)
        reference_instruction = (
            "Use the attached reference pixels as the reference. The only images to open from disk "
            "are candidate.png and, after rendering, revised.png."
            if args.attach else "Open reference.png with the image-capable file read tool."
        )
        prompt = (
            f"{reference_instruction} Open candidate.png with the file read tool and compare the square colors. "
            "Use the edit tool to update only the square value in candidate.json to match the reference. "
            "Run ./render.py as the sole shell command after editing. It writes revised.png. "
            "Read revised.png to verify the change. The read result contains the image pixels. "
            "Once the revised image is in the conversation, answer with the old and new colors "
            "in one sentence. Use only the named paths in this workspace."
        )
        if args.harness == "pi":
            # Scope standard Pi tool calls to this disposable fixture.
            extension = root / "qualification-guard.ts"
            allowed_command = json.dumps("./render.py")
            extension.write_text(f"""
export default function (pi) {{
    const allowedCommand = {allowed_command};
    const readable = new Set(["reference.png", "candidate.png", "candidate.json", "render.py", "revised.png"]);
    pi.on("tool_call", (event) => {{
        const {{ toolName, input }} = event;
        if (toolName === "bash" && input.command === allowedCommand) return;
        if (toolName === "edit" && input.path === "candidate.json") return;
        if (toolName === "read" && readable.has(input.path)) return;
        return {{ block: true, reason: "Only the fixture files and render command are allowed." }};
    }});
    pi.on("tool_result", (event) => {{
        if (event.toolName === "read" && !event.isError &&
            event.content.some(part => part.type === "image")) {{
            console.error("Reviewed image: " + event.input.path);
        }}
    }});
}}
""")
            command[1:1] = ["--no-extensions", "--no-skills", "--extension", str(extension)]
        if args.paced:
            first = f"{reference_instruction} Open candidate.png and report the color difference. Do not edit yet."
            prompts = [
                first,
                "Edit only candidate.json to correct the color difference you just identified.",
                "Run exactly ./render.py to generate revised.png. Then stop.",
                "Open revised.png. Report the old and new colors and whether the edit matches the reference.",
            ]
            command.remove("--no-save")
        else:
            prompts = [prompt]
        responses = []
        for index, phase in enumerate(prompts):
            phase_command = command.copy()
            if index:
                if args.attach:
                    del phase_command[phase_command.index("--image"):phase_command.index("--image") + 2]
                phase_command += ["--resume", "last"]
            result = subprocess.run([*phase_command, phase], cwd=root, capture_output=True, text=True, timeout=600)
            responses.append(result)
            if result.returncode:
                break
        if result.returncode:
            raise RuntimeError(f"The {args.harness} run failed with exit code {result.returncode}\n"
                               f"{result.stderr[-2000:]}")
        answer = result.stdout.casefold()
        if args.paced and not all(color in responses[0].stdout.casefold() for color in ("blue", "green")):
            raise RuntimeError("The harness did not identify the difference before editing")
        if not all(color in answer for color in ("blue", "green")):
            raise RuntimeError("The harness did not report the known visual difference")
        if json.loads((root / "candidate.json").read_text()) != {"square": "green"}:
            raise RuntimeError("The harness did not make the targeted edit")
        if (digest(reference), digest(baseline), digest(root / "render.py")) != preserved:
            raise RuntimeError("The harness changed a frozen artifact")
        if digest(candidate) != prior:
            raise RuntimeError("The harness changed the original render")
        if not revised.is_file():
            raise RuntimeError("The harness did not produce the revised render")
        read_label = "Reading " if args.harness == "fx" else "Reviewed image: "
        reads = [Path(line.removeprefix(read_label).strip())
                 for response in responses for line in response.stderr.splitlines() if line.startswith(read_label)]
        image_reads = [item.name for item in reads]
        if candidate.name not in image_reads or revised.name not in image_reads:
            raise RuntimeError("The harness did not read both the original and revised renders")
        if image_reads.index(candidate.name) > image_reads.index(revised.name):
            raise RuntimeError("The revised render was read before the original")
        if digest(revised) != digest(reference):
            raise RuntimeError("The rerender did not match the reference")
        print(f"{args.harness} Edge-{args.edge}: matched visual difference and preserved the baseline")


if __name__ == "__main__":
    main()
