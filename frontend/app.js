/* Missing Context 前端（组员 B）。纯原生 JS，无需构建。 */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

function initSessionId(forceNew = false) {
  const key = "mc_session_id";
  if (!forceNew) {
    try {
      const saved = sessionStorage.getItem(key);
      if (saved) return saved;
    } catch {}
  }
  const next = "s-" + Math.random().toString(36).slice(2, 8);
  try { sessionStorage.setItem(key, next); } catch {}
  return next;
}

const SCENE_OPTIONS = ["全部场景", "组会", "日常", "工作协作", "服务沟通"];
const sceneSelectHtml = (defaultScene = "全部场景") =>
  `<select name="scene" aria-label="适用场景">${SCENE_OPTIONS.map(s =>
    `<option value="${esc(s)}"${s === defaultScene ? " selected" : ""}>${esc(s)}</option>`).join("")}</select>`;

const state = {
  sessionId: initSessionId(),
  uTurn: null,          // 当前“听懂对方”的发言编号
  uText: "",            // 上次分析“听懂对方”时提交的文字（判断是否换了一句新话）
  eTurn: null,          // 当前“准备回复”的发言编号
  eText: "",            // 上次检查“准备回复”时提交的草稿（同一草稿重复检查时复用发言编号）
  analyzedContact: null,// 上一次“听懂对方”分析时的联系人
  hint: "",             // 演示样例的标准文字（模拟转写用）
  audio: {},            // turn_id -> {url, duration, pauses, segments, isWav}
  contacts: [],
  expandDetails: false, // 是否默认展开判断依据（与“我的档案·显示偏好”联动）
};

/* ---------------- 通用工具 ---------------- */
function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("show"), 2200);
}

async function api(path, { method = "GET", body, form, timeout = 8000 } = {}) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeout);
  try {
    const res = await fetch(path, {
      method, signal: ctrl.signal,
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : form,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || ("请求失败（" + res.status + "）"));
    return data;
  } catch (e) {
    if (e.name === "AbortError") throw new Error("服务超时");
    throw e;
  } finally { clearTimeout(timer); }
}

function speak(text) {
  if (!("speechSynthesis" in window)) return toast("当前浏览器不支持朗读");
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text);
  u.lang = /[\u4e00-\u9fff]/.test(text) ? "zh-CN" : "en-US";
  speechSynthesis.speak(u);
}

async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast("已复制，可以自己粘贴发送"); }
  catch { toast("复制失败，请手动选中文字复制"); }
}

const U_EMPTY_HTML = `<div class="card studio-empty">
  <h2><span class="num">02</span> 对话解读</h2>
  <p class="muted">点选左侧「一键体验」、现场录一句或直接输入文字，再点 <strong>「分析原话 →」</strong>，这里会拆分出已明确事实、待确认信息、可回听的声音停顿与追问建议。</p>
</div>`;

function resetUnderstandResult() {
  $("#u-result").innerHTML = U_EMPTY_HTML;
}

function formatQuoteHtml(quote, highlight) {
  const q = String(quote ?? "");
  const h = String(highlight ?? "").trim();
  if (!h || !q.includes(h)) return `“${esc(q)}”`;
  const idx = q.indexOf(h);
  return `“${esc(q.slice(0, idx))}<mark>${esc(h)}</mark>${esc(q.slice(idx + h.length))}”`;
}

/* ---------------- Studio Live 实时声学频谱与字号缩放 ---------------- */
const IDLE_WAVE = [
  86,82,69,48,46,20,6,6,6,6,6,29,68,73,67,56,60,58,59,59,37,35,80,94,92,84,76,64,
  62,62,59,14,21,80,77,61,54,66,74,79,81,81,51,49,19,6,6,6,6,6,6,14,79,83,82,55,
  21,55,66,67,66,62,80,94,91,76,58,52,11,76,96,91,83,27,75,90,78,64,68,70,56,53,49,17
];
let ctxAudio = null, meter = null, playerNode = null, micNode = null, fontScale = 0;
const samplesBuf = new Float32Array(2048), freqBuf = new Float32Array(1024), barLevels = new Float32Array(220);

function connectSound() {
  try {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return Promise.resolve();
    if (!ctxAudio) {
      ctxAudio = new AC();
      meter = ctxAudio.createAnalyser();
      meter.fftSize = 2048;
      meter.smoothingTimeConstant = 0.55;
      playerNode = ctxAudio.createMediaElementSource(player);
      playerNode.connect(ctxAudio.destination);
      playerNode.connect(meter);
    }
    return ctxAudio.state === "suspended" ? ctxAudio.resume() : Promise.resolve();
  } catch {
    return Promise.resolve();
  }
}

$("#size").addEventListener("click", () => {
  fontScale = (fontScale + 1) % 3;
  document.body.style.fontSize = ["16.5px", "18.5px", "20.5px"][fontScale];
  toast(["标准字号", "大字号", "特大字号"][fontScale]);
});

$$(".steps li[data-goto]").forEach(li => {
  li.addEventListener("click", () => showTab(li.dataset.goto));
});

const player = new Audio();
function playRange(turnId, start, end) {
  const a = state.audio[turnId];
  if (!a) return toast("这句话没有录音");
  const from = Math.max(0, start - 0.3), to = end + 0.3;
  const go = () => {
    player.onloadedmetadata = null;
    player.currentTime = from;
    connectSound().finally(() => player.play());
  };
  if (player.src === a.url && player.readyState >= 1) go();
  else { player.onloadedmetadata = go; player.src = a.url; }
  clearTimeout(player._h);
  player._h = setTimeout(() => player.pause(), (to - from) * 1000);
}

