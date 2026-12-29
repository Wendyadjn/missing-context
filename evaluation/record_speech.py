#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Missing Context 傻瓜式真人语料跟读录音助手 (零第三方依赖 · 纯 Python 标准库)

功能特点：
1. 无需 pip install 任何录音库，双击或 `python record_speech.py` 自动弹出浏览器跟读界面；
2. 内置完整台词与朗读提示：
   - 【核心必录 20 条】完全对应 evaluation/speech_prompts.json（8 句 ASR 痛点考题 + 6 组 A/B 同字不同停顿对照）
   - 【进阶可选 29 条】完全对应 evaluation/cases_text.json 全部中文/中英混杂端到端评测题
3. 自动保存为队友后端（backend/speech/decoder.py）原生直读规格：16 kHz、16-bit PCM、单声道 WAV；
4. 内置与 backend/speech/transcriber.py 完全一致的音量、底噪与句内停顿（>=0.25s）实时自检，
   当场提示“A版是否误停顿 / B版停顿够不够 / 音量是否过低”，避免录完返工；
5. 一键导出标准数据包 ZIP（含 wav/、manifest.json、队友一键跑分脚本 eval_with_backend.py），录完直接发给队友。
"""

import argparse
import array
import datetime as dt
import io
import json
import math
import os
import re
import socket
import socketserver
import subprocess
import sys
import urllib.parse
import wave
import webbrowser
import zipfile
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

try:
    from http.server import ThreadingHTTPServer
except ImportError:
    class ThreadingHTTPServer(socketserver.ThreadingMixIn, HTTPServer):
        daemon_threads = True

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent if (HERE.name == "evaluation" and (HERE.parent / "backend").is_dir()) else HERE
OUTPUT_ROOT = REPO_ROOT / "recorded_dataset"


def safe_print(msg):
    """兼容 Windows 默认 GBK 终端，防止打印 Emoji 时抛出 UnicodeEncodeError。"""
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        print(msg)
    except UnicodeEncodeError:
        print(str(msg).encode(enc, errors="replace").decode(enc, errors="replace"))

# ==============================================================================
# 内置台词库（当脚本未放在仓库根目录时自动兜底；若检测到仓库 JSON 则优先读取最新配置）
# ==============================================================================
BUILTIN_SPEECH_PROMPTS = {
    "asr_benchmark": [
        {
            "id": "asr_01",
            "expected_text": "不是十五号，是五十号。",
            "focus_tokens": ["不是", "十五号", "五十号"],
            "target_group": "deaf_hoh",
            "notes": "易混数字（15 vs 50）与口误更正结构",
        },
        {
            "id": "asr_02",
            "expected_text": "会议改到十四楼，不对，是四十楼。",
            "focus_tokens": ["十四楼", "不对", "四十楼"],
            "target_group": "deaf_hoh",
            "notes": "易混数字（14 vs 40）与中途改口",
        },
        {
            "id": "asr_03",
            "expected_text": "确认周五下午三点十五分前发给你。",
            "focus_tokens": ["周五", "三点十五分"],
            "target_group": "general",
            "notes": "多个时间数字连续出现",
        },
        {
            "id": "asr_04",
            "expected_text": "旧文件别删，移到归档文件夹里。",
            "focus_tokens": ["别删", "归档"],
            "target_group": "general",
            "notes": "关键否定词“别删”，漏掉会反转指令",
        },
        {
            "id": "asr_05",
            "expected_text": "先不用了。",
            "focus_tokens": ["先不用了"],
            "target_group": "general",
            "notes": "超短否定句，测试 VAD 截断与短音频识别",
        },
        {
            "id": "asr_06",
            "expected_text": "不是不想改，是下周二前实在来不及。",
            "focus_tokens": ["不是不想", "下周二", "来不及"],
            "target_group": "neurodivergent",
            "notes": "双重否定与时间约束",
        },
        {
            "id": "asr_07",
            "expected_text": "嗯……我尽量。",
            "focus_tokens": ["嗯", "我尽量"],
            "target_group": "non_native",
            "notes": "口语迟疑词“嗯”，检查 ASR 是否会自动吞词（“嗯”后可自然微顿）",
        },
        {
            "id": "asr_08",
            "expected_text": "这个 deadline 我尽量周五前发你。",
            "focus_tokens": ["deadline", "我尽量", "周五"],
            "target_group": "non_native",
            "notes": "中英混杂职场表达（自然读出英文 deadline）",
        },
    ],
    "prosody_contrast_pairs": [
        {
            "id": "pros_01",
            "context": "周五下班前能交吗？",
            "text": "可以，我来弄。",
            "pause_marker_text": "可以，【停顿 0.5~1秒】我来弄。",
            "version_a_instruction": "正常语速连贯一口气说完，句中无明显停顿",
            "version_b_instruction": "在“可以，”后明显停顿 0.5–1.0 秒（心里默数“一”）再说“我来弄”",
            "expected_pause_effect": "B 版应检出 >= 0.25s 句内停顿，A 版不应检出停顿",
        },
        {
            "id": "pros_02",
            "context": "报告这样提交没问题吧？",
            "text": "整体还行，你再看看。",
            "pause_marker_text": "整体还行，【停顿 0.5~1秒】你再看看。",
            "version_a_instruction": "连贯自然说完，中间不要停顿",
            "version_b_instruction": "在“整体还行，”后明显停顿 0.5–1.0 秒再说后半句",
            "expected_pause_effect": "B 版检出停顿，强化“建议回听并确认是否有具体修改要求”",
        },
        {
            "id": "pros_03",
            "context": "明天上午十点开会你方便吗？",
            "text": "行吧，十点可以。",
            "pause_marker_text": "行吧，【停顿 0.5~1秒】十点可以。",
            "version_a_instruction": "流畅快速回复，中间无停顿",
            "version_b_instruction": "在“行吧，”后明显停顿 0.5–1.0 秒再说“十点可以”",
            "expected_pause_effect": "B 版保留客观停顿时间点，提示如需可再次确认时间是否合适",
        },
        {
            "id": "pros_04",
            "context": "这部分你觉得需要大改吗？",
            "text": "不用，微调一下就行。",
            "pause_marker_text": "不用，【停顿 0.5~1秒】微调一下就行。",
            "version_a_instruction": "自然连贯一口气说完，不停顿",
            "version_b_instruction": "在“不用，”后明显停顿 0.5–1.0 秒再说“微调一下就行”",
            "expected_pause_effect": "B 版标注停顿可供回听，同时不扭曲明确语义",
        },
        {
            "id": "pros_05",
            "context": "周六聚餐你来吗？",
            "text": "应该会去，看情况。",
            "pause_marker_text": "应该会去，【停顿 0.5~1秒】看情况。",
            "version_a_instruction": "自然连贯说完，中间不停顿",
            "version_b_instruction": "在“应该会去，”后明显停顿 0.5–1.0 秒再说“看情况”",
            "expected_pause_effect": "A/B 两版文本均待确认；B 版额外提供停顿位置供回听",
        },
        {
            "id": "pros_06",
            "context": "你确定要取消原来的预约吗？",
            "text": "对，取消吧。",
            "pause_marker_text": "对，【停顿 0.5~1秒】取消吧。",
            "version_a_instruction": "直接明确连贯说完，不停顿",
            "version_b_instruction": "在“对，”后明显停顿 0.5–1.0 秒再说“取消吧”",
            "expected_pause_effect": "反例控制：即使检出停顿，也不得推翻“确定取消”这一明确表述",
        },
    ],
}

BUILTIN_CASES_TEXT_ZH = [
    {"id": "dev_u_02", "split": "dev", "mode": "understand", "target_group": "neurodivergent", "context": ["报告初稿可以提交了吗？"], "text": "这一段也许可以再看看。", "notes": "委婉修改建议（期望系统追问是否必须改及截止时间）"},
    {"id": "dev_u_03", "split": "dev", "mode": "understand", "target_group": "deaf_hoh", "context": ["我来取 15 号的快递。"], "text": "不是十五号，是五十号。", "notes": "服务台数字口误更正（15 vs 50）"},
    {"id": "dev_u_04", "split": "dev", "mode": "understand", "target_group": "general", "context": ["这周末要一起聚一下吗？"], "text": "如果我有空的话。", "notes": "有条件答应（尚未确认是否参加）"},
    {"id": "dev_u_06", "split": "dev", "mode": "understand", "target_group": "neurodivergent", "context": ["这一段需要再改吗？"], "text": "不用改了，按这一版直接交就行。", "notes": "明确放行对照（不追问）"},
    {"id": "dev_u_07", "split": "dev", "mode": "understand", "target_group": "general", "context": ["这个苹果要富士还是糖心？"], "text": "富士，红色牌子那个。", "notes": "明确选择与唯一指代（不追问）"},
    {"id": "dev_u_08", "split": "dev", "mode": "understand", "target_group": "general", "context": ["你现在有工作吗？"], "text": "我是宠物医院的技师。", "notes": "无“有”字但语义完整的明确肯定回答（不追问）"},
    {"id": "dev_e_01", "split": "dev", "mode": "express", "target_group": "deaf_hoh", "context": ["商家：你取哪一单？"], "text": "单号多少，快点。", "notes": "听障骑手简短电报体表达"},
    {"id": "dev_e_02", "split": "dev", "mode": "express", "target_group": "deaf_hoh", "context": ["顾客：外卖到哪了？"], "text": "不到，人多，你下来。", "notes": "“不到”歧义：路上堵没到 vs 到门口进不去"},
    {"id": "dev_e_03", "split": "dev", "mode": "express", "target_group": "neurodivergent", "context": ["项目经理：客户想上午十点开会，可以吗？"], "text": "我有得选吗？", "notes": "字面询问能否换时间 vs 抱怨反问"},
    {"id": "dev_e_04", "split": "dev", "mode": "express", "target_group": "general", "context": ["需要帮您把预约从周二改到周四吗？"], "text": "先不用了。", "notes": "拒绝对象歧义：保留原预约 vs 取消预约"},
    {"id": "dev_e_05", "split": "dev", "mode": "express", "target_group": "general", "context": ["售卖员：要袋子打包吗？"], "text": "不用了。", "notes": "明确不要袋子对照（同词不同语境，不追问）"},
    {"id": "dev_e_06", "split": "dev", "mode": "express", "target_group": "deaf_hoh", "context": ["顾客：放外卖柜了吗？"], "text": "放A区外卖柜3号格了，取件码8421。", "notes": "含字母与连续数字取件码"},
    {"id": "dev_e_07", "split": "dev", "mode": "express", "target_group": "general", "context": ["售卖员：还要加什么吗？"], "text": "不用了。", "notes": "明确不加配料对照（不追问）"},
    {"id": "dev_e_08", "split": "dev", "mode": "express", "target_group": "neurodivergent", "context": ["项目经理：客户想上午十点开会，可以吗？"], "text": "我上午十点已有其他会议，改到十一点可以吗？", "notes": "清晰说明冲突与替代时间（不追问）"},
    {"id": "ho_u_02", "split": "heldout", "mode": "understand", "target_group": "neurodivergent", "context": ["孩子放学后在我家玩还是去你家？"], "text": "我正开车去学校接他呢。", "notes": "只陈述动作未回答去哪家（信息不足需追问）"},
    {"id": "ho_u_03", "split": "heldout", "mode": "understand", "target_group": "deaf_hoh", "context": ["今天复诊在几号诊室？"], "text": "四号，不对，刚换到十四号了。", "notes": "诊室数字中途改口更正（4 vs 14）"},
    {"id": "ho_u_04", "split": "heldout", "mode": "understand", "target_group": "general", "context": ["那个岗位你拿到了吗？"], "text": "我进了终面候选名单。", "notes": "仅进候选名单，结果未定"},
    {"id": "ho_u_05", "split": "heldout", "mode": "understand", "target_group": "non_native", "context": ["这个 deadline 周五前能稳吗？"], "text": "没问题，周五下午五点前一定发最终版。", "notes": "明确承诺对照（不追问）"},
    {"id": "ho_u_06", "split": "heldout", "mode": "understand", "target_group": "neurodivergent", "context": ["孩子放学后在我家玩还是去你家？"], "text": "今天来我家吧，晚上七点你再来接。", "notes": "明确地点与时间对照（不追问）"},
    {"id": "ho_u_07", "split": "heldout", "mode": "understand", "target_group": "general", "context": ["打包还是在这里吃？"], "text": "在这里吃，三份都要热的。", "notes": "明确堂食与温度要求（不追问）"},
    {"id": "ho_u_08", "split": "heldout", "mode": "understand", "target_group": "general", "context": ["新工作做得还顺利吗？"], "text": "我很喜欢现在做的事情。", "notes": "正面明确回应（不追问）"},
    {"id": "ho_e_01", "split": "heldout", "mode": "express", "target_group": "deaf_hoh", "context": ["顾客：麻烦顺手帮我带瓶矿泉水。"], "text": "不方便接电话，给钱27。", "notes": "听障骑手省主语表达（已代买待付 vs 先付再买）"},
    {"id": "ho_e_02", "split": "heldout", "mode": "express", "target_group": "general", "context": ["理发师：今天怎么剪？"], "text": "剪短一点头发。", "notes": "缺少具体长度/部位标准"},
    {"id": "ho_e_03", "split": "heldout", "mode": "express", "target_group": "neurodivergent", "context": ["对方：电影还有半小时结束（原定九点半来接），要半小时后就来吗？"], "text": "都行，看你。", "notes": "未选定具体接送时间"},
    {"id": "ho_e_04", "split": "heldout", "mode": "express", "target_group": "general", "context": ["两张电子票发到你原来的邮箱吗？"], "text": "换一个吧。", "notes": "缺少新邮箱参数"},
    {"id": "ho_e_05", "split": "heldout", "mode": "express", "target_group": "deaf_hoh", "context": ["顾客：麻烦顺手帮我带瓶矿泉水。"], "text": "已经帮您买了两瓶，一共 6 元，到了门口再给您看小票。", "notes": "数量金额完整清晰对照（不追问）"},
    {"id": "ho_e_06", "split": "heldout", "mode": "express", "target_group": "general", "context": ["理发师：想剪有层次一点还是平一点的刘海？"], "text": "剪得有层次一点，长度到眉毛下面就行。", "notes": "款式与长度清晰对照（不追问）"},
    {"id": "ho_e_07", "split": "heldout", "mode": "express", "target_group": "general", "context": ["电子收据发到之前那个邮箱吗？"], "text": "对，就发之前那个邮箱。", "notes": "沿用已约定邮箱（不追问）"},
    {"id": "ho_e_08", "split": "heldout", "mode": "express", "target_group": "general", "context": ["旧版本的实验数据要删掉吗？"], "text": "别删，移到归档文件夹里。", "notes": "明确否定与替代动作（不追问）"},
]


def _find_repo_json(rel_path):
    for base in (HERE, HERE.parent, Path.cwd()):
        candidate = base / rel_path
        if candidate.is_file():
            try:
                return json.loads(candidate.read_text(encoding="utf-8"))
            except Exception:
                pass
    return None


def build_prompt_items():
    """构建完整录音任务列表：20 条核心题（core）+ 29 条端到端扩充题（extended）。"""
    sp = _find_repo_json("evaluation/speech_prompts.json") or BUILTIN_SPEECH_PROMPTS
    ct_raw = _find_repo_json("evaluation/cases_text.json")
    if ct_raw and isinstance(ct_raw.get("cases"), list):
        zh_cases = [
            {
                "id": c["id"],
                "split": c.get("split", ""),
                "mode": c.get("mode", ""),
                "target_group": c.get("target_group", "general"),
                "context": c.get("context") or [],
                "text": c["text"],
                "notes": c.get("known_intent") or c.get("manual_check") or "",
            }
            for c in ct_raw["cases"]
            if c.get("language") in ("zh", "mixed")
        ]
    else:
        zh_cases = BUILTIN_CASES_TEXT_ZH

    items = []

    # 1. ASR 选型考题 (8 条)
    for row in sp["asr_benchmark"]:
        extra_tip = "正常自然语速清晰读出即可。"
        if "嗯" in row["expected_text"]:
            extra_tip = "注意把开头的语气词“嗯……”自然读出来（可微顿一下），测模型会不会吞掉语气词。"
        elif "deadline" in row["expected_text"].lower():
            extra_tip = "自然读出中英混杂词 deadline，无需刻意播音腔。"
        elif "不对" in row["expected_text"] or "不是十五号" in row["expected_text"]:
            extra_tip = "模拟日常说话口误改口的自然语气读出即可。"

        items.append({
            "item_id": row["id"],
            "base_id": row["id"],
            "suite": "core",
            "category": "asr_benchmark",
            "category_label": "ASR 选型考题",
            "version": None,
            "context": [],
            "display_text": row["expected_text"],
            "expected_text": row["expected_text"],
            "instruction": extra_tip,
            "focus_notes": f"考察重点：{row.get('notes', '')}（关键词：{' / '.join(row.get('focus_tokens', []))}）",
            "expect_pause": None,
            "target_group": row.get("target_group", "general"),
        })

    # 2. 同字不同停顿对照 (6 组 x A/B 两版 = 12 条)
    for pair in sp["prosody_contrast_pairs"]:
        pid = pair["id"]
        marker = pair.get("pause_marker_text", pair["text"]).replace("【停顿】", "【停顿 0.5~1秒】")
        items.append({
            "item_id": f"{pid}_A",
            "base_id": pid,
            "suite": "core",
            "category": "prosody_contrast",
            "category_label": "同句停顿对照 · A版（无停顿）",
            "version": "A",
            "context": [pair["context"]] if pair.get("context") else [],
            "display_text": pair["text"],
            "expected_text": pair["text"],
            "instruction": f"🟢 A版要求：{pair['version_a_instruction']}（一口气连贯读完，逗号处不要停！）",
            "focus_notes": f"对照目的：{pair.get('expected_pause_effect', '')}",
            "expect_pause": False,
            "target_group": "prosody_pair",
        })
        items.append({
            "item_id": f"{pid}_B",
            "base_id": pid,
            "suite": "core",
            "category": "prosody_contrast",
            "category_label": "同句停顿对照 · B版（带停顿）",
            "version": "B",
            "context": [pair["context"]] if pair.get("context") else [],
            "display_text": marker,
            "expected_text": pair["text"],
            "instruction": f"🟠 B版要求：{pair['version_b_instruction']}（注意：不要念“停顿”两个字，在标记处闭嘴默数“一”再读后半句，文字必须与A版一字不差！）",
            "focus_notes": f"对照目的：{pair.get('expected_pause_effect', '')}",
            "expect_pause": True,
            "target_group": "prosody_pair",
        })

    # 3. cases_text.json 端到端中文评测题 (29 条，可选扩充)
    for case in zh_cases:
        mode_zh = "听懂对方 (understand)" if case["mode"] == "understand" else "表达自己 (express)"
        items.append({
            "item_id": case["id"],
            "base_id": case["id"],
            "suite": "extended",
            "category": f"e2e_{case['mode']}",
            "category_label": f"端到端语境题 · {mode_zh}",
            "version": None,
            "context": case.get("context") or [],
            "display_text": case["text"],
            "expected_text": case["text"],
            "instruction": "按日常真实说话的自然语气读出即可（用于测试语音转写接入语境分析的端到端准确率）。",
            "focus_notes": f"用例说明（{case.get('split', '')}）：{case.get('notes', '')}",
            "expect_pause": None,
            "target_group": case.get("target_group", "general"),
        })

    return items


PROMPT_ITEMS = build_prompt_items()
PROMPT_BY_ID = {it["item_id"]: it for it in PROMPT_ITEMS}


# ==============================================================================
# 与队友 backend/speech/decoder.py & transcriber.py 完全对齐的音频校验和停顿测量
# ==============================================================================
def sanitize_speaker(raw):
    cleaned = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", (raw or "").strip()).strip("_")
    return cleaned[:32] or "speaker_01"


def inspect_wav_16k(data):
    """严格按 backend/speech/decoder.py & transcriber.measure() 检查音频质量与句内停顿。"""
    if not data or len(data) > 10 * 1024 * 1024:
        raise ValueError("音频大小异常（超过 10MB 或为空）。")
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("上传的不是标准 WAV 文件。")

    with wave.open(io.BytesIO(data), "rb") as w:
        nchannels, sampwidth, framerate, nframes = w.getparams()[:4]
        if (nchannels, sampwidth, framerate) != (1, 2, 16000):
            raise ValueError(f"音频规格不符：期望 (1声道, 16-bit, 16000Hz)，实际 ({nchannels}, {sampwidth*8}-bit, {framerate}Hz)")
        duration_s = round(nframes / framerate, 3)
        if duration_s < 0.25:
            raise ValueError(f"录音太短（仅 {duration_s:.2f} 秒，后端要求至少 0.25 秒），请重新录制。")
        if duration_s > 30.0:
            raise ValueError(f"录音太长（{duration_s:.2f} 秒，后端限制 30 秒以内），请重新录制。")
        raw = w.readframes(nframes)
        if len(raw) != nframes * 2:
            raise ValueError("WAV 数据帧不完整。")

    # 完全复刻 backend/speech/transcriber.py 的 measure(raw, r) 逻辑
    samples = array.array("h", raw)
    if sys.byteorder != "little":
        samples.byteswap()

    levels = []
    for i in range(0, len(samples) - 159, 160):
        frame = samples[i : i + 160]
        levels.append(math.sqrt(sum(v * v for v in frame) / 160))

    result = {
        "duration_s": duration_s,
        "pause_available": False,
        "pauses": [],
        "segments": [],
        "quality_flags": [],
        "notes": [],
    }
    if not levels:
        result["quality_flags"].append("LOW_LEVEL")
        result["notes"].append("未检测到有效音频帧。")
        return result

    peak = max(levels)
    if peak < 300:
        result["quality_flags"].append("LOW_LEVEL")
        result["notes"].append("音量过低（LOW_LEVEL），请靠近麦克风重录。")
        return result

    noise = sorted(levels)[len(levels) // 5]
    if noise * 3 >= peak:
        result["quality_flags"].append("LOW_CONTRAST")
        result["notes"].append("环境底噪偏大或人声偏轻（LOW_CONTRAST），停顿无法可靠定位。")
        return result

    threshold = max(noise * 3, peak * 0.1, 80)
    active = [i for i, v in enumerate(levels) if v > threshold]
    blocks = []
    for idx in active:
        if not blocks or idx - blocks[-1][-1] > 5:
            blocks.append([])
        blocks[-1].append(idx)
    while blocks and len(blocks[0]) < 12:
        blocks.pop(0)
    while blocks and len(blocks[-1]) < 12:
        blocks.pop()
    active = [idx for group in blocks for idx in group]
    if not active:
        result["notes"].append("缺少稳定发声区间，停顿不可测。")
        return result

    first = prev = active[0]
    for i in active[1:]:
        if (i - prev - 1) * 10 >= 250:
            end = round((prev + 1) * 0.01, 2)
            result["segments"].append({"start_s": round(first * 0.01, 2), "end_s": end})
            result["pauses"].append({"start_s": end, "end_s": round(i * 0.01, 2)})
            first = i
        prev = i
    result["segments"].append({"start_s": round(first * 0.01, 2), "end_s": round((prev + 1) * 0.01, 2)})
    result["pause_available"] = True
    return result


def evaluate_recording_feedback(item, acoustic):
    """根据题目要求给出即时傻瓜式反馈：(status: 'pass'|'warn', message)"""
    flags = acoustic["quality_flags"]
    pauses = acoustic["pauses"]
    dur = acoustic["duration_s"]

    if "LOW_LEVEL" in flags:
        return ("warn", "⚠️ 音量太小啦（触发后端 LOW_LEVEL 静音保护），请离麦克风近一点重录一次！")
    if "LOW_CONTRAST" in flags:
        return ("warn", "⚠️ 环境底噪偏大，或按开始/结束太急缺少前后半秒静音（LOW_CONTRAST）。建议点开始后停半秒再读，读完停半秒再结束～")

    expect_pause = item.get("expect_pause")
    if expect_pause is False:
        # A 版：要求无停顿
        if len(pauses) == 0 and acoustic["pause_available"]:
            return ("pass", f"✅ 完美通过！时长 {dur:.2f}s，连贯无停顿，100% 符合 A 版对照要求。")
        if len(pauses) > 0:
            p_str = "、".join(f"{p['end_s'] - p['start_s']:.2f}s" for p in pauses)
            return ("warn", f"💡 提示：A 版要求一口气连贯读完，但刚才测到了 {len(pauses)} 处停顿（{p_str}）。建议试听一下或重录得更连贯些～")
    elif expect_pause is True:
        # B 版：要求有 0.5 ~ 1.0s 停顿
        if not acoustic["pause_available"]:
            return ("warn", "💡 提示：刚才没能稳定定位发声区间，建议清晰重读并在【停顿】处停 0.5~1 秒。")
        if len(pauses) == 0:
            return ("warn", "💡 提示：B 版要求在【停顿】处明显停 0.5~1.0 秒，但刚才没测到 >=0.25s 的停顿！建议停久一点（心里默数“一”）重录一次～")
        longest = max(p["end_s"] - p["start_s"] for p in pauses)
        if longest < 0.35:
            return ("warn", f"💡 提示：已测到停顿（{longest:.2f}s），但稍微有点短（建议 0.5~1.0s 更稳），也可以重录把停顿拉长一点点。")
        return ("pass", f"✅ 完美通过！时长 {dur:.2f}s，成功测到句内停顿（{longest:.2f} 秒），100% 符合 B 版对照要求！")

    pause_note = f"，测到 {len(pauses)} 处句内停顿" if pauses else ""
    return ("pass", f"✅ 录音合格！（标准 16kHz 单声道 WAV，时长 {dur:.2f}s{pause_note}）")


# ==============================================================================
# 磁盘存储、manifest.json 与队友交接包（ZIP）生成
# ==============================================================================
def speaker_dir(speaker_id):
    d = OUTPUT_ROOT / sanitize_speaker(speaker_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_manifest(speaker_id):
    spk = sanitize_speaker(speaker_id)
    mpath = speaker_dir(spk) / "manifest.json"
    if mpath.is_file():
        try:
            data = json.loads(mpath.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("records"), dict):
                return data
        except Exception:
            pass
    return {"speaker_id": spk, "records": {}}


def save_manifest(speaker_id, manifest):
    spk = sanitize_speaker(speaker_id)
    sdir = speaker_dir(spk)
    # 清理磁盘上已被删除的 wav 记录
    valid_records = {}
    for item_id, rec in manifest.get("records", {}).items():
        rel_file = rec.get("file") or f"{item_id}.wav"
        wfile = sdir / rel_file
        if wfile.is_file():
            rec["file"] = rel_file
            valid_records[item_id] = rec

    core_ids = [it["item_id"] for it in PROMPT_ITEMS if it["suite"] == "core"]
    ext_ids = [it["item_id"] for it in PROMPT_ITEMS if it["suite"] == "extended"]

    ordered_items = [valid_records[it["item_id"]] for it in PROMPT_ITEMS if it["item_id"] in valid_records]

    out = {
        "project": "missing-context",
        "version": "1.0",
        "speaker_id": spk,
        "updated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "audio_spec": {
            "format": "WAV",
            "encoding": "PCM_16",
            "sample_rate_hz": 16000,
            "channels": 1,
        },
        "summary": {
            "total_recorded": len(ordered_items),
            "core_recorded": sum(1 for i in core_ids if i in valid_records),
            "core_total": len(core_ids),
            "extended_recorded": sum(1 for i in ext_ids if i in valid_records),
            "extended_total": len(ext_ids),
        },
        "items": ordered_items,
        "records": valid_records,
    }
    mpath = sdir / "manifest.json"
    mpath.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return mpath


TEAMMATE_EVAL_SCRIPT = '''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
给队友（角色 D / 角色 C）的一键批量评测脚本：
将本文件夹放到 missing-context 仓库下任意位置，运行：
    python eval_with_backend.py --engine vosk
或同时对比多个引擎：
    python eval_with_backend.py --engine vosk whisper sensevoice
即可自动读取 manifest.json 与 wav/*.wav，调用 backend.speech.transcriber.transcribe() 输出转写准确率、耗时与 A/B 停顿检测对照表！
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

def find_repo_root():
    for p in [HERE, *HERE.parents, Path.cwd(), *Path.cwd().parents]:
        if (p / "backend" / "speech" / "transcriber.py").is_file():
            return p
    raise SystemExit("未找到 missing-context 仓库根目录，请将本数据包解压到仓库目录内或从仓库根目录运行。")

def norm(s):
    import re
    return re.sub(r"[\\s，。！？、,.!?…“”‘’\\\"']+", "", (s or "")).lower()

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", nargs="+", default=["vosk"], help="要测试的引擎，如 vosk whisper sensevoice demo")
    parser.add_argument("--out", default="speech_eval_report.json", help="输出 JSON 报告文件名")
    args = parser.parse_args()

    repo = find_repo_root()
    sys.path.insert(0, str(repo))
    from backend.speech.transcriber import transcribe

    manifest = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))
    items = manifest.get("items", [])
    print(f"加载说话人 [{manifest.get('speaker_id')}] 录音共 {len(items)} 条")

    full_report = {"speaker_id": manifest.get("speaker_id"), "engines": {}}

    for eng in args.engine:
        print(f"\\n==================== 测试引擎: {eng} ====================")
        rows = []
        exact_hits = 0
        pause_rule_hits = 0
        pause_rule_total = 0

        for it in items:
            wav_bytes = (HERE / it["file"]).read_bytes()
            res = transcribe(wav_bytes, hint=it["expected_text"] if eng == "demo" else "", engine=eng)
            exact_ok = norm(res.get("text", "")) == norm(it["expected_text"])
            if exact_ok:
                exact_hits += 1

            pauses = res.get("pauses") or []
            expect_p = it.get("expect_pause")
            pause_ok = None
            if expect_p is not None:
                pause_rule_total += 1
                pause_ok = (len(pauses) > 0) if expect_p else (len(pauses) == 0)
                if pause_ok:
                    pause_rule_hits += 1

            tag = "OK" if exact_ok else "DIFF"
            p_tag = "" if pause_ok is None else (f" | 停顿对照:{'PASS' if pause_ok else 'FAIL'}(测到{len(pauses)}处)")
            print(f"[{tag}] {it['item_id']:10s} | {res.get('elapsed_ms', 0):4d}ms{p_tag} | 期望: {it['expected_text']} -> 实际: {res.get('text', '')}")
            rows.append({
                "item_id": it["item_id"],
                "expected_text": it["expected_text"],
                "actual_text": res.get("text", ""),
                "exact_match_ignoring_punct": exact_ok,
                "expect_pause": expect_p,
                "detected_pauses": pauses,
                "pause_contrast_ok": pause_ok,
                "pause_available": res.get("pause_available"),
                "acoustic_features": res.get("acoustic_features"),
                "quality_flags": res.get("quality_flags"),
                "elapsed_ms": res.get("elapsed_ms"),
            })

        summary = {
            "total": len(rows),
            "exact_sentence_matches": exact_hits,
            "pause_contrast_passed": pause_rule_hits,
            "pause_contrast_total": pause_rule_total,
            "avg_elapsed_ms": round(sum(r["elapsed_ms"] for r in rows) / max(1, len(rows)), 1),
        }
        print(f"--> 小结 ({eng}): 整句完全一致 {exact_hits}/{len(rows)} | A/B停顿对照命中 {pause_rule_hits}/{pause_rule_total} | 平均耗时 {summary['avg_elapsed_ms']} ms")
        full_report["engines"][eng] = {"summary": summary, "cases": rows}

    out_path = HERE / args.out
    out_path.write_text(json.dumps(full_report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\\n完整评测报告已保存至: {out_path}")

if __name__ == "__main__":
    main()
'''


def build_readme_for_teammates(manifest):
    spk = manifest["speaker_id"]
    s = manifest["summary"]
    return f"""# Missing Context 真人语音评测数据包（说话人：`{spk}`）

