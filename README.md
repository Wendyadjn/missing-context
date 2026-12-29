# Missing Context

A communication assistant designed to help people understand ambiguous speech and express what they mean. The first prototype focuses on Mandarin speech and Simplified Chinese text.

[Hackbridge × neXus AI Hackathon 2027](https://nexushk.tech/university) · Track 04 · Voice & Multimodal

## 项目说明

- **解决什么问题**　口语中的委婉表达和省略容易引起误解。例如“我尽量”表示愿意尝试，但可能被写成已经确认的交付承诺。项目面向非母语者、听障人士及其他有沟通辅助需求的用户。
- **怎么做**　用户可以回听原声、校对字幕并查看对话前文。遇到可能影响下一步行动的歧义时，助手给出可供选择的澄清问题，并让用户在复制前确认或编辑回复。
- **用了哪些技术**　浏览器负责录音和回听，FastAPI 串联本地语音处理、文字分析和 SQLite 偏好管理。已验证的组合是 Vosk 普通话转写、Silero 人声检测和 OpenDev 文字分析。
- **做到哪一步**　[本地网页](#运行样例)已通过真人录音、字幕校对、停顿回听和澄清联调。转写没有结果时可手填继续，分析超时后可保留原文重试。数字更正会突出最终编号，取件号等关键信息可选用一句复述来核对。

## 一句“我尽量”能写进会议纪要吗？

> 甲：周五下班前能把报告发给客户吗？  
> 乙：嗯……我尽量。

如果把“周五前发出报告”直接写成已确认事项，双方可能会对交付时间产生不同预期。Missing Context 把这段对话拆成三个可以核对的部分。

| 用户看到的内容 | 示例 |
| --- | --- |
| 原话和声音线索 | 录音后点按时间线上的停顿回听停顿前后的录音 |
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

| 模块 | 当前功能 |
| --- | --- |
| 语音与字幕 | 录完一句后转写，支持回放、纠错和按时间定位。仅显示实际测得的声音线索。 |
| 理解对方 | 根据校对后的文字和前文分析含义，网页另列可回听的停顿。 |
| 表达自己 | 当不同理解会改变下一步行动时，提出一个澄清问题。允许自填、跳过和保留原文。 |
| 个人与联系人记忆 | 两类偏好分开管理。首版用模拟联系人验证授权、切换和撤回，当前明确表达优先于历史偏好。 |
| 会话复盘 | 逐条查看本次交流，回听相关片段，检查哪些安排仍待确认。 |

## 运行样例

```bash
pip install -r requirements.txt               # 建议 Python 3.12
python -m uvicorn backend.app:app --port 8000 # 在仓库根目录运行
# 浏览器打开 http://localhost:8000 ，接口文档在 /docs
python -m tests.smoke_test                    # 另开终端，在默认语音模式下运行
```

“听懂对方”和“准备回复”提供一键文字样例。默认语音模式使用样例或手填字幕，录音停顿可通过能量法测量。默认文字分析使用本地规则。

### 启用本地普通话转写

使用 64 位 Python 3.11/3.12，运行 `python run.py --speech`（或 `start.bat --speech` / `bash start.sh --speech`），沿用团队文字模型配置。只测本地声学和规则可用 `python backend/speech/start_speech.py`。使用 `--speech --check` 自检后退出。不要同时启动两套后端。默认 SenseVoice + Silero + Parselmouth，具体见[运行说明](backend/speech/README.md)。无参数启动仍是手填字幕模式。

上传 `backend/speech/check.wav` 可检查转写。另录“周五下午三点，我尽量发给你”，在“三点”后停约一秒。核对字幕，点击橙色停顿回听，再分析是否保留了具体时间和“尽量”的不确定性。

### 可选语言模型

在仓库根目录将 `.env.example` 复制为 `.env`（已有则直接编辑）。以下三个模型字段留空时使用本地规则。接入兼容 Chat Completions 的服务时填写以下三项并重启后端。

- `MC_LLM_BASE_URL` 填 HTTPS 接口根地址，保留服务商指定的版本路径。程序会追加 `/chat/completions`。
- `MC_LLM_MODEL` 填账号实际可用的模型 ID。
- `MC_LLM_API_KEY` 填个人密钥，仅保存在本地。

模型接收当前文字和本会话同一联系人最近三条前文，改写时另发用户选择的意思和风格。未选联系人时共用同一组匿名上下文。默认不外发停顿或偏好。仅“听懂对方”支持下方单次授权。跳过改写不会请求模型。配置不全、请求失败或输出校验失败时接口返回 503。

#### 本次附加证据（只用于 /analyze 的 understand 模式）

- `share_pauses`、`share_memory` 为独立布尔值，默认 false。已配置文本模型时才显示两个选项，提交后即重置。服务端从本轮取数据，不信任前端提交的停顿、记忆或授权状态。只传有效 Silero 内部间隔编号与毫秒数，最多 8 条；原声、F0、强度和精确位置不发。
- 仅在联系人明确允许外部文本服务处理后，由运行者在 `.env` 设置 `MC_LLM_MEMORY_CONTACTS=demo-alex`（示例为模拟联系人，多个 ID 以逗号分隔），重启服务。仅保留本地授权、名单许可、单次勾选且命中当前短语的一条记录。只发匹配短语、用法与场景；不附联系人 ID、姓名或完整档案。无勾选、无匹配、撤回后均不发。名单不是法定授权管理或身份验证，演示只用虚构联系人。撤回需同时去掉配置中的 ID，外部模型已收到的内容无法靠本地删除撤回。
- 响应 `sent_evidence_ids` 为额外发送项，`evidence_ids` 为模型明确引用项；两者与本地 `memory_used` 提示不同。不接受未知/重复引用。当前明确表述优先，不得依据间隔判定情绪。日志与模型文本可能包含用户自己写入的敏感内容，请先脱敏。
- 测试 `python -m unittest tests.test_joint tests.test_llm` 模拟模型，不产生费用。不要用同一台对外共享的演示服务存储不同用户的真实联系人或私人资料。

`python -m tests.smoke_test` 验证本地规则，`python -m unittest tests.test_llm` 用模拟响应验证模型接口。两者均不消耗额度。

配置完成后运行 `python -m tests.live_eval`，默认发送 17 次真实请求。用 `--batch original` 单跑原始 8 条对话和 1 条改写，或用 `--batch additional` 单跑后续 8 条对话。两批都是回归样例。

每条显示预期、实际追问和供人工核对的输出。批次小结分别统计漏问、多问、接口失败（含输出校验失败）和分类偏差。单条失败后继续跑剩余样例。有自动判分偏差时退出码为 1，配置不完整时为 2。追问是否问到重点、改写是否保留原意需要人工核对。

### 一键启动与公开部署

- **本机一键启动**　Windows 双击 `start.bat`，macOS / Linux 运行 `sh start.sh`（等价于 `python run.py`）。首次会自动建 `.venv`、装依赖、自检后打开浏览器。默认不做自动语音识别；需要真实识别请用上文的语音模块启动方式。
- **Docker（默认带真实识别）**　`docker build -t missing-context .` 后 `docker run --rm -p 7860:7860 missing-context`。镜像内置 SenseVoiceSmall（CPU INT8，构建时下载约 242 MB 并校验 SHA-256）和 Silero 人声检测。只要轻量版可加 `--build-arg SPEECH_ENGINE=demo`，此时网页会明确标注“演示模式，不做自动识别”。
- **展示方式**　优先本机演示，浏览器麦克风需 localhost 或 HTTPS。Docker 为可选路径，初赛无需在本脚本中发布到第三方平台。
- **部署后自查**　打开 `/health`：`speech_engine` 为 `sensevoice` 且 `speech_ready` 为 `true`，说明服务启动时已用 `check.wav` 真实跑通一次识别；`false` 时 `speech_detail` 给出原因。网页顶部状态栏同步显示。

### 目录与分工

```
frontend/                 网页（B）
backend/app.py            接口、会话与发言编号（B）
backend/ai/analyzer.py    理解、澄清、改写（A 调用，C 定规则与提示词）
backend/ai/llm.py         模型请求与输出校验（A）
backend/prompts/tasks.py  三类任务的初版提示词（供 C 迭代）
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

1. **语音处理**　PyAV 统一解码。默认 SenseVoice 生成字幕，Silero 定位人声和停顿，Parselmouth 估计基频和未校准的强度。Whisper 与 Vosk 按需安装。
2. **上下文与记忆**　后端从会话中取前文。理解对方时，按授权联系人和短语查找 SQLite 偏好，在本地显示记忆提示。用户可保存偏好，也可撤回模拟联系人的授权。
3. **分析与澄清**　语言模型模式下，后端检查结构化输出和更正引文，停顿时间来自语音模块。明确更正可附带复述确认，仍显示为明确。缺少执行信息时，网页支持直接补填。

4. **用户确认**　网页分别呈现原话、可核查的线索和建议。用户决定是否改写、复制或单独保存偏好。

记忆审核流程参考 [AstrBot 自主学习插件](https://github.com/NickCharlie/astrbot_plugin_self_learning)，澄清问题的设计参考 [AskBeforeAnswer](https://github.com/chrisjcc/ask-before-answer) 和 [ClariQ](https://github.com/aliannejadi/ClariQ)。这些项目用于设计参考。

## 如何验证效果

[评测集与命令](evaluation/README.md)包含 32 条文本、8 条改写和 8 条记忆用例，另附录音台词。运行 `python -m evaluation.run_eval --engine rules --suite all` 可查看规则基线。将 `rules` 改成 `llm` 会调用配置好的模型并消耗额度。统计时分别查看漏问、多问和接口失败，人工核对问题是否问到重点。

以下对照实验用于后续用户研究。

| 想回答的问题 | 对照方式 | 观察指标 |
| --- | --- | --- |
| 声音线索有帮助吗？ | 固定转写和上下文，比较有无音频线索 | 理解正确数、缺乏依据的推断数 |
| 个人记忆有帮助吗？ | 用未参与记忆建立的新句子，对比启用和关闭记忆 | 原意保留率、错误套用他人偏好的次数 |
| 值得多问一句吗？ | 比较直接改写与先澄清再改写 | 接收方理解正确率、不必要的追问次数、额外耗时 |

如果一句话本来就没有确定答案，评测会检查系统能否保留不确定性。团队内部样本用于发现问题，目标用户的实际体验需要另行验证。

## 后续方向

语音和文字流程稳定后，再引入视频，对齐面部动作、说话片段和上下文，比较加入画面前后的效果。视线或表情不能单独证明一个人的意图。后续也会评估英语、粤语、连续字幕，以及面向第三方应用和 AI Agent 的接口。