/* ---------------- 选项卡（含键盘左右方向键无障碍切换） ---------------- */
const tabButtons = $$(".tabs button[role='tab']");
tabButtons.forEach((b, idx) => {
  b.addEventListener("click", () => showTab(b.dataset.tab));
  b.addEventListener("keydown", e => {
    let next = -1;
    if (e.key === "ArrowRight") next = (idx + 1) % tabButtons.length;
    else if (e.key === "ArrowLeft") next = (idx - 1 + tabButtons.length) % tabButtons.length;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = tabButtons.length - 1;
    if (next >= 0) {
      e.preventDefault();
      tabButtons[next].focus();
      showTab(tabButtons[next].dataset.tab);
    }
  });
});
function showTab(name) {
  tabButtons.forEach(b => {
    const active = b.dataset.tab === name;
    b.setAttribute("aria-selected", active);
    b.tabIndex = active ? 0 : -1;
  });
  $$("main > section").forEach(s => s.hidden = s.id !== "tab-" + name);
  if (name === "memory") loadMemory();
  if (name === "review") loadReview();
}

/* ---------------- 联系人与本人偏好同步 ---------------- */
async function syncSelfPreferences() {
  try {
    const { items } = await api("/preferences?subject=self");
    const stylePref = items.find(p => p.phrase.trim() === "表达风格");
    if (stylePref) {
      const m = stylePref.meaning;
      if (m.includes("委婉") || m.includes("礼貌")) $("#style").value = "polite";
      else if (m.includes("简洁")) $("#style").value = "concise";
      else if (m.includes("直接")) $("#style").value = "direct";
    }
    const detailPref = items.find(p => p.phrase.trim() === "显示偏好");
    if (detailPref) {
      const expanded = detailPref.meaning.includes("自动展开") || (detailPref.meaning.includes("展开") && !detailPref.meaning.includes("简短"));
      state.expandDetails = expanded;
      $("#detail-mode").value = expanded ? "expanded" : "brief";
    }
  } catch {}
}

$("#detail-mode").addEventListener("change", () => {
  state.expandDetails = $("#detail-mode").value === "expanded";
  $$("main details").forEach(d => { d.open = state.expandDetails; });
  toast(state.expandDetails ? "已设为自动展开判断依据" : "已设为只看简短结论（可按需点开依据）");
});

function resetSharing() {
  const item=state.contacts.find(x=>x.contact_id===$("#contact").value);
  const audio=state.audio[state.uTurn];
  $("#share-memory").checked=$("#share-pauses").checked=false;
  $("#share-memory").disabled=!item?.external_memory_allowed;
  $("#share-pauses").disabled=!audio?.canShare;
}
$("#contact").addEventListener("change", () => {
  detachRecording("已切换联系人，请重新录音或校对文字。");
  state.eTurn=null;
  if (state.analyzedContact && state.analyzedContact !== $("#contact").value && !$("#u-result .studio-empty")) {
    toast("已切换交流对象，点「分析原话 →」可按新对象重新分析");
  }
});
async function loadContacts() {
  const { items } = await api("/contacts");
  state.contacts = items;
  const sel = $("#contact"), cur = sel.value || "demo-alex";
  sel.innerHTML = items.map(c =>
    `<option value="${esc(c.contact_id)}">${esc(c.name)}（${c.authorized ? "已授权" : "未授权"}）</option>`).join("")
    + `<option value="stranger">陌生人</option>`;
  sel.value = cur;
  resetSharing();
}
const contactName = () => (state.contacts.find(c => c.contact_id === $("#contact").value) || {}).name || "陌生人";

/* ---------------- 听懂对方：样例 ---------------- */
const U_EXAMPLES = {
  group:  { ctx: "周五下班前能把报告发给客户吗？", text: "嗯……我尽量。", contact: "demo-alex" },
  english:{ ctx: "Can you guarantee Friday?", text: "We can try.", contact: "demo-alex" },
  pickup: { ctx: "我来取 15 号的快递。", text: "不是十五号，是五十号。", contact: "stranger" },
  mentor: { ctx: "这是我论文的第二章。", text: "这一段也许可以再看看。", contact: "demo-bella" },
  clear:  { ctx: "明天的会几点开始？", text: "明天上午十点，在三楼会议室。", contact: "stranger" },
};
$$("[data-u]").forEach(b => b.addEventListener("click", () => {
  const ex = U_EXAMPLES[b.dataset.u];
  $("#u-context").value = ex.ctx; $("#u-text").value = ex.text; $("#contact").value = ex.contact;
  state.hint = ex.text; state.uTurn = null; state.uText = ""; resetSharing();
  $("#audio-box").hidden = true; resetUnderstandResult();
  $("#rec-status").textContent = "已填入样例。也可以按住 ● 把这句话读一遍，体验真实的频谱与停顿检测。";
}));
$("#u-text").addEventListener("input", () => {
  state.hint = ""; resetSharing();
  // 清空字幕视为要分析新的一句：解除与上一段录音的绑定，避免旧停顿被当成新句子的证据
  if (!$("#u-text").value.trim() && state.uTurn && state.audio[state.uTurn]) {
    detachRecording("字幕已清空：接下来输入的内容会作为新的一句分析，不再绑定刚才的录音。");
  }
});

function detachRecording(msg) {
  state.uTurn = null; state.uText = ""; resetSharing();
  $("#audio-box").hidden = true;
  $("#u-download").hidden = true;
  $("#u-timeline").innerHTML = "";
  $("#u-notes").textContent = "";
  if (msg) $("#rec-status").textContent = msg;
}
$("#u-detach")?.addEventListener("click", () => {
  detachRecording("已解除录音绑定：现在输入的文字会作为新的一句分析（不带声音证据）。");
  $("#u-text").focus();
});

