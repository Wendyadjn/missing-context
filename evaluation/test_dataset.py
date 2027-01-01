"""评测集完整性与离线运行器自检。运行：python -m unittest evaluation.test_dataset"""
import json
import unittest
from collections import Counter
from pathlib import Path

from evaluation import run_eval

EVAL_DIR = Path(__file__).resolve().parent
VALID_SPLITS = {"dev", "heldout"}
VALID_MODES = {"understand", "express"}
VALID_GROUPS = {"non_native", "deaf_hoh", "neurodivergent", "general"}
VALID_LANGUAGES = {"zh", "en", "mixed"}
VALID_KINDS = {"clear", "correction", "tentative", "indirect", "incomplete"}
VALID_OPT_MODES = {"choices", "free_input", "either", "none"}


def load(name):
    with (EVAL_DIR / name).open("r", encoding="utf-8") as fh:
        return json.load(fh)


class DatasetIntegrityTests(unittest.TestCase):
    def test_counts_across_all_json_files(self):
        text_data = load("cases_text.json")
        rw_data = load("cases_rewrite.json")
        mem_data = load("cases_memory.json")
        sp_data = load("speech_prompts.json")

        self.assertEqual(len(text_data["cases"]), 32)
        split_counts = Counter(c["split"] for c in text_data["cases"])
        self.assertEqual(split_counts, {"dev": 16, "heldout": 16})

        self.assertEqual(len(rw_data["cases"]), 8)
        self.assertEqual(len(mem_data["cases"]), 8)
        self.assertEqual(len(sp_data["asr_benchmark"]), 8)
        self.assertEqual(len(sp_data["prosody_contrast_pairs"]), 6)
        self.assertIn("expected_speech_fields", sp_data)

    def test_text_cases_balance_and_schema(self):
        cases = load("cases_text.json")["cases"]
        ids = [c["id"] for c in cases]
        self.assertEqual(len(ids), len(set(ids)), "cases_text.json 存在重复 id")

        buckets = Counter()
        for c in cases:
            self.assertIn(c["split"], VALID_SPLITS)
            self.assertIn(c["mode"], VALID_MODES)
            self.assertIn(c["target_group"], VALID_GROUPS)
            self.assertIn(c["language"], VALID_LANGUAGES)
            self.assertIsInstance(c["expected_ask"], bool)

            for field in ("source_type", "source_ref", "text", "known_intent", "manual_check"):
                self.assertIsInstance(c[field], str, f"{c['id']}.{field} 应为字符串")
                self.assertTrue(c[field].strip(), f"{c['id']}.{field} 不能为空")

            self.assertIsInstance(c["context"], list)
            self.assertTrue(len(c["context"]) >= 1 and all(isinstance(x, str) and x.strip() for x in c["context"]))

            self.assertIsInstance(c["forbidden_inferences"], list)
            self.assertTrue(
                len(c["forbidden_inferences"]) >= 1
                and all(isinstance(x, str) and x.strip() for x in c["forbidden_inferences"])
            )

            if c["mode"] == "understand":
                self.assertIn(c["expected_kind"], VALID_KINDS)
                self.assertIsNone(c["expected_options_mode"])
                if c["expected_kind"] == "correction":
                    self.assertTrue(c["expected_ask"], f"{c['id']} correction 应预期给出确认句")
                    self.assertTrue(c["expected_highlight"], f"{c['id']} correction 必须指定 expected_highlight")
                    self.assertIn(c["expected_highlight"], c["text"], f"{c['id']} highlight 必须是原话子串")
                else:
                    self.assertEqual(c["expected_highlight"], "")
            else:
                self.assertIsNone(c["expected_kind"])
                self.assertEqual(c["expected_highlight"], "")
                self.assertIn(c["expected_options_mode"], VALID_OPT_MODES)
                if c["expected_ask"]:
                    self.assertNotEqual(c["expected_options_mode"], "none")
                else:
                    self.assertEqual(c["expected_options_mode"], "none")

            buckets[(c["split"], c["mode"], c["expected_ask"])] += 1

        for split in ("dev", "heldout"):
            for mode in ("understand", "express"):
                self.assertEqual(buckets[(split, mode, True)], 4, f"{split}/{mode} 应追问条数不为 4")
                self.assertEqual(buckets[(split, mode, False)], 4, f"{split}/{mode} 不追问条数不为 4")

    def test_rewrite_and_memory_unique_ids(self):
        rw_ids = [c["id"] for c in load("cases_rewrite.json")["cases"]]
        mem_ids = [c["id"] for c in load("cases_memory.json")["cases"]]
        self.assertEqual(len(rw_ids), len(set(rw_ids)))
        self.assertEqual(len(mem_ids), len(set(mem_ids)))

        sp = load("speech_prompts.json")
        asr_ids = [c["id"] for c in sp["asr_benchmark"]]
        pros_ids = [c["id"] for c in sp["prosody_contrast_pairs"]]
        self.assertEqual(len(asr_ids), len(set(asr_ids)))
        self.assertEqual(len(pros_ids), len(set(pros_ids)))

    def test_relative_pitch_policy(self):
        sp = load("speech_prompts.json")
        guardrail = sp["expected_speech_fields"]["interpretation_guardrail"]
        self.assertIn("严禁把 f0_hz 或 intensity_median_db 的绝对值", guardrail)
        self.assertIn("relative_pitch", guardrail)

        policy = sp["relative_pitch"]
        self.assertGreaterEqual(policy["min_baseline_utterances"], 5)
        self.assertLess(0, policy["threshold_st"])
        # 丢弃上限须低于一个八度（12 半音），否则拦不住倍频误差
        self.assertLess(policy["threshold_st"], policy["discard_above_st"])
        self.assertLess(policy["discard_above_st"], 12)
        for key in ("formula", "baseline", "valid_when", "decision", "allowed_use", "forbidden_use", "model_instruction"):
            self.assertTrue(policy[key], key)

    def test_offline_runner_end_to_end(self):
        report = run_eval.run_all(engine="rules", suite="all", split="all")
        self.assertEqual(report["engine"], "rules")
        self.assertEqual(set(report["suites"].keys()), {"text", "rewrite", "memory"})

        text_s = report["suites"]["text"]["summary"]
        self.assertEqual(text_s["total"], 32)
        self.assertEqual(text_s.get("api_error", 0), 0)

        rw_s = report["suites"]["rewrite"]["summary"]
        self.assertEqual(rw_s["total"], 8)
        self.assertEqual(rw_s.get("api_error", 0), 0)
        self.assertEqual(rw_s.get("skip_passed", 0), 1)
        self.assertEqual(rw_s.get("skip_total", 0), 1)

        mem_s = report["suites"]["memory"]["summary"]
        self.assertEqual(mem_s["total"], 8)
        self.assertEqual(mem_s.get("api_error", 0), 0)
        self.assertEqual(mem_s.get("cross_contact_leak", 0), 0)
        self.assertEqual(mem_s.get("revocation_purge_pass", 0), 2)
        self.assertEqual(mem_s.get("revocation_purge_total", 0), 2)


if __name__ == "__main__":
    unittest.main()
