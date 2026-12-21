import subprocess
import sys
import unittest

class Preflight(unittest.TestCase):
    def test_no_permission_no_camera(self):
        r = subprocess.run([sys.executable, "-m", "tools.camera_baseline"],
                           capture_output=True, check=False, timeout=8)
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"Camera not opened", r.stderr)