/* ---------------- 录音 / 上传 ---------------- */
let recorder = null, chunks = [];
// 打开麦克风是异步的（首次还会弹出授权框）。若用户在麦克风就绪前已经松手，
// 就不能再开始录音，否则录音会一直开着停不下来。
let recStarting = false, releasedWhileStarting = false;
async function startRec() {
  if (recorder || recStarting) return;
  recStarting = true; releasedWhileStarting = false;
  player.pause();
  try {
    await connectSound();
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    if (releasedWhileStarting) {
      stream.getTracks().forEach(t => t.stop());
      $("#rec-status").textContent = "麦克风已就绪，请重新按住 ● 说话，说完再松开。";
      return;
    }
    if (ctxAudio && meter) {
      try { micNode = ctxAudio.createMediaStreamSource(stream); micNode.connect(meter); } catch {}
    }
    recorder = new MediaRecorder(stream); chunks = [];
    recorder.ondataavailable = e => chunks.push(e.data);
    recorder.onstop = () => {
      try { micNode?.disconnect(); } catch {}
      micNode = null;
      stream.getTracks().forEach(t => t.stop());
      handleAudio(new Blob(chunks));
      recorder = null;
    };
    recorder.start();
    $("#rec-btn").classList.add("on"); $("#rec-btn").textContent = "■ 正在听…松开结束";
  } catch (e) {
    try { micNode?.disconnect(); } catch {}
    micNode = null;
    toast("无法打开麦克风：" + e.message);
  } finally {
    recStarting = false;
  }
}
function stopRec() {
  if (recStarting) { releasedWhileStarting = true; return; }
  if (!recorder || recorder.state !== "recording") return;
  recorder.stop();
  $("#rec-btn").classList.remove("on"); $("#rec-btn").textContent = "● 按住说话";
}
const rb = $("#rec-btn");
rb.addEventListener("pointerdown", e => { e.preventDefault(); startRec(); });
["pointerup", "pointerleave", "pointercancel"].forEach(ev => rb.addEventListener(ev, stopRec));
rb.addEventListener("keydown", e => {
  if (e.key === "Enter" || e.key === " ") {
    e.preventDefault();
    if (e.repeat) return; // 防止长按空格/回车触发浏览器连发导致反复开关麦克风
    (recorder || recStarting) ? stopRec() : startRec();
  }
});
$("#upload").addEventListener("change", e => { if (e.target.files[0]) handleAudio(e.target.files[0]); e.target.value = ""; });

async function toWav(blob) {   // 浏览器录音（webm）统一转成 16k 单声道 WAV 再上传
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  const buf = await ctx.decodeAudioData(await blob.arrayBuffer());
  ctx.close();
  const len = buf.length, sr = buf.sampleRate, mono = new Float32Array(len);
  for (let c = 0; c < buf.numberOfChannels; c++) {
    const d = buf.getChannelData(c); for (let i = 0; i < len; i++) mono[i] += d[i] / buf.numberOfChannels;
  }
  const target = 16000, ratio = sr / target, n = Math.floor(len / ratio), pcm = new Int16Array(n);
  for (let i = 0; i < n; i++) { const s = Math.max(-1, Math.min(1, mono[Math.floor(i * ratio)])); pcm[i] = s < 0 ? s * 0x8000 : s * 0x7fff; }
  const ab = new ArrayBuffer(44 + n * 2), v = new DataView(ab);
  const w = (o, s) => [...s].forEach((ch, i) => v.setUint8(o + i, ch.charCodeAt(0)));
  w(0, "RIFF"); v.setUint32(4, 36 + n * 2, true); w(8, "WAVE"); w(12, "fmt "); v.setUint32(16, 16, true);
  v.setUint16(20, 1, true); v.setUint16(22, 1, true); v.setUint32(24, target, true); v.setUint32(28, target * 2, true);
  v.setUint16(32, 2, true); v.setUint16(34, 16, true); w(36, "data"); v.setUint32(40, n * 2, true);
  new Int16Array(ab, 44).set(pcm);
  return { wav: new Blob([ab], { type: "audio/wav" }), duration: len / sr };
}

async function handleAudio(blob) {
  detachRecording();
  const recordedContact = $("#contact").value;
  const st = $("#rec-status");
  st.innerHTML = '<span class="spinner"></span> 正在转写…';
  try {
    let uploadBlob = blob, filename = blob.name || "speech.webm", localDuration = 0, isWav = false;
    try {
      const converted = await toWav(blob);
      uploadBlob = converted.wav;
      filename = "speech.wav";
      localDuration = converted.duration;
      isWav = true;
    } catch {
      // 浏览器端无法直接解码的音频容器，回退交给后端解码器处理
    }
    const form = new FormData();
    form.append("audio", uploadBlob, filename);
    form.append("session_id", state.sessionId);
    form.append("contact_id", recordedContact);
    form.append("hint", state.hint || $("#u-text").value.trim());
    const r = await api("/transcribe", { method: "POST", form, timeout: 25000 });
    if (recordedContact !== $("#contact").value) return;
    const notesText = (r.notes || []).join(" ");

    // 静音、未检测到人声或音频无效时：清空上一轮残留的时间轴与旧 turn，避免新旧录音串台
    if (r.silent || !r.turn_id || ["invalid", "silent", "no_speech"].includes(r.status)) {
      state.uTurn = null;
      $("#audio-box").hidden = true;
      $("#u-download").hidden = true;
      $("#u-timeline").innerHTML = "";
      $("#u-notes").textContent = "";
      st.textContent = "😶 " + (notesText || "未检测到清晰人声。") + " 可以再录一次，或直接输入文字。";
      return;
    }

    const duration = r.duration_s || localDuration || 0;
    const blobUrl = URL.createObjectURL(uploadBlob);
    state.uTurn = r.turn_id;
    state.uText = r.text || "";
    state.audio[r.turn_id] = {
      canShare: r.status === "ok" && r.vad_engine === "silero_v6" && r.pause_available && r.pauses?.length > 0,
      url: blobUrl,
      duration,
      pauses: r.pauses || [],
      segments: r.segments || [],
      isWav,
    };
    resetSharing();
    const dl = $("#u-download");
    dl.href = blobUrl;
    dl.download = isWav ? `mc-${r.turn_id}.wav` : filename;
    dl.hidden = false;
    resetUnderstandResult(); // 新录音尚未分析，重置右侧解读面板
    renderTimeline(r.turn_id);
    $("#u-notes").textContent = notesText ? " " + notesText : "";

    const pauseSummary = r.pause_available === false
      ? "当前环境停顿不可测"
      : `测到 ${(r.pauses || []).length} 处停顿`;

    if (r.status === "demo") {
      // 演示模式没有做语音识别：绝不把输入框/样例里的文字说成“识别结果”
      st.textContent = `ℹ️ 演示模式：录到 ${duration.toFixed(1)} 秒，${pauseSummary}。当前服务没有开启自动语音识别，下方文字不是识别结果，请按你刚才说的内容核对或填写。`;
      if (!$("#u-text").value.trim()) $("#u-text").focus();
    } else if (r.text) {
      $("#u-text").value = r.text;
      st.textContent = `✅ 已自动识别（${r.engine || "本地模型"}）：录到 ${duration.toFixed(1)} 秒，${pauseSummary}。字幕不对可以直接改。`;
    } else if (r.status === "asr_failed") {
      // 真语音识别失败时：若输入框里只是刚才点过的预设样例，先清掉以免旧样例冒充识别结果
      if (state.hint && $("#u-text").value.trim() === state.hint) $("#u-text").value = "";
      state.hint = "";
      $("#u-text").placeholder = "自动识别未成功，请在这里手动输入刚才说的话";
      const hasDraft = Boolean($("#u-text").value.trim());
      st.textContent = `⚠️ 录到 ${duration.toFixed(1)} 秒（${pauseSummary}），但自动转写未生成新字幕。${hasDraft ? "请核对或替换下方原有文字" : "请在下方手动输入原话"}后再分析。`;
      $("#u-text").focus();
    } else {
      $("#u-text").placeholder = "未生成字幕，请在这里输入刚才说的话";
      st.textContent = `✅ 录到 ${duration.toFixed(1)} 秒，${pauseSummary}。请在下方填写或校对原话后再分析。`;
    }
  } catch (e) {
    st.textContent = "❌ 转写失败：" + e.message + "。你仍然可以直接输入文字。";
  }
}

