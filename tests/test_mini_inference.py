"""Contract tests for the pinned inference stream shape."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
from threading import Thread
import unittest

from agent.inference import NativeCompletion, NativeToolCall, generate_tool_completion, read_completion
from backend.model_catalog import FLASH_NEXT_INSTRUCT
from backend.enrollment import Rejected


class CompletionTests(unittest.TestCase):
    def completion(self, *frames):
        stream = io.BytesIO(b"\n\n".join(frames) + b"\n\n")
        return read_completion(stream, input_limit=1024, output_limit=128)

    def test_answer_excludes_reasoning_and_keeps_tagged_counts(self):
        text, usage = self.completion(
            b": keepalive",
            b'data: {"choices":[{"delta":{"reasoning_content":"private"}}]}',
            b'data: {"choices":[{"delta":{"content":"Hi"}}]}',
            b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
            b'data: {"choices":[],"usage":{"prompt_tokens":7,"completion_tokens":3}}',
            b"data: [DONE]",
        )
        self.assertEqual(text, "Hi")
        self.assertEqual(usage, {"input": {"kind": "measured", "value": 7},
                                 "output": {"kind": "measured", "value": 3}})

    def test_lost_terminal_and_tool_output_are_fenced(self):
        for frames in (
            (b'data: {"choices":[{"delta":{"content":"Hi"}}]}',),
            (b'data: {"choices":[{"delta":{"tool_calls":[{}]}}]}', b"data: [DONE]"),
            (b'data: {"choices":[{"delta":{"content":"Hi","name":"other"},"finish_reason":"stop"}]}',
             b"data: [DONE]"),
            (b'data: {"choices":[{"delta":{"content":"Hi","tool_call_id":"1"},"finish_reason":"stop"}]}',
             b"data: [DONE]"),
            (b'data: {"choices":[{"delta":{"content":"Hi"}}]}', b"data: [DONE]"),
        ):
            with self.subTest(frames=frames), self.assertRaises(Rejected):
                self.completion(*frames)

    def test_structured_tools_assemble_and_fail_closed(self):
        def stream(name="read", arguments='"/tmp/example"}', finish="tool_calls", sentinel=True):
            choices = [
                {"delta": {"reasoning_content": "private"}},
                {"delta": {"tool_calls": [{"index": 0, "id": "call_1", "type": "function",
                                           "function": {"name": name, "arguments": '{"path":'}}]}},
                {"delta": {"tool_calls": [{"index": 0, "function": {"arguments": arguments}}]}},
                {"delta": {}, "finish_reason": finish},
            ]
            frames = [b"data: " + json.dumps({"choices": [choice]}).encode() for choice in choices]
            if sentinel:
                frames.append(b"data: [DONE]")
            return io.BytesIO(b"\n\n".join(frames) + b"\n\n")

        result, _ = read_completion(stream(), input_limit=1024, output_limit=128,
                                    tool_names={"read"}, require_thinking=True)
        self.assertEqual(result, NativeCompletion("", "tool_calls", (
            NativeToolCall("call_1", "read", '{"path":"/tmp/example"}'),
        )))
        for change in ({"name": "bash"}, {"arguments": "NaN}"}, {"finish": "stop"}, {"sentinel": False}):
            with self.subTest(change=change), self.assertRaises(Rejected):
                read_completion(stream(**change), input_limit=1024, output_limit=128, tool_names={"read"})

    def test_native_tool_request_preserves_tool_result_roles(self):
        requests = []

        class Runtime(BaseHTTPRequestHandler):
            def do_POST(self):
                requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b'data: {"choices":[{"delta":{"content":"Done"},"finish_reason":"stop"}]}\n\n'
                                 b"data: [DONE]\n\n")

            def log_message(self, *_args):
                pass

        definitions = [{"type": "function", "function": {
            "name": "read", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
        }}]
        messages = [
            {"role": "user", "content": "Read the file."},
            {"role": "assistant", "content": None, "tool_calls": [{
                "id": "call_r", "type": "function", "function": {"name": "read", "arguments": '{"path":"test"}'},
            }]},
            {"role": "tool", "tool_call_id": "call_r", "content": "Synthetic file contents."},
        ]
        with HTTPServer(("127.0.0.1", 0), Runtime) as server:
            thread = Thread(target=server.handle_request)
            server.timeout = 3
            thread.start()
            try:
                result, _ = generate_tool_completion(server.server_port, messages, definitions,
                                                     input_limit=1024, output_limit=128, timeout=2,
                                                     temperature=0.7, sampling=FLASH_NEXT_INSTRUCT)
            finally:
                thread.join()
        self.assertEqual(result, NativeCompletion("Done", "stop", ()))
        self.assertEqual(requests[0]["tools"], definitions)
        self.assertEqual(requests[0]["messages"], messages)
        self.assertEqual({key: requests[0][key] for key in (
            "temperature", "top_p", "top_k", "min_p", "presence_penalty", "repetition_penalty", "enable_thinking",
        )}, {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0,
             "presence_penalty": 1.5, "repetition_penalty": 1.0, "enable_thinking": False})

    def test_mlx_vlm_nullable_tool_metadata_is_accepted(self):
        text, _ = self.completion(
            b'data: {"choices":[{"delta":{"role":"assistant","content":"Hi",'
            b'"reasoning":null,"reasoning_content":null,"name":null,"tool_call_id":null,"tool_calls":null}}]}',
            b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
            b"data: [DONE]",
        )
        self.assertEqual(text, "Hi")

    def test_search_withholds_a_truncated_answer_even_without_usage(self):
        frames = (b'data: {"choices":[{"delta":{"content":"Incomplete [S1]"},"finish_reason":"length"}]}'
                  b"\n\ndata: [DONE]\n\n")
        with self.assertRaisesRegex(Rejected, "publication_withheld"):
            read_completion(io.BytesIO(frames), input_limit=1024, output_limit=128, reject_truncated=True)
        self.assertEqual(read_completion(io.BytesIO(frames), input_limit=1024, output_limit=128)[0],
                         "Incomplete [S1]")

    def test_thinking_stream_exposes_only_answer_and_counts_all_generated_tokens(self):
        frames = (
            b'data: {"choices":[{"delta":{"reasoning":"local reasoning"}}]}',
            b'data: {"choices":[{"delta":{"content":"Answer"}}]}',
            b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
            b'data: {"choices":[],"usage":{"prompt_tokens":20,"completion_tokens":17}}',
            b"data: [DONE]",
        )
        stream = io.BytesIO(b"\n\n".join(frames) + b"\n\n")
        text, usage = read_completion(stream, input_limit=1024, output_limit=128, require_thinking=True)
        self.assertEqual(text, "Answer")
        self.assertEqual(usage["output"], {"kind": "measured", "value": 17})

    def test_thinking_stream_without_usage_keeps_counts_unknown(self):
        frames = (
            b'data: {"choices":[{"delta":{"reasoning":"private"}}]}',
            b'data: {"choices":[{"delta":{"content":"Answer"},"finish_reason":"stop"}]}',
            b"data: [DONE]",
        )
        stream = io.BytesIO(b"\n\n".join(frames) + b"\n\n")
        _, usage = read_completion(stream, input_limit=1024, output_limit=128, require_thinking=True)
        self.assertEqual(usage, {"input": {"kind": "unknown"}, "output": {"kind": "unknown"}})

    def test_thinking_stream_fences_ambiguous_channels_and_truncation(self):
        cases = (
            ([b'data: {"choices":[{"delta":{"content":"No hidden channel"},"finish_reason":"stop"}]}'],
             "runtime_reasoning_channel"),
            ([b'data: {"choices":[{"delta":{"reasoning":[]}}]}'], "runtime_reasoning_channel"),
            ([b'data: {"choices":[{"delta":{"reasoning":"one","reasoning_content":"two"}}]}'],
             "runtime_reasoning_channel"),
            ([b'data: {"choices":[{"delta":{"reasoning":"hidden"}}]}',
              b'data: {"choices":[{"delta":{"content":"visible"}}]}',
              b'data: {"choices":[{"delta":{"reasoning":"ambiguous"},"finish_reason":"stop"}]}'],
             "runtime_reasoning_channel"),
            ([b'data: {"choices":[{"delta":{"reasoning":"unfinished"},"finish_reason":"length"}]}'],
             "publication_withheld"),
        )
        for frames, error in cases:
            with self.subTest(error=error, frames=frames), self.assertRaisesRegex(Rejected, error):
                stream = io.BytesIO(b"\n\n".join([*frames, b"data: [DONE]"]) + b"\n\n")
                read_completion(stream, input_limit=1024, output_limit=128, require_thinking=True)

    def test_missing_usage_is_unknown(self):
        _, usage = self.completion(
            b'data: {"choices":[{"delta":{"content":"Hi"},"finish_reason":"stop"}]}',
            b"data: [DONE]",
        )
        self.assertEqual(usage, {"input": {"kind": "unknown"}, "output": {"kind": "unknown"}})


class LoopbackRuntimeTests(unittest.TestCase):
    def test_fixed_route_and_text_payload(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import json
        from threading import Thread

        from agent.inference import generate_text

        seen = []

        class FakeRuntime(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append((self.path, payload))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                if payload.get("chat_template_kwargs") == {"enable_thinking": True}:
                    self.wfile.write(b'data: {"choices":[{"delta":{"reasoning":"local notes"}}]}\n\n')
                self.wfile.write(
                    b'data: {"choices":[{"delta":{"content":"Hello"},"finish_reason":"stop"}]}\n\n'
                    b"data: [DONE]\n\n"
                )

        with HTTPServer(("127.0.0.1", 0), FakeRuntime) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                text, _ = generate_text(server.server_port, [{"role": "user", "content": "Hi"}],
                                        input_limit=1024, output_limit=32, timeout=2)
                self.assertEqual(text, "Hello")
                route, payload = seen[0]
                self.assertEqual(route, "/v1/chat/completions")
                self.assertEqual(payload["max_tokens"], 32)
                self.assertTrue(payload["stream"])
                self.assertEqual(payload["messages"], [{"role": "user", "content": "Hi"}])
                self.assertNotIn("model", payload)
                self.assertNotIn("tools", payload)
                with self.assertRaises(Rejected):
                    generate_text(server.server_port,
                                  [{"role": "user", "content": [{"type": "image_url"}]}],
                                  input_limit=1024, output_limit=32, timeout=2)
                self.assertEqual(len(seen), 1)
                text, _ = generate_text(server.server_port, [{"role": "user", "content": "Hi"}],
                                        input_limit=1024, output_limit=32, timeout=2, enable_thinking=True)
                self.assertEqual(text, "Hello")
                self.assertEqual(seen[1][1], {**payload, "chat_template_kwargs": {"enable_thinking": True}})
            finally:
                server.shutdown()
                thread.join(timeout=2)


class DecodeMeasurementTests(unittest.TestCase):
    def test_reasoning_only_measures_usage_without_a_publishable_answer(self):
        stream = (
            b'data: {"choices":[{"delta":{"reasoning":"private"}}]}\n\n'
            b'data: {"choices":[{"delta":{},"finish_reason":"length"}]}\n\n'
            b'data: {"choices":[],"usage":{"prompt_tokens":22,"completion_tokens":32}}\n\n'
            b'data: [DONE]\n\n'
        )
        with self.assertRaisesRegex(Rejected, "runtime_stream_invalid"):
            read_completion(io.BytesIO(stream), input_limit=128, output_limit=32)
        answer, usage = read_completion(io.BytesIO(stream), input_limit=128, output_limit=32,
                                        measure_only=True)
        self.assertEqual(answer, "")
        self.assertEqual(usage["output"], {"kind": "measured", "value": 32})
