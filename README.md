# Missing Context

A communication assistant designed to help people understand ambiguous speech and express what they mean. The first prototype focuses on Mandarin speech and Simplified Chinese text.

**Missing Context 是一款面向日常交流的双向沟通助手。** 听到一句拿不准的话，可以回听原声、查看上下文，找到值得追问的地方。准备回复时，可以先确认自己想表达的意思，再决定怎么说。

[Hackbridge × neXus AI Hackathon 2027](https://nexushk.tech/university) · Track 04 · Voice & Multimodal

> **项目状态**　已完成首版范围设计、模块分工与开源方案调研，并提供一个**可在本地运行的交互样例**（见[运行样例](#运行样例)）。样例中的语音转写与语义分析暂为模拟实现，停顿检测为真实测量；尚无用户实测结果。

## 一句“我尽量”能写进会议纪要吗？

> 甲：周五下班前能把报告发给客户吗？  
> 乙：嗯……我尽量。

如果把“周五前发出报告”直接写成已确认事项，双方可能会对交付时间产生不同预期。Missing Context 计划把这段对话拆成三个可以核对的部分。

| 用户看到的内容 | 示例 |
| --- | --- |
| 原话和声音线索 | 点按“嗯……我尽量”回听停顿前后的录音 |
| 已知与待确认的信息 | 乙表示愿意尝试，但没有明确承诺周五前完成。单凭停顿无法判断原因。 |
| 可以继续问的一句 | “那我先把周五记成目标日期，还是可以跟客户确认周五交付？” |

如果你是乙，也可以输入“我尽量”，选择“愿意试，但还不能保证”，再编辑建议草稿“我会争取周五前发出，目前还不能保证。”你可以保留原文、修改或复制，系统不会代发。

## 谁可以使用

- **非母语者**可以在中文讨论中核对委婉表达、间接请求与明确承诺之间的区别。
- **听障用户**可以查看并校对字幕。例如对方说“不是十五号，是五十号”，保留更正过程，方便确认取件号码。
- **希望获得沟通辅助的神经多样性用户**可以按需展开额外解释，把“这段也许可以再看看”转成具体问题，例如“这段需要在交稿前改完吗？”
- **其他用户**也可以在日常交流中检查简短消息是否容易引起误解。使用功能无需申报身份。

## 初赛原型

首版采用简体中文界面，先用普通话短录音和中文文本验证完整流程。用户可以现场录一句，也可以事后上传短音频或粘贴文字。

| 模块 | 计划实现 |
| --- | --- |
| 语音与字幕 | 录完一句后转写，支持回放、纠错和按时间定位。仅显示实际测得的声音线索。 |
| 理解对方 | 结合原话、最近几轮对话和可用的声音证据，区分明确信息与尚未确认的解释。 |
| 表达自己 | 当不同理解会改变下一步行动时，提出一个澄清问题。允许自填、跳过和保留原文。 |
| 个人与联系人记忆 | 两类档案分开检索。首版用模拟联系人验证授权、切换和撤回，当前明确表达优先于历史偏好。 |
| 会话复盘 | 逐条查看本次交流，回听相关片段，检查哪些安排仍待确认。 |

## 运行样例

```bash
pip install -r requirements.txt               # Python 3.6+
python -m uvicorn backend.app:app --port 8000 # 在仓库根目录运行
# 浏览器打开 http://localhost:8000 ，接口文档在 /docs
python -m tests.smoke_test                    # 接口验收测试
```

每个页面都有「一键体验」按钮：小组讨论（“嗯……我尽量”）、服务台取件（“不是十五号，是五十号”）、导师反馈（“这一段也许可以再看看”）、写回复（“我尽量”“不用了”“不到，人多，你下来”）。

| 样例中的部分 | 实现程度 |
| --- | --- |
| 录音、上传、字幕纠错、按片段回听 | 已实现。浏览器录音转为 16 kHz WAV 上传 |
| 句内停顿与说话区间 | **真实测量**（能量阈值），无法测量时不显示 |
| 语音转写 | 模拟：文字来自演示样例或用户校对。接入模型时替换 `transcriber._asr()` |
| 理解 / 澄清 / 改写 | 规则模拟，覆盖上述场景。接入语言模型后替换 `analyzer.py` 内部实现，字段不变 |
| 双档案记忆 | SQLite 实现。授权在服务端检查，撤回即清除；联系人为模拟数据 |
| 失败处理 | 超时或出错时保留原文并提供重试，不把失败显示为“没有歧义” |

### 目录与分工

```
frontend/                 网页（B）
backend/app.py            接口、会话与发言编号（B）
backend/ai/analyzer.py    理解、澄清、改写（A 调用，C 定规则与提示词）
backend/memory/store.py   个人与联系人记忆（A）
backend/speech/           解码、转写、停顿检测（D）
tests/smoke_test.py       接口验收
```

### 接口

| 接口 | 说明 |
| --- | --- |
| `POST /transcribe` | 表单 `audio`（WAV）、`session_id`、`hint`；返回 `turn_id`、`text`、`segments`、`pauses` |
| `POST /analyze` | `{mode: "understand" \| "express", session_id, turn_id, contact_id, text, context_text}` |
| `POST /rewrite` | `{session_id, turn_id, meaning, style}`；`meaning` 为 `null` 表示跳过并保留原文 |
| `GET/POST /preferences`、`DELETE /preferences/{id}` | 查看、保存、删除记忆 |
| `GET /contacts`、`POST /contacts/{id}/authorization` | 模拟联系人与授权开关 |
| `GET /session/{id}` | 本次会话逐条复盘 |

接收模式返回示例：

```json
{
  "quote": "嗯……我尽量。",
  "evidence": [{"turn_id": "t2", "type": "pause", "start_s": 0.4, "end_s": 1.1}],
  "explicit": "对方表示愿意尝试",
  "uncertain": "尚未明确承诺周五完成",
  "follow_up": "那我先把周五记成目标日期，还是可以确认周五一定完成？"
}
```

## 技术方案

1. **语音处理**　比较 [SenseVoice](https://github.com/QwenAudio/SenseVoice) 与 [faster-whisper](https://github.com/SYSTRAN/faster-whisper) 的普通话转写效果。用带时间戳的语音区间定位停顿。纯文字输入直接进入下一步。
2. **上下文与记忆**　Python 后端按当前用户、说话人和场景检索 SQLite 中已确认的偏好。未获授权的联系人仅使用当前对话。单次纠正默认不写入长期记忆。
3. **分析与澄清**　根据“理解对方”或“表达自己”选择提示词，调用语言模型返回结构化结果。服务端检查引文能否对应原文、时间点是否落在实际录音中。模型不可用时保留原文。
4. **用户确认**　网页分别呈现原话、可核查的线索和建议。用户决定是否改写、复制或单独保存偏好。

记忆审核流程参考 [AstrBot 自主学习插件](https://github.com/NickCharlie/astrbot_plugin_self_learning)，澄清问题的设计参考 [AskBeforeAnswer](https://github.com/chrisjcc/ask-before-answer) 和 [ClariQ](https://github.com/aliannejadi/ClariQ)。这些是设计参考，尚未确定最终依赖。

## 如何验证效果

| 想回答的问题 | 对照方式 | 观察指标 |
| --- | --- | --- |
| 声音线索有帮助吗？ | 固定转写和上下文，比较有无音频线索 | 理解正确数、缺乏依据的推断数 |
| 个人记忆有帮助吗？ | 用未参与记忆建立的新句子，对比启用和关闭记忆 | 原意保留率、错误套用他人偏好的次数 |
| 值得多问一句吗？ | 比较直接改写与先澄清再改写 | 接收方理解正确率、不必要的追问次数、额外耗时 |

如果一句话本来就没有确定答案，评测会检查系统能否保留不确定性。团队内部样本用于发现问题，目标用户的实际体验需要另行验证。

## 后续方向

语音和文字流程稳定后，再引入视频，对齐面部动作、说话片段和上下文，比较加入画面前后的效果。视线或表情不能单独证明一个人的意图。后续也会评估英语、粤语、连续字幕、语音回读，以及面向第三方应用和 AI Agent 的接口。