function renderTimeline(turnId) {
  const a = state.audio[turnId], tl = $("#u-timeline"), D = a.duration || 1;
  const pct = x => Math.min(100, Math.max(0, x / D * 100)).toFixed(2) + "%";
  const segs = a.segments.length ? a.segments : [{ start_s: 0, end_s: D, text: "整段录音（点击回听）" }];
  tl.innerHTML =
    segs.map(s => `<button class="seg" style="left:${pct(s.start_s)};width:${pct(Math.max(0.02 * D, s.end_s - s.start_s))}"
       title="${esc(s.text || "说话片段（点击回听）")}" aria-label="回听 ${s.start_s} 到 ${s.end_s} 秒"
       data-s="${s.start_s}" data-e="${s.end_s}"></button>`).join("") +
    a.pauses.map(p => `<button class="pause" style="left:${pct(p.start_s)};width:${pct(Math.max(0.015 * D, p.end_s - p.start_s))}"
       title="停顿 ${(p.end_s - p.start_s).toFixed(1)} 秒（点击回听）" aria-label="回听停顿 ${p.start_s} 秒"
       data-s="${p.start_s}" data-e="${p.end_s}"></button>`).join("");
  $$("button", tl).forEach(b => b.addEventListener("click", () => playRange(turnId, +b.dataset.s, +b.dataset.e)));
  $("#audio-box").hidden = false;
}

/* ---------------- 听懂对方：分析 ---------------- */
$("#u-analyze").addEventListener("click", analyzeUnderstand);
async function analyzeUnderstand() {
  const text = $("#u-text").value.trim(), box = $("#u-result");
  if (!text) return toast("先输入或录一句话");
  box.innerHTML = '<div class="card"><span class="spinner"></span> 正在分析…</div>';
  // 有录音的发言：改字幕视为校对，继续沿用同一条发言（保留声音证据）。
  // 纯文字发言：文字变了就是新的一句，新建发言，不覆盖复盘里的上一句。
  const hasAudio = Boolean(state.uTurn && state.audio[state.uTurn]);
  const requestContact = $("#contact").value;
  const extra = !$("#share-extra").hidden;
  const share_pauses = extra && $("#share-pauses").checked && !$("#share-pauses").disabled;
  const share_memory = extra && $("#share-memory").checked && !$("#share-memory").disabled;
  resetSharing();
  const reuseTurn = state.uTurn && (hasAudio || text === state.uText) ? state.uTurn : null;
  try {
    const r = await api("/analyze", { method: "POST", timeout: 20000, body: {
      mode: "understand", session_id: state.sessionId, turn_id: reuseTurn, share_pauses, share_memory,
      contact_id: $("#contact").value, text, context_text: $("#u-context").value,
      simulate_failure: $("#fail-toggle").checked } });
    if (requestContact !== $("#contact").value) return;
    state.uTurn = r.turn_id;
    state.uText = text;
    renderUnderstand(r);
  } catch (e) {
    box.innerHTML = `<div class="card"><div class="box err"><h3>⚠️ 分析失败：${esc(e.message)}</h3>
      <p>这<strong>不代表</strong>这句话没有歧义。你的原话已保留，可以重试，或者自己判断后手动回复。</p>
      <div class="btns"><button id="u-retry">🔁 重试</button></div></div></div>`;
    $("#u-retry").onclick = analyzeUnderstand;
  }
}

