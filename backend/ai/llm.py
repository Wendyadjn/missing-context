"""OpenAI 兼容的文本接口。未配置时由调用方使用本地规则。"""
import json
import os
from pathlib import Path
from typing import Literal

import httpx
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field

from backend.prompts import tasks

load_dotenv(Path(__file__).resolve().parents[2] / ".env")


class ModelError(Exception):
    pass


def enabled():
    settings = [os.getenv("MC_LLM_" + key, "").strip() for key in ("BASE_URL", "MODEL", "API_KEY")]
    if any(settings) and not all(settings):
        raise ModelError("模型配置不完整，请检查地址、模型名和密钥")
    return all(settings)


class Output(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Understanding(Output):
    kind: Literal["clear", "correction", "tentative", "indirect", "incomplete"]
    explicit: str = Field(min_length=1)
    uncertain: str
    follow_up: str
    highlight: str
    why: str = Field(min_length=1)


class GroundedUnderstanding(Understanding):
    evidence_ids: list[str] = Field(default_factory=list, max_length=9)


class Expression(Output):
    question: str
    options: list[str] = Field(max_length=3)
    why: str = Field(min_length=1)


class Draft(Output):
    suggested_text: str = Field(min_length=1)


def request(task, schema, data):
    url = os.environ["MC_LLM_BASE_URL"].strip().rstrip("/") + "/chat/completions"
    if not url.startswith("https://"):
        raise ModelError("请使用 HTTPS 模型地址")
    system = tasks.COMMON + task + json.dumps(schema.model_json_schema(), ensure_ascii=False)
    body = {"model": os.environ["MC_LLM_MODEL"].strip(), "messages": [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
    ]}
    try:
        response = httpx.post(url, json=body, timeout=15,
                              headers={"Authorization": "Bearer " + os.environ["MC_LLM_API_KEY"].strip()})
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        return schema.model_validate_json(content).model_dump()
    except httpx.TimeoutException:
        raise ModelError("模型响应超时，请稍后重试") from None
    except httpx.HTTPStatusError as exc:
        raise ModelError(f"模型服务返回 HTTP {exc.response.status_code}") from None
    except (httpx.RequestError, httpx.InvalidURL):
        raise ModelError("无法连接模型服务，请检查地址或网络") from None
    except (ValueError, KeyError, IndexError, TypeError):
        raise ModelError("模型返回格式错误，请重试") from None


def understand(text, context, *, pauses=(), preference=None):
    data = dict(text=text, context=context)
    allowed = set()
    if pauses:
        data['pauses'] = [{'id': 'p%d' % i, 'duration_ms': round(1000 * (p['end_s']-p['start_s']))}
                          for i,p in enumerate(pauses[:8], 1)]
        allowed.update(p['id'] for p in data['pauses'])
    if preference:
        data['memory'] = [dict(id='m1', **preference)]
        allowed.add('m1')
    schema = GroundedUnderstanding if allowed else Understanding
    task = tasks.UNDERSTAND + (tasks.EVIDENCE if allowed else '')
    result = request(task, schema, data)
    used = result.get('evidence_ids', [])
    if not set(used) <= allowed or len(used) != len(set(used)):
        raise ModelError('模型引用了未提供或重复的声音/偏好证据')
    result['sent_evidence_ids'] = sorted(allowed)
    if 'm1' in used and result['kind'] in ('clear', 'correction'):
        raise ModelError('明确原话或更正不得以记忆为依据')
    highlight = result["highlight"]
    ambiguous = bool(result["uncertain"])
    correction = result["kind"] == "correction"
    invalid_follow_up = ambiguous if correction else ambiguous != bool(result["follow_up"])
    if (highlight not in text or bool(highlight) != correction
            or invalid_follow_up or (result["kind"] == "clear" and ambiguous)
            or (result["kind"] == "incomplete" and not ambiguous)):
        raise ModelError("模型的引文或澄清信息不一致，请重试")
    return dict(result, ambiguous=ambiguous, quote=text, follow_up_en="")


def express(text, context):
    result = request(tasks.EXPRESS, Expression, dict(text=text, context=context))
    options = result["options"]
    if ((options and not result["question"]) or len(options) == 1
            or "" in options or len(set(options)) != len(options)):
        raise ModelError("模型的澄清选项无效，请重试")
    return dict(result, needs_clarification=bool(result["question"]), quote=text)


def rewrite(text, meaning, style, context):
    data = dict(text=text, meaning=meaning, style=style, context=context)
    return request(tasks.REWRITE, Draft, data)["suggested_text"]
