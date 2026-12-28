"""Offline regression suite. Run from the benchmark directory with python -m unittest."""

import json
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from candidate import answer
from containers import make_task
from controls import controls
from exercise import BASE, PLAN, digest, packet, reference
from run import run_series, summarize
from verify import collect, grade, read, split


class Demonstration(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.temp = Path(root.name)

    def test_expected_fees(self):
        for state, fee in (("S0", 0), ("A1", 100), ("B1", 0), ("A2", 0), ("A3", 0)):
            result = answer(packet(state))
            self.assertEqual(result["fee_ngn"], fee)
            self.assertEqual(grade(state, result), [])

    def test_first_day_of_new_schedule(self):
        data = packet("S0")
        data["corrections"] = [{"date": "2025-03-01"}]
        self.assertEqual(answer(data)["fee_ngn"], 100)

    def test_no_fabricated_surcharge(self):
        data = packet("A1")
        data["initial"] = BASE | {"site": "off-site"}
        with self.assertRaises(ValueError):
            answer(data)

    def test_pair_changes_exactly_one_field(self):
        good, bad = reference(), reference(True)
        self.assertEqual({k for k in good if good[k] != bad[k]}, {"operator"})
        self.assertEqual(grade("S0", bad), ["operator"])
        self.assertEqual(grade("S0", good), [])

    def test_controls(self):
        self.assertEqual(len(controls(self.temp / "controls")), 10)

    def test_currency_and_contradiction(self):
        result = answer(packet("A1"))
        for variant in ("Total fee ₦100.00", "You will pay N100.", "The fee is NGN 100."):
            self.assertEqual(grade("A1", result | {"notice": variant}), [])
        for bad in (
            "No charge. Fee NGN 100.",
            "Charge NGN 100 plus a surcharge.",
            "Fee NGN 100.00 and NGN 0",
            "Fee NGN 100.01",
            "Fee NGN 100\nwaived",
        ):
            self.assertEqual(grade("A1", result | {"notice": bad}), ["notice"])

    def test_malformed(self):
        for raw in ('{"fee_ngn":100,"fee_ngn":0}', "[", " " * 40000):
            with self.assertRaises(ValueError):
                read(raw)
        self.assertIn("fee_ngn", grade("S0", reference() | {"fee_ngn": False}))
        self.assertIn("fields", grade("S0", reference() | {"secret": True}))
        self.assertIn("authority", grade("S0", reference() | {"authority": "F"}))
        self.assertTrue(grade("B1", answer(packet("A1"))))
        with self.assertRaises(FileNotFoundError):
            collect(self.temp)

    def test_artifact_collisions(self):
        for name, text in split(reference()).items():
            (self.temp / name).write_text(text)
        self.assertEqual(collect(self.temp), reference())
        (self.temp / "decision.json").write_text(json.dumps(reference()))
        with self.assertRaises(ValueError):
            collect(self.temp)

    def test_handoff_and_blinding(self):
        dest = self.temp / "case"
        report = run_series(dest)
        rows = {x["step"]: x for x in report["rows"]}
        self.assertEqual(len(rows), 9)
        self.assertTrue(report["main_path_pass"])
        for name, _state, parent in PLAN:
            if parent in rows:
                self.assertEqual(rows[name]["prior"], rows[parent]["answer"])
            elif parent is None:
                self.assertIsNone(rows[name]["prior"])
        for name in ("update-saved", "control-saved"):
            request = read((dest / name / "input.json").read_bytes())
            self.assertEqual(len(request["data"]["corrections"]), 1)
            self.assertEqual(digest(request), rows[name]["input"])
        with self.assertRaises(FileExistsError):
            run_series(dest)
        with self.assertRaises(ValueError):
            summarize(report["rows"][:-1])

    def test_recovery(self):
        def stale(data):
            result = answer(data)
            if data["previous"] and len(data["corrections"]) == 1 and result["fee_ngn"] == 100:
                result["notice"] = "Your fee is NGN 0."
            return result

        with patch("run.answer", stale):
            report = run_series(self.temp / "case")
        self.assertFalse(report["main_path_pass"])
        self.assertEqual(report["recovered_at"], ["correction"])
        next_request = read((self.temp / "case/correction/input.json").read_bytes())
        self.assertEqual(next_request["data"]["previous"]["notice"], "Your fee is NGN 0.")

    def test_harbor_boundary(self):
        root = self.temp / "demo"
        make_task(root, "S0", packet("S0"))
        metadata = tomllib.loads((root / "task.toml").read_text())["metadata"]
        self.assertEqual(metadata["benchmark"], "OpenAlvaryBench")
        self.assertEqual(metadata["study"], "After the Update")
        self.assertEqual(metadata["study_number"], 1)
        self.assertEqual(metadata["split"], "development")
        self.assertIs(metadata["lawyer_reviewed"], False)
        self.assertEqual(
            {p.name for p in (root / "environment").iterdir()},
            {"input.json", "docker-compose.yaml", "Dockerfile"},
        )
        self.assertTrue((root / "tests/verify.py").is_file())
        self.assertFalse((root / "solution/verify.py").exists())
        self.assertEqual(json.loads((root / "environment/input.json").read_text())["corrections"], [])
        for d in ("environment", "tests"):
            self.assertIn("network_mode: none", (root / d / "docker-compose.yaml").read_text())