function renderUnderstand(r) {
  const c = $("#contact").value, contact = state.contacts.find(x => x.contact_id === c);
  state.analyzedContact = c;
  const canRemember = contact && contact.authorized && r.ambiguous && !r.memory_used;
  const clearHint = r.kind === "correction"
    ? "对方已当场更正，关键数字或编号仍建议核对字幕或复述确认"
    : "可以放心按字面意思理解";
  let html = `<div class="card"><h2><span class="num">02</span> 对话解读</h2>
    <div class="quote">${formatQuoteHtml(r.quote, r.highlight)}</div>`;
  if (r.highlight) html += `<p>最终结果：<span class="big">${esc(r.highlight)}</span></p>`;
  html += `<div class="grid">
      <div class="box ok"><h3>✅ 明确的</h3><p>${esc(r.explicit)}</p></div>
      <div class="box ${r.uncertain ? "warn" : "ok"}"><h3>${r.uncertain ? "❓ 还不确定的" : "👍 没有待确认的"}</h3>
        <p>${esc(r.uncertain || clearHint)}</p></div></div>`;
  if (r.memory_note) html += `<div class="box mem"><h3>📒 记忆提示</h3><p>${esc(r.memory_note)}</p></div>`;
  if (r.follow_up) html += `<div class="box ask"><h3>💬 ${r.kind === "correction" && !r.ambiguous ? "可选：复述确认" : "可以这样问对方"}</h3>
      <p class="ask-text">${esc(r.follow_up)}</p>
      ${r.follow_up_en ? `<p class="muted">${esc(r.follow_up_en)}</p>` : ""}
      <div class="btns">
        <button data-act="to-reply">✍️ 带入回复框</button>
        <button data-act="speak">🔊 朗读给对方听</button>
        <button data-act="copy">📋 复制</button>
        ${r.follow_up_en ? '<button data-act="copy-en">📋 复制英文</button>' : ""}
      </div></div>`;
  html += `<details${state.expandDetails ? " open" : ""}><summary>为什么这样判断？（依据）</summary><p>${esc(r.why)}</p>
      ${r.evidence.length ? "<p>声音证据：" + r.evidence.map(ev =>
        `<button class="chip" data-s="${ev.start_s}" data-e="${ev.end_s}" data-t="${esc(ev.turn_id)}">▶ ${ev.start_s}–${ev.end_s} 秒 · ${esc(ev.label)}</button>`).join("") + "</p>"
        : '<p class="muted">本句没有录音，只根据文字和前后文判断（纯文字也能用）。</p>'}
    </details>`;
  if (canRemember) html += `<div id="remember-wrap" style="margin-top:.8em">
      <p class="small muted" style="margin:0">${esc(contact.name)} 当面确认过这句话的意思？
        <button data-act="open-remember">📒 记到 ${esc(contact.name)} 的档案</button></p>
      <form id="remember-form" class="remember-box" hidden>
        <div class="small muted">只保存<strong>经 ${esc(contact.name)} 本人当面确认过</strong>的用法（未经确认的猜测请勿保存）：</div>
        <div class="row-fields">
          <input name="phrase" value="${esc(r.quote.replace(/[。.!！]+$/, ""))}" placeholder="短语" required aria-label="要记住的短语">
          <input name="meaning" placeholder="${esc(contact.name)} 确认过的真实意思是…" required aria-label="对方确认的含义">
          ${sceneSelectHtml("组会")}
          <button type="submit" class="primary">保存</button>
          <button type="button" data-act="cancel-remember" class="ghost">取消</button>
        </div>
      </form>
    </div>`;
  html += "</div>";
  if (r.sent_evidence_ids?.length) html += `<p class="small muted">本轮额外发送：${esc(r.sent_evidence_ids.join('、'))}；模型引用：${esc(r.evidence_ids?.join('、') || '无')}（p 为停顿，m 为记忆）</p>`;
  const box = $("#u-result"); box.innerHTML = html;

  const q = r.follow_up;
  const rForm = $("#remember-form", box);
  if (rForm) {
    rForm.onsubmit = async ev => {
      ev.preventDefault();
      const phrase = rForm.phrase.value.trim(), meaning = rForm.meaning.value.trim(), scene = rForm.scene.value;
      if (!phrase || !meaning) return toast("请填写短语和对方确认的含义");
      try {
        await api("/preferences", { method: "POST", body: { subject: c, phrase, meaning, scene } });
        toast(`已保存到 ${contact.name} 的档案（场景：${scene}）`);
        $("#remember-wrap", box).innerHTML = `<p class="small muted">✅ 已记入 ${esc(contact.name)} 的档案：「${esc(phrase)}」→ ${esc(meaning)}（${esc(scene)}）</p>`;
      } catch (err) { toast(err.message); }
    };
  }
  box.onclick = e => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.s) return playRange(b.dataset.t, +b.dataset.s, +b.dataset.e);
    const act = b.dataset.act;
    if (act === "to-reply") { $("#e-text").value = q; $("#e-context").value = r.quote; showTab("express"); toast("已带入回复框"); }
    if (act === "speak") speak(q);
    if (act === "copy") copy(q);
    if (act === "copy-en") copy(r.follow_up_en);
    if (act === "open-remember" && rForm) { rForm.hidden = false; rForm.meaning.focus(); }
    if (act === "cancel-remember" && rForm) { rForm.hidden = true; }
  };
}

/* ---------------- 准备回复 ---------------- */
const E_EXAMPLES = {
  try:      { ctx: "周五下班前能把报告发给客户吗？", text: "我尽量。" },
  appt:     { ctx: "需要帮您把预约改到下周吗？", text: "不用了。" },
  rider:    { ctx: "", text: "不到，人多，你下来" },
  whatever: { ctx: "周末想去哪里吃饭？", text: "随便" },
};
$$("[data-e]").forEach(b => b.addEventListener("click", () => {
  const ex = E_EXAMPLES[b.dataset.e];
  $("#e-context").value = ex.ctx; $("#e-text").value = ex.text; $("#e-result").innerHTML = "";
  state.eTurn = null; state.eText = "";
}));
$("#e-check").addEventListener("click", checkExpress);