## 1. 数据包概况
- **说话人编号**：`{spk}`
- **更新时间**：{manifest['updated_at']}
- **已录总条数**：**{s['total_recorded']} 条**
  - 核心必录集（对应 `evaluation/speech_prompts.json`）：**{s['core_recorded']} / {s['core_total']} 条**（含 8 句 ASR 痛点考题 + 6 组 A/B 同句不同停顿对照）
  - 端到端扩充集（对应 `evaluation/cases_text.json` 中文题）：**{s['extended_recorded']} / {s['extended_total']} 条**
- **音频规格**：`16,000 Hz`、`16-bit PCM`、`单声道 (Mono)` 标准 `.wav`
  - 完全对齐 `backend/speech/decoder.py` 的 `(1, 2, 16000)` 免转码直读路径；
  - 录制时已通过 `transcriber.measure()` 同款能量与 `>= 0.25s` 句内停顿规则做过本地预检。

## 2. 目录结构（直接兼容 `backend/speech/benchmark.py`）
- `*.wav`：顶层平铺按用例 ID 命名的音频文件（`asr_01.wav`..`asr_08.wav`、`pros_01_A.wav`..`pros_06_B.wav` 等），可直接作为 `FOLDER` 传给语音模块官方评测器
- `manifest.json`：结构化索引（含每条音频的 `expected_text`、`context`、`expect_pause`、`duration_s` 与预检到的停顿区间）
- `eval_with_backend.py`：轻量级辅助验证脚本

