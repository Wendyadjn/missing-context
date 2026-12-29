"""理解、澄清、改写。规则与模型共用本地声音证据和记忆提示。"""
import re

from backend.ai import llm

DATE_RE = re.compile(r"(周[一二三四五六日天]|星期[一二三四五六日天]|明天|后天|今天|下周|月底|\d+\s*号|"
                     r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|tomorrow)", re.I)
COMMIT_RE = re.compile(r"(保证|一定|肯定|没问题|确定能|confirmed|definitely|for sure|i promise|will do)", re.I)
EN_DAY = {"周一": "Monday", "周二": "Tuesday", "周三": "Wednesday", "周四": "Thursday",
          "周五": "Friday", "周六": "Saturday", "周日": "Sunday", "周天": "Sunday",
          "明天": "tomorrow", "后天": "the day after tomorrow"}


def _is_cjk(s):
    return re.search(r"[\u4e00-\u9fff]", s) is not None


def _context_date(context):
    for t in reversed(context):
        m = DATE_RE.search(t)
        if m:
            return m.group(1)
    return None


def _evidence(turn_id, pauses):
    return [{"turn_id": turn_id, "type": "pause", "start_s": p["start_s"], "end_s": p["end_s"],
             "label": "停顿 %.1f 秒" % (p["end_s"] - p["start_s"])} for p in pauses]


# ---------------------------------------------------------------- 理解对方
def understand(text, context, pauses, turn_id, memory, contact_name=None, *, share_pauses=False, preference=None):
    t = text.strip()
    res = {"quote": t, "ambiguous": False, "explicit": "", "uncertain": "", "follow_up": "",
           "follow_up_en": "", "highlight": "", "why": "", "kind": "clear",
           "evidence": _evidence(turn_id, pauses), "memory_note": "", "memory_used": False}
    if llm.enabled():
        res.update(llm.understand(t, context, pauses=pauses if share_pauses else (),
                                  preference=None if COMMIT_RE.search(t) else preference))
    else:
        _apply_rules(res, t, context)
    return _with_local_evidence(res, t, memory, contact_name)


def _apply_rules(res, t, context):
    date = _context_date(context)
    m = (re.search(r"不是(.+?)[，,、\s]*(?:而是|是)(.+?)[。！!.\s]*$", t)
         or re.search(r"\bnot\s+(.+?),\s*(?:it'?s|but)\s+(.+?)[.!\s]*$", t, re.I))
    if m:
        wrong, right = m.group(1).strip(), m.group(2).strip()
        res.update(kind="correction", explicit="最终是「%s」，前面说的「%s」已被更正" % (right, wrong),
                   uncertain="", highlight=right, follow_up="我确认一下，是%s吗？" % right,
                   why="句子里出现了“不是……是……”的更正结构。字幕保留完整原话，只把最后的结果突出显示，避免记错。")
    elif re.search(r"(we can try|we'?ll try|i'?ll try|可以试试|试试看|试一下|尽量|争取)", t, re.I) \
            and not COMMIT_RE.search(t):
        if date and _is_cjk(t):
            zh = "那我先把%s记成目标日期，还是可以确认%s一定完成？" % (date, date)
        elif date:
            zh = "%s是目标日期，还是已经确认的截止日？" % date
        else:
            zh = "这件事是确定会完成，还是先尽量试试？"
        en_day = EN_DAY.get(date, date) if date else None
        en = ("Should I put %s down as a target or a confirmed deadline?" % en_day) if en_day \
            else "Is this a firm commitment, or more of a best effort?"
        res.update(kind="tentative", ambiguous=True, explicit="对方表示愿意尝试",
                   uncertain=("尚未明确承诺%s完成" % date) if date else "尚未明确承诺一定完成",
                   follow_up=zh, follow_up_en=en,
                   why="“尽量 / 试试 / try”通常表达意愿，不等于承诺。如果要写进会议纪要或排计划，最好当面确认。")
        if re.search(r"(嗯|呃|额|……|\.\.\.)", t):
            res["why"] += " 原话里有“嗯……”这样的迟疑，但单凭迟疑无法判断原因。"
    elif re.search(r"(也许可以|或许可以|可能需要|要不再|再看看|再考虑一下|是不是可以|"
                   r"might want to|could maybe|you may want to|perhaps)", t, re.I):
        q = ("这部分需要在%s前改完吗？" % date) if date else "这部分是必须改吗？需要什么时候改完？"
        res.update(kind="indirect", ambiguous=True, explicit="对方提到这部分可以再修改",
                   uncertain="没有说是否必须改，也没有说什么时候交", follow_up=q,
                   why="“也许可以再看看”是一种委婉说法，常常其实是修改要求，但缺少“是否必须”和“截止时间”两条关键信息。")
    else:
        res.update(explicit="意思比较明确，不需要追问",
                   why="没有发现承诺不清、委婉要求或数字更正等常见误解点。")



def _with_local_evidence(res, t, memory, contact_name):
    if res["evidence"]:
        res["why"] += " 录音里测到 %d 处句内停顿（可点击回听）。停顿只是可观察的线索，不能单独说明对方的情绪或意图。" \
                      % len(res["evidence"])

    if memory:
        who = contact_name or "该联系人"
        if COMMIT_RE.search(t) or (llm.enabled() and not res["ambiguous"]):
            res["memory_note"] = "当前明确表述优先于 %s 的历史习惯。" % who
        else:
            p = memory[0]
            res["memory_used"] = True
            res["memory_note"] = "%s 之前确认过：在「%s」场景里，他说「%s」%s。" % (who, p["scene"], p["phrase"], p["meaning"])
            if not res["ambiguous"]:
                res["ambiguous"] = True
                res["uncertain"] = "根据 %s 的历史用法，这句话可能另有含义" % who
    return res


