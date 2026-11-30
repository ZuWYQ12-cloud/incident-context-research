import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import export_development_gold as exporter


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.out = self.root / "out"
        self.prompt = b"observations only"
        (self.root / "prompt.txt").write_bytes(self.prompt)
        self.example = {"case_id": "C", "incident_id": "incident", "prompt_file": "prompt.txt",
                        "answer": "grounded answer", "operator_only_fact": "DO NOT EXPORT"}
        self.write("draft.json", {"examples": [self.example]})
        self.review = {"decision": "conclusions_agreed", "draft_file": "draft.json",
                       "draft_sha256": exporter.sha((self.root / "draft.json").read_bytes()),
                       "review_scope": "author agreement", "independent_expert_review": False,
                       "examples": [{"case_id": "C", "incident_id": "incident",
                                     "decision": "conclusions_agreed",
                                     "answer_sha256": exporter.sha(b"grounded answer")}]}
        self.write("review.json", self.review)
        self.write("SCENARIO_REGISTRY.json", {"cases": [{"case_id": "C", "incident_id": "incident",
                   "partition": "development", "held_out_eligible": False,
                   "gold_review_file": "review.json", "family": "test"}]})
        self.checked = {"draft_sha256": self.review["draft_sha256"], "examples": [
            {"case_id": "C", "incident_id": "incident", "prompt_sha256": exporter.sha(self.prompt)}]}

    def write(self, name, data):
        (self.root / name).write_text(json.dumps(data), encoding="utf-8")

    def run_export(self):
        with patch.object(exporter, "check", return_value=self.checked):
            return exporter.export(self.root, self.out, ["review.json"])

    def test_only_messages_exported_and_no_overwrite(self):
        result = self.run_export()
        raw = (self.out / "examples.jsonl").read_bytes()
        row = json.loads(raw)
        self.assertEqual(row, {"messages": [{"role": "user", "content": "observations only"},
                                            {"role": "assistant", "content": "grounded answer"}]})
        self.assertEqual(exporter.sha(raw), result["data_sha256"])
        self.assertTrue((self.out / "COMPLETE").exists())
        with self.assertRaises(FileExistsError):
            self.run_export()
        self.assertEqual(raw, (self.out / "examples.jsonl").read_bytes())

    def test_modified_draft_rejected_before_output(self):
        self.example["answer"] = "changed"
        self.write("draft.json", {"examples": [self.example]})
        with self.assertRaises(ValueError):
            self.run_export()
        self.assertFalse(self.out.exists())

    def test_wrong_approved_answer_rejected(self):
        self.review["examples"][0]["answer_sha256"] = "wrong"
        self.write("review.json", self.review)
        with self.assertRaises(ValueError):
            self.run_export()
        self.assertFalse(self.out.exists())

    def test_changed_prompt_after_check_rejected(self):
        (self.root / "prompt.txt").write_text("different")
        with self.assertRaises(ValueError):
            self.run_export()
        self.assertFalse(self.out.exists())

    def test_failed_evidence_check_creates_no_export(self):
        with patch.object(exporter, "check", side_effect=ValueError("snapshot changed")):
            with self.assertRaises(ValueError):
                exporter.export(self.root, self.out, ["review.json"])
        self.assertFalse(self.out.exists())

    def test_test_partition_is_rejected(self):
        p = self.root / "SCENARIO_REGISTRY.json"
        data = json.loads(p.read_bytes())
        data["cases"][0]["partition"] = "test"
        self.write(p.name, data)
        with self.assertRaises(ValueError):
            self.run_export()
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
