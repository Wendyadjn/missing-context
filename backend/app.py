"""Missing Context 后端入口（组员 B 负责）。

职责：统一管理会话、发言编号和当前用户；接收网页请求，调用 D（speech）和 A（ai、memory）的模块。
启动：在仓库根目录运行  python -m uvicorn backend.app:app --port 8000
"""
import logging
import math
import os
import threading
import time
from collections import OrderedDict
from typing import List, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, StrictBool

from backend.ai import analyzer, llm
from backend.memory import store
from backend.speech import transcriber

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
app = FastAPI(title="Missing Context API", version="0.1.0")
store.init_db()

# 会话只放在单进程内存里：首版不持久化原始音视频，重启即清空；做容量上限防止长期运行内存无限增长
SESSIONS = OrderedDict()
MAX_SESSIONS = 200
MAX_TURNS_PER_SESSION = 100

if int(os.getenv("WEB_CONCURRENCY", "1") or "1") > 1:
    logging.getLogger("uvicorn.error").warning(
        "Missing Context 会话保存在单进程内存中，部署时请固定 --workers 1（WEB_CONCURRENCY=1），否则跨进程会丢失发言上下文。"
    )


# 语音识别就绪状态：启动时在后台用 check.wav 真跑一次识别，既预热模型（避免第一位用户等很久），
# 也让 /health 如实报告“识别是否真的可用”，而不是只报配置名。
SPEECH_STATUS = {"ready": None, "detail": ""}


def _warm_speech():
    if os.getenv("MC_SPEECH", "demo") == "demo":
        SPEECH_STATUS.update(ready=False, detail="demo：未启用自动识别")
        return
    try:
        with open(os.path.join(ROOT, "backend", "speech", "check.wav"), "rb") as f:
            r = transcriber.transcribe(f.read())
        ok = r.get("status") == "ok" and bool(r.get("text"))
        SPEECH_STATUS.update(ready=ok, detail=r.get("text") if ok else ",".join(r.get("quality_flags") or []))
    except Exception as e:  # 预热失败不影响服务启动，只如实上报
        SPEECH_STATUS.update(ready=False, detail=type(e).__name__)
    logging.getLogger("uvicorn.error").info("Missing Context 语音识别预热：%s", SPEECH_STATUS)


@app.on_event("startup")
def warm_speech_in_background():
    if not getattr(app.state, 'speech_prechecked', False):
        threading.Thread(target=_warm_speech, daemon=True).start()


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
    if session_id in SESSIONS:
        SESSIONS.move_to_end(session_id)
        return SESSIONS[session_id]
    while len(SESSIONS) >= MAX_SESSIONS:
        SESSIONS.popitem(last=False)
    SESSIONS[session_id] = {"turns": OrderedDict(), "counter": 0}
    return SESSIONS[session_id]


def new_turn(session, speaker, mode, text=""):
    while len(session["turns"]) >= MAX_TURNS_PER_SESSION:
        session["turns"].popitem(last=False)
    session["counter"] += 1
    turn_id = "t%d" % session["counter"]
    session["turns"][turn_id] = {"turn_id": turn_id, "speaker": speaker, "mode": mode, "text": text,
                                 "segments": [], "pauses": [], "has_audio": False,
                                 "analysis": None, "final_text": None, "created_at": time.time()}
    return session["turns"][turn_id]


SELF_META_KEYS = {"表达风格", "显示偏好"}
KEEP_LITERAL_OPTION = "按字面意思，保留原话"


def lookup_self_phrases(text):
    """检索本人档案中的自定义表达习惯（排除界面/风格元配置，兼容“我说‘xxx’”写法）。"""
    low = text.lower()
    hits = []
    for p in store.list_prefs(store.SELF):
        raw_phrase = p["phrase"].strip()
        if raw_phrase in SELF_META_KEYS:
            continue
        cleaned = raw_phrase
        for prefix in ("我说", "我写", "我发"):
            if cleaned.startswith(prefix):
                cleaned = cleaned[len(prefix):].strip()
        cleaned = cleaned.strip("“”\"'‘’：: ")
        variants = [v.strip().lower().strip("“”\"'‘’") for v in cleaned.split("/") if v.strip()]
        if any(v and v in low for v in variants):
            hits.append(p)
    return hits


