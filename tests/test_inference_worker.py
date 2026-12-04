import unittest
from pathlib import Path
from types import SimpleNamespace

from agent.inference_worker import resident_runtime_requested


class ResidentRuntimeSelectionTests(unittest.TestCase):
    def args(self, node, inference_config, resident_text=False):
        return SimpleNamespace(node=node, inference_config=inference_config,
                               resident_text=resident_text)

    def test_configured_studios_are_resident_without_legacy_flag(self):
        config = Path("runtime.json")
        self.assertTrue(resident_runtime_requested(self.args("studio-a", config)))
        self.assertTrue(resident_runtime_requested(self.args("studio-b", config)))

    def test_unconfigured_or_mini_hosts_are_not_forced_resident(self):
        config = Path("runtime.json")
        self.assertFalse(resident_runtime_requested(self.args("studio-a", None)))
        self.assertFalse(resident_runtime_requested(self.args("fios-core", config)))


if __name__ == "__main__":
    unittest.main()
