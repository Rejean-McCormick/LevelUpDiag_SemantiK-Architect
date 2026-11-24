"""Lot 8: fail-closed regression checks for synthetic reports and canonical schemas."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from levelupdiag_core.report import Report
from levelupdiag_core.runner import run_campaign
from levels import s10_semantik_architecture_lock as s10
from levels import s30_semantik_contracts as s30


class Lot8OverlayRegressions(unittest.TestCase):
    def test_s10_allows_profile_gf_but_rejects_source_tree_gf(self):
        tool = Path(__file__).resolve().parents[1]
        p = json.loads((tool / "levelupdiag.config.json").read_text(encoding="utf-8"))["semantik"]
        self.assertIn("**/*.gf", p["forbidden_globs"])
        self.assertEqual(p["allowed_grammar_source_globs"], ["profiles/**/*.gf"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "profiles" / "allowed").mkdir(parents=True)
            (root / "profiles" / "allowed" / "Example.gf").write_text("abstract Example = {}", encoding="utf-8")
            report = Report("S10", "Architecture", "test", str(root), "lot8")
            s10.run({"_target_root": str(root), "semantik": p}, report)
            tree = next(f for f in report.findings if f["id"] == "semantik.architecture.single_canonical_tree")
            self.assertEqual(tree["verdict"], "PASS")
            (root / "src" / "unapproved").mkdir(parents=True)
            (root / "src" / "unapproved" / "Shadow.gf").write_text("abstract Shadow = {}", encoding="utf-8")
            report = Report("S10", "Architecture", "test", str(root), "lot8")
            s10.run({"_target_root": str(root), "semantik": p}, report)
            tree = next(f for f in report.findings if f["id"] == "semantik.architecture.single_canonical_tree")
            self.assertEqual(tree["verdict"], "FAIL")
            self.assertIn("src/unapproved/Shadow.gf", tree["evidence"])
            (root / "unapproved-root.gf").write_text("abstract Shadow2 = {}", encoding="utf-8")
            report = Report("S10", "Architecture", "test", str(root), "lot8")
            s10.run({"_target_root": str(root), "semantik": p}, report)
            tree = next(f for f in report.findings if f["id"] == "semantik.architecture.single_canonical_tree")
            self.assertEqual(tree["verdict"], "FAIL")
            self.assertIn("unapproved-root.gf", tree["evidence"])

    def test_s30_missing_schema_declaration_remains_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "schemas").mkdir()
            (root / "schemas" / "declared.json").write_text('{"$id":"https://example.invalid/one"}', encoding="utf-8")
            (root / "schemas" / "undeclared.json").write_text('{"$id":"https://example.invalid/two"}', encoding="utf-8")
            cfg = {"_target_root": str(root), "semantik": {"schema_files": ["schemas/declared.json"], "schema_example_pairs": []}}
            # Probe responses are not the focus of this inventory test.
            with patch.object(s30, "run_target_python", return_value={"exit_code": 1, "stdout_tail": "", "stderr_tail": "not available"}):
                report = Report("S30", "Contracts", "test", str(root), "lot8")
                s30.run(cfg, report)
            finding = next(f for f in report.findings if f["id"] == "semantik.contracts.schema_inventory_alignment")
            self.assertEqual(finding["verdict"], "FAIL")
            self.assertEqual(finding["evidence"]["undeclared"], ["schemas/undeclared.json"])

    def _run_synthetic(self, fail_fast):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tool = root / "diagnostic"
            target = root / "target"
            tool.mkdir()
            target.mkdir()
            fake_worker = '''import json, pathlib, sys
args = sys.argv[1:]
level = args[args.index("--level") + 1]
out = pathlib.Path(args[args.index("--output") + 1])
run_id = args[args.index("--run-id") + 1]
target = args[args.index("--target") + 1]
data = {"schema":"levelupdiag.report.v2", "standard":"LevelUpDiag",
        "standard_version":"2.1.0", "run_id":run_id,
        "level_id":level,"level_name":level,"purpose":"test",
        "target_repo_root":target,"started_at":"t0","ended_at":"t1",
        "verdict":"ERROR" if level == "A" else "PASS", "findings":[],
        "artifacts":[],"metrics":{}}
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(data), encoding="utf-8")
'''
            (tool / "levelupdiag.py").write_text(fake_worker, encoding="utf-8")
            levels = [
                {"id": "A", "name": "A", "order": 1, "required": True, "depends_on": []},
                {"id": "B", "name": "B", "order": 2, "required": True, "depends_on": ["A"]},
                {"id": "C", "name": "C", "order": 3, "required": True, "depends_on": ["B"]},
            ]
            cfg = {"_target_root": str(target), "_control_root": str(target / ".levelupdiag"),
                   "execution": {"protect_tracked_files": False, "max_parallel": 1, "fail_fast": fail_fast}}
            with patch("levelupdiag_core.runner.load_manifest", return_value={}), \
                 patch("levelupdiag_core.runner.load_config", return_value=cfg), \
                 patch("levelupdiag_core.runner.resolve_selection", return_value=levels):
                summary, code, run_root = run_campaign(tool, "standard", fail_fast=fail_fast)
            self.assertEqual(summary["verdict"], "ERROR")
            self.assertEqual(code, 30)
            self.assertEqual(summary["counts"]["BLOCKED"], 2)
            self.assertEqual(summary["counts"]["ERROR"], 1)
            self.assertTrue((run_root / "summary.json").is_file())
            for level in ("B", "C"):
                result = run_root / "levels" / level / "result.json"
                latest = target / ".levelupdiag" / "latest" / level / "result.json"
                self.assertTrue(result.is_file(), f"missing BLOCKED evidence for {level}")
                self.assertEqual(json.loads(result.read_text(encoding="utf-8"))["verdict"], "BLOCKED")
                self.assertEqual(result.read_bytes(), latest.read_bytes())
            if fail_fast:
                data = json.loads((run_root / "levels" / "B" / "result.json").read_text(encoding="utf-8"))
                self.assertIn("fail_fast", data["findings"][0]["evidence"]["dependencies"])
            else:
                data = json.loads((run_root / "levels" / "B" / "result.json").read_text(encoding="utf-8"))
                self.assertEqual(data["findings"][0]["evidence"]["dependencies"], {"A": "ERROR"})

    def test_runner_records_blocked_dependency_evidence(self):
        self._run_synthetic(fail_fast=False)

    def test_runner_records_fail_fast_blocked_evidence(self):
        self._run_synthetic(fail_fast=True)


if __name__ == "__main__":
    unittest.main()
