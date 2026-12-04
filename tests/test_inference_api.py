from contextlib import contextmanager
from http.client import HTTPConnection
import json
from threading import Thread
import unittest

from backend.chat_bridge import BridgeError
from backend.inference_api import InferenceServer


class Bridge:
    active = False
    answer = "Published answer"
    targeted = {}

    def __init__(self):
        self.calls = []

    def call(self, action, data):
        assert action.startswith("inference-api-")
        action = action.removeprefix("inference-api-")
        self.calls.append((action, data))
        return {
            "catalog": {"aliases": {"coding": {"available": True, "reason": "ready", "output": 512,
                                               "structured_tools": True}, **self.targeted},
                        "incarnation": "current"},
            "create": {"id": "conversation"},
            "image": {"handle": "a" * 32, "digest": "b" * 64},
            "submit": {"job": "job"},
            "stream": {"ticket": "ticket"},
            "conversation": {"turns": [{
                "job": "job", "state": "running" if self.active else "succeeded",
                "answer": self.answer, "usage": {"input": {"kind": "measured", "value": 7},
                                                       "output": {"kind": "measured", "value": 3}},
            }]},
            "delete": {},
            "stop": {},
        }[action]


class InferenceAPITest(unittest.TestCase):
    @contextmanager
    def connection(self, bridge):
        with InferenceServer(0, bridge, "test") as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            try:
                yield connection
            finally:
                connection.close()
                server.shutdown()
                thread.join()

    def test_catalog_and_auth(self):
        bridge = Bridge()
        with self.connection(bridge) as client:
            client.request("GET", "/v1/models")
            with client.getresponse() as response:
                self.assertEqual(response.status, 401)
                response.read()
            self.assertEqual(bridge.calls, [])
            client.request("GET", "/v1/models", headers={"Authorization": "Bearer test"})
            with client.getresponse() as response:
                self.assertEqual(response.status, 200)
                self.assertEqual([model["id"] for model in json.load(response)["data"]], ["coding"])

    def test_loopback_api_can_run_without_an_external_api_key(self):
        bridge = Bridge()
        with self.connection(bridge) as client:
            with InferenceServer(0, bridge, None) as server:
                thread = Thread(target=server.serve_forever)
                thread.start()
                try:
                    client.close()
                    client = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                    client.request("GET", "/v1/models")
                    with client.getresponse() as response:
                        self.assertEqual(response.status, 200)
                        response.read()
                finally:
                    client.close()
                    server.shutdown()
                    thread.join()

    def request(self, client, **fields):
        payload = {"model": "coding", "messages": [{"role": "user", "content": "Hello"}], **fields}
        client.request("POST", "/v1/chat/completions", json.dumps(payload),
                       {"Authorization": "Bearer test", "Content-Type": "application/json"})
        return client.getresponse()

    def test_published_stream_and_usage(self):
        bridge = Bridge()
        with self.connection(bridge) as client:
            with self.request(client, stream=True, stream_options={"include_usage": True}) as response:
                self.assertEqual(response.status, 200)
                events = response.read().decode()
                self.assertIn("Published answer", events)
                self.assertIn('"total_tokens": 10', events)
                self.assertIn("data: [DONE]", events)
        self.assertEqual(bridge.calls[-1], ("delete", {"id": "conversation"}))

    def test_busy_status_poll_resumes_with_existing_attachment_ticket(self):
        class BrieflyBusy(Bridge):
            def call(self, action, data):
                if action == "inference-api-conversation" and self.active:
                    self.active = False
                    raise BridgeError("store_busy", 503)
                return super().call(action, data)

        bridge = BrieflyBusy()
        bridge.active = True
        with self.connection(bridge) as client:
            with self.request(client, stream=True) as response:
                self.assertEqual(response.status, 200)
                self.assertIn(b"Published answer", response.read())
        attachments = [data["ticket"] for action, data in bridge.calls if action == "stream"]
        self.assertEqual(attachments, [None, "ticket"])
        self.assertEqual(sum(action == "submit" for action, _ in bridge.calls), 1)

    def test_disconnect_cancels_job(self):
        bridge = Bridge()
        bridge.active = True
        with self.connection(bridge) as client:
            with self.request(client, stream=True) as response:
                self.assertIn(b'"role": "assistant"', response.readline())
            client.close()
        self.assertEqual(bridge.calls[-2:], [
            ("stop", {"job": "job"}), ("delete", {"id": "conversation"}),
        ])

    def test_unsupported_tools_and_output_limit_never_submit(self):
        bridge = Bridge()
        with self.connection(bridge) as client:
            for fields in ({"tools": [{"type": "function"}]}, {"max_tokens": 64}):
                with self.request(client, **fields) as response:
                    self.assertEqual(response.status, 400)
                    response.read()
        self.assertNotIn("submit", [action for action, _ in bridge.calls])

    def test_structured_tool_call_stream_validates_declared_schema(self):
        bridge = Bridge()
        tool = {"type": "function", "function": {"name": "read", "parameters": {
            "type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"],
        }}}
        call = {"id": "call_fixture", "type": "function", "function": {
            "name": "read", "arguments": '{"path":"fixture.py"}',
        }}
        result = {"content": "", "finish_reason": "tool_calls", "tool_calls": [call]}
        with self.connection(bridge) as client:
            bridge.answer = json.dumps(result)
            with self.request(client, stream=True, tools=[tool]) as response:
                self.assertEqual(response.status, 200)
                event_stream = response.read().decode()
                self.assertIn('"id": "call_fixture"', event_stream)
                self.assertIn('"finish_reason": "tool_calls"', event_stream)
            call["function"]["arguments"] = '{"path":7}'
            bridge.answer = json.dumps(result)
            with self.request(client, tools=[tool]) as response:
                self.assertEqual(response.status, 502)
                self.assertEqual(json.load(response)["error"]["code"], "invalid_coding_result")
        submitted = [data for action, data in bridge.calls if action == "submit"]
        self.assertEqual(submitted[0]["coding_request"]["tools"], [tool])

    def test_named_studio_model_submits_an_explicit_slot(self):
        bridge = Bridge()
        bridge.targeted = {"flash-next-edge-b": {"available": True, "reason": "ready", "output": 512}}
        with self.connection(bridge) as client:
            with self.request(client, model="flash-next-edge-b") as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(json.load(response)["model"], "flash-next-edge-b")
            with self.request(client, model="flash-next-edge-a") as response:
                self.assertEqual(response.status, 503)
                response.read()
        [submission] = [data for action, data in bridge.calls if action == "submit"]
        self.assertEqual(submission["alias"], "coding")
        self.assertEqual(submission["coding_slot"], "studio-b")

    def test_studio_followup_can_queue_during_worker_cleanup(self):
        bridge = Bridge()
        bridge.targeted = {
            "flash-next-edge-a": {"available": True, "reason": "occupied", "output": 512},
            "flash-next-edge-b": {"available": True, "reason": "waiting_capacity", "output": 512},
        }
        with self.connection(bridge) as client:
            with self.request(client, model="flash-next-edge-a") as response:
                self.assertEqual(response.status, 200)
                response.read()
            with self.request(client, model="flash-next-edge-b") as response:
                self.assertEqual(response.status, 503)
                response.read()
        [submission] = [data for action, data in bridge.calls if action == "submit"]
        self.assertEqual(submission["coding_slot"], "studio-a")

    def test_structured_request_preserves_leading_system_blocks(self):
        from backend.inference_api import completion_request
        from backend.enrollment import Rejected

        tools = [{"type": "function", "function": {
            "name": "read", "parameters": {"type": "object", "properties": {}},
        }}]
        messages = [{"role": "system", "content": "Workspace instructions."},
                    {"role": "developer", "content": "Coding instructions."},
                    {"role": "user", "content": "Read a fixture."}]
        body = {"model": "coding", "messages": messages, "tools": tools}
        payload = completion_request(body)[-1]
        self.assertEqual(payload["messages"], [
            {"role": "system", "content": "Workspace instructions.\n\nCoding instructions."}, messages[-1],
        ])
        with self.assertRaisesRegex(Rejected, "unsupported_instruction_order"):
            completion_request({**body, "messages": [messages[0], messages[-1], messages[1], messages[-1]]})

    def test_studio_summary_uses_the_structured_checker_even_without_tools(self):
        bridge = Bridge()
        bridge.targeted = {"flash-next-edge-a": {
            "available": True, "reason": "ready", "output": 2048,
            "structured_tools": True, "studio_policy": True,
        }}
        bridge.answer = json.dumps({"content": "Summary", "finish_reason": "stop", "tool_calls": []})
        with self.connection(bridge) as client:
            with self.request(client, model="flash-next-edge-a") as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(json.load(response)["choices"][0]["message"]["content"], "Summary")
        [submission] = [data for action, data in bridge.calls if action == "submit"]
        self.assertEqual(submission["coding_request"], {
            "messages": [{"role": "user", "content": "Hello"}], "tools": [],
        })

    def test_image_is_explicitly_rejected_by_text_only_profile(self):
        bridge = Bridge()
        with self.connection(bridge) as client:
            with self.request(client, messages=[{"role": "user", "content": [
                {"type": "text", "text": "Describe this image."},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,eA=="}},
            ]}]) as response:
                self.assertEqual(response.status, 400)
                self.assertEqual(json.load(response)["error"]["code"], "model_vision_unavailable")
        self.assertEqual(bridge.calls, [("catalog", {})])

    def test_vision_uploads_image_separately_from_text_submission(self):
        bridge = Bridge()
        bridge.targeted = {"flash-next-edge-a": {
            "available": True, "reason": "ready", "output": 2048,
            "structured_tools": True, "studio_vision": True,
        }}
        bridge.answer = json.dumps({"content": "Blue", "finish_reason": "stop", "tool_calls": []})
        uri = "data:image/png;base64,eA=="
        image = {"type": "image_url", "image_url": {"url": uri}}
        with self.connection(bridge) as client:
            with self.request(client, model="flash-next-edge-a", messages=[{"role": "user", "content": [
                *[image] * 5, {"type": "text", "text": "What color?"},
            ]}]) as response:
                self.assertEqual(response.status, 200)
                response.read()
        [upload] = [data for action, data in bridge.calls if action == "image"]
        [submission] = [data for action, data in bridge.calls if action == "submit"]
        self.assertEqual(upload, {"id": "conversation", "url": uri})
        self.assertNotIn(uri, json.dumps(submission))
        self.assertEqual(submission["coding_request"]["messages"][0]["content"][:5],
                         [{"type": "coding_image", "handle": "a" * 32, "digest": "b" * 64}] * 5)
