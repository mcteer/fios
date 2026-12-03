import json
import unittest

from agent.publication_prompt import messages_for, prompt_digest


class StudioCodingPolicyTest(unittest.TestCase):
    def test_proposed_action_is_repeated_as_json_after_full_transcript(self):
        action = '{"tool_calls":[{"function":{"name":"read_file","arguments":"{\\"path\\":\\"src/example.py\\"}"}}]}'
        publication = json.dumps({"request": {"messages": [{"role": "user", "content": "Read a fixture."}]},
                                  "answer": action})
        case = {"purpose": "answer", "text": publication}
        legacy = messages_for(case, "structured-coding")
        studio = messages_for(case, "studio-coding")
        self.assertEqual(studio[:-1], legacy[:-1])
        self.assertTrue(studio[-1]["content"].startswith(legacy[-1]["content"]))
        self.assertEqual(json.loads(studio[-1]["content"].splitlines()[-1]), {"proposed_action": action})
        self.assertNotEqual(prompt_digest("studio-coding"), prompt_digest("structured-coding"))

    def test_studio_publication_rejects_missing_action(self):
        with self.assertRaises(ValueError):
            messages_for({"purpose": "answer", "text": "{}"}, "studio-coding")
