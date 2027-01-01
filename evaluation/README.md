# Missing Context 评测集与实验说明（角色 C）

本目录存放 Missing Context 的语境推理、改写保真度、双档案记忆隔离评测集，以及面向语音模块（角色 D）的录音测试台词单。所有用例均基于公开学术语料与真实沟通误解原型脱敏构建，**不包含真实用户隐私或私人录音**。

## 一、数据来源与脱敏说明

| 来源类型 | 具体出处 | 覆盖痛点 |
| --- | --- | --- |
| 开源中文真实客服对话 | [`ygan/Chinese-Ambiguous-Reference`](https://github.com/ygan/Chinese-Ambiguous-Reference)（SIGDIAL 2024） | 指代/参数缺失、同词“不用了”在不同语境下的是否放行对照 |
| 开源英文间接回答语料 | [`google-research-datasets/circa`](https://github.com/google-research-datasets/circa)（EMNLP 2020, CC BY 4.0） | 有条件答应、非是也非否的间接回复、明确但无字面“是/有”的回答 |
| 听障沟通真实新闻原型（脱敏） | 虎嗅/知著网关于听障外卖骑手短信沟通误解报道原型 | 极简电报体/省主语导致的语气与行动误会、服务台数字口误更正 |
| 神经多样性社区真实讨论原型（脱敏） | Reddit `r/AutismTranslated`、`r/RedditForGrownups` | 间接修改要求、未回答核心问题的陈述、字面反问被误读为情绪顶撞 |
| 跨文化职场委婉表达参考 | Anglo-Dutch Translation Table & 团队协作原型 | 非母语语境下的“愿意尝试 vs 明确承诺”、英式礼貌搁置表达 |
| 配对清晰对照 | 由上述正例同场景改写 | 防止助手过度追问（`over_ask`）或把明确放行过度解读成潜台词 |

## 二、目录结构与评测指标

- `cases_text.json`：**32 条**文本语境理解与澄清用例，严格拆分为 `dev`（16 条，调优用）与 `heldout`（16 条，盲测用，不用于改提示词）。每个 split 内 `understand` 与 `express` 各 8 条，且**追问与不追问严格 1:1（各 4 条）**。
  - 核心指标：通过率、追问命中率、漏问（`missed_ask`）、多问（`over_ask`）、分类偏差（`kind_mismatch`）、更正高亮偏差（`highlight_mismatch`）、选项形态偏差（`options_mismatch`）、接口失败（`api_error`）、不当推断告警（`forbidden_warnings_count`，带简单否定前缀过滤，仍需人工复核）。
- `cases_rewrite.json`：**8 条**改写保真度用例（含 1 条 `meaning=null` 跳过保留原文测试）。
  - 核心指标：关键词组保真命中、禁用词越界/失真检测（例如把“我尽量”升级成“保证完成”，或把“保留周二原预约”改成“取消”）、跳过原样保留率。
- `cases_memory.json`：**8 条**双档案记忆对照与防误导用例（每条运行前调用 `/demo/reset` 重置隔离临时库）。
  - 核心指标：已授权联系人命中、当前明确表达覆盖历史习惯、跨联系人/陌生人/已撤回泄露数（`cross_contact_leak`，目标为 0）、撤回授权后读取 403 且重授权后为空列表的清除校验（`revocation_purge_pass`）。
- `speech_prompts.json`：提供给角色 D（`feature/speech-context`）的 **8 句 ASR 选型考题**与 **6 组同字不同停顿对照台词**（含 `pros_06` 明确确认反例）。
- `run_eval.py`：评测运行器，自动使用临时 SQLite 数据库隔离本地状态。
- `test_dataset.py`：数据集结构、1:1 平衡性与离线运行器自检单元测试。

## 三、常用命令

在仓库根目录执行：

```bash
# 1. 校验数据集完整性与离线运行器
python -m unittest evaluation.test_dataset

# 2. 跑离线规则基线（不调用外部模型，默认退出码 0）
python -m evaluation.run_eval --engine rules --suite all

# 3. 接入 OpenDev / OpenAI 兼容模型（配置 .env 后）跑 dev 集调优
python -m evaluation.run_eval --engine llm --suite text --split dev --verbose

# 4. 盲测 heldout 集并导出 JSON 报告
python -m evaluation.run_eval --engine llm --suite all --split heldout --out evaluation/report_llm.json

# 5. 如需在 CI 中遇未通过项返回非零退出码，可加 --strict
python -m evaluation.run_eval --engine llm --suite all --strict
```

## 四、给角色 D 的 `speech_prompts.json` 使用说明

1. **`asr_benchmark`（8 句）**：正常语速各录 1 遍，重点对比 Vosk / SenseVoice / faster-whisper 在易混数字（15/50、14/40）、否定词（“别删”）、超短句（“先不用了”）、口语迟疑词（“嗯”）与中英混杂句上的转写准确率和 `elapsed_ms`。
2. **`prosody_contrast_pairs`（6 组）**：每组录 **A 版（流畅无停顿）** 与 **B 版（在 `【停顿】` 处停顿 0.5–1.0 秒）**，文字保持一字不差，用于后续对比「纯文字 vs +停顿线索」。
3. **声学特征解读护栏**：仅将 `pause_available=true` 且无 `LOW_CONTRAST`/`LOW_LEVEL` 告警时的客观停顿位置作为待确认线索；不同说话人 `f0_hz` 基频差异大且 `intensity_median_db` 未校准，**严禁将绝对音高或音量当作情绪、态度或生气程度的依据**。
4. **相对音高怎么参考**：不同人的音高不能直接比，但可以和说话人自己比。完整规则见 `speech_prompts.json` 的 `relative_pitch`，其中 `model_instruction` 可在接入模型时直接使用。**目前只是规则约定，尚未接入 `/analyze`。**
   - **算法**：`delta_st = 12 × log2(本句 f0_hz.median ÷ 基线)`，单位为半音。基线取同一会话、同一说话人、同一设备下，之前至少 5 句有效录音的中位数。陌生人无法确认是同一人，不计算；基线只留在当前会话，不写入联系人档案。
   - **何时提示**：相差 3 个半音及以上才提示；达到 10 个半音时多半是倍频误差，丢弃；基线不足 5 句时按不可测处理。
   - **能做什么**：文字本身已有歧义时，提醒“这句的音高和对方前几句相比明显偏高（或偏低），可以回听确认”。
   - **不能做什么**：不推断情绪，不推翻明确表述，不看句内起伏幅度（普通话声调本身就会造成起伏），不单凭它判断疑问句。音量受麦克风距离影响，相对值也暂不使用。
   - **参数依据**：用 7 个 macOS 中文合成音色各读本文件的 14 句台词，共 98 句。不同音色的中位音高最多相差 15.9 个半音；同一音色的句子与自身其余句子相比，95% 在约 2.6 个半音以内。随机抽 5 句作基线时，约 6% 的句子会超过 3 个半音，3 句基线约 8%。[’t Hart（1981）](https://scilit.com/publications/c7d54f67ee6d5e24421f363bc1735878)也认为，超过 3 个半音的差别才在交流中起作用。合成音色不代表真人，接入前需用真人录音校准。

## 五、已知基线待协调项（联调 A / D）

1. **数字更正的复述确认**：`dev_u_03` 与 `ho_u_03` 要求保留最终编号并提供可选复述。后端接受 `kind=correction`、`uncertain=""` 且带 `follow_up` 的结果，网页仍将更正显示为明确。
2. **多模态与记忆尚未注入模型提示词**：当前 PR #1 中 `llm.understand(text, context)` 尚未传入 `pauses` 与 `memory`；接通后即可直接用 `cases_memory.json` 和 `speech_prompts.json` 录制的 A/B 音频做对照实验。
