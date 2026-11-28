"""Rehearse private search consent and Stop using disposable local WebKit state."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


if __name__ == "__main__":
    subprocess.run([sys.executable, "-B", "tests/macos/verify_search_container.py"],
                   env={**os.environ, "PYTHONPATH": "src"}, check=True, timeout=150)
    with TemporaryDirectory(prefix="fios-search-webkit-") as directory:
        binary = Path(directory) / "check-search"
        subprocess.run(["swiftc", "tests/macos/check_search_webkit.swift", "-module-cache-path",
                        str(Path(directory) / "modules"), "-o", binary],
                       check=True, timeout=60)
        subprocess.run([sys.executable, "-B", "-m", "unittest", "-v",
                        "test_chat_web.ChatWebTests.test_search_preview_confirmation_and_stop"],
                       env={**os.environ, "PYTHONPATH": "src:tests",
                            "FIOS_SEARCH_TEST_WEBKIT": str(binary)}, check=True, timeout=40)
