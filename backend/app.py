"""Missing Context 后端入口（组员 B 负责）。

职责：统一管理会话、发言编号和当前用户；接收网页请求，调用 D（speech）和 A（ai、memory）的模块。
启动：在仓库根目录运行  python -m uvicorn backend.app:app --port 8000
"""
import os
import time
from collections import OrderedDict
from typing import List, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel

from backend.ai import analyzer, llm
from backend.memory import store
from backend.speech import transcriber

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
app = FastAPI(title="Missing Context API", version="0.1.0")
store.init_db()

# 会话只放在内存里：首版不持久化原始音视频，重启即清空
SESSIONS = {}


@app.exception_handler(llm.ModelError)
async def model_error(request, exc):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


def recent_context(session, turn):
    turns = list(session["turns"].values())
    previous = turns[:turns.index(turn)]
    return [t["text"] for t in previous
            if t.get("contact_id") == turn.get("contact_id")
            and (t["analysis"] is not None or t["mode"] == "context")][-3:]


def get_session(session_id):
    return SESSIONS.setdefault(session_id, {"turns": OrderedDict(), "counter": 0})


def new_turn(session, speaker, mode, text=""):
    session["counter"] += 1
    turn_id = "t%d" % session["counter"]
    session["turns"][turn_id] = {"turn_id": turn_id, "speaker": speaker, "mode": mode, "text": text,
                                 "segments": [], "pauses": [], "has_audio": False,
                                 "analysis": None, "final_text": None, "created_at": time.time()}
    return session["turns"][turn_id]


def check_contact(contact_id):
    if contact_id in (None, "", "stranger"):
        return None
    contact = store.get_contact(contact_id)
    if not contact:
        raise HTTPException(404, "联系人不存在")
    return contact


# ---------------------------------------------------------------- 请求格式
class AnalyzeReq(BaseModel):
    mode: str                       # "understand" | "express"
    session_id: str
    turn_id: Optional[str] = None
    contact_id: Optional[str] = None
    text: str
    context_text: Optional[str] = None   # 上一句（可选）
    scene: Optional[str] = None
    simulate_failure: bool = False       # 演示“服务失败”时的界面处理


class RewriteReq(BaseModel):
    session_id: str
    turn_id: str
    meaning: Optional[str] = None   # None 表示用户选择“跳过”
    style: str = "direct"           # direct | concise | polite


class PrefReq(BaseModel):
    subject: str                    # "self" 或联系人编号
    phrase: str
    meaning: str
    scene: str = "全部场景"


class AuthReq(BaseModel):
    authorized: bool


# ---------------------------------------------------------------- 接口
@app.post("/transcribe")
async def transcribe(audio: UploadFile = File(...), session_id: str = Form(...),
                     hint: str = Form(""), speaker: str = Form("对方"),
                     contact_id: Optional[str] = Form(None)):
    data = await audio.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(413, "音频太大，请上传 10MB 以内的短音频")
    contact = check_contact(contact_id)
    result = await run_in_threadpool(transcriber.transcribe, data, hint)
    if result['status'] in ('invalid', 'silent', 'no_speech'):
        return dict(result, turn_id=None)
    session = get_session(session_id)
    turn = new_turn(session, speaker, "understand", result["text"])
    turn.update(segments=result["segments"], pauses=result["pauses"], has_audio=not result["silent"],
                contact_id=contact["contact_id"] if contact else None)
    turn['speech_context'] = {key: result.get(key) for key in (
        'status', 'engine', 'duration_s', 'speech_regions', 'pause_available', 'alignment',
        'acoustic_features', 'quality_flags', 'vad_engine', 'elapsed_ms', 'token_anchors')}
    return dict(result, turn_id=turn['turn_id'])


