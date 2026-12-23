"""Temporary-only publication checks for both report layouts."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from levelupdiag_core import latest, runner
from levelupdiag_core.util import read_json, write_json


class LatestCampaignTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.control = Path(tmp.name)

    def create(self, run_id, ids):
        run = self.control / "runs" / run_id
        levels = []
        for lid in ids:
            rel = f"levels/{lid}/result.json"
            levels.append({"id": lid, "result": rel, "verdict": "PASS"})
            write_json(run / rel, {"level_id": lid, "run_id": run_id, "verdict": "PASS"})
        summary = {"run_id": run_id, "levels": levels, "expected_levels": ids, "verdict": "PASS"}
        write_json(run / "summary.json", summary)
        return self.control, run, summary

    def assert_latest(self, run_id):
        pointer = read_json(self.control / "latest.json")
        self.assertEqual(pointer["run_id"], run_id)
        view = self.control / "latest"
        summary = read_json(view / "summary.json")
        self.assertEqual(summary, read_json(self.control / pointer["summary"]))
        self.assertEqual(summary["run_id"], run_id)
        for level in summary["levels"]:
            for path in (view / level["result"], view / level["id"] / "result.json"):
                self.assertEqual(read_json(path)["run_id"], run_id)

    def test_full_then_shorter_run(self):
        runner.publish_latest(*self.create("long", ["N00", "N01"]))
        self.assert_latest("long")
        runner.publish_latest(*self.create("short", ["N00"]))
        self.assert_latest("short")
        self.assertFalse((self.control / "latest/N01").exists())
        self.assertFalse((self.control / "latest/levels/N01").exists())
        self.assertTrue((self.control / "runs/long/levels/N01/result.json").is_file())
        self.assertEqual(list(self.control.glob(".latest-previous-*")), [])

    def test_copy_error_or_missing_evidence_preserves_view(self):
        runner.publish_latest(*self.create("first", ["N00"]))
        args = self.create("next", ["N00"])
        with patch.object(latest.shutil, "copy2", side_effect=OSError("synthetic interruption")):
            with self.assertRaises(OSError):
                runner.publish_latest(*args)
        self.assert_latest("first")
        (args[1] / "levels/N00/result.json").unlink()
        with self.assertRaises(FileNotFoundError):
            runner.publish_latest(*args)
        self.assert_latest("first")

    def test_pointer_failure_restores_view(self):
        runner.publish_latest(*self.create("a", ["N00"]))
        args = self.create("b", ["N00"])
        real_replace = os.replace
        def fail_pointer(src, dst):
            if Path(dst).name == "latest.json":
                raise OSError("interrupted pointer commit")
            return real_replace(src, dst)
        with patch.object(os, "replace", side_effect=fail_pointer), self.assertRaises(OSError):
            runner.publish_latest(*args)
        self.assert_latest("a")

    def test_preserves_unrelated_files_outside_current_view(self):
        runner.publish_latest(*self.create("a", ["N00"]))
        marker = self.control / "latest/operator-note.txt"
        marker.write_text("manual", encoding="utf-8")
        runner.publish_latest(*self.create("b", ["N00"]))
        self.assert_latest("b")
        saved = list(self.control.glob(".latest-previous-*/operator-note.txt"))
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].read_text(encoding="utf-8"), "manual")

    def test_parallel_completion_has_one_consistent_view(self):
        runs = [self.create(f"run-{i}", ["N00", f"N{i:02}"]) for i in range(1, 5)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = [pool.submit(runner.publish_latest, *args) for args in runs]
            for job in jobs:
                job.result(timeout=20)
        self.assert_latest(read_json(self.control / "latest.json")["run_id"])

    def test_runner_publishes_one_generation_even_after_failure(self):
        cfg = {"_target_root": str(self.control), "_control_root": str(self.control / "reports"),
               "_target_kind": "distribution-v10", "execution": {"protect_tracked_files": False}}
        levels = [dict(id="N00", name="Start", required=True),
                  dict(id="N01", name="Context", required=True, depends_on=["N00"])]
        def worker(cmd, **kw):
            lid = cmd[cmd.index("--level") + 1]
            rid = cmd[cmd.index("--run-id") + 1]
            write_json(Path(cmd[cmd.index("--output") + 1]),
                       {"level_id": lid, "level_name": lid, "run_id": rid, "verdict": "FAIL"})
            return runner.subprocess.CompletedProcess(cmd, 1, "", "")
        with patch.object(runner, "load_manifest", return_value={"levels": levels}), \
                patch.object(runner, "load_config", return_value=cfg), \
                patch.object(runner, "resolve_selection", return_value=levels), \
                patch.object(runner.subprocess, "run", side_effect=worker):
            summary, code, run = runner.run_campaign(self.control, "N01", fail_fast=True)
        self.assertEqual((summary["verdict"], code), ("FAIL", 10))
        self.assertEqual(summary["counts"]["BLOCKED"], 1)
        self.control = self.control / "reports"
        self.assert_latest(run.name)

    def test_foreign_run_rejected_before_swap(self):
        runner.publish_latest(*self.create("known", ["N00"]))
        control, run, summary = self.create("new", ["N00"])
        result = run / "levels/N00/result.json"
        write_json(result, dict(read_json(result), run_id="other"))
        with self.assertRaises(ValueError):
            runner.publish_latest(control, run, summary)
        self.assert_latest("known")

    def test_expected_levels_are_complete_and_unique(self):
        runner.publish_latest(*self.create("first", ["N00"]))
        for name, ids in (("duplicate", ["N00", "N00"]), ("partial", ["N00"]), ("empty", [])):
            control, run, summary = self.create(name, ids)
            if name == "partial":
                summary["expected_levels"] = ["N00", "N01"]
                write_json(run / "summary.json", summary)
            with self.assertRaises(ValueError):
                runner.publish_latest(control, run, summary)
            self.assert_latest("first")

    def test_reader_uses_one_pointer_even_during_swap(self):
        runner.publish_latest(*self.create("first", ["N00"]))
        expected = self.control / "runs/first/summary.json"
        pointer = self.control / "latest.json"
        pointer.unlink()
        self.assertEqual(latest.latest_summary(self.control), expected)
        runner.publish_latest(*self.create("next", ["N00"]))
        (self.control / "latest").rename(self.control / "previous")
        self.assertEqual(latest.latest_summary(self.control), self.control / "runs/next/summary.json")
        write_json(pointer, {"run_id": "next", "summary": "runs/first/summary.json", "verdict": "PASS"})
        with self.assertRaises(ValueError):
            latest.latest_summary(self.control)