def preferred_self_style():
    """从本人档案读取默认表达风格；未设置时默认 direct。"""
    for p in store.list_prefs(store.SELF):
        if p["phrase"].strip() == "表达风格":
            m = p["meaning"]
            if "委婉" in m or "礼貌" in m:
                return "polite"
            if "简洁" in m:
                return "concise"
            if "直接" in m:
                return "direct"
    return "direct"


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
    share_pauses: StrictBool = False
    share_memory: StrictBool = False
    simulate_failure: bool = False       # 演示“服务失败”时的界面处理


class RewriteReq(BaseModel):
    session_id: str
    turn_id: str
    meaning: Optional[str] = None   # None 表示用户选择“跳过”
    style: Optional[str] = None     # direct | concise | polite；为空时读取本人档案默认风格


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


def permitted_pauses(turn):
    sc = turn.get('speech_context') or {}
    blocked = {'LOW_LEVEL','LOW_CONTRAST','NO_SPEECH_DETECTED','VAD_UNAVAILABLE'}
    if (not turn.get('has_audio') or not sc.get('pause_available')
            or blocked.intersection(sc.get('quality_flags') or [])):
        return []
    limit = sc.get('duration_s') or 0
    out = []
    for p in turn.get('pauses', []):
        a, b = p.get('start_s'), p.get('end_s')
        if (type(a) in (int,float) and type(b) in (int,float) and math.isfinite(b)
                and 0 <= a < b <= limit + .0001 and b-a >= .25-1e-6):
            out.append(dict(start_s=a, end_s=b))
    return out


def shareable_contacts():
    # Separate operator grant for the prototype; local read permission alone is not enough.
    return {s.strip() for s in os.getenv('MC_LLM_MEMORY_CONTACTS','').split(',') if s.strip()}


def shared_preference(req, contact_id, hits, text):
    if not (req.share_memory and hits and contact_id in shareable_contacts()
            and store.can_read(contact_id)):
        return None
    p = hits[0]
    if req.scene and p['scene'] not in ('全部场景',req.scene): return None
    phrase = next((v.strip() for v in p['phrase'].split('/') if v.strip() and v.strip().lower() in text.lower()), '')
    if not phrase or len(phrase)>80 or len(p['meaning'])>200 or len(p['scene'])>60: return None
    return dict(phrase=phrase,meaning=p['meaning'],scene=p['scene'])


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
    if req.turn_id and not turn:
        raise HTTPException(409, '这条发言已失效，请重新录音或按纯文字提交')
    if turn and (turn['mode']!=req.mode or (turn.get('contact_id') != contact_id and (turn.get('contact_id') is not None or turn.get('analysis') is not None))):
        raise HTTPException(409, '发言与联系人或模式不一致，请另起一句')
    ctx_text = req.context_text.strip() if req.context_text else ""
    created_ctx_id = None
    if ctx_text:
        existing_ctx_id = turn.get("context_turn_id") if turn else None
        if existing_ctx_id and existing_ctx_id in session["turns"]:
            session["turns"][existing_ctx_id]["text"] = ctx_text
            session["turns"][existing_ctx_id]["contact_id"] = contact_id
        else:
            prev = [t for t in session["turns"].values() if t is not turn and t.get("contact_id") == contact_id]
            # 前文若已出现在最近几条里（例如重复检查同一句、从“听懂对方”带入回复），就不再重复建一条
            if ctx_text not in [t["text"] for t in prev[-3:]]:
                ctx_turn = new_turn(session, "我" if req.mode == "understand" else "对方", "context", ctx_text)
                ctx_turn["contact_id"] = contact_id
                created_ctx_id = ctx_turn["turn_id"]
                if turn:  # 让上下文排在当前发言之前
                    turn["context_turn_id"] = created_ctx_id
                    session["turns"].move_to_end(turn["turn_id"])
    if turn is None:
        turn = new_turn(session, "对方" if req.mode == "understand" else "我", req.mode)
        if created_ctx_id:
            turn["context_turn_id"] = created_ctx_id
    if 'speech_context' in turn and turn['text'] != text:
        turn['speech_context'].update(alignment='none', token_anchors=[])
        for part in turn['segments']:
            part['text'] = ''
    turn["text"] = text          # 用户校对过的字幕/草稿
    turn.update(mode=req.mode, contact_id=contact_id, analysis=None, final_text=None)

    context = recent_context(session, turn)

    if req.mode == "understand":
        memory = store.lookup(contact["contact_id"], text) if contact else []
        pauses = permitted_pauses(turn)
        sc = turn.get('speech_context') or {}
        share = req.share_pauses and sc.get('status')=='ok' and sc.get('vad_engine')=='silero_v6'
        result = analyzer.understand(text, context, pauses, turn['turn_id'], memory,
                                     contact['name'] if contact else None, share_pauses=share,
                                     preference=shared_preference(req,contact_id,memory,text))
    else:
        result = dict(analyzer.express(text, context))
        self_hits = lookup_self_phrases(text)
        if self_hits:
            p = self_hits[0]
            result["memory_used"] = True
            result["memory_note"] = "我的档案记录：你说「%s」通常想表达「%s」（场景：%s）。" % (
                p["phrase"], p["meaning"], p["scene"])
            if result.get("needs_clarification"):
                opts = list(result.get("options") or [])
                if p["meaning"] not in opts:
                    opts.insert(0, p["meaning"])
                result["options"] = opts
            else:
                result.update(
                    needs_clarification=True,
                    question="你在「我的档案」里记录过「%s」的意思，这次要按这个意思改写吗？" % p["phrase"],
                    options=[p["meaning"], KEEP_LITERAL_OPTION],
                )
    turn["analysis"] = result
    return dict(result, turn_id=turn["turn_id"], mode=req.mode)


