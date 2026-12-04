"""A host-local native inference runner with fail-closed process ownership."""

import fcntl
from hashlib import file_digest, sha256
from http.client import HTTPConnection, HTTPException
import json
import os
import platform
from pathlib import Path
import signal
import subprocess
import threading
import time

from backend.enrollment import Rejected, private_path
from backend.job_ledger import encoded
from backend.model_catalog import (FLASH_NEXT_INSTRUCT, NARRATOR_ALIAS, Profile, RESEARCH_ALIAS,
                                   RESEARCH_DEFAULT_THINKING, thinking_settings)
from .publication_prompt import prompt_digest
from .inference import generate_text, generate_tool_completion


def verify_model_manifest(model, files):
    """Verify the complete local set before a native serving process can load it."""
    recognized = {".json", ".jinja", ".model", ".rows", ".safetensors", ".txt"}
    if not isinstance(files, dict) or not files or len(files) > 256:
        raise ValueError("Expected a pinned local model file manifest")
    staged = {path.name for path in model.iterdir() if path.suffix in recognized}
    if (set(files) != staged or "config.json" not in staged
            or not any(name.endswith(".safetensors") for name in staged)):
        raise ValueError("Model file manifest does not match the staged model")
    for name, expected in sorted(files.items()):
        path = model / name
        if (not isinstance(expected, str) or len(expected) != 64
                or path.is_symlink() or not path.is_file()):
            raise ValueError("Invalid staged model file")
        with path.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError("Staged model file digest changed")


