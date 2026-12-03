from contextlib import contextmanager
from http.client import HTTPConnection
import json
from threading import Thread
import unittest

from backend.inference_api import InferenceServer


class Bridge:
    active = False

    def __init__(self):
        self.calls = []

    def call(self, action, data):
        self.calls.append((action, data))
        return {
            "catalog": {"aliases": {"coding": {"available": True, "reason": "ready", "output": 512}},
                        "incarnation": "current"},
            "create": {"id": "conversation"},
            "submit": {"job": "job"},
            "stream": {"ticket": "ticket"},
            "conversation": {"turns": [{
                "job": "job", "state": "running" if self.active else "succeeded",
                "answer": "Published answer", "usage": {"input": {"kind": "measured", "value": 7},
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
