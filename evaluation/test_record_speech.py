"""跟读录音助手离线单元测试（零第三方依赖）。运行：python -m unittest evaluation.test_record_speech"""
import io
import json
import math
import struct
import tempfile
import unittest
import wave
import zipfile
from pathlib import Path

from evaluation import record_speech as rs


def _make_wav(pause_sec=0.0, sr=16000, amp=6000):
    samples = []
    samples += [12 if i % 2 == 0 else -12 for i in range(int(0.25 * sr))]
    samples += [int(amp * math.sin(2 * math.pi * 220 * i / sr)) for i in range(int(0.5 * sr))]
    samples += [12 if i % 2 == 0 else -12 for i in range(int(pause_sec * sr))]
    samples += [int(amp * math.sin(2 * math.pi * 260 * i / sr)) for i in range(int(0.5 * sr))]
    samples += [12 if i % 2 == 0 else -12 for i in range(int(0.25 * sr))]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setparams((1, 2, sr, 0, "NONE", ""))
        w.writeframes(struct.pack("<" + "h" * len(samples), *samples))
    return buf.getvalue()


class SpeechRecorderTests(unittest.TestCase):
    def test_prompt_counts_align_with_repo_json(self):
        core = [x for x in rs.PROMPT_ITEMS if x["suite"] == "core"]
        ext = [x for x in rs.PROMPT_ITEMS if x["suite"] == "extended"]
        self.assertEqual(len(core), 20)
        self.assertEqual(len(ext), 29)
        core_ids = {x["item_id"] for x in core}
        self.assertIn("asr_01", core_ids)
        self.assertIn("asr_08", core_ids)
        self.assertIn("pros_01_A", core_ids)
        self.assertIn("pros_06_B", core_ids)

    def test_acoustic_precheck_and_flat_benchmark_export(self):
        no_pause = rs.inspect_wav_16k(_make_wav(0.0))
        self.assertTrue(no_pause["pause_available"])
        self.assertEqual(no_pause["pauses"], [])
        st_a, _ = rs.evaluate_recording_feedback(rs.PROMPT_BY_ID["pros_01_A"], no_pause)
        st_b_fail, _ = rs.evaluate_recording_feedback(rs.PROMPT_BY_ID["pros_01_B"], no_pause)
        self.assertEqual(st_a, "pass")
        self.assertEqual(st_b_fail, "warn")

        with_pause = rs.inspect_wav_16k(_make_wav(0.7))
        self.assertEqual(len(with_pause["pauses"]), 1)
        st_b_ok, _ = rs.evaluate_recording_feedback(rs.PROMPT_BY_ID["pros_01_B"], with_pause)
        self.assertEqual(st_b_ok, "pass")

        quiet = rs.inspect_wav_16k(_make_wav(0.0, amp=100))
        self.assertIn("LOW_LEVEL", quiet["quality_flags"])

        old_root = rs.OUTPUT_ROOT
        tmpdir = tempfile.TemporaryDirectory()
        try:
            rs.OUTPUT_ROOT = Path(tmpdir.name)
            sdir = rs.speaker_dir("spk01")
            (sdir / "asr_01.wav").write_bytes(_make_wav(0.0))
            manifest = rs.load_manifest("spk01")
            manifest["records"]["asr_01"] = {
                "item_id": "asr_01",
                "base_id": "asr_01",
                "suite": "core",
                "category": "asr_benchmark",
                "version": None,
                "speaker_id": "spk01",
                "file": "asr_01.wav",
                "context": [],
                "expected_text": rs.PROMPT_BY_ID["asr_01"]["expected_text"],
                "expect_pause": None,
                "duration_s": 1.5,
            }
            rs.save_manifest("spk01", manifest)
            zpath = rs.export_speaker_zip("spk01")
            with zipfile.ZipFile(str(zpath), "r") as zf:
                names = set(zf.namelist())
                # 顶层平铺 spk01/asr_01.wav，解压后可直接传给 backend.speech.benchmark
                self.assertIn("spk01/asr_01.wav", names)
                self.assertIn("spk01/manifest.json", names)
                saved = json.loads(zf.read("spk01/manifest.json").decode("utf-8"))
                self.assertEqual(saved["summary"]["core_recorded"], 1)
        finally:
            rs.OUTPUT_ROOT = old_root
            tmpdir.cleanup()


if __name__ == "__main__":
    unittest.main()