async function checkExpress() {
  const text = $("#e-text").value.trim(), box = $("#e-result");
  if (!text) return toast("先写一句草稿");
  box.innerHTML = '<div class="card"><span class="spinner"></span> 正在检查…</div>';
  try {
    const r = await api("/analyze", { method: "POST", timeout: 20000, body: {
      mode: "express", session_id: state.sessionId, contact_id: $("#contact").value,
      // 同一句草稿重复检查时沿用原发言编号，避免复盘里出现重复记录
      turn_id: state.eTurn && state.eText === text ? state.eTurn : null,
      text, context_text: $("#e-context").value, simulate_failure: $("#fail-toggle").checked } });
    state.eTurn = r.turn_id;
    state.eText = text;
    if (!r.needs_clarification) return renderDraft(text, text, "👍 " + r.why, r.memory_note);
    box.innerHTML = `<div class="card"><h2>🤔 先确认一下你的意思</h2>
      <div class="quote">“${esc(r.quote)}”</div>
      ${r.memory_note ? `<div class="box mem" style="margin-bottom:.8em"><h3>📒 我的档案提示</h3><p>${esc(r.memory_note)}</p></div>` : ""}
      <p class="ask-text">${esc(r.question)}</p>
      <div class="options">${r.options.map(o => `<button data-m="${esc(o)}">${esc(o)}</button>`).join("")}</div>
      <div class="self-fill"><input id="e-own" placeholder="${r.options.length ? "都不是？自己说说你想表达什么" : "填写需要补充的信息"}"><button id="e-own-btn">✏️ 用我的说法</button></div>
      <p><button class="ghost" id="e-skip">⏭ 跳过，保留原文</button></p>
      <details${state.expandDetails ? " open" : ""}><summary>为什么先问这一句？（依据）</summary><p class="small muted">${esc(r.why)}</p></details></div>`;
    $$("[data-m]", box).forEach(b => b.onclick = () => doRewrite(b.dataset.m, r.memory_note));
    $("#e-own-btn").onclick = () => { const v = $("#e-own").value.trim(); v ? doRewrite(v, r.memory_note) : toast("先写下你的意思"); };
    $("#e-skip").onclick = () => doRewrite(null, r.memory_note);
  } catch (e) {
    box.innerHTML = `<div class="card"><div class="box err"><h3>⚠️ 检查失败：${esc(e.message)}</h3>
      <p>这<strong>不代表</strong>草稿没有问题。原文已保留，你可以重试或直接复制。</p>
      <div class="btns"><button id="e-retry">🔁 重试</button><button id="e-copy-raw">📋 复制原文</button></div></div></div>`;
    $("#e-retry").onclick = checkExpress; $("#e-copy-raw").onclick = () => copy(text);
  }
}

async function doRewrite(meaning, memoryNote = "") {
  try {
    const r = await api("/rewrite", { method: "POST", timeout: 20000, body: {
      session_id: state.sessionId, turn_id: state.eTurn, meaning, style: $("#style").value } });
    const keptLiteral = !meaning || meaning === "按字面意思，保留原话";
    renderDraft(
      r.original,
      r.suggested_text,
      keptLiteral ? "已保留原文" : `已按「${meaning}」改写（风格：${$("#style").selectedOptions[0].text}）`,
      memoryNote
    );
  } catch (e) { toast("改写失败：" + e.message + "，原文已保留"); }
}

function renderDraft(orig, suggested, note, memoryNote = "") {
  $("#e-result").innerHTML = `<div class="card"><h2>📝 可以发送的版本</h2>
    ${memoryNote ? `<div class="box mem" style="margin-bottom:.8em"><h3>📒 我的档案提示</h3><p>${esc(memoryNote)}</p></div>` : ""}
    <p class="small muted">${esc(note)}</p>
    <div class="compare">
      <div><h3>你的原文</h3><div class="orig">${esc(orig)}</div></div>
      <div><h3>建议版本（可以再改）</h3><textarea id="e-final" rows="3">${esc(suggested)}</textarea></div>
    </div>
    <div class="actions">
      <button class="primary" id="e-copy">📋 复制</button>
      <button id="e-speak">🔊 朗读给对方听</button>
      <span class="small muted">助手不会替你发送，复制后由你自己发。</span>
    </div></div>`;
  $("#e-copy").onclick = () => copy($("#e-final").value);
  $("#e-speak").onclick = () => speak($("#e-final").value);
}
$("#style").addEventListener("change", () => toast("表达风格已切换，重新选择意思即可看到不同写法"));

/* ---------------- 记忆管理 ---------------- */
function prefItems(items) {
  if (!items.length) return '<li class="muted">还没有记录</li>';
  return items.map(p => `<li><div><b>${esc(p.phrase)}</b> → ${esc(p.meaning)}
      <div class="src">场景：${esc(p.scene)} · 来源：${esc(p.source)}</div></div>
      <button data-del="${p.id}" aria-label="删除">🗑 删除</button></li>`).join("");
}

async function loadMemory() {
  await loadContacts();
  const self = await api("/preferences?subject=self");
  $("#self-prefs").innerHTML = prefItems(self.items);
  const cards = [];
  for (const c of state.contacts) {
    let body;
    if (c.authorized) {
      const r = await api("/preferences?subject=" + encodeURIComponent(c.contact_id));
      body = `<ul class="prefs">${prefItems(r.items)}</ul>
        <form class="add-pref" data-subject="${esc(c.contact_id)}">
          <input name="phrase" placeholder="${esc(c.name)} 常说的话" required>
          <input name="meaning" placeholder="对方确认过的意思" required>
          ${sceneSelectHtml("组会")}
          <button>＋ 保存</button></form>`;
    } else {
      body = `<div class="locked">🔒 ${esc(c.name)} 还没有授权。助手只使用本次对话内容，不读取、也不保存任何关于 ${esc(c.name)} 的习惯。</div>`;
    }
    cards.push(`<div class="card"><div class="contact-head">
        <h2>👤 ${esc(c.name)} 的档案 <small class="muted">${esc(c.note)}</small></h2>
        <label class="switch"><input type="checkbox" data-auth="${esc(c.contact_id)}" ${c.authorized ? "checked" : ""}>
          <span class="badge ${c.authorized ? "on" : "off"}">${c.authorized ? "已授权" : "未授权"}</span></label>
      </div>${body}</div>`);
  }
  $("#contact-cards").innerHTML = cards.join("");
}