def digest_file(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def manifest_digest(document):
    return sha256(encoded(document).encode("ascii")).hexdigest()


def environment_root(engine):
    roots = list(engine.parent.parent.glob("lib/python*/site-packages"))
    if len(roots) != 1 or roots[0].is_symlink() or not roots[0].is_dir():
        raise ValueError("Expected one private virtual environment")
    return roots[0]


def deployment_stamp(engine, model):
    """Detect deployment changes after the startup digest verification."""
    root = environment_root(engine)
    paths = [engine, *model.iterdir(), *root.rglob("*")]
    signature = []
    for path in sorted(paths):
        raw = path.stat() if path == engine else path.lstat()
        signature.append((str(path), raw.st_ino, raw.st_size, raw.st_mtime_ns, raw.st_ctime_ns))
    return signature


def adapter_stamp(path):
    result = []
    for member in sorted(path.iterdir()):
        state = member.lstat()
        result.append((member.name, state.st_ino, state.st_size, state.st_mtime_ns, state.st_ctime_ns))
    return result


def verify_environment(engine, manifest, entry, executable_digest, *, paired=False, large=False, research=False):
    """Pin installed package contents and launcher alongside the interpreter."""
    file = Path(manifest)
    private_path(file)
    with file.open("rb") as stream:
        raw = stream.read(16 * 1024 * 1024 + 1)
    if len(raw) > 16 * 1024 * 1024:
        raise ValueError("Runtime environment manifest is too large")
    expected = json.loads(raw)
    if not isinstance(expected, dict) or not expected:
        raise ValueError("Expected a pinned runtime environment")
    root = environment_root(engine)
    observed = {}
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError("Runtime environment contains a symbolic link")
        if path.is_file():
            name = path.relative_to(root).as_posix()
            if name not in expected:
                raise ValueError("Unlisted runtime environment file")
            observed[name] = digest_file(path)
    if observed != expected:
        raise ValueError("Runtime environment digest changed")
    launcher = digest_file(Path(__file__).with_name("native_executor.py"))
    adapter = digest_file(Path(__file__).with_name("inference.py"))
    identity = {"executable": executable_digest, "packages": expected,
                "entry": entry, "launcher": launcher, "adapter": adapter,
                "harness": {name: digest_file(Path(__file__).with_name(name))
                            for name in ("harness.py", "requirements-harness.txt")}}
    if paired:
        identity["paired"] = {name: digest_file(Path(__file__).with_name(name)) for name in
                              ("paired_runtime.py", "jaccl_executor.py", "jaccl_transport.py",
                               "inference_worker.py")}
    if large:
        identity["paired"].update({
            name: digest_file(Path(__file__).with_name(name))
            for name in ("native_runtime.py", "macos_memory.py", "moe_watchdog.py", "rank_monitor.py")
        })
    if research:
        identity["research"] = {name: digest_file(Path(__file__).with_name(name)) for name in
                                ("native_runtime.py", "inference_worker.py")}
    return manifest_digest(identity)


class NativeRuntime:
    def __init__(self, path, state, *, clock=time.monotonic, require_manifest=False, purpose=None, probe_artifact=None, pair_only=False, policy_input_limit=4096, policy_variant="framed"):
        private_path(Path(path))
        private_path(Path(state), directory=True)
        self.state = Path(state)
        with Path(path).open("rb") as stream:
            raw = stream.read(64 * 1024 + 1)
        if len(raw) > 64 * 1024:
            raise ValueError("Runtime configuration is too large")
        config = json.loads(raw)
        fields = {"revision", "model", "engine", "executable_sha256", "entry", "port"}
        hashed = fields | {"model_files"}
        if purpose == "inference":
            options = hashed | {"environment_manifest", "profile"}
            supported = (options, options | {"adapter"}, options | {"policy_config"},
                         options | {"policy_config", "image_policy_config"})
        elif purpose == "policy":
            supported = (hashed | {"environment_manifest"},)
        else:
            supported = (hashed,) if require_manifest else (fields, hashed)
        if not isinstance(config, dict) or config.keys() not in supported:
            raise ValueError("Invalid runtime configuration")
        for field in ("revision", "executable_sha256"):
            value = config[field]
            if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
                raise ValueError("Invalid runtime digest")
        entry = config["entry"]
        if entry not in ("mlx_lm.server", "mlx_vlm.server"):
            raise ValueError("Unsupported native runtime entry")
        self.model = Path(config["model"])
        self.engine = Path(config["engine"])
        if (not self.model.is_absolute() or not self.model.is_dir()
                or not self.engine.is_absolute() or not self.engine.is_file()):
            raise ValueError("Use absolute verified runtime and model paths")
        with self.engine.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != config["executable_sha256"]:
                raise ValueError("Runtime executable digest changed")
        if "model_files" in config:
            verify_model_manifest(self.model, config["model_files"])
        if type(config["port"]) is not int or not 1 <= config["port"] <= 65535:
            raise ValueError("Invalid runtime port")
        self.revision, self.entry, self.port = config["revision"], entry, config["port"]
        self.profile_document = None
        self.temperature = 0
        self.sampling = None
        self.enable_thinking = False
        self.limits = None
        self.verified_deployment = None
        self.adapter = None
        self.adapter_stamp = None
        self.studio_policy = None
        self.image_policy_config = None
        if purpose:
            profile = Profile.parse(config["profile"]) if purpose == "inference" else None
            document = self.profile_document = profile.document() if profile else None
            paired = document is not None and "devices" in document
            artifact = self.staged_artifact = manifest_digest(config["model_files"])
            large = document is not None and document.get("alias") == "large-moe"
            research = document is not None and document.get("alias") == RESEARCH_ALIAS
            narrator = document is not None and document.get("alias") == NARRATOR_ALIAS
            if narrator != ("adapter" in config) or (narrator and entry != "mlx_lm.server"):
                raise ValueError("Narrator requires a pinned MLX-LM adapter")
            self.no_thinking = narrator
            if narrator:
                from .post_training import identity, verify_candidate

                self.adapter = Path(config["adapter"])
                if (not self.adapter.is_absolute()
                        or verify_candidate(self.adapter, "narrator", identity(self.model)) != document["adapter"]):
                    raise ValueError("Narrator adapter does not match its serving profile")
                self.adapter_stamp = adapter_stamp(self.adapter)
            budgeted = document and document["settings"].get("thinking_budgets")
            if research and not budgeted and entry != "mlx_lm.server":
                raise ValueError("Research requires the qualified MLX-LM reasoning server")
            if budgeted and entry != "mlx_vlm.server":
                raise ValueError("Thinking budgets require the qualified MLX-VLM reasoning server")
            if large != pair_only or (probe_artifact is not None and not large):
                raise ValueError("Large profiles require an explicitly configured paired worker")
            if large and {path.name for path in self.model.iterdir()} != config["model_files"].keys():
                raise ValueError("Large-model directory contains an unreviewed file")
            environment = verify_environment(self.engine, config["environment_manifest"], entry,
                                             config["executable_sha256"], paired=paired, large=large, research=research)
            if narrator:
                environment = manifest_digest({"environment": environment, "narrator": {
                    name: digest_file(Path(__file__).with_name(name))
                    for name in ("native_runtime.py", "resident_mlx.py", "post_training_preview.py", "inference_worker.py")}})
            if purpose == "policy":
                identity = {"artifact": artifact, "engine": environment, "prompt": prompt_digest(policy_variant),
                            "worker": digest_file(Path(__file__).with_name("policy_worker.py"))}
                if policy_input_limit != 4096:
                    identity["input_limit"] = policy_input_limit
                    identity["rank"] = {
                        name: digest_file(Path(__file__).with_name(name))
                        for name in ("policy_rank.py", "macos_memory.py", "moe_watchdog.py")
                    }
                if manifest_digest(identity) != self.revision:
                    raise ValueError("Policy revision does not match the staged runtime and prompt")
            else:
                template = config["model_files"].get("chat_template.jinja",
                                                     config["model_files"].get("tokenizer_config.json"))
                if (profile.revision != self.revision or (probe_artifact or document["artifact"]) != artifact
                        or document["engine"] != environment or document["template"] != template):
                    raise ValueError("Serving profile does not match the staged runtime")
                self.temperature = document["settings"]["temperature"]
                self.sampling = document["settings"].get("sampling")
                if self.sampling == FLASH_NEXT_INSTRUCT:
                    if entry != "mlx_vlm.server":
                        raise ValueError("Flash Next sampling requires the MLX-VLM adapter")
                    self.no_thinking = True
                self.enable_thinking = research and not budgeted
                self.limits = document["context"] - document["output"], document["output"]
                if document["settings"].get("studio_policy") is True:
                    policy_config = Path(config.get("policy_config", ""))
                    if not policy_config.is_absolute():
                        raise ValueError("Studio coding requires a pinned local policy config")
                    from .publication_prompt import STUDIO_VISION_POLICY

                    policy_variant = (STUDIO_VISION_POLICY if document["settings"].get("studio_vision")
                                      else "studio-coding")
                    self.studio_policy = NativeRuntime(
                        policy_config, state, clock=clock, purpose="policy",
                        policy_input_limit=40960, policy_variant=policy_variant)
                    if self.studio_policy.revision != document["policy"]:
                        raise ValueError("Studio checker differs from the serving profile")
                elif "policy_config" in config:
                    raise ValueError("Unexpected Studio checker configuration")
                if document["settings"].get("studio_vision") is True:
                    self.image_policy_config = Path(config.get("image_policy_config", ""))
                    if not self.image_policy_config.is_absolute():
                        raise ValueError("Studio vision requires a pinned image reviewer")
                elif "image_policy_config" in config:
                    raise ValueError("Unexpected image reviewer configuration")
            self.verified_deployment = deployment_stamp(self.engine, self.model)
        self.clock = clock
        self.lock = threading.RLock()
        self.process = None
        self.descriptor = None
        self.interrupted = threading.Event()

    def acquire_executor(self):
        path = self.state / "runtime.lock"
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            private_path(path)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except BaseException:
            os.close(fd)
            raise

    def environment(self):
        return {"PATH": "/usr/bin:/bin", "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
                "HF_HOME": str(self.state / "hf"), "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1"}

    def check_prompt(self, messages, limit, deadline, *, reasoning=None, tools=None):
        if self.enable_thinking and tools is None:
            return self.check_research_prompt(messages, limit, deadline)
        # The OpenAI wire uses a JSON string for arguments. The pinned
        # tokenizer template expects the corresponding argument object.
        tokenizer_loader = (
            "from pathlib import Path\n"
            "from mlx_vlm.utils import load_tokenizer\n"
            "tokenizer=load_tokenizer(Path(sys.argv[1]))\n"
            if self.entry == "mlx_vlm.server" else
            "from transformers import AutoTokenizer\n"
            "tokenizer=AutoTokenizer.from_pretrained(sys.argv[1],local_files_only=True,"
            "trust_remote_code=False)\n"
        )
        code = (
            "import json,sys\n" + tokenizer_loader +
            "payload=json.load(sys.stdin)\n"
            "messages=payload['messages']\n"
            "tools=payload['tools']\n"
            "kwargs={'enable_thinking':False} if sys.argv[3]=='plain' else {}\n"
            "if len(sys.argv)>4: kwargs={'enable_thinking':True,'reasoning_effort':sys.argv[4]}\n"
            "template_messages=messages\n"
            "if tools is not None:\n"
            "    import copy\n"
            "    kwargs['tools']=tools\n"
            "    template_messages=copy.deepcopy(messages)\n"
            "    for message in template_messages:\n"
            "        for call in message.get('tool_calls', []):\n"
            "            function=call['function']\n"
            "            function['arguments']=json.loads(function['arguments'])\n"
            "while True:\n"
            "    tokens=tokenizer.apply_chat_template(template_messages,tokenize=True,return_dict=False,"
            "add_generation_prompt=True,**kwargs)\n"
            "    if not tokens: raise SystemExit(1)\n"
            "    if len(tokens)<=int(sys.argv[2]): break\n"
            "    if tools is not None: raise SystemExit(1)\n"
            "    start=int(messages[0]['role']=='system')\n"
            "    if len(messages)<=start+1: raise SystemExit(1)\n"
            "    del messages[start:start+2]\n"
            "json.dump(messages,sys.stdout,ensure_ascii=True,separators=(',',':'))\n"
        )
        remaining = deadline - self.clock()
        if remaining <= 0:
            raise Rejected("runtime_deadline", 504)
        arguments = [str(self.engine), "-B", "-c", code, str(self.model), str(limit),
                     "plain" if getattr(self, "no_thinking", False) else "default"]
        if reasoning:
            arguments.append(reasoning)
        helper = subprocess.run(arguments,
                                input=json.dumps({"messages": messages, "tools": tools}).encode("ascii"), stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env=self.environment(), timeout=min(5, remaining))
        from backend.coding_completion import STUDIO_REQUEST_BYTES

        limit_bytes = STUDIO_REQUEST_BYTES if getattr(self, "studio_policy", None) else 80 * 1024
        if helper.returncode or len(helper.stdout) > limit_bytes:
            raise Rejected("context_limit", 413)
        return json.loads(helper.stdout)

    def check_research_prompt(self, messages, limit, deadline):
        # Match the pinned MLX-LM server's tokenizer wrapper and thinking arguments.
        # Evidence snippets cannot be silently removed to bring a run under budget.
        code = """
from pathlib import Path
from mlx_lm.utils import load_config, load_tokenizer
import json, sys
path = Path(sys.argv[1])
tokenizer = load_tokenizer(path, {"trust_remote_code": False},
                           eos_token_ids=load_config(path).get("eos_token_id"))
messages = json.load(sys.stdin)
tokens = tokenizer.apply_chat_template(messages, tools=None, tokenize=True,
                                       add_generation_prompt=True, enable_thinking=True)
raise SystemExit(0 if 0 < len(tokens) <= int(sys.argv[2]) else 65)
"""
        remaining = deadline - self.clock()
        if remaining <= 0:
            raise Rejected("runtime_deadline", 504)
        result = subprocess.run([str(self.engine), "-B", "-c", code, str(self.model), str(limit)],
                                input=json.dumps(messages).encode("ascii"), stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, env=self.environment(), timeout=min(8, remaining))
        if result.returncode == 65:
            raise Rejected("context_limit", 413)
        if result.returncode:
            raise Rejected("runtime_failure", 503)
        return messages

    def fit_project(self, options, limit, deadline, *, thinking=None):
        """Find the longest authorized excerpt prefix that fits this tokenizer."""
        remaining = deadline - self.clock()
        if remaining <= 0:
            raise Rejected("runtime_deadline", 504)
        program = """
from pathlib import Path
import json, sys

model, limit, paired, no_thinking, effort = sys.argv[1:]
if paired == '1':
    from mlx_lm.utils import load_config, load_tokenizer
    path = Path(model)
    tokenizer = load_tokenizer(path, {'trust_remote_code': False},
                               eos_token_ids=load_config(path).get('eos_token_id'))
else:
    from transformers import AutoTokenizer
    tokenizer = AutoTokenizer.from_pretrained(model, local_files_only=True, trust_remote_code=False)
options = json.load(sys.stdin)
messages = options['messages']
data = json.loads(messages[-1]['content'])
sources = data['sources']
kwargs = {'enable_thinking': False} if no_thinking == '1' else {}
if effort:
    kwargs.update(enable_thinking=True, reasoning_effort=effort)
for count in range(len(sources), options['mandatory'] - 1, -1):
    data['sources'] = sources[:count]
    messages[-1]['content'] = json.dumps(data, sort_keys=True, separators=(',', ':'), allow_nan=False)
    tokens = tokenizer.apply_chat_template(messages, tokenize=True, return_dict=False,
                                           add_generation_prompt=True, **kwargs)
    if 0 < len(tokens) <= int(limit):
        print(count)
        break
else:
    raise SystemExit(65)
"""
        paired = hasattr(self, "rank")
        reasoning = thinking_settings(self.profile_document, thinking)[0] if thinking is not None else ""
        result = subprocess.run([str(self.engine), "-B", "-c", program, str(self.model), str(limit),
                                 str(int(paired)), str(int(getattr(self, "no_thinking", False))), reasoning],
                                input=json.dumps(options).encode("ascii"), stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env=self.environment(), timeout=min(8, remaining))
        if result.returncode == 65:
            raise Rejected("context_limit", 413)
        if result.returncode or not result.stdout.strip().isdigit():
            raise Rejected("runtime_failure", 503)
        return int(result.stdout)

    def launch(self):
        self.spawn()

    def check_deployment(self):
        if (self.verified_deployment is not None
                and self.verified_deployment != deployment_stamp(self.engine, self.model)):
            raise Rejected("profile_changed", 409)
        if self.adapter is not None and self.adapter_stamp != adapter_stamp(self.adapter):
            raise Rejected("profile_changed", 409)

    def spawn(self, entry=None, arguments=(), environment=None, *, capture=False, observers=()):
        self.check_deployment()
        if self.adapter is not None and entry is None:
            raise Rejected("profile_changed", 409)
        if platform.system() != "Darwin" or platform.machine() != "arm64":
            raise Rejected("native_macos_required", 409)
        if entry is None:
            entry = self.entry
            arguments = ("--model", str(self.model), "--host", "127.0.0.1", "--port", str(self.port))
            environment = self.environment()
        with self.lock:
            if self.interrupted.is_set():
                raise Rejected("fenced", 409)
            if self.process is not None:
                raise Rejected("runtime_busy", 409)
            self.descriptor = self.acquire_executor()
            if entry in ("agent.jaccl_executor", "agent.policy_rank", "agent.resident_mlx",
                         "agent.coding_vision_rank"):
                launcher = ["-m", entry, "--parent", str(os.getpid())]
            else:
                path = Path(__file__).with_name("native_executor.py").resolve()
                launcher = [str(path), str(os.getpid()), entry]
            try:
                self.process = subprocess.Popen(
                    [str(self.engine), "-B", *launcher, *arguments],
                    env=environment, cwd=self.state, stdin=subprocess.PIPE if capture else subprocess.DEVNULL,
                    stdout=subprocess.PIPE if capture else subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    start_new_session=True, pass_fds=(self.descriptor, *observers))
                return self.process
            except BaseException:
                os.close(self.descriptor)
                self.descriptor = None
                raise

    def wait_ready(self, deadline):
        while self.clock() < deadline and not self.interrupted.is_set():
            with self.lock:
                if self.process is None or self.process.poll() is not None:
                    break
                pid = self.process.pid
            try:
                sockets = subprocess.run(
                    ["/usr/sbin/lsof", "-nP", "-a", "-p", str(pid), f"-iTCP:{self.port}",
                     "-sTCP:LISTEN", "-Fn"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    text=True, timeout=min(2, max(0.05, deadline - self.clock())))
            except subprocess.TimeoutExpired:
                continue
            if f"n127.0.0.1:{self.port}" not in sockets.stdout.splitlines():
                self.interrupted.wait(0.1)
                continue
            client = HTTPConnection("127.0.0.1", self.port, timeout=0.25)
            try:
                # MLX-VLM opens its socket before background model loading ends.
                client.request("GET", "/health" if self.entry == "mlx_vlm.server" else "/v1/models")
                with client.getresponse() as result:
                    if result.status == 200:
                        if self.entry != "mlx_vlm.server":
                            return
                        body = result.read(16385)
                        if len(body) > 16384:
                            raise Rejected("runtime_unavailable", 503)
                        status = json.loads(body)
                        if not isinstance(status, dict):
                            raise Rejected("runtime_unavailable", 503)
                        if status.get("preload_failures"):
                            raise Rejected("runtime_model_load", 503)
                        model = status.get("loaded_model")
                        if (status.get("model_ready") is True and isinstance(model, str)
                                and Path(model).resolve() == self.model.resolve()):
                            return
            except (OSError, HTTPException):
                pass
            finally:
                client.close()
            self.interrupted.wait(0.1)
        raise Rejected("runtime_unavailable", 503)

    def arm(self):
        """Called by the owner before scheduling a new assignment."""
        with self.lock:
            if self.process is not None:
                raise Rejected("runtime_busy", 409)
            self.interrupted.clear()

    def generate(self, revision, messages, input_limit, output_limit, deadline, *,
                 preserve_context=False, on_first_generated=None, on_first_text=None, reject_truncated=False,
                 thinking=None, tools=None):
        if revision != self.revision or (self.limits is not None and self.limits != (input_limit, output_limit)):
            raise Rejected("profile_changed", 409)
        if self.interrupted.is_set():
            raise Rejected("fenced", 409)
        if (thinking is None and self.profile_document and self.profile_document["alias"] == RESEARCH_ALIAS
                and self.profile_document["settings"].get("thinking_budgets")):
            thinking = RESEARCH_DEFAULT_THINKING
        limits = thinking_settings(self.profile_document, thinking) if thinking is not None else None
        options = {"reasoning": limits[0]} if limits else {}
        if tools is not None and (self.entry != "mlx_vlm.server" or not self.profile_document
                                  or self.profile_document["settings"].get("structured_tools") is not True):
            # This path requires a separately qualified tool-capable template.
            raise Rejected("runtime_tools_unavailable", 409)
        if tools is not None:
            options["tools"] = tools
        checked = self.check_prompt(messages, input_limit, deadline, **options)
        if preserve_context and checked != messages:
            raise Rejected("context_limit", 413)
        self.launch()
        self.wait_ready(deadline)
        duration = deadline - self.clock()
        if duration <= 0:
            raise Rejected("runtime_deadline", 504)
        settings = dict(input_limit=input_limit, output_limit=output_limit, timeout=duration,
                        temperature=self.temperature, reject_truncated=reject_truncated,
                        enable_thinking=self.enable_thinking, thinking=limits,
                        on_first_generated=on_first_generated, on_first_text=on_first_text,
                        local_model=str(self.model) if self.entry == "mlx_vlm.server" else None)
        if self.sampling is not None:
            settings["sampling"] = self.sampling
        if tools is not None:
            return generate_tool_completion(self.port, checked, tools, **settings)
        return generate_text(self.port, checked, **settings)

    def generate_vision(self, revision, payload, images, input_limit, output_limit, deadline):
        """Run only checked Studio images in the release-owned native rank."""
        if (revision != self.revision or not self.profile_document["settings"].get("studio_vision")
                or self.limits != (input_limit, output_limit)):
            raise Rejected("profile_changed", 409)
        remaining = deadline - self.clock()
        if remaining <= 0:
            raise Rejected("runtime_deadline", 504)
        environment = self.environment()
        environment["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
        child = self.spawn("agent.coding_vision_rank", (str(self.model), str(input_limit), str(output_limit)),
                           environment, capture=True)
        raw, _ = child.communicate(json.dumps({"request": payload, "images": images}).encode("ascii"),
                                   timeout=remaining)
        if len(raw) > 80 * 1024:
            raise Rejected("runtime_stream_invalid", 502)
        try:
            response = json.loads(raw)
        except ValueError:
            # The rank's output can contain request data. Log only its exit status.
            print(f"Studio vision rank returned no valid response (exit {child.returncode}).", flush=True)
            raise Rejected("runtime_stream_invalid", 502) from None
        if child.returncode:
            reason = response.get("error")
            if reason == "context_limit":
                raise Rejected("context_limit", 413)
            if reason in ("invalid_tool_calls", "invalid_tool_arguments", "invalid_coding_result",
                          "invalid_usage", "runtime_reasoning_channel"):
                print(f"Studio vision rank rejected its output ({reason}).", flush=True)
                raise Rejected(reason, 502)
            print(f"Studio vision rank failed (exit {child.returncode}).", flush=True)
            raise Rejected("runtime_unavailable", 503)
        from backend.coding_completion import request, result
        from backend.job_ledger import usage_counts

        answer = result(response["answer"], request(payload, staged_images=True))
        usage = usage_counts(response["usage"], output_limit, input_limit=input_limit)
        return json.dumps(answer, allow_nan=False), usage

    def stop(self):
        self.interrupted.set()
        if getattr(self, "studio_policy", None):
            self.studio_policy.stop()
        with self.lock:
            if self.process is None:
                return
            process = self.process
            for signum, grace in ((signal.SIGTERM, 1), (signal.SIGKILL, 1)):
                try:
                    os.killpg(process.pid, signum)
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=grace)
                except subprocess.TimeoutExpired:
                    continue
                try:
                    os.killpg(process.pid, 0)
                except ProcessLookupError:
                    self.process = None
                    os.close(self.descriptor)
                    self.descriptor = None
                    return
            raise Rejected("cleanup_required", 409)

    def quiescent(self):
        with self.lock:
            if self.process is not None:
                return False
            try:
                fd = self.acquire_executor()
            except BlockingIOError:
                return False
            os.close(fd)
            return True
