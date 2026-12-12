"""Tests for hive.cli (Slice B).

Like tests/test_sim.py, this needs Slice A (hive/content.py, hive/node.py),
which was built in parallel and is absent from this branch's clone. Loading
the sibling test_sim module installs its contract-faithful fakes for the
missing modules only; once Slice A merges, the real modules are used and
no fakes are installed. See test_sim.py for the full explanation.
"""

import importlib.util
import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout


def _load_sibling_test_sim():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_sim.py")
    spec = importlib.util.spec_from_file_location("_hive_test_sim_fakes", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_test_sim = _load_sibling_test_sim()
CONTRACT_KEYS = _test_sim.CONTRACT_KEYS

from hive.cli import main  # noqa: E402


def run_cli(argv):
    stdout, stderr = io.StringIO(), io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = main(argv)
    return code, stdout.getvalue(), stderr.getvalue()


class CliTests(unittest.TestCase):
    def test_sim_json_output(self):
        code, out, _ = run_cli(
            [
                "sim",
                "--peers", "10",
                "--requests", "200",
                "--assets", "5",
                "--seed", "1",
                "--json",
            ]
        )
        self.assertEqual(code, 0)
        metrics = json.loads(out)
        self.assertEqual(set(metrics), CONTRACT_KEYS)
        self.assertEqual(metrics["peers"], 10)
        self.assertEqual(metrics["requests"], 200)
        self.assertEqual(metrics["assets"], 5)
        self.assertEqual(metrics["seed"], 1)

    def test_sim_human_output_is_labelled_simulation(self):
        code, out, _ = run_cli(
            ["sim", "--peers", "10", "--requests", "200", "--assets", "5"]
        )
        self.assertEqual(code, 0)
        self.assertIn("simulation", out.lower())
        self.assertIn("not real WebRTC", out)
        self.assertIn("origin load reduction", out)
        self.assertIn("availability after origin kill", out)

    def test_sim_churn_flag_accepted(self):
        code, out, _ = run_cli(
            [
                "sim",
                "--peers", "20",
                "--requests", "200",
                "--assets", "5",
                "--churn", "0.5",
                "--json",
            ]
        )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["requests_after_kill"], 100)

    def test_no_subcommand_is_usage_error(self):
        code, _, err = run_cli([])
        self.assertEqual(code, 2)
        self.assertIn("usage", err.lower())

    def test_unknown_subcommand_is_usage_error(self):
        code, _, _ = run_cli(["bogus"])
        self.assertEqual(code, 2)

    def test_out_of_range_values_are_usage_errors(self):
        for argv in (
            ["sim", "--peers", "0"],
            ["sim", "--requests", "-5"],
            ["sim", "--assets", "0"],
            ["sim", "--churn", "1.5"],
            ["sim", "--churn", "-0.1"],
        ):
            with self.subTest(argv=argv):
                code, _, err = run_cli(argv)
                self.assertEqual(code, 2)
                self.assertIn("error", err.lower())

    def test_non_integer_value_is_usage_error(self):
        code, _, _ = run_cli(["sim", "--peers", "many"])
        self.assertEqual(code, 2)

    def test_help_exits_zero(self):
        code, out, _ = run_cli(["--help"])
        self.assertEqual(code, 0)
        self.assertIn("sim", out)
        code, out, _ = run_cli(["sim", "--help"])
        self.assertEqual(code, 0)
        self.assertIn("--churn", out)


if __name__ == "__main__":
    unittest.main()