$("#tab-memory").addEventListener("click", async e => {
  const del = e.target.closest("[data-del]");
  if (del) { await api("/preferences/" + del.dataset.del, { method: "DELETE" }); toast("已删除"); loadMemory(); }
});
$("#tab-memory").addEventListener("change", async e => {
  const id = e.target.dataset.auth; if (!id) return;
  const on = e.target.checked, name = state.contacts.find(c => c.contact_id === id).name;
  if (!on && !confirm(`撤回授权会立即删除 ${name} 的全部记录，确定吗？`)) { e.target.checked = true; return; }
  const r = await api(`/contacts/${encodeURIComponent(id)}/authorization`, { method: "POST", body: { authorized: on } });
  toast(on ? `${name} 已授权（模拟）` : `已撤回授权，删除了 ${r.removed} 条记录`);
  loadMemory();
});
$("#tab-memory").addEventListener("submit", async e => {
  e.preventDefault();
  const f = e.target;
  const body = {
    subject: f.dataset.subject,
    phrase: f.phrase.value,
    meaning: f.meaning.value,
    scene: f.scene ? f.scene.value : "全部场景",
  };
  try {
    await api("/preferences", { method: "POST", body });
    f.phrase.value = ""; f.meaning.value = "";
    toast("已保存");
    await syncSelfPreferences();
    loadMemory();
  } catch (err) { toast(err.message); }
});
$("#reset-demo").addEventListener("click", async () => {
  if (!confirm("恢复演示初始数据？当前对话和记忆都会重置。")) return;
  await api("/demo/reset", { method: "POST" });
  state.sessionId = initSessionId(true);
  state.audio = {}; state.uTurn = state.eTurn = null; state.analyzedContact = null;
  $("#audio-box").hidden = true; resetUnderstandResult(); $("#e-result").innerHTML = "";
  await syncSelfPreferences();
  toast("已恢复初始演示状态"); loadMemory();
});

/* ---------------- 对话复盘 ---------------- */
$("#new-session").addEventListener("click", () => {
  state.sessionId = initSessionId(true);
  state.audio = {}; state.uTurn = state.eTurn = null; state.analyzedContact = null;
  $("#audio-box").hidden = true; resetUnderstandResult(); $("#e-result").innerHTML = "";
  toast("已开启新会话（长期档案记忆不受影响）");
  loadReview();
});

function contactLabel(contactId) {
  if (!contactId) return "";
  const found = state.contacts.find(c => c.contact_id === contactId);
  return found ? found.name : "陌生人";
}

async function loadReview() {
  const { turns } = await api("/session/" + state.sessionId);
  const list = $("#review-list"), meta = $("#review-meta");
  if (!turns.length) {
    meta.textContent = "当前会话编号：" + state.sessionId + "（尚无对话记录）";
    list.innerHTML = '<li class="muted">还没有对话。去“听懂对方”或“准备回复”试一句吧。</li>';
    return;
  }
  const pendingCount = turns.filter(t =>
    (t.mode === "understand" && t.analysis && t.analysis.uncertain) ||
    (t.mode === "express" && t.analysis && t.analysis.needs_clarification && !t.final_text)
  ).length;
  meta.textContent = `当前会话共 ${turns.length} 条记录，其中 ${pendingCount} 项待确认 · 原始音视频仅驻留当前页面内存，不落盘保存。`;

  list.innerHTML = turns.map(t => {
    const a = t.analysis || {};
    const whoTag = contactLabel(t.contact_id);
    let sum = "";
    if (t.mode === "understand" && t.analysis) {
      sum = a.uncertain
        ? "❓ 待确认：" + a.uncertain + (a.follow_up ? " → 建议追问：" + a.follow_up : "")
        : "✅ 意思明确" + (a.highlight ? `（确认值：${a.highlight}）` : "");
    }
    if (t.mode === "express" && t.analysis) {
      sum = t.final_text
        ? "📝 最终版本：" + t.final_text
        : (a.needs_clarification ? "🤔 待你确认表达意图" : "👍 意思明确，保留原文");
    }
    if (t.mode === "context") sum = "（对话前文）";

    const audio = state.audio[t.turn_id];
    const pauseBtns = audio && audio.pauses && audio.pauses.length
      ? audio.pauses.map(p =>
          `<button class="chip" data-t="${esc(t.turn_id)}" data-s="${p.start_s}" data-e="${p.end_s}">▶ 停顿 ${p.start_s}–${p.end_s}s</button>`
        ).join("")
      : "";
    const audioControls = audio
      ? `<button data-t="${esc(t.turn_id)}" data-s="0" data-e="${audio.duration}">▶ 重听整句</button>${pauseBtns}`
      : (t.has_audio ? `<span class="small muted">（页面刷新后按隐私规则不留存录音）</span>` : "");
    const followUpBtn = (t.mode === "understand" && a.follow_up)
      ? `<button data-reply="${esc(a.follow_up)}" data-quote="${esc(t.text)}">✍️ 带入回复框</button>`
      : "";

    return `<li>
      <div><span class="who">${esc(t.speaker)}${whoTag ? " · " + esc(whoTag) : ""}</span>${esc(t.text)}</div>
      <span class="sum">${esc(sum)}</span>
      ${(audioControls || followUpBtn) ? `<div class="review-actions">${audioControls}${followUpBtn}</div>` : ""}
    </li>`;
  }).join("");

  list.onclick = e => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.t) return playRange(b.dataset.t, +b.dataset.s, +b.dataset.e);
    if (b.dataset.reply) {
      $("#e-text").value = b.dataset.reply;
      $("#e-context").value = b.dataset.quote || "";
      showTab("express");
      toast("已从复盘带入回复框");
    }
  };
}