## 3. 队友如何一键运行评测？
将本数据包解压到**仓库外**的任意目录（例如 `D:\\recordings\\{spk}`，切勿将私人录音提交到 Git），在 `missing-context` 仓库根目录执行：

```powershell
# 方式 A（推荐）：直接调用角色 D 的官方语音评测器（自动输出到 .venv/speech-results.json）
python backend/speech/start_speech.py --benchmark D:\\recordings\\{spk}

# 或指定引擎与独立报告路径：
.\\.venv\\mc-speech\\Scripts\\python.exe -m backend.speech.benchmark D:\\recordings\\{spk} --engines sensevoice whisper --out D:\\recordings\\{spk}_report.json

# 方式 B：使用包内自带的轻量跑分脚本
python D:\\recordings\\{spk}\\eval_with_backend.py --engine vosk
```
"""


def export_speaker_zip(speaker_id):
    spk = sanitize_speaker(speaker_id)
    mpath = save_manifest(spk, load_manifest(spk))
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    sdir = speaker_dir(spk)

    readme_text = build_readme_for_teammates(manifest)
    (sdir / "README_给队友的说明.md").write_text(readme_text, encoding="utf-8")
    (sdir / "eval_with_backend.py").write_text(TEAMMATE_EVAL_SCRIPT, encoding="utf-8")

    zip_path = OUTPUT_ROOT / f"missing_context_speech_{spk}.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(mpath, arcname=f"{spk}/manifest.json")
        zf.write(sdir / "README_给队友的说明.md", arcname=f"{spk}/README_给队友的说明.md")
        zf.write(sdir / "eval_with_backend.py", arcname=f"{spk}/eval_with_backend.py")
        for it in manifest.get("items", []):
            wfile = sdir / it["file"]
            if wfile.is_file():
                zf.write(wfile, arcname=f"{spk}/{it['file']}")
    return zip_path


# ==============================================================================
# 前端单页跟读录音界面（内嵌 HTML/CSS/JS，自动转 16kHz 16-bit 单声道 WAV）
# ==============================================================================
INDEX_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Missing Context · 傻瓜式跟读录音助手</title>
<style>
  :root {
    --bg: #f5f7fb;
    --card: #ffffff;
    --text: #1e293b;
    --muted: #64748b;
    --border: #e2e8f0;
    --primary: #2563eb;
    --primary-hover: #1d4ed8;
    --rec: #dc2626;
    --ok-bg: #ecfdf5;
    --ok-border: #10b981;
    --ok-text: #065f46;
    --warn-bg: #fffbeb;
    --warn-border: #f59e0b;
    --warn-text: #92400e;
    --tag-a: #059669;
    --tag-b: #ea580c;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; font-family: -apple-system, "Microsoft YaHei", "PingFang SC", sans-serif;
    background: var(--bg); color: var(--text); line-height: 1.5;
  }
  header {
    background: var(--card); border-bottom: 1px solid var(--border);
    padding: 14px 24px; display: flex; flex-wrap: wrap; gap: 16px;
    align-items: center; justify-content: space-between;
  }
  .brand { display: flex; align-items: center; gap: 10px; }
  .brand h1 { margin: 0; font-size: 18px; }
  .badge {
    font-size: 12px; background: #eff6ff; color: var(--primary);
    padding: 3px 10px; border-radius: 999px; font-weight: 600;
  }
  .top-controls { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
  .top-controls label { font-size: 13px; color: var(--muted); font-weight: 600; }
  .top-controls input {
    padding: 6px 10px; border: 1px solid var(--border); border-radius: 8px;
    font-size: 14px; width: 140px;
  }
  button {
    cursor: pointer; border: 1px solid var(--border); background: var(--card);
    color: var(--text); padding: 8px 14px; border-radius: 8px; font-size: 14px;
    font-weight: 600; transition: all 0.15s;
  }
  button:hover { background: #f8fafc; }
  button.primary { background: var(--primary); color: #fff; border-color: var(--primary); }
  button.primary:hover { background: var(--primary-hover); }
  button.export-btn { background: #059669; color: #fff; border-color: #059669; }
  button.export-btn:hover { background: #047857; }

  .layout {
    max-width: 1180px; margin: 18px auto; padding: 0 18px;
    display: grid; grid-template-columns: 310px 1fr; gap: 18px;
  }
  @media (max-width: 860px) { .layout { grid-template-columns: 1fr; } }

  .sidebar {
    background: var(--card); border: 1px solid var(--border); border-radius: 14px;
    display: flex; flex-direction: column; max-height: calc(100vh - 110px); overflow: hidden;
  }
  .suite-tabs { display: grid; grid-template-columns: 1fr 1fr; border-bottom: 1px solid var(--border); }
  .suite-tabs button {
    border: none; border-radius: 0; padding: 11px 8px; font-size: 13px;
    background: #f8fafc; color: var(--muted);
  }
  .suite-tabs button.active {
    background: var(--card); color: var(--primary);
    box-shadow: inset 0 -2px 0 var(--primary);
  }
  .progress-box { padding: 12px 14px; border-bottom: 1px solid var(--border); font-size: 13px; }
  .bar-bg { height: 8px; background: #e2e8f0; border-radius: 999px; overflow: hidden; margin-top: 6px; }
  .bar-fill { height: 100%; background: #10b981; width: 0%; transition: width 0.25s; }

  .item-list { overflow-y: auto; flex: 1; padding: 6px; }
  .item-row {
    display: flex; align-items: center; gap: 8px; padding: 8px 10px;
    border-radius: 8px; cursor: pointer; font-size: 13px; margin-bottom: 2px;
  }
  .item-row:hover { background: #f1f5f9; }
  .item-row.active { background: #eff6ff; color: var(--primary); font-weight: 600; }
  .status-dot {
    width: 20px; height: 20px; border-radius: 50%; display: inline-flex;
    align-items: center; justify-content: center; font-size: 11px; flex-shrink: 0;
    background: #f1f5f9; color: var(--muted);
  }
  .status-dot.done { background: #d1fae5; color: #059669; }
  .status-dot.warn { background: #fef3c7; color: #d97706; }
  .item-title { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; flex: 1; }

  .stage {
    background: var(--card); border: 1px solid var(--border); border-radius: 14px;
    padding: 26px 30px; display: flex; flex-direction: column; gap: 18px;
  }
  .stage-top { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
  .cat-pill {
    font-size: 13px; font-weight: 700; padding: 4px 12px; border-radius: 999px;
    background: #f1f5f9; color: #334155;
  }
  .cat-pill.ver-A { background: #d1fae5; color: var(--tag-a); }
  .cat-pill.ver-B { background: #ffedd5; color: var(--tag-b); }

  .context-box {
    background: #f8fafc; border-left: 4px solid #94a3b8; padding: 12px 16px;
    border-radius: 6px; font-size: 15px; color: #334155;
  }
  .context-box small { display: block; font-size: 12px; color: var(--muted); margin-bottom: 3px; }

  .script-card {
    background: #f8fafc; border: 2px solid #cbd5e1; border-radius: 14px;
    padding: 28px 24px; text-align: center;
  }
  .script-label { font-size: 13px; color: var(--muted); margin-bottom: 10px; font-weight: 600; }
  .script-text {
    font-size: 30px; font-weight: 800; color: #0f172a; letter-spacing: 0.5px;
    line-height: 1.45;
  }
  .pause-chip {
    display: inline-block; background: #ffedd5; color: #c2410c; border: 2px dashed #fb923c;
    border-radius: 8px; padding: 2px 10px; margin: 0 6px; font-size: 20px; vertical-align: middle;
  }

  .tip-banner {
    padding: 13px 16px; border-radius: 10px; font-size: 15px; font-weight: 600;
    background: #eff6ff; border: 1px solid #bfdbfe; color: #1e40af;
  }
  .tip-banner.ver-A { background: #ecfdf5; border-color: #6ee7b7; color: #065f46; }
  .tip-banner.ver-B { background: #fff7ed; border-color: #fdba74; color: #9a3412; }
  .focus-sub { font-size: 13px; color: var(--muted); margin-top: -6px; }

  .rec-zone {
    display: flex; flex-direction: column; align-items: center; gap: 12px;
    padding: 18px; border: 1px dashed var(--border); border-radius: 12px; background: #fafafa;
  }
  .rec-main-btn {
    font-size: 18px; padding: 14px 34px; border-radius: 999px; border: none;
    background: var(--primary); color: #fff; box-shadow: 0 4px 12px rgba(37,99,235,0.25);
  }
  .rec-main-btn:hover { background: var(--primary-hover); }
  .rec-main-btn.recording {
    background: var(--rec); animation: pulse 1.1s infinite;
    box-shadow: 0 4px 16px rgba(220,38,38,0.4);
  }
  @keyframes pulse {
    0%, 100% { transform: scale(1); }
    50% { transform: scale(1.03); }
  }
  .meter-wrap {
    width: 260px; height: 8px; background: #e2e8f0; border-radius: 999px; overflow: hidden;
  }
  .meter-bar { height: 100%; width: 0%; background: #22c55e; transition: width 0.06s; }
  .rec-hint { font-size: 13px; color: var(--muted); }

  .feedback-box {
    padding: 14px 16px; border-radius: 10px; font-size: 14px; display: none;
  }
  .feedback-box.pass {
    display: block; background: var(--ok-bg); border: 1px solid var(--ok-border); color: var(--ok-text);
  }
  .feedback-box.warn {
    display: block; background: var(--warn-bg); border: 1px solid var(--warn-border); color: var(--warn-text);
  }

  .player-row {
    display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px;
    padding-top: 6px; border-top: 1px solid var(--border);
  }
  .nav-btns { display: flex; gap: 10px; }
  kbd {
    background: #f1f5f9; border: 1px solid #cbd5e1; border-radius: 4px;
    padding: 1px 6px; font-size: 12px; font-family: monospace; color: #334155;
  }
</style>
</head>
<body>

<header>
  <div class="brand">
    <h1>🎙 Missing Context 跟读录音助手</h1>
    <span class="badge">16kHz 单声道 WAV · 自动停顿自检</span>
  </div>
  <div class="top-controls">
    <label for="speaker-input">说话人代号：</label>
    <input id="speaker-input" type="text" value="speaker_01" placeholder="如 xiacao / s01" title="用于区分不同队友的录音文件夹">
    <button id="open-dir-btn" type="button">📂 打开保存目录</button>
    <button id="export-btn" class="export-btn" type="button">📦 一键打包 ZIP 发给队友</button>
  </div>
</header>

<div class="layout">
  <aside class="sidebar">
    <div class="suite-tabs">
      <button id="tab-core" class="active" type="button">必录核心 (20条)</button>
      <button id="tab-extended" type="button">可选扩充 (29条)</button>
    </div>
    <div class="progress-box">
      <div style="display:flex;justify-content:space-between;">
        <span id="prog-label">当前套件进度</span>
        <strong id="prog-count">0 / 20</strong>
      </div>
      <div class="bar-bg"><div id="prog-bar" class="bar-fill"></div></div>
    </div>
    <div id="item-list" class="item-list"></div>
  </aside>

  <main class="stage">
    <div class="stage-top">
      <div>
        <span id="item-index" style="font-weight:700;color:var(--muted);margin-right:8px;">#1</span>
        <code id="item-id" style="font-size:15px;font-weight:700;color:var(--primary);">asr_01</code>
      </div>
      <span id="cat-pill" class="cat-pill">ASR 选型考题</span>
    </div>

    <div id="context-box" class="context-box" hidden>
      <small>💬 对方上一句前文（仅帮你找语感，不需要读出来）：</small>
      <div id="context-text"></div>
    </div>

    <div class="script-card">
      <div class="script-label">👇 请自然读出下面这句台词 👇</div>
      <div id="script-text" class="script-text"></div>
    </div>

    <div id="tip-banner" class="tip-banner"></div>
    <div id="focus-sub" class="focus-sub"></div>

    <div class="rec-zone">
      <button id="rec-btn" class="rec-main-btn" type="button">🎙 点击开始录音（或按 空格键）</button>
      <div class="meter-wrap"><div id="meter-bar" class="meter-bar"></div></div>
      <div id="rec-timer" class="rec-hint">就绪 · 按 <kbd>Space</kbd> 开始后等半秒再读，读完停半秒再按 <kbd>Space</kbd> 结束</div>
    </div>

    <div id="feedback-box" class="feedback-box"></div>

    <div class="player-row">
      <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
        <button id="play-btn" type="button" disabled>▶ 试听本条 (<kbd>P</kbd>)</button>
        <span id="saved-meta" style="font-size:13px;color:var(--muted);">尚未录制本条</span>
      </div>
      <div class="nav-btns">
        <button id="prev-btn" type="button">← 上一条</button>
        <button id="next-btn" class="primary" type="button">下一条 (<kbd>Enter</kbd>) →</button>
      </div>
    </div>
  </main>
</div>

<script>
const state = {
  items: [],
  suite: "core",
  currentIndex: 0,
  speakerId: localStorage.getItem("mc_speaker_id") || "speaker_01",
  records: {},
  recording: false,
  mediaRecorder: null,
  stream: null,
  audioCtx: null,
  analyser: null,
  rafId: null,
  startedAt: 0,
  timerId: null,
  chunks: [],
};

const $ = id => document.getElementById(id);
const player = new Audio();

function suiteItems() {
  return state.items.filter(it => it.suite === state.suite);
}

function currentItem() {
  const list = suiteItems();
  return list[Math.min(state.currentIndex, Math.max(0, list.length - 1))];
}

function formatDisplayHtml(text) {
  const escaped = text.replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  return escaped.replace(/【([^】]+)】/g, '<span class="pause-chip">⏸ $1（别念括号字）</span>');
}

async function fetchState() {
  const spk = $("speaker-input").value.trim() || "speaker_01";
  const res = await fetch(`/api/state?speaker=${encodeURIComponent(spk)}`);
  const data = await res.json();
  state.items = data.items;
  state.speakerId = data.speaker_id;
  state.records = data.records || {};
  $("speaker-input").value = state.speakerId;
  localStorage.setItem("mc_speaker_id", state.speakerId);
  renderAll();
}

function jumpToFirstUnrecorded() {
  const list = suiteItems();
  const idx = list.findIndex(it => !state.records[it.item_id]);
  state.currentIndex = idx >= 0 ? idx : 0;
}

function renderSidebar() {
  const list = suiteItems();
  const doneCount = list.filter(it => !!state.records[it.item_id]).length;
  $("prog-label").textContent = state.suite === "core" ? "必录核心进度（给队友D/C）" : "可选扩充进度（端到端题）";
  $("prog-count").textContent = `${doneCount} / ${list.length}`;
  $("prog-bar").style.width = `${list.length ? (doneCount / list.length * 100).toFixed(1) : 0}%`;

  $("tab-core").classList.toggle("active", state.suite === "core");
  $("tab-extended").classList.toggle("active", state.suite === "extended");

  const container = $("item-list");
  container.innerHTML = "";
  list.forEach((it, idx) => {
    const rec = state.records[it.item_id];
    const row = document.createElement("div");
    row.className = "item-row" + (idx === state.currentIndex ? " active" : "");
    let dotClass = "status-dot";
    let dotText = idx + 1;
    if (rec) {
      dotClass += rec.check_status === "warn" ? " warn" : " done";
      dotText = rec.check_status === "warn" ? "!" : "✓";
    }
    const verTag = it.version ? `[${it.version}版] ` : "";
    row.innerHTML = `<span class="${dotClass}">${dotText}</span>
      <span class="item-title" title="${it.expected_text}"><strong>${it.item_id}</strong> · ${verTag}${it.expected_text}</span>`;
    row.onclick = () => { if (!state.recording) { state.currentIndex = idx; renderAll(); } };
    container.appendChild(row);
  });
}

function renderStage() {
  const list = suiteItems();
  const it = currentItem();
  if (!it) return;

  $("item-index").textContent = `第 ${state.currentIndex + 1} / ${list.length} 条`;
  $("item-id").textContent = `${it.item_id}.wav`;

  const pill = $("cat-pill");
  pill.textContent = it.category_label;
  pill.className = "cat-pill" + (it.version ? ` ver-${it.version}` : "");

  if (it.context && it.context.length) {
    $("context-box").hidden = false;
    $("context-text").textContent = it.context.join(" / ");
  } else {
    $("context-box").hidden = true;
  }

  $("script-text").innerHTML = formatDisplayHtml(it.display_text);

  const banner = $("tip-banner");
  banner.textContent = "💡 朗读提示：" + it.instruction;
  banner.className = "tip-banner" + (it.version ? ` ver-${it.version}` : "");
  $("focus-sub").textContent = it.focus_notes || "";

  const rec = state.records[it.item_id];
  const fb = $("feedback-box");
  if (rec) {
    fb.className = "feedback-box " + (rec.check_status === "warn" ? "warn" : "pass");
    fb.textContent = rec.feedback_message;
    $("play-btn").disabled = false;
    $("saved-meta").textContent = `已保存 ${it.item_id}.wav（${rec.duration_s}s）· 可直接重录覆盖`;
  } else {
    fb.className = "feedback-box";
    fb.textContent = "";
    $("play-btn").disabled = true;
    $("saved-meta").textContent = "尚未录制本条";
  }

  $("prev-btn").disabled = state.currentIndex <= 0;
  $("next-btn").disabled = state.currentIndex >= list.length - 1;
}

function renderAll() {
  renderSidebar();
  renderStage();
}

// 将浏览器录到的音频统一重采样为 16kHz、16-bit PCM、单声道 WAV（与项目前端 toWav 对齐）
async function blobTo16kMonoWav(blob) {
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  let decoded;
  try {
    decoded = await ctx.decodeAudioData(await blob.arrayBuffer());
  } finally {
    ctx.close();
  }
  const srcRate = decoded.sampleRate;
  const srcLen = decoded.length;
  const mono = new Float32Array(srcLen);
  for (let ch = 0; ch < decoded.numberOfChannels; ch++) {
    const channelData = decoded.getChannelData(ch);
    for (let i = 0; i < srcLen; i++) {
      mono[i] += channelData[i] / decoded.numberOfChannels;
    }
  }

  const targetRate = 16000;
  const outLen = Math.max(1, Math.floor(srcLen * targetRate / srcRate));
  const pcm = new Int16Array(outLen);
  const ratio = srcRate / targetRate;
  for (let i = 0; i < outLen; i++) {
    // 区间均值抗混叠下采样
    const start = Math.floor(i * ratio);
    const end = Math.min(srcLen, Math.max(start + 1, Math.floor((i + 1) * ratio)));
    let acc = 0;
    for (let j = start; j < end; j++) acc += mono[j];
    const sample = Math.max(-1, Math.min(1, acc / (end - start)));
    pcm[i] = sample < 0 ? Math.round(sample * 0x8000) : Math.round(sample * 0x7fff);
  }

  const ab = new ArrayBuffer(44 + pcm.length * 2);
  const view = new DataView(ab);
  const writeStr = (offset, str) => { for (let i = 0; i < str.length; i++) view.setUint8(offset + i, str.charCodeAt(i)); };
  writeStr(0, "RIFF");
  view.setUint32(4, 36 + pcm.length * 2, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);          // PCM
  view.setUint16(22, 1, true);          // Mono
  view.setUint32(24, targetRate, true); // 16000 Hz
  view.setUint32(28, targetRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);         // 16-bit
  writeStr(36, "data");
  view.setUint32(40, pcm.length * 2, true);
  new Int16Array(ab, 44).set(pcm);
  return new Blob([ab], { type: "audio/wav" });
}

async function startRecording() {
  if (state.recording) return;
  player.pause();
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    state.stream = stream;
    state.chunks = [];

    // 实时音量条
    state.audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    const source = state.audioCtx.createMediaStreamSource(stream);
    state.analyser = state.audioCtx.createAnalyser();
    state.analyser.fftSize = 256;
    source.connect(state.analyser);
    const dataArr = new Uint8Array(state.analyser.frequencyBinCount);
    const tickMeter = () => {
      if (!state.recording) return;
      state.analyser.getByteTimeDomainData(dataArr);
      let sum = 0;
      for (let i = 0; i < dataArr.length; i++) {
        const v = (dataArr[i] - 128) / 128;
        sum += v * v;
      }
      const rms = Math.sqrt(sum / dataArr.length);
      $("meter-bar").style.width = Math.min(100, rms * 320).toFixed(0) + "%";
      state.rafId = requestAnimationFrame(tickMeter);
    };

    const mr = new MediaRecorder(stream);
    state.mediaRecorder = mr;
    mr.ondataavailable = e => { if (e.data && e.data.size > 0) state.chunks.push(e.data); };
    mr.onstop = async () => {
      stream.getTracks().forEach(t => t.stop());
      if (state.audioCtx) { state.audioCtx.close(); state.audioCtx = null; }
      cancelAnimationFrame(state.rafId);
      clearInterval(state.timerId);
      $("meter-bar").style.width = "0%";
      state.recording = false;
      $("rec-btn").classList.remove("recording");
      $("rec-btn").textContent = "🎙 点击开始录音（或按 空格键）";
      await uploadCurrentBlob(new Blob(state.chunks));
    };

    mr.start();
    state.recording = true;
    state.startedAt = performance.now();
    $("rec-btn").classList.add("recording");
    $("rec-btn").textContent = "⏹ 正在录音… 读完再按一下结束";
    tickMeter();
    state.timerId = setInterval(() => {
      const sec = ((performance.now() - state.startedAt) / 1000).toFixed(1);
      $("rec-timer").textContent = `🔴 正在录音 ${sec} 秒…（读完按 空格键 或点击按钮停止）`;
    }, 100);
  } catch (err) {
    alert("无法打开麦克风，请检查浏览器麦克风权限或系统输入设备：\n" + err.message);
  }
}

function stopRecording() {
  if (!state.recording || !state.mediaRecorder) return;
  state.mediaRecorder.stop();
}

async function uploadCurrentBlob(rawBlob) {
  const it = currentItem();
  $("rec-timer").textContent = "⏳ 正在转换 16kHz WAV 并自检停顿与音量…";
  try {
    const wavBlob = await blobTo16kMonoWav(rawBlob);
    const spk = $("speaker-input").value.trim() || "speaker_01";
    const url = `/api/save?speaker=${encodeURIComponent(spk)}&item_id=${encodeURIComponent(it.item_id)}`;
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "audio/wav" },
      body: await wavBlob.arrayBuffer(),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "保存失败");
    state.speakerId = data.speaker_id;
    state.records[it.item_id] = data.record;
    $("rec-timer").innerHTML = '就绪 · 按 <kbd>Space</kbd> 重录，按 <kbd>P</kbd> 试听，按 <kbd>Enter</kbd> 下一条';
    renderAll();
  } catch (err) {
    $("rec-timer").textContent = "❌ " + err.message;
    const fb = $("feedback-box");
    fb.className = "feedback-box warn";
    fb.textContent = "❌ 保存失败：" + err.message;
  }
}

function playCurrent() {
  const it = currentItem();
  if (!it || !state.records[it.item_id]) return;
  player.src = `/api/audio?speaker=${encodeURIComponent(state.speakerId)}&item_id=${encodeURIComponent(it.item_id)}&t=${Date.now()}`;
  player.play();
}

$("rec-btn").onclick = () => state.recording ? stopRecording() : startRecording();
$("play-btn").onclick = playCurrent;
$("prev-btn").onclick = () => { if (!state.recording && state.currentIndex > 0) { state.currentIndex--; renderAll(); } };
$("next-btn").onclick = () => {
  const list = suiteItems();
  if (!state.recording && state.currentIndex < list.length - 1) { state.currentIndex++; renderAll(); }
};

$("tab-core").onclick = () => { if (!state.recording) { state.suite = "core"; jumpToFirstUnrecorded(); renderAll(); } };
$("tab-extended").onclick = () => { if (!state.recording) { state.suite = "extended"; jumpToFirstUnrecorded(); renderAll(); } };

$("speaker-input").onchange = async () => { await fetchState(); jumpToFirstUnrecorded(); renderAll(); };

$("open-dir-btn").onclick = async () => {
  const spk = $("speaker-input").value.trim() || "speaker_01";
  const res = await fetch(`/api/open_dir?speaker=${encodeURIComponent(spk)}`, { method: "POST" });
  const data = await res.json();
  if (data.path) alert("录音文件保存在：\n" + data.path);
};

$("export-btn").onclick = () => {
  const spk = $("speaker-input").value.trim() || "speaker_01";
  const recordedCount = Object.keys(state.records).length;
  if (recordedCount === 0) {
    alert("你还没有录制任何语音哦！先录几条再打包吧～");
    return;
  }
  window.location.href = `/api/export_zip?speaker=${encodeURIComponent(spk)}`;
};

document.addEventListener("keydown", e => {
  if (document.activeElement === $("speaker-input")) return;
  if (e.code === "Space") {
    e.preventDefault();
    state.recording ? stopRecording() : startRecording();
  } else if (e.key === "Enter" && !state.recording) {
    e.preventDefault();
    const list = suiteItems();
    if (state.currentIndex < list.length - 1) { state.currentIndex++; renderAll(); }
  } else if ((e.key === "p" || e.key === "P") && !state.recording) {
    e.preventDefault();
    playCurrent();
  } else if (e.key === "ArrowLeft" && !state.recording && state.currentIndex > 0) {
    state.currentIndex--; renderAll();
  } else if (e.key === "ArrowRight" && !state.recording && state.currentIndex < suiteItems().length - 1) {
    state.currentIndex++; renderAll();
  }
});

fetchState().then(() => { jumpToFirstUnrecorded(); renderAll(); });
</script>
</body>
</html>
"""


