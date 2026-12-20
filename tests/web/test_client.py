"""Run the actual ES modules with an in-memory DOM, SSE and HTTP substitute."""
import os
from pathlib import Path
import shutil
import subprocess
import unittest


class OfflineClientTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js is needed only for the offline JS unit")
    def test_modals_device_consent_and_record_rendering(self):
        fixture = Path(__file__).resolve().with_name("client_checks.cjs")
        result = subprocess.run(
            [shutil.which("node"), "--experimental-vm-modules", "--no-warnings", str(fixture)],
            cwd=fixture.parents[2], capture_output=True, encoding="utf-8", timeout=5,
            env={k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "ok")