/* ---------------- Studio Live 顶部频谱渲染循环 ---------------- */
(function initSpectrumStage() {
  const art = $("#art"), motion = $("#motion");
  if (!art || !motion) return;
  const ctx = art.getContext("2d");
  const reduceIdle = window.matchMedia("(prefers-reduced-motion: reduce)");
  let moving = true, phase = 0, lastPaint = 0, lastBeat = 0, lastActive = -Infinity;

  function drawSpectrum(w, h) {
    const active = Boolean(micNode) || !player.paused;
    let rms = 0;
    if (active && meter) {
      meter.getFloatTimeDomainData(samplesBuf);
      meter.getFloatFrequencyData(freqBuf);
      for (const v of samplesBuf) rms += v * v;
      rms = Math.sqrt(rms / samplesBuf.length);
    }
    const db = 20 * Math.log10(Math.max(1e-6, rms));
    const gain = Math.min(1, Math.max(0, (db + 60) / 48));
    const now = performance.now();
    if (active) lastActive = now;
    const fade = Math.max(0, Math.min(1, (now - lastActive - 400) / 650));
    const idle = fade * fade * (3 - 2 * fade);
    const t = reduceIdle.matches ? 0 : phase;
    const count = Math.max(1, Math.ceil(w / 10) - 1);
    const sr = ctxAudio ? ctxAudio.sampleRate : 48000;

    let prev = 2;
    for (let k = 0; k < count; k++) {
      const stop = Math.max(prev + 1, Math.floor(85 * Math.pow(100, (k + 1) / count) * 2048 / sr));
      let peak = -120;
      for (let j = prev; j < stop && j < freqBuf.length; j++) peak = Math.max(peak, freqBuf[j]);
      prev = stop;
      const target = gain * Math.min(1, Math.max(0, (peak + 92) / 56));
      barLevels[k] = Math.max(target, (barLevels[k] || 0) * 0.82);

      const x = (k + 1) * 10;
      const idx = Math.min(IDLE_WAVE.length - 1, Math.floor((x / Math.max(1, w)) * IDLE_WAVE.length));
      const amp = IDLE_WAVE[idx] / 100;
      const beat = amp * (9 + 2 * Math.sin(t * 3 + x * 0.05));
      const height = Math.round(barLevels[k] * 12) * (1 - idle) + beat * idle;
      for (let j = 0; j < 12; j++) {
        ctx.fillStyle = j < height ? (idle < 1 && j > 9 ? "#ffdfae" : "#fa8953") : "#2a2c30";
        ctx.fillRect(x, h - 15 - j * 8, 7, 5);
      }
    }
    ctx.fillStyle = micNode ? "#ff9865" : "#cac8c4";
    ctx.font = "12px monospace";
    const modeTag = micNode ? "● MIC" : (active ? "▶ PLAY" : "○ IDLE");
    const dbTag = db <= -100 ? "−∞" : db.toFixed(1);
    ctx.fillText(`${modeTag}   ${dbTag} dBFS`, 12, 18);
  }

  function paint() {
    const w = art.clientWidth || 800, h = art.clientHeight || 124;
    if (art.width !== w * 2 || art.height !== h * 2) {
      art.width = w * 2;
      art.height = h * 2;
    }
    ctx.setTransform(2, 0, 0, 2, 0, 0);
    ctx.clearRect(0, 0, w, h);
    drawSpectrum(w, h);
  }

  function frame(ms) {
    if (ms - lastBeat > 65) { if (moving) phase += 0.025; lastBeat = ms; }
    if (ms - lastPaint > 30) { if (moving) paint(); lastPaint = ms; }
    requestAnimationFrame(frame);
  }

  function updateMotionCaption() {
    motion.textContent = moving ? "Ⅱ" : "▶";
    motion.title = moving ? "冻结频谱显示" : "恢复频谱显示";
    motion.setAttribute("aria-label", motion.title);
  }

  window.addEventListener("resize", paint);
  motion.addEventListener("click", () => { moving = !moving; updateMotionCaption(); });
  updateMotionCaption();
  paint();
  requestAnimationFrame(frame);
})();

async function loadRuntimeStatus() {
  const el = $("#runtime-status");
  if (!el) return;
  try {
    const h = await api("/health");
    if (h.analysis_engine === "misconfigured") {
      el.classList.add("warn");
      el.textContent = "⚠️ .env 语言模型配置不完整（分析将报 503，请补全或清空三项 MC_LLM_* 配置）";
      return;
    }
    el.classList.remove("warn");
    let speechLabel;
    if (h.speech_engine === "demo") speechLabel = "演示模式·不做自动识别（只测停顿）";
    else if (h.speech_ready === true) speechLabel = `${h.speech_engine} 自动识别已就绪`;
    else if (h.speech_ready === null || h.speech_ready === undefined) {
      speechLabel = `${h.speech_engine} 正在加载…`;
      setTimeout(loadRuntimeStatus, 3000);
    } else {
      speechLabel = `⚠️ ${h.speech_engine} 未就绪（${h.speech_detail || "请检查模型"}），录音后请手填字幕`;
      el.classList.add("warn");
    }
    $("#share-extra").hidden = h.analysis_engine !== "llm";
    const llmLabel = h.analysis_engine === "llm" ? "语言模型已配置" : "本地规则基线";
    el.textContent = `● 服务在线 · 语音: ${speechLabel} · 语境推理: ${llmLabel}`;
  } catch {
    el.textContent = "";
  }
}

/* ---------------- 启动 ---------------- */
Promise.all([loadContacts(), syncSelfPreferences(), loadRuntimeStatus()]).catch(() =>
  toast("连不上后端，请确认已启动服务")
);