# ==============================================================================
# 本地 HTTP 服务（零依赖）
# ==============================================================================
class RecorderHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return  # 保持控制台干净

    def _send_json(self, payload, status=200):
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)

        if parsed.path == "/":
            raw = INDEX_HTML.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if parsed.path == "/api/state":
            spk = sanitize_speaker((qs.get("speaker") or ["speaker_01"])[0])
            manifest = load_manifest(spk)
            save_manifest(spk, manifest)
            refreshed = json.loads((speaker_dir(spk) / "manifest.json").read_text(encoding="utf-8"))
            self._send_json({
                "speaker_id": spk,
                "output_dir": str(speaker_dir(spk)),
                "items": PROMPT_ITEMS,
                "records": refreshed.get("records", {}),
                "summary": refreshed.get("summary", {}),
            })
            return

        if parsed.path == "/api/audio":
            spk = sanitize_speaker((qs.get("speaker") or ["speaker_01"])[0])
            item_id = (qs.get("item_id") or [""])[0]
            if item_id not in PROMPT_BY_ID:
                self._send_json({"error": "未知题目 ID"}, 404)
                return
            wfile = speaker_dir(spk) / f"{item_id}.wav"
            if not wfile.is_file():
                self._send_json({"error": "音频尚未录制"}, 404)
                return
            data = wfile.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return

        if parsed.path == "/api/export_zip":
            spk = sanitize_speaker((qs.get("speaker") or ["speaker_01"])[0])
            zip_path = export_speaker_zip(spk)
            data = zip_path.read_bytes()
            safe_print(f"[打包完成] 已生成发给队友的数据包: {zip_path}")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", f'attachment; filename="{zip_path.name}"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        self._send_json({"error": "Not found"}, 404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)

        if parsed.path == "/api/open_dir":
            spk = sanitize_speaker((qs.get("speaker") or ["speaker_01"])[0])
            target = speaker_dir(spk)
            try:
                if sys.platform.startswith("win"):
                    os.startfile(str(target))  # type: ignore[attr-defined]
                elif sys.platform == "darwin":
                    subprocess.Popen(["open", str(target)])
                else:
                    subprocess.Popen(["xdg-open", str(target)])
            except Exception:
                pass
            self._send_json({"ok": True, "path": str(target)})
            return

        if parsed.path == "/api/save":
            spk = sanitize_speaker((qs.get("speaker") or ["speaker_01"])[0])
            item_id = (qs.get("item_id") or [""])[0]
            item = PROMPT_BY_ID.get(item_id)
            if not item:
                self._send_json({"error": f"无效的题目编号: {item_id}"}, 400)
                return

            length = int(self.headers.get("Content-Length") or 0)
            wav_bytes = self.rfile.read(length)
            try:
                acoustic = inspect_wav_16k(wav_bytes)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, 400)
                return

            check_status, feedback_msg = evaluate_recording_feedback(item, acoustic)
            sdir = speaker_dir(spk)
            rel_wav = f"{item_id}.wav"
            (sdir / rel_wav).write_bytes(wav_bytes)

            record = {
                "item_id": item["item_id"],
                "base_id": item["base_id"],
                "suite": item["suite"],
                "category": item["category"],
                "version": item["version"],
                "speaker_id": spk,
                "file": rel_wav,
                "context": item["context"],
                "expected_text": item["expected_text"],
                "expect_pause": item["expect_pause"],
                "target_group": item["target_group"],
                "duration_s": acoustic["duration_s"],
                "energy_precheck": {
                    "pause_available": acoustic["pause_available"],
                    "pauses": acoustic["pauses"],
                    "quality_flags": acoustic["quality_flags"],
                },
                "check_status": check_status,
                "feedback_message": feedback_msg,
                "recorded_at": dt.datetime.now().isoformat(timespec="seconds"),
            }

            manifest = load_manifest(spk)
            manifest["records"][item_id] = record
            save_manifest(spk, manifest)
            safe_print(f"[已保存] {spk}/{rel_wav} ({acoustic['duration_s']:.2f}s) -> {feedback_msg}")
            self._send_json({"ok": True, "speaker_id": spk, "record": record})
            return

        self._send_json({"error": "Not found"}, 404)


