"""接口冒烟测试：不需要启动服务器，直接调用 FastAPI 应用。
运行：python -m tests.smoke_test   （仓库根目录）
"""
import io
import math
import os
import struct
import tempfile
import wave

for key in ("BASE_URL", "MODEL", "API_KEY"):
    os.environ["MC_LLM_" + key] = ""

os.environ["MC_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")

from fastapi.testclient import TestClient  # noqa: E402
from backend.app import app  # noqa: E402

c = TestClient(app)
S = "test-session"


def make_wav():
    """0.6 秒说话 + 0.5 秒静音 + 0.6 秒说话，用来验证停顿检测。"""
    rate, frames = 16000, []
    for sec, amp in [(0.2, 0), (0.6, 8000), (0.5, 0), (0.6, 8000), (0.2, 0)]:
        for i in range(int(sec * rate)):
            frames.append(int(amp * math.sin(2 * math.pi * 220 * i / rate)))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(struct.pack("<%dh" % len(frames), *frames))
    return buf.getvalue()


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    assert cond, name


r = c.post("/transcribe", data={"session_id": S, "hint": "We can try."},
           files={"audio": ("a.wav", make_wav(), "audio/wav")}).json()
check("转写返回 1 处停顿", len(r["pauses"]) == 1 and 0.7 < r["pauses"][0]["start_s"] < 0.9)
tid = r["turn_id"]

r = c.post("/analyze", json={"mode": "understand", "session_id": S, "turn_id": tid, "contact_id": "demo-alex",
                             "text": "We can try.", "context_text": "能保证周五交吗？"}).json()
check("理解：识别为暂定并带周五", r["kind"] == "tentative" and "周五" in r["follow_up"])
check("理解：带声音证据", r["evidence"] and r["evidence"][0]["turn_id"] == tid)
check("理解：使用 Alex 的授权记忆", r["memory_used"])

r = c.post("/analyze", json={"mode": "understand", "session_id": S, "contact_id": "demo-bella",
                             "text": "We can try."}).json()
check("切换到 Bella 不串用 Alex 记忆", not r["memory_used"] and r["memory_note"] == "")

r = c.post("/analyze", json={"mode": "understand", "session_id": "s-try", "contact_id": "demo-alex",
                             "text": "嗯……我尽量。", "context_text": "周五下班前能把报告发给客户吗？"}).json()
check("理解：“我尽量”待确认周五", r["kind"] == "tentative" and "周五" in r["uncertain"] and r["memory_used"])
r = c.post("/analyze", json={"mode": "express", "session_id": "s-try2", "text": "我尽量",
                             "context_text": "周五下班前能把报告发给客户吗？"}).json()
r2 = c.post("/rewrite", json={"session_id": "s-try2", "turn_id": r["turn_id"],
                              "meaning": "愿意试，但还不能保证"}).json()
check("表达：“我尽量”改写带周五", r["needs_clarification"] and r2["suggested_text"] == "我会争取周五前完成，目前还不能保证。")

r = c.post("/analyze", json={"mode": "understand", "session_id": S, "text": "不是十五号，是五十号。"}).json()
check("数字更正突出最终结果", r["highlight"] == "五十号")

r = c.post("/analyze", json={"mode": "express", "session_id": S, "text": "不用了。",
                             "context_text": "需要帮您把预约改到下周吗？"}).json()
check("表达：需要澄清并给两个选项", r["needs_clarification"] and len(r["options"]) == 2)
r2 = c.post("/rewrite", json={"session_id": S, "turn_id": r["turn_id"], "meaning": "取消预约", "style": "polite"}).json()
check("改写：委婉版", "取消" in r2["suggested_text"])
r3 = c.post("/rewrite", json={"session_id": S, "turn_id": r["turn_id"], "meaning": None}).json()
check("跳过：保留原文", r3["suggested_text"] == "不用了。")

check("未授权联系人读取被拒绝", c.get("/preferences?subject=demo-bella").status_code == 403)
check("模拟失败返回错误而不是“无歧义”",
      c.post("/analyze", json={"mode": "understand", "session_id": S, "text": "x", "simulate_failure": True}).status_code == 503)

c.post("/contacts/demo-alex/authorization", json={"authorized": False})
r = c.post("/analyze", json={"mode": "understand", "session_id": S, "contact_id": "demo-alex",
                             "text": "We can try."}).json()
check("撤回授权后不再出现旧偏好", not r["memory_used"])
check("撤回授权后记录已清除", c.post("/contacts/demo-alex/authorization", json={"authorized": True}).status_code == 200
      and c.get("/preferences?subject=demo-alex").json()["items"] == [])
S2 = "s-dedupe"
ASK = "需要帮您把预约改到下周吗？"
a = c.post("/analyze", json={"mode": "express", "session_id": S2, "text": "不用了。", "context_text": ASK}).json()
b = c.post("/analyze", json={"mode": "express", "session_id": S2, "turn_id": a["turn_id"],
                             "text": "不用了。", "context_text": ASK}).json()
turns = c.get("/session/" + S2).json()["turns"]
check("重复检查同一草稿不产生重复记录", b["turn_id"] == a["turn_id"] and len(turns) == 2)
d = c.post("/analyze", json={"mode": "express", "session_id": S2, "text": "不用了，谢谢。", "context_text": ASK}).json()
turns = c.get("/session/" + S2).json()["turns"]
check("换了草稿新建一条，但不重复记前文", d["turn_id"] != a["turn_id"] and len(turns) == 3)

check("网页可访问", c.get("/").status_code == 200)
print("\n全部通过 ✅")
