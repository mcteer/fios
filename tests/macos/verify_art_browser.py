"""Exercise the actual Project art preview in disposable native HTTP and WebKit."""

import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--orbstack", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    with ExitStack() as resources:
        staging = Path(resources.enter_context(TemporaryDirectory(prefix="fios-art-browser-")))
        browser = staging / "webkit"
        subprocess.run(["/usr/bin/xcrun", "swiftc", "-module-cache-path", staging / "modules",
                        root / "tests/macos/check_art_webkit.swift", "-o", browser], check=True, timeout=90)
        renderer = staging / "renderer"
        subprocess.run(["/usr/bin/xcrun", "swiftc", "-module-cache-path", staging / "modules",
                        root / "ops/campaign-art/RenderHandout.swift", "-o", renderer], check=True, timeout=90)
        env = {**os.environ, "PYTHONPATH": str(root / "src"), "FIOS_ART_TEST_WEBKIT": str(browser),
               "FIOS_ART_TEST_RENDERER": str(renderer)}
        if args.orbstack:
            docker = ["docker", "--context", "orbstack"]
            image = "fios-art-browser:" + secrets.token_hex(6)
            subprocess.run([*docker, "build", "--quiet", "--tag", image, "."], cwd=root, check=True, timeout=180)
            resources.callback(subprocess.run, [*docker, "image", "rm", image], capture_output=True, timeout=20)
            env["FIOS_CHAT_TEST_IMAGE"] = image
        subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests",
                        "-p", "test_chat_web.py", "-k", "campaign_art_preview_in_webkit", "-v"],
                       cwd=root, env=env, check=True, timeout=58)


if __name__ == "__main__":
    main()
