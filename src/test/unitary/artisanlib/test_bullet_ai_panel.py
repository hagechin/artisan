"""Run widget tests separately from Artisan's existing Qt application fixtures."""

import os
from pathlib import Path
import subprocess
import sys
import unittest


class BulletAIPanelProcessTests(unittest.TestCase):
    def test_qt_panel_scenarios(self) -> None:
        cases = Path(__file__).with_name('bullet_ai_panel_cases.py').resolve()
        source = cases.parents[3]
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen')
        env['PYTHONPATH'] = str(source) + os.pathsep + env.get('PYTHONPATH', '')
        result = subprocess.run([sys.executable, str(cases)], cwd=source, env=env,
                                capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