# ---------------------------------------------------------------- 准备回复
EXPRESS_RULES = [
    (r"^(不用了|不用啦|不需要了)[。！!]?$", None),  # 选项依赖前文，见下方
    (r"(不到|没到).*(人多|下来)|人多.*(下来)",
     ("“不到”是指哪种情况？", ["我还没到（路上人多，堵住了）", "我到门口了，但人太多进不去"])),
    (r"^(嗯[…，,. ]*)?(我尽量|尽量吧|我试试|我争取)[。！!]?$",
     ("你说“我尽量”，想表达哪种意思？", ["愿意试，但还不能保证", "我能做到，可以确认"])),
    (r"^随便[。！!吧]?$", ("“随便”可能被理解成两种态度，你想表达哪种？", ["我都可以，你来决定", "我其实不太想参与"])),
    (r"^(再说吧|回头再说|以后再说)[。！!]?$", ("“再说吧”你想表达哪种？", ["之后再讨论，我会主动找你", "我目前不太想做这件事"])),
    (r"^(可以吧|还行吧|行吧)[。！!]?$", ("这句话听起来可能有点勉强，你想表达哪种？", ["我同意", "我勉强接受，但有些保留"])),
]


def express(text, context):
    t = text.strip()
    if llm.enabled():
        return llm.express(t, context)
    for pattern, spec in EXPRESS_RULES:
        if re.search(pattern, t, re.I):
            if spec is None:
                if any(re.search(r"(预约|改期|改时间|appointment)", c) for c in context):
                    spec = ("你想保留原预约，还是取消预约？", ["保留原预约，不再改期", "取消预约"])
                else:
                    spec = ("“不用了”可能有两种意思，你想表达哪种？", ["谢谢，不需要对方再帮忙", "取消这件事"])
            return {"needs_clarification": True, "quote": t, "question": spec[0], "options": spec[1],
                    "why": "这句话很短，对方可能理解成不同的行动。只问你一个问题，选好后再帮你写清楚。"}
    return {"needs_clarification": False, "quote": t, "question": "", "options": [],
            "why": "意思已经明确，不打断你，保留原文。"}


TEMPLATES = {
    "保留原预约，不再改期": ("不用改期了，保持原来的预约。", "保持原预约。", "谢谢您，不用帮我改期了，按原来的预约就好。"),
    "取消预约": ("我想取消这个预约。", "取消预约。", "不好意思，我想取消这次预约，麻烦您了。"),
    "谢谢，不需要对方再帮忙": ("谢谢，不需要了。", "不需要了，谢谢。", "非常感谢，暂时不需要了。"),
    "取消这件事": ("这件事取消吧。", "取消。", "不好意思，这件事我们先取消吧。"),
    "我还没到（路上人多，堵住了）": ("我还没到，路上人多，麻烦你下来一趟。", "还没到，人多，请下楼。",
                          "不好意思，我还没到，路上人太多了，能麻烦您下来取一下吗？"),
    "我到门口了，但人太多进不去": ("我到门口了，人太多进不去，请你下来拿。", "到门口了，进不去，请下楼。",
                        "您好，我已经到门口了，但人太多进不去，能麻烦您下来取一下吗？"),
    "我都可以，你来决定": ("我都可以，你定吧。", "都行，你定。", "我这边都可以，听你的安排～"),
    "我其实不太想参与": ("这次我不太想参加。", "这次不参加。", "谢谢邀请，不过这次我可能就不参加了。"),
    "之后再讨论，我会主动找你": ("这个之后再聊，我会主动联系你。", "之后再聊，我联系你。", "这件事我们晚点再讨论吧，我准备好后主动联系你。"),
    "我目前不太想做这件事": ("我目前不打算做这件事。", "暂时不做。", "谢谢，不过我目前暂时不考虑这件事。"),
    "我同意": ("我同意。", "同意。", "好的，我觉得可以。"),
    "我勉强接受，但有些保留": ("可以，但我有些顾虑想说一下。", "可以，有顾虑。", "可以的，不过我有几点小顾虑，想和你再沟通一下。"),
}
# 带 {when} 的模板会根据前文里的时间填空，例如“周五前”
TEMPLATES.update({
    "愿意试，但还不能保证": ("我会争取{when}完成，目前还不能保证。", "争取{when}完成，暂不能保证。",
                    "我会尽力争取{when}完成，不过目前还不能百分百保证，有变化我第一时间告诉你。"),
    "我能做到，可以确认": ("可以，我确认{when}完成。", "确认{when}完成。", "没问题，我这边可以确认{when}完成。"),
})
STYLE_INDEX = {"direct": 0, "concise": 1, "polite": 2}


def rewrite(original, meaning, style, context=None):
    if llm.enabled():
        return llm.rewrite(original, meaning, style, context or [])
    i = STYLE_INDEX.get(style, 0)
    if meaning in TEMPLATES:
        date = _context_date(context or [])
        return TEMPLATES[meaning][i].format(when=(date + "前") if date else "按时")
    core = meaning.strip().rstrip("。.!！")
    return [core + "。", core.split("（")[0] + "。", "不好意思，我想说明一下：" + core + "。谢谢！"][i]
