"""An interrupted/invalid checkpoint must not destroy the previous valid state."""

import json
from pathlib import Path
import tempfile
import unittest

from llm_pipeline.runner import write_json


class CheckpointTest(unittest.TestCase):
    def test_failed_serialization_preserves_previous_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            write_json(path, {"status": "completed"})
            with self.assertRaises(TypeError):
                write_json(path, {"bad": object()})
            self.assertEqual(json.loads(path.read_text()), {"status": "completed"})
            self.assertEqual(list(Path(directory).iterdir()), [path])
            write_json(path, {"status": "next"})
            self.assertEqual(json.loads(path.read_text()), {"status": "next"})


if __name__ == "__main__":
    unittest.main()
