"""Fixed guest adapter for ordinary Python tests."""

import json
import os
import sys
import unittest

sys.path.insert(0, "/tmp/inputs")
suite = unittest.defaultTestLoader.loadTestsFromName("test_source")
result = unittest.TextTestRunner().run(suite)
with os.fdopen(int(sys.argv[1]), "w") as report:
    json.dump({"tests": result.testsRun, "failures": len(result.failures) + len(result.errors)}, report)
sys.exit(0 if result.wasSuccessful() else 1)
