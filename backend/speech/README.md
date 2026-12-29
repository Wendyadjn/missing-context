# D · 语音输入与声学证据

集成基线 PR #7（含 PR #6）。沿用 B 的 FastAPI 应用及原网页。**通过 `backend/speech/START.cmd` 启动，默认 SenseVoiceSmall 中文（CPU / INT8）**。未设置 `MC_SPEECH` 时，直接用原仓库 uvicorn 命令仍为 demo。默认使用本地规则，不发远程文本请求。若要沿用团队配置，运行 `python backend/speech/start_speech.py --team`；若启用文本服务，必须在本机确认，拒绝则退出。无须 API Key。不要将录音、个人标注和模型权重传入公共仓库。

## 依赖与模式

- 根目录启动器 `python run.py`：文字/演示。`python run.py --speech`：真实中文语音并尊重团队 LLM 配置。默认监听 127.0.0.1:8000。用 `--check` 只体检。
- 本地默认语音和 Docker 使用 `backend/speech/requirements.txt`。NumPy、ONNX Runtime、kaldi-native-fbank 用于 SenseVoice，PyAV 用于格式兼容，Parselmouth 用于音高/强度。只从校验后的 faster-whisper 1.2.1 发行文件取 Silero v6 ONNX 和许可证；不安装 Whisper 推理栈。离线可设置 `MC_VAD_MODEL` 指向匹配的 silero_vad_v6.onnx，SHA-256 见 acoustics.py。
- 可选：Whisper 只在选择时安装 faster-whisper，Vosk 只在选择时安装 vosk。评测才装 opencc-python-reimplemented。手动跑完整单测需补装 `python -m pip install opencc-python-reimplemented==0.1.7`。已有环境不会卸载旧依赖。无自动上传或外部模型回退。
- 参考：[SenseVoice](https://github.com/QwenAudio/SenseVoice/blob/main/model.py)、[Silero VAD](https://github.com/snakers4/silero-vad)、[faster-whisper VAD](https://github.com/SYSTRAN/faster-whisper/blob/v1.2.1/faster_whisper/vad.py)。VAD 固定短音频 16 kHz、512 样本步长、64 样本左上下文，0.50/0.35 双阈值。对照 20 条合成、9 条真人开发样本的原版时间轴；不代表真人集的标注准确率。

## 启动和验收

Windows x64，Python 3.11 或 3.12。完整解压仓库，关闭旧服务，双击 START.cmd。首次会在 `.venv/mc-speech` 安装依赖，下载约 242 MB 的 SenseVoice 权重及配套文件并核对 SHA-256。`check.wav` 自检字幕参考为“下午三点开会”。等 Uvicorn 启动后访问 http://127.0.0.1:8000 。按 Ctrl+C 退出。其他平台尚未验收。

可用 `MC_SPEECH=whisper`（另下载约 486 MB）切换到词级时间估计；`MC_SPEECH=vosk` 保留旧基线。网络受限时可将 `MC_SENSE_DIR` 指向含 model_quant.onnx、tokens.json、am.mvn 的本地目录，将 `MC_WHISPER_MODEL` 指向 CTranslate2 small 目录。`weights.json` 列出 ModelScope 来源及文件摘要；自备本地权重请自行核验。使用模型前请核对其使用条款。

B 现场验收：用麦克风录“不是十五号，是五十号”，检查否定、数字和时间轴。点击停顿时原网页前后各预留约 0.3 秒。改字幕再分析，确认发言编号不变。静音重录，检查不会把旧字幕当新识别。失败时旧网页可能保留原稿，请人工核对后再分析。

## 返回字段

`transcribe(data, hint='')` 接收 0.25–30 秒的短音频。`text` 是当前自动转写（仅 demo 使用 hint）；时间以解码后未裁剪录音开头为零点，单位秒。SenseVoice 返回整句字幕，`alignment=none` 时 `segments` 是无字的人声区间，不能作为逐词位置。Whisper 尝试 `alignment=word`，无可靠对齐时不分摊文字。`speech_regions`、`pauses`、`pause_available` 独立于识别文字。Silero VAD v6：阈值 0.5，最短人声 96 ms，最短静音 200 ms，padding 0；只报内部间隔 ≥250 ms。低音量、低对比度、未检出人声或 Silero 不可用时不列停顿。不可测不等于没有停顿。

`acoustic_features` 仅为观测：有效有声帧基频 P10/中位/P90 Hz，Praat 未校准强度中位 dB、人声总秒数。不可用为 null。不得用于直接判断情绪或意图。`quality_flags` 和 `status` 标记异常；`elapsed_ms` 是本地函数时间。会话保留 `speech_context`，校对后取消旧文字对齐和锚点，声学区间仍保留；仅经本次勾选的可靠间隔时长可以给文字模型，详见根 README。

## 同语料复测

在仓库根目录执行。每位说话人单独一目录，建议放在仓库外。按 `evaluation/speech_prompts.json` 录 `asr_01.wav` 至 `asr_08.wav`，另录 `pros_01_A.wav`、`pros_01_B.wav` 至 `pros_06_A.wav`、`pros_06_B.wav`。也接受 m4a、webm、ogg、mp3。不要重复编号。录音人如说错台词，需先校对并注明，不要把台词直接视作真实逐字稿。

```powershell
python backend/speech/start_speech.py --benchmark D:\recordings\S01
```

结果写到 `.venv/speech-results.json`，含逐条转写，换人前请另存或指定 `--out` 路径。每次各引擎先暖机；缺文件或引擎启动失败会报不完整。仅测 8 句时不要当作全套通过。启动后运行测试：`.\.venv\mc-speech\Scripts\python.exe -m unittest backend.speech.test_speech`。

## 开发对照记录（2026-12-29）

Microsoft Huihui 单音色合成，非真人留出。两引擎共用同一批输入，CPU 4 线程，含统一解码、Silero 和 Praat；每条一次，不含下载、暖机与网络。按参考台词而不是人工听写评分。NFKC、简繁归一、英文小写、独立 0–99 数字转中文、去标点空格后算 CER。数字与“不/没/别”只在参考含标记的句子上按序匹配；不是语义正确率。重点词是归一化后的子串命中。

|候选|CER|数字|否定|重点词|中位 ms|P95 ms|通过结构校验的词时间戳|
|---|---:|---:|---:|---:|---:|---:|---:|
|SenseVoiceSmall ONNX|3/91|5/5|5/5|17/19|216|256|0/8|
|faster-whisper small|4/91|5/5|5/5|17/19|3160.5|3721|8/8|

两者均漏掉 asr_07 的“嗯”和“我尽量”完整短语，都把 asr_04 的“旧”识别为“就”。同样 8 条在此前一轮 Whisper 为 6/91；小样本时延和误差不稳定。按本次测试优先选择 SenseVoice 做短句快速转写；需要词位置时用 Whisper。不要宣称普遍优于另一个模型。

直接用逗号合成会自然产生停顿，故另用相同左右半句裁掉首尾静音后拼接 80/700 ms 的受控间隔。6 组 A 均无 ≥250 ms 间隔，B 均有，共用一个 Silero 检测器，不是两次独立评估。真实停顿起止仍需 B/C 回听标注。`pros_06` 的明确取消不应被停顿推翻。

### 时间戳实例（合成 asr_01，非用户录音）

```json
{
  "text": "不是十五号是五十号",
  "alignment": "none",
  "segments": [
    {
      "start_s": 0.192,
      "end_s": 1.28,
      "text": ""
    },
    {
      "start_s": 1.76,
      "end_s": 2.592,
      "text": ""
    }
  ],
  "pauses": [
    {
      "start_s": 1.28,
      "end_s": 1.76
    }
  ],
  "pause_available": true
}
```

### 可选实验：CTC 激活帧

默认关闭。设置 `MC_SENSE_CTC=1` 后，ONNX 适配器尝试用独立 `token_anchors` 返回识别激活位置，`alignment=none`，不改 `segments`，不代表逐字发音起止或强制对齐。Silero 的 `speech_regions` 独立保留。29 条开发录音仅核对了文字一致性及时间结构，不代表定位准确率。

## 断网与评测故障

首次安装和模型获取需联网。提前启动并通过自检，再在同一台机器、同一目录断网试跑。已验证文件复用；中断保留 .part，若源不支持 Range 则重新下载。自备权重可用上述环境变量指向本地目录。备用 Vosk 也需提前联网预热：在 PowerShell 执行 `$env:MC_SPEECH="vosk"; python backend/speech/start_speech.py --check`。关闭窗口后环境变量不保留，实际使用前重新设置。不要把带私人录音的目录提交 Git。

评测选项 `--repeats 5` 交替运行；只准备 `--engines` 指定的引擎。检查 `complete`、`missing`、`status_counts`、`quality_degraded` 和 `gaps_unavailable`。缺文件、无效输入、模型执行失败、声学降级或停顿不可测会导致不完整，程序返回非零。仅成功识别的 ASR 样本进入 CER、重点词和时延，失败单列；无有效样本时为 null。转写错误与停顿不匹配仍是有效测量，不等于执行失败。比较前必须核对两边有效样本完全一致。P95 为最近秩，8 个样本时等于最大值。数字与否定仅比较标记，不代表理解正确。表格来自一次热启动复测，不是 SLA。
