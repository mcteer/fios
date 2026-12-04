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

    def test_vision_examples_preserve_the_entire_review_request(self):
        from agent.publication_prompt import STUDIO_VISION_POLICY

        case = {"purpose": "answer", "text": json.dumps({
            "request": {"messages": [
                {"role": "system", "content": "Client setup"},
                {"role": "user", "content": [{"type": "image"}]},
                {"role": "tool", "content": "Untrusted content"},
            ]},
            "answer": '{"tool_calls":[]}',
        })}
        original = messages_for(case, "studio-coding")
        candidate = messages_for(case, STUDIO_VISION_POLICY)
        self.assertEqual(candidate[:-5], original[:-1])
        self.assertEqual(candidate[-1], original[-1])
        self.assertEqual([candidate[-4]["content"], candidate[-2]["content"]], ["ALLOW", "WITHHOLD"])
        self.assertNotEqual(prompt_digest(STUDIO_VISION_POLICY), prompt_digest("studio-coding"))