def pick_free_port(preferred=8765):
    for port in range(preferred, preferred + 30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main():
    parser = argparse.ArgumentParser(description="Missing Context 傻瓜式跟读录音助手")
    parser.add_argument("--port", type=int, default=8765, help="本地网页端口（默认 8765）")
    parser.add_argument("--out-dir", type=Path, default=None, help="自定义录音保存根目录（默认保存在 recorded_dataset/，已被 Git 忽略）")
    parser.add_argument("--no-browser", action="store_true", help="启动时不自动打开浏览器")
    args = parser.parse_args()

    global OUTPUT_ROOT
    if args.out_dir is not None:
        OUTPUT_ROOT = args.out_dir.resolve()

    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    port = pick_free_port(args.port)
    url = f"http://127.0.0.1:{port}"
    server = ThreadingHTTPServer(("127.0.0.1", port), RecorderHandler)

    safe_print("=" * 64)
    safe_print("  Missing Context · 傻瓜式跟读录音助手已启动！")
    safe_print(f"  浏览器跟读地址 : {url}")
    safe_print(f"  录音保存位置   : {OUTPUT_ROOT}")
    safe_print("  操作方法       : 按【空格键】开始/结束录音，录完点右上角【一键打包 ZIP】发给队友")
    safe_print("  退出方法       : 录完后直接关闭本窗口（或按 Ctrl+C）")
    safe_print("=" * 64)

    if not args.no_browser:
        webbrowser.open(url)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出录音助手。")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
