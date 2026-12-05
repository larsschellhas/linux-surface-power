"""scripts/thermal-action-test.py: how a stage is started. Every command goes to a stand-in: nothing reaches this machine."""
import contextlib
import importlib.util
import io
import os
import tempfile
import unittest
from unittest import mock

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "thermal-action-test.py")


def load():
    spec = importlib.util.spec_from_file_location("thermal_action_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class StartOfAStage(unittest.TestCase):
    def test_the_start_limit_of_the_unit_does_not_refuse_a_stage(self):
        script, calls = load(), []

        def sh(*cmd, check=True):
            calls.append(" ".join(cmd))
            return "TEST armed" if cmd[0] == "journalctl" else ""

        forbidden = mock.Mock(side_effect=AssertionError("a real command"))
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(script, "sh", sh), \
                mock.patch.object(script, "TEST_DIR", f"{tmp}/test"), mock.patch.object(script, "DROPIN_DIR", f"{tmp}/dropin"), \
                mock.patch.object(script, "DROPIN", f"{tmp}/dropin/90.conf"), \
                mock.patch.object(script.subprocess, "run", forbidden), mock.patch.object(script.subprocess, "Popen", forbidden), \
                contextlib.redirect_stdout(io.StringIO()):
            script.setup({"mode": "--control"}, ["--control"])
        restart = calls.index(f"systemctl restart {script.UNIT}")
        self.assertEqual(calls[restart - 1], f"systemctl reset-failed {script.UNIT}")


if __name__ == "__main__":
    unittest.main()
