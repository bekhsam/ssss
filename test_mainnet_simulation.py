"""Opt-in Mainnet test: SNIPER_MAINNET_TESTS=1 .venv/bin/python -m unittest test_mainnet_simulation

It reads public chain state and simulates unsigned transactions built by the
bot. No key is loaded and nothing is broadcast. Skipped by default so the
regular suite stays offline and deterministic.
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path


@unittest.skipUnless(os.getenv('SNIPER_MAINNET_TESTS') == '1', 'set SNIPER_MAINNET_TESTS=1 for Mainnet simulations')
class MainnetSimulationTest(unittest.TestCase):
    def test_native_buy_and_full_sell_pass_the_pre_signature_check(self):
        script = Path(__file__).with_name('mainnet_simulation_check.py')
        completed = subprocess.run([sys.executable, str(script), '--samples', '1', '--scan', '200'],
                                   capture_output=True, text=True, timeout=900, check=False)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertIn('coverage complete', completed.stderr)


if __name__ == '__main__':
    unittest.main()