@app.post("/rewrite")
def rewrite(req: RewriteReq):
    session = get_session(req.session_id)
    turn = session["turns"].get(req.turn_id)
    if not turn:
        raise HTTPException(404, "找不到这条发言")
    chosen_style = (req.style or "").strip() or preferred_self_style()
    if req.meaning is None or not req.meaning.strip() or req.meaning.strip() == KEEP_LITERAL_OPTION:
        suggested = turn["text"]   # 跳过或选择按字面保留原文
    else:
        context = recent_context(session, turn)
        suggested = analyzer.rewrite(turn["text"], req.meaning, chosen_style, context)
    turn["final_text"] = suggested
    return {"turn_id": req.turn_id, "original": turn["text"], "suggested_text": suggested, "style": chosen_style}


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
    items=store.list_contacts()
    for contact in items:
        contact['external_memory_allowed']=bool(contact['authorized'] and contact['contact_id'] in shareable_contacts())
    return {'items':items}


@app.post("/contacts/{contact_id}/authorization")
def authorize(contact_id: str, req: AuthReq):
    check_contact(contact_id)
    removed = store.set_authorization(contact_id, req.authorized)
    return {"contact_id": contact_id, "authorized": req.authorized, "removed": removed}


@app.get("/session/{session_id}")
def session_detail(session_id: str):
    return {"session_id": session_id, "turns": list(get_session(session_id)["turns"].values())}


@app.get("/health")
def health():
    analysis_engine = "rules"
    try:
        if llm.enabled():
            analysis_engine = "llm"
    except llm.ModelError:
        analysis_engine = "misconfigured"
    return {
        "status": "ok",
        "speech_engine": os.getenv("MC_SPEECH", "demo"),
        "speech_ready": SPEECH_STATUS["ready"],     # None = 仍在加载；True = 实测识别成功；False = 不可用
        "speech_detail": SPEECH_STATUS["detail"],
        "vad_engine": "silero" if os.getenv("MC_SPEECH") in ("sensevoice", "whisper") else os.getenv("MC_VAD", "energy"),
        "analysis_engine": analysis_engine,
        "active_sessions": len(SESSIONS),
    }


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
