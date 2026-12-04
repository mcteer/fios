"""Serve a verified native text model on a private Unix socket between jobs."""

import argparse
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import socket
from socketserver import ThreadingUnixStreamServer
from tempfile import TemporaryDirectory
import threading
import time

from backend.enrollment import Rejected
from .inference import read_completion
from .macos_memory import footprint, headroom
from .native_executor import watch_parent
from .native_runtime import NativeRuntime


class LocalConnection(HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("localhost", timeout=timeout)
        self.path = str(path)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


class ResidentRuntime(NativeRuntime):
    """Reusable single-host execution. The owner still reaps on failure or fencing."""

    def __init__(self, configuration, state, *, mini_memory=None, **options):
        super().__init__(configuration, state, purpose="inference", **options)
        self.mini_memory = mini_memory
        self.socket_directory = None
        self.ready = False

    def check_budget(self, *, loading=False):
        with self.lock:
            process = self.process
            if self.ready and (process is None or process.poll() is not None):
                raise Rejected("runtime_unavailable", 503)
        if self.mini_memory is None:
            return
        available, pressure = headroom(self.mini_memory)
        # The Mini also runs independent checkers. Leave room for them and
        # the controller even when their model processes are not yet loaded.
        if pressure != "normal" or available < (12 if loading else 5) * 1024**3:
            raise Rejected("runtime_memory_pressure", 503)
        if process is not None and footprint(process.pid)[1] >= 24_000_000_000:
            raise Rejected("runtime_memory_budget", 503)

    def arm(self):
        with self.lock:
            if self.ready:
                if self.interrupted.is_set() or self.process.poll() is not None:
                    raise Rejected("runtime_unavailable", 503)
                self.check_deployment()
            else:
                super().arm()

    @property
    def endpoint(self):
        return Path(self.socket_directory.name) / "mlx.sock"

    def preload(self, deadline):
        from backend import __file__ as backend_init

        try:
            with self.lock:
                if self.ready:
                    return
                self.check_budget(loading=True)
                self.socket_directory = TemporaryDirectory(prefix="fios-mlx-", dir="/tmp")
                endpoint = self.endpoint
                environment = self.environment()
                environment["PYTHONPATH"] = os.pathsep.join(
                    (str(Path(__file__).resolve().parents[1]), str(Path(backend_init).resolve().parents[1])))
                arguments = (self.entry, str(self.model), str(endpoint))
                if self.adapter is not None:
                    arguments += ("--adapter", str(self.adapter))
                process = self.spawn("agent.resident_mlx", arguments, environment)
            while self.clock() < deadline and not self.interrupted.is_set() and process.poll() is None:
                connection = LocalConnection(endpoint, 0.25)
                try:
                    connection.request("GET", "/health")
                    with connection.getresponse() as response:
                        if response.status == 200:
                            status = json.loads(response.read(16384))
                            if isinstance(status, dict) and (status.get("status") == "ok" or (
                                    status.get("model_ready") is True and status.get("loaded_model") == str(self.model))):
                                with self.lock:
                                    if not self.interrupted.is_set() and self.process is process:
                                        self.check_budget()
                                        self.ready = True
                                        return
                except (OSError, HTTPException):
                    pass
                finally:
                    connection.close()
                self.interrupted.wait(0.1)
            raise Rejected("runtime_unavailable", 503)
        except BaseException:
            self.stop()
            raise

    def generate(self, revision, messages, input_limit, output_limit, deadline, *,
                 preserve_context=False, reject_truncated=False, thinking=None, tools=None):
        from backend.model_catalog import RESEARCH_ALIAS, RESEARCH_DEFAULT_THINKING, thinking_settings
        from .harness import run_text

        if revision != self.revision or (input_limit, output_limit) != self.limits:
            raise Rejected("profile_changed", 409)
        if self.interrupted.is_set():
            raise Rejected("fenced", 409)
        profile = self.profile_document
        if tools is not None and (self.entry != "mlx_vlm.server"
                                  or profile["settings"].get("structured_tools") is not True):
            raise Rejected("runtime_tools_unavailable", 409)
        if thinking is None and profile["alias"] == RESEARCH_ALIAS and profile["settings"].get("thinking_budgets"):
            thinking = RESEARCH_DEFAULT_THINKING
        limits = thinking_settings(profile, thinking) if thinking is not None else None
        checked = self.check_prompt(messages, input_limit, deadline, **({"reasoning": limits[0]} if limits else {}))
        if preserve_context and checked != messages:
            raise Rejected("context_limit", 413)
        self.preload(deadline)

        def complete(transcript):
            options = {"model": str(self.model)} if self.entry == "mlx_vlm.server" else {}
            if self.enable_thinking:
                options["chat_template_kwargs"] = {"enable_thinking": True}
            if limits:
                options.update(enable_thinking=True, reasoning_effort=limits[0], thinking_budget=limits[1])
            request = dict(messages=transcript, max_tokens=output_limit, stream=True,
                           temperature=self.temperature, stream_options={"include_usage": True}, **options)
            if tools is not None:
                request["tools"] = tools
            body = json.dumps(request).encode("ascii")
            if len(body) > 256 * 1024:
                raise Rejected("too_large", 413)
            remaining = deadline - self.clock()
            if remaining <= 0:
                raise Rejected("runtime_deadline", 504)
            connection = LocalConnection(self.endpoint, remaining)
            timer = None
            try:
                connection.connect()
                native_socket = connection.sock

                def interrupt():
                    try:
                        native_socket.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass

                timer = threading.Timer(remaining, interrupt)
                timer.start()
                connection.request("POST", "/v1/chat/completions", body,
                                   {"Content-Type": "application/json", "Accept": "text/event-stream"})
                with connection.getresponse() as response:
                    if response.status != 200 or response.getheader("Content-Type", "").split(";")[0].strip() != "text/event-stream":
                        raise Rejected("runtime_unavailable", 502)
                    return read_completion(response, input_limit=input_limit, output_limit=output_limit,
                                           deadline=deadline, clock=self.clock, reject_truncated=reject_truncated,
                                           require_thinking=self.enable_thinking or limits is not None)
            except (OSError, HTTPException):
                raise Rejected("runtime_unavailable", 502) from None
            finally:
                if timer is not None:
                    timer.cancel()
                connection.close()

        result = run_text(checked, complete)
        self.check_budget()
        return result

    def stop(self):
        with self.lock:
            super().stop()
            self.ready = False
            if self.socket_directory is not None:
                self.socket_directory.cleanup()
                self.socket_directory = None


def serve_mlx_lm(model, endpoint, adapter=None):
    import sys
    from mlx_lm import server

    class Handler(server.APIHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            if self.path != "/health":
                self.send_error(404)
            elif self.response_generator.model_provider.model is None:
                self.send_error(503)
            else:
                self.handle_health_check()

    class WeightsOnlyCache(server.LRUPromptCache):
        def insert_cache(self, *_args, **_kwargs):
            # Retain model weights. Each grant receives a new prompt cache.
            return

    def serve(_host, _port, generator):
        with ThreadingUnixStreamServer(endpoint, lambda *args: Handler(generator, *args)) as listener:
            listener.daemon_threads = True
            listener.serve_forever()

    server._run_http_server = serve
    server.LRUPromptCache = WeightsOnlyCache
    sys.argv[1:] = ["--model", model, "--allowed-origins", ""]
    if adapter is not None:
        sys.argv[1:] += ["--adapter-path", adapter]
    server.main()


def serve_mlx_vlm(model, endpoint):
    import sys
    import uvicorn

    os.environ.update(APC_ENABLED="0", APC_DISK_ENABLED="0")
    from mlx_vlm.server.cli import main as serve

    run = uvicorn.run

    def private_run(app, *, host, port, **options):
        run(app, uds=endpoint, **options)

    uvicorn.run = private_run
    sys.argv[1:] = ["--model", model, "--vision-cache-size", "0"]
    serve()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parent", type=int, required=True)
    parser.add_argument("entry", choices=("mlx_lm.server", "mlx_vlm.server"))
    parser.add_argument("model")
    parser.add_argument("endpoint")
    parser.add_argument("--adapter")
    args = parser.parse_args()
    if os.getppid() != args.parent or os.getpgrp() != os.getpid():
        return
    watch_parent(args.parent)
    if args.entry == "mlx_lm.server":
        serve_mlx_lm(args.model, args.endpoint, args.adapter)
    elif args.adapter is None:
        serve_mlx_vlm(args.model, args.endpoint)
    else:
        raise ValueError("Adapter requires MLX-LM")


if __name__ == "__main__":
    main()
