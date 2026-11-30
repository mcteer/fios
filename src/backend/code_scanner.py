"""Run the local, reviewed scanner image without giving source to a shell."""

import re
import secrets
import subprocess

from agent.code_review import LANGUAGES, ReviewOutputError, findings

DOCKER = ("docker", "--context", "orbstack")


def scan(image, language, source):
    if (language not in LANGUAGES or not isinstance(image, str)
            or not re.fullmatch(r"sha256:[a-f0-9]{64}", image)):
        raise ReviewOutputError("invalid scanner configuration")
    try:
        data = source.encode()
    except UnicodeError as error:
        raise ReviewOutputError("invalid source encoding") from error
    if not 0 < len(data) <= 16_384:
        raise ReviewOutputError("invalid source length")
    name = "fios-review-" + secrets.token_hex(12)
    command = [*DOCKER, "run", "--pull=never", "--name", name, "-i",
               "--network=none", "--read-only", "--cap-drop=ALL",
               "--security-opt=no-new-privileges", "--user=65532:65532",
               "--memory=256m", "--cpus=0.5", "--pids-limit=32", "--log-driver=none",
               "--tmpfs=/tmp:rw,nosuid,nodev,noexec,size=16m,mode=1777", image, language]
    try:
        result = subprocess.run(command, input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                check=True, timeout=25)
        return findings(result.stdout.decode(), source, "static")
    except (OSError, UnicodeError, subprocess.SubprocessError) as error:
        raise ReviewOutputError("static scan unavailable") from error
    finally:
        # The caller owns only this random name. Clean it even after a lost Docker reply.
        try:
            cleanup = subprocess.run([*DOCKER, "container", "rm", "--force", name],
                                     capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError) as error:
            raise ReviewOutputError("static scanner cleanup unavailable") from error
        if cleanup.returncode and b"No such container" not in cleanup.stderr:
            raise ReviewOutputError("static scanner cleanup unavailable")
