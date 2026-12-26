"""只模拟模型服务，经过实际 FastAPI 路由和输出校验。"""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

db = tempfile.TemporaryDirectory()
os.environ["MC_DB_PATH"] = os.path.join(db.name, "test.db")
from backend.app import app

CLEAR = dict(kind="clear", explicit="已经确认", uncertain="", highlight="", follow_up="", why="原话明确")


@patch.dict(os.environ, MC_LLM_BASE_URL="https://example.invalid/v1/",
            MC_LLM_MODEL="test", MC_LLM_API_KEY="fake-token")
class Integration(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.session = self.id()
        mocked = patch("backend.ai.llm.httpx.post")
        self.post = mocked.start()
        self.addCleanup(mocked.stop)

    def reply(self, data):
        self.post.return_value = httpx.Response(200, request=httpx.Request("POST", "https://example.invalid"),
            json={"choices": [{"message": {"content": json.dumps(data)}}]})

    def analyze(self, text, mode="understand", **fields):
        return self.client.post("/analyze", json=dict(session_id=self.session, text=text, mode=mode, **fields))

    def payload(self):
        return json.loads(self.post.call_args.kwargs["json"]["messages"][1]["content"])

    def test_context_and_local_memory(self):
        self.reply(CLEAR)
        self.analyze("其他人的内容", contact_id="demo-bella")
        for i in range(4):
            self.analyze(str(i), contact_id="demo-alex")
        self.reply(dict(CLEAR, kind="tentative", explicit="愿意尝试", uncertain="时间", follow_up="什么时候？"))
        r = self.analyze("我尽量", contact_id="demo-alex").json()
        self.assertEqual(self.payload(), {"text": "我尽量", "context": ["1", "2", "3"]})
        self.assertEqual(self.post.call_args.args[0], "https://example.invalid/v1/chat/completions")
        self.assertTrue(r["ambiguous"] and r["memory_used"])
        self.assertEqual(r["quote"], "我尽量")

    def test_express_rewrite_skip(self):
        self.reply(dict(question="改时间还是取消？", options=["改时间", "取消"], why="行动不同"))
        r = self.analyze("先别约了", "express", context_text="要改预约吗？").json()
        self.assertTrue(r["needs_clarification"])
        turn = dict(session_id=self.session, turn_id=r["turn_id"])
        self.reply(dict(suggested_text="请帮我取消预约。"))
        response = self.client.post("/rewrite", json=dict(turn, meaning="取消", style="polite"))
        self.assertEqual(response.json()["suggested_text"], "请帮我取消预约。")
        self.assertEqual(self.payload()["meaning"], "取消")
        self.assertEqual(self.payload()["context"], ["要改预约吗？"])
        self.assertEqual(self.client.post("/rewrite", json=turn).json()["suggested_text"], "先别约了")
        self.assertEqual(self.post.call_count, 2)

    def test_missing_information(self):
        self.reply(dict(CLEAR, kind="incomplete", explicit="包含安装",
                        uncertain="运费未知", follow_up="是否包含运费？"))
        r = self.analyze("包含安装", context_text="运费也包吗？")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["ambiguous"])

        self.reply(dict(question="要换成哪个邮箱？", options=[], why="缺少新地址"))
        r = self.analyze("换一个吧", "express", context_text="发原邮箱吗？")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["needs_clarification"])
        self.assertEqual(r.json()["options"], [])

    def test_invalid(self):
        for data in [{}, dict(CLEAR, kind="correction", highlight="虚构"),
                     dict(CLEAR, evidence=[{"start_s": 5}]), dict(CLEAR, uncertain="缺失")]:
            self.reply(data)
            self.assertEqual(self.analyze("原话").status_code, 503)
        self.reply(dict(question="哪个？", options=["一样", "一样"], why="有歧义"))
        self.assertEqual(self.analyze("这个", "express").status_code, 503)

    def test_timeout(self):
        self.post.side_effect = httpx.ReadTimeout("fake-token")
        r = self.analyze("我尽量")
        self.assertEqual(r.status_code, 503)
        self.assertNotIn("fake-token", r.text)

    def test_partial_config(self):
        os.environ["MC_LLM_MODEL"] = ""
        self.assertEqual(self.analyze("明天").status_code, 503)
        self.post.assert_not_called()