@app.post("/analyze")
def analyze(req: AnalyzeReq):
    if req.simulate_failure:
        raise HTTPException(503, "模拟：分析服务超时")
    text = req.text.strip()
    if not text:
        raise HTTPException(400, "请先输入或录入一句话")
    if req.mode not in ("understand", "express"):
        raise HTTPException(400, "mode 只能是 understand 或 express")
    contact = check_contact(req.contact_id)
    contact_id = contact["contact_id"] if contact else None
    session = get_session(req.session_id)

    turn = session["turns"].get(req.turn_id) if req.turn_id else None
    if req.context_text and req.context_text.strip():
        prev = [t for t in session["turns"].values() if t is not turn and t.get("contact_id") == contact_id]
        if not prev or prev[-1]["text"] != req.context_text.strip():
            ctx_turn = new_turn(session, "我" if req.mode == "understand" else "对方", "context",
                                req.context_text.strip())
            ctx_turn["contact_id"] = contact_id
            if turn:  # 让上下文排在当前发言之前
                session["turns"].move_to_end(turn["turn_id"])
    if turn is None:
        turn = new_turn(session, "对方" if req.mode == "understand" else "我", req.mode)
    if 'speech_context' in turn and turn['text'] != text:
        turn['speech_context'].update(alignment='none', token_anchors=[])
        for part in turn['segments']:
            part['text'] = ''
    turn["text"] = text          # 用户校对过的字幕/草稿
    turn.update(mode=req.mode, contact_id=contact_id, analysis=None, final_text=None)

    context = recent_context(session, turn)

    if req.mode == "understand":
        memory = store.lookup(contact["contact_id"], text) if contact else []
        result = analyzer.understand(text, context, turn["pauses"], turn["turn_id"], memory,
                                     contact["name"] if contact else None)
    else:
        result = analyzer.express(text, context)
    turn["analysis"] = result
    return dict(result, turn_id=turn["turn_id"], mode=req.mode)


@app.post("/rewrite")
def rewrite(req: RewriteReq):
    session = get_session(req.session_id)
    turn = session["turns"].get(req.turn_id)
    if not turn:
        raise HTTPException(404, "找不到这条发言")
    if req.meaning is None or not req.meaning.strip():
        suggested = turn["text"]   # 跳过：保留原文
    else:
        context = recent_context(session, turn)
        suggested = analyzer.rewrite(turn["text"], req.meaning, req.style, context)
    turn["final_text"] = suggested
    return {"turn_id": req.turn_id, "original": turn["text"], "suggested_text": suggested}


@app.get("/preferences")
def get_preferences(subject: str = "self"):
    try:
        return {"subject": subject, "items": store.list_prefs(subject)}
    except PermissionError as e:
        raise HTTPException(403, str(e))


@app.post("/preferences")
def add_preference(req: PrefReq):
    if not req.phrase.strip() or not req.meaning.strip():
        raise HTTPException(400, "短语和含义都要填写")
    source = "本人设置" if req.subject == store.SELF else "对方已确认（模拟）"
    try:
        pid = store.add_pref(req.subject, req.phrase.strip(), req.meaning.strip(), req.scene.strip(), source)
    except PermissionError as e:
        raise HTTPException(403, str(e))
    return {"id": pid}


@app.delete("/preferences/{pref_id}")
def delete_preference(pref_id: int):
    if not store.delete_pref(pref_id):
        raise HTTPException(404, "记录不存在")
    return {"deleted": pref_id}


@app.get("/contacts")
def contacts():
    return {"items": store.list_contacts()}


@app.post("/contacts/{contact_id}/authorization")
def authorize(contact_id: str, req: AuthReq):
    check_contact(contact_id)
    removed = store.set_authorization(contact_id, req.authorized)
    return {"contact_id": contact_id, "authorized": req.authorized, "removed": removed}


@app.get("/session/{session_id}")
def session_detail(session_id: str):
    return {"session_id": session_id, "turns": list(get_session(session_id)["turns"].values())}


@app.post("/demo/reset")
def demo_reset():
    SESSIONS.clear()
    store.init_db(reset=True)
    return {"ok": True}


# 若存在 prototypes/ 视觉原型目录（如 Studio Live），挂载到 /prototypes 方便同端口直观对比预览
PROTOTYPES_DIR = os.path.join(ROOT, "prototypes")
if os.path.isdir(PROTOTYPES_DIR):
    app.mount("/prototypes", StaticFiles(directory=PROTOTYPES_DIR, html=True), name="prototypes")

# 网页静态文件：放在最后挂载，避免覆盖上面的接口
app.mount("/", StaticFiles(directory=os.path.join(ROOT, "frontend"), html=True), name="frontend")
