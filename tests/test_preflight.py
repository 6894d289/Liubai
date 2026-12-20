import json
import subprocess
import sys
import unittest
from unittest.mock import patch

from adapters.minicpm import Suggestion, demo_contract, ReviewGate


class Preflight(unittest.TestCase):
    def test_offline_contract(self):
        with patch('socket.socket', side_effect=AssertionError("network")):
            report = demo_contract()
        self.assertEqual(report["network_calls"], 0)
        self.assertEqual(len(report["rejections"]), 6)
        data = json.loads(json.dumps(report["valid"]))
        for bad in (None, [], {}, data | {"action": []}, data | {"evidence": [7]},
                    data | {"message": "a\nb"}, data | {"needs_confirmation": 1},
                    data | {"message": "a"*81}):
            with self.assertRaises(ValueError):
                Suggestion.parse(bad, "demo-001", {"demo-001"})

    def test_no_permission_no_camera(self):
        r = subprocess.run([sys.executable, "-m", "tools.camera_baseline"],
                           capture_output=True, check=False, timeout=8)
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"Camera not opened", r.stderr)

    def test_gate_defaults_closed(self):
        gate = ReviewGate()
        self.assertIsNone(gate.begin("demo", 1, "a", 0))
        gate.configure(authorized=True, connected=False)
        self.assertIsNone(gate.begin("demo", 1, "a", 0))
        gate.configure(authorized=False, connected=True)
        self.assertIsNone(gate.begin("demo", 1, "a", 0))
