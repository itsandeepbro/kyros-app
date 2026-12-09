/* =====================================================================
   Kyros v2.0 — app shell wiring
   Midnight Glass UI · 5-state orb · chat (Markdown/LaTeX/code) ·
   voice routing · settings · drawer · A.R.I.S.E. · Sculta · bridge.
   ===================================================================== */
(function () {
  "use strict";

  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };
  var sleep = function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };

  var STORE = {
    history: "kyros_chat_history",
    pipeline: "kyros_pipeline_logs",
    name: "kyros_user_name"
  };

  var convo = [];          // {role:"user"|"assistant", content}
  var chatId = null;
  var sending = false;
  var lastVoiceInput = false;

  /* ---------------- pipeline log ---------------- */
  function readJson(key, fallback) {
    try { return JSON.parse(localStorage.getItem(key) || "null") || fallback; }
    catch (e) { return fallback; }
  }
  function writeJson(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) {}
  }
  var KyrosPipeline = {
    log: function (name, status, detail) {
      var logs = readJson(STORE.pipeline, []);
      logs.unshift({ name: name, status: status, detail: detail || "", at: new Date().toISOString() });
      writeJson(STORE.pipeline, logs.slice(0, 40));
      renderPipeline();
    }
  };
  window.KyrosPipeline = KyrosPipeline;

  function renderPipeline() {
    var host = $("#pipelineLog");
    if (!host) return;
    var logs = readJson(STORE.pipeline, []);
    if (!logs.length) {
      host.innerHTML = '<p class="empty-note">No pipeline activity yet.</p>';
      return;
    }
    host.innerHTML = logs.slice(0, 12).map(function (l) {
      var dot = l.status === "success" ? "ok" : (l.status === "failed" ? "bad" : "warn");
      var time = new Date(l.at).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" });
      return '<div class="log-line"><i class="dot ' + dot + '"></i> <b>' + esc(l.name) + '</b> · ' +
        esc(l.status) + ' · ' + time + (l.detail ? '<br><span style="color:#6f879c">' + esc(String(l.detail).slice(0, 160)) + '</span>' : "") + '</div>';
    }).join("");
  }

  /* ---------------- helpers ---------------- */
  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function nowLabel() {
    var d = new Date();
    return d.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" });
  }
  function bridge(name) { return window[name] || null; }
  function nativeTTS(text) {
    var t = bridge("KyrosTTS");
    if (t && typeof t.speak === "function") {
      try { t.speak(text); return true; } catch (e) {}
    }
    if (window.speechSynthesis) {
      try {
        var u = new SpeechSynthesisUtterance(text);
        u.lang = "en-IN"; u.rate = 1.02; u.pitch = 0.92;
        window.speechSynthesis.cancel();
        window.speechSynthesis.speak(u);
        return true;
      } catch (e) {}
    }
    return false;
  }

  /* ---------------- orb ---------------- */
  var Orb = (function () {
    var state = "idle";
    var labels = {
      idle: ["IDLE", "STANDBY"],
      listening: ["LISTENING", "MIC LIVE"],
      thinking: ["THINKING", "REASONING"],
      speaking: ["SPEAKING", "VOICE OUT"],
      executing: ["EXECUTING", "TOOL RUN"]
    };
    var levelTimer = null;
    var num = 0;

    function els() {
      return [$("#mainOrb"), $("#chatOrb")].filter(Boolean);
    }
    function paint() {
      els().forEach(function (el) {
        el.dataset.state = state;
        var st = $(".orb-state", el), sub = $(".orb-sub", el);
        if (st) st.textContent = labels[state][0];
        if (sub) sub.textContent = labels[state][1];
      });
      var s = $("#orbState"), sub = $("#orbSub");
      if (s) s.textContent = labels[state][0];
      if (sub) sub.textContent = labels[state][1];
    }
    function set(next) {
      if (labels[next]) { state = next; paint(); }
    }
    function setLevel(v) {
      v = Math.max(0, Math.min(1, v || 0));
      els().forEach(function (el) { el.style.setProperty("--level", v.toFixed(3)); });
      var n = $("#orbNum");
      if (n) n.textContent = (v * 9.99).toFixed(2);
    }
    function fakeSpeaking(on) {
      if (levelTimer) { clearInterval(levelTimer); levelTimer = null; }
      if (!on) { setLevel(0); return; }
      levelTimer = setInterval(function () {
        setLevel(0.2 + Math.random() * 0.65);
      }, 130);
    }
    function tickIdle() {
      num = (num + 0.003) % 9.99;
      var n = $("#orbNum");
      if (n && state === "idle") n.textContent = num.toFixed(2);
    }
    setInterval(tickIdle, 700);
    return { set: set, setLevel: setLevel, fakeSpeaking: fakeSpeaking, get: function () { return state; } };
  })();
  window.KyrosOrb = { setState: Orb.set, setLevel: Orb.setLevel };

  /* ---------------- markdown + LaTeX + code ---------------- */
  function inlineMd(s) {
    s = esc(s);
    s = s.replace(/`([^`]+)`/g, function (_, code) { return "<code>" + code + "</code>"; });
    s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/\*([^*]+)\*/g, "<em>$1</em>");
    s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
    return s;
  }

  function markdownToHtml(md) {
    var blocks = [];
    var fences = [];
    var text = String(md || "");

    // pull fenced code out first
    text = text.replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, function (_, lang, code) {
      var idx = fences.length;
      fences.push({ lang: (lang || "").toLowerCase(), code: code.replace(/\n$/, "") });
      return "\u0000FENCE" + idx + "\u0000";
    });

    var lines = text.split("\n");
    var out = [];
    var listType = null;
    var para = [];

    function flushPara() {
      if (para.length) {
        out.push("<p>" + inlineMd(para.join(" ")) + "</p>");
        para = [];
      }
    }
    function closeList() {
      if (listType) { out.push("</" + listType + ">"); listType = null; }
    }

    lines.forEach(function (raw) {
      var line = raw.replace(/\s+$/, "");
      if (/^\u0000FENCE\d+\u0000$/.test(line.trim())) {
        flushPara(); closeList();
        out.push(line.trim());
        return;
      }
      if (!line.trim()) { flushPara(); closeList(); return; }
      var h = /^(#{1,4})\s+(.*)$/.exec(line);
      if (h) {
        flushPara(); closeList();
        var lvl = Math.min(3, h[1].length);
        out.push("<h" + lvl + ">" + inlineMd(h[2]) + "</h" + lvl + ">");
        return;
      }
      if (/^(-{3,}|\*{3,})$/.test(line.trim())) { flushPara(); closeList(); out.push("<hr>"); return; }
      var ul = /^\s*[-*•]\s+(.*)$/.exec(line);
      var ol = /^\s*\d+[.)]\s+(.*)$/.exec(line);
      if (ul || ol) {
        flushPara();
        var type = ul ? "ul" : "ol";
        if (listType !== type) { closeList(); out.push("<" + type + ">"); listType = type; }
        out.push("<li>" + inlineMd((ul || ol)[1]) + "</li>");
        return;
      }
      var bq = /^>\s?(.*)$/.exec(line);
      if (bq) { flushPara(); closeList(); out.push("<blockquote>" + inlineMd(bq[1]) + "</blockquote>"); return; }
      closeList();
      para.push(line);
    });
    flushPara(); closeList();

    // re-insert fences as placeholders for post-processing
    return { html: out.join("\n"), fences: fences };
  }

  function renderInto(bubble, md) {
    var parsed = markdownToHtml(md);
    bubble.innerHTML = parsed.html;

    // Replace fence placeholders with real <pre> or mark sculta mount points.
    var nodes = $$("p", bubble).filter(function (p) { return /^\u0000FENCE\d+\u0000$/.test(p.textContent.trim()); });
    var scultaJobs = [];
    nodes.forEach(function (p) {
      var m = /^\u0000FENCE(\d+)\u0000$/.exec(p.textContent.trim());
      if (!m) return;
      var fence = parsed.fences[+m[1]];
      if (!fence) return;
      if (fence.lang === "sculta") {
        var holder = document.createElement("div");
        holder.className = "sculta-holder";
        p.replaceWith(holder);
        scultaJobs.push({ holder: holder, code: fence.code });
      } else {
        var pre = document.createElement("pre");
        var codeEl = document.createElement("code");
        codeEl.textContent = fence.code;
        pre.appendChild(codeEl);
        p.replaceWith(pre);
      }
    });

    // KaTeX for $...$, $$...$$, \(...\), \[...\]
    if (window.renderMathInElement) {
      try {
        window.renderMathInElement(bubble, {
          delimiters: [
            { left: "$$", right: "$$", display: true },
            { left: "\\[", right: "\\]", display: true },
            { left: "$", right: "$", display: false },
            { left: "\\(", right: "\\)", display: false }
          ],
          throwOnError: false,
          strict: false
        });
      } catch (e) {}
    }

    scultaJobs.forEach(function (job) {
      try {
        if (window.KyrosSculta && window.KyrosSculta.available) {
          window.KyrosSculta.mount(job.holder, job.code);
        } else {
          var pre = document.createElement("pre");
          pre.textContent = job.code;
          job.holder.appendChild(pre);
        }
      } catch (e) {
        job.holder.textContent = "Sculta error: " + (e.message || e);
      }
    });
    return scultaJobs.length;
  }

  /* ---------------- chat UI ---------------- */
  function chatLog() { return $("#chatLog"); }
  function scrollChat(stick) {
    var log = chatLog();
    if (!log) return;
    if (stick !== false) log.scrollTop = log.scrollHeight;
  }
  function nearBottom() {
    var log = chatLog();
    if (!log) return true;
    return log.scrollHeight - log.scrollTop - log.clientHeight < 70;
  }
  function addMessage(role, content, opts) {
    opts = opts || {};
    var log = chatLog();
    if (!log) return null;
    var stick = nearBottom();
    var wrap = document.createElement("div");
    wrap.className = "msg " + role;
    var meta = document.createElement("div");
    meta.className = "meta";
    meta.textContent = (role === "user" ? "YOU" : role === "kyros" ? "KYROS" : "SYSTEM") + " · " + nowLabel();
    var bubble = document.createElement("div");
    bubble.className = "bubble";
    wrap.appendChild(meta);
    wrap.appendChild(bubble);
    log.appendChild(wrap);

    if (role === "kyros") {
      renderInto(bubble, content);
    } else if (role === "system") {
      bubble.textContent = content;
    } else {
      bubble.textContent = content;
    }
    scrollChat(stick);
    return bubble;
  }
  function addTyping() {
    var log = chatLog();
    if (!log) return null;
    var wrap = document.createElement("div");
    wrap.className = "msg kyros";
    wrap.id = "typingMsg";
    wrap.innerHTML = '<div class="meta">KYROS · ' + nowLabel() + '</div><div class="bubble"><span class="typing"><i></i><i></i><i></i></span></div>';
    log.appendChild(wrap);
    scrollChat();
    return wrap;
  }
  function removeTyping() {
    var t = $("#typingMsg");
    if (t) t.remove();
  }

  /* ---------------- chat history ---------------- */
  function persistConversation() {
    if (!convo.length) return;
    if (!chatId) chatId = "c" + Date.now();
    var all = readJson(STORE.history, []);
    var firstUser = convo.filter(function (m) { return m.role === "user"; })[0];
    var title = firstUser ? firstUser.content.slice(0, 60) : "Conversation";
    var entry = { id: chatId, title: title, at: new Date().toISOString(), messages: convo.slice(-30) };
    var idx = all.findIndex(function (x) { return x.id === chatId; });
    if (idx >= 0) all[idx] = entry; else all.unshift(entry);
    writeJson(STORE.history, all.slice(0, 20));
    renderHistory();
  }
  function renderHistory() {
    var host = $("#historyList");
    if (!host) return;
    var all = readJson(STORE.history, []);
    if (!all.length) {
      host.innerHTML = '<p class="empty-note">No saved conversations yet.</p>';
      return;
    }
    host.innerHTML = all.map(function (h) {
      return '<button class="hist-item" data-chat="' + esc(h.id) + '">' + esc(h.title) +
        '<small>' + new Date(h.at).toLocaleString("en-IN") + ' · ' + (h.messages ? h.messages.length : 0) + ' MSGS</small></button>';
    }).join("");
  }
  function loadConversation(id) {
    var all = readJson(STORE.history, []);
    var entry = all.find(function (x) { return x.id === id; });
    if (!entry) return;
    chatId = entry.id;
    convo = (entry.messages || []).slice();
    var log = chatLog();
    if (log) log.innerHTML = "";
    convo.forEach(function (m) {
      addMessage(m.role === "assistant" ? "kyros" : "user", m.content);
    });
    closeDrawer();
    switchView("chat");
  }

  /* ---------------- voice ---------------- */
  var Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  var recog = null;
  var listening = false;

  function supportsVoice() { return !!Recognition; }

  function startVoice() {
    if (!supportsVoice()) {
      addMessage("system", "Voice recognition is not available in this WebView. Use the keyboard, or enable Full Power.");
      Orb.set("idle");
      return;
    }
    if (listening) { stopVoice(); return; }
    try { window.KyrosSFX && window.KyrosSFX.resume(); } catch (e) {}
    var b = bridge("KyrosBridge");
    if (b && typeof b.requestMic === "function") { try { b.requestMic(); } catch (e) {} }

    try {
      recog = new Recognition();
      recog.lang = "en-IN";
      recog.interimResults = true;
      recog.continuous = false;
      recog.maxAlternatives = 1;
      listening = true;
      Orb.set("listening");
      var mic = $("#micBtn");
      if (mic) mic.classList.add("listening");

      recog.onresult = function (ev) {
        var finalText = "";
        for (var i = ev.resultIndex; i < ev.results.length; i++) {
          if (ev.results[i].isFinal) finalText += ev.results[i][0].transcript;
        }
        if (finalText.trim()) {
          stopVoice();
          sendMessage(finalText.trim(), { voice: true });
        }
      };
      recog.onerror = function (ev) {
        stopVoice();
        addMessage("system", "Voice error: " + (ev.error || "unknown") + ". Check microphone permission.");
      };
      recog.onend = function () { stopVoice(); };
      recog.start();
    } catch (e) {
      stopVoice();
      addMessage("system", "Voice start failed: " + (e.message || e));
    }
  }
  function stopVoice() {
    listening = false;
    var mic = $("#micBtn");
    if (mic) mic.classList.remove("listening");
    if (recog) { try { recog.stop(); } catch (e) {} recog = null; }
    if (Orb.get() === "listening") Orb.set("idle");
    updateChips();
  }

  /* ---------------- brain ---------------- */
  function providerAvailable() {
    if (!window.KyrosBrain) return false;
    return ["gemini", "openrouter", "groq"].some(function (p) {
      try { return !!window.KyrosBrain.getKey(p); } catch (e) { return false; }
    });
  }

  function localReply(text) {
    var t = text.toLowerCase();
    if (/^(hi|hello|hey|yo)\b/.test(t)) return "Hello, sir. Kyros online. Ask for a briefing, a study plan, or a 3D model.";
    if (/time|date/.test(t)) return "It is " + new Date().toLocaleString("en-IN") + ".";
    if (/who are you|your name/.test(t)) return "Kyros. Standalone core, v2.0. No server, no leash.";
    return "No brain key is saved yet, sir. Open Settings and add a Gemini, OpenRouter or Groq key. Until then I can still run A.R.I.S.E., Sculta and the local tools.";
  }

  async function sendMessage(text, opts) {
    opts = opts || {};
    text = String(text || "").trim();
    if (!text || sending) return;
    var input = $("#chatInput");
    if (input) input.value = "";
    lastVoiceInput = !!opts.voice;

    // A.R.I.S.E. interception — open the protocol, answer locally.
    if (window.KyrosArise && window.KyrosArise.detect(text)) {
      addMessage("user", text);
      convo.push({ role: "user", content: text });
      var reply = "A.R.I.S.E. Protocol engaged, sir. The System is open. Your quests are live — clear them, and rank up.";
      addMessage("kyros", reply);
      convo.push({ role: "assistant", content: reply });
      window.KyrosArise.open();
      KyrosPipeline.log("ARISE_PROTOCOL", "success", "Quest overlay opened from command");
      persistConversation();
      if (lastVoiceInput) speak(reply);
      return;
    }

    addMessage("user", text);
    convo.push({ role: "user", content: text });
    updateHistoryMeta();
    sending = true;
    Orb.set("thinking");
    addTyping();

    var history = convo.slice(0, -1).slice(-16);
    var result;
    if (providerAvailable()) {
      try {
        result = await new Promise(function (resolve) {
          var done = false;
          var timer = setTimeout(function () {
            if (!done) { done = true; resolve({ ok: false, reply: "The provider took too long. Try again, sir." }); }
          }, 95000);
          window.KyrosBrain.reactLoop(text, history, function (r) {
            if (done) return;
            done = true;
            clearTimeout(timer);
            resolve(r);
          });
        });
      } catch (e) {
        result = { ok: false, reply: "Brain error: " + (e.message || e) };
      }
    } else {
      result = { ok: true, reply: localReply(text), provider: "local" };
    }

    var replyText = (result && result.reply) || "I have nothing useful to add, sir.";
    removeTyping();
    sending = false;
    Orb.set("idle");

    addMessage("kyros", replyText);
    convo.push({ role: "assistant", content: replyText });
    persistConversation();

    // A.R.I.S.E. can also be triggered from the answer (system suggests it).
    if (result && /A\.R\.I\.S\.E\.|study system|syllabus/i.test(replyText) && !convo.some(function (m) { return m.role === "system" && /ARISE/i.test(m.content); })) {
      // do not auto-open here; the user asked for it via the pill/command regex.
    }

    // Sculta: mount cards for any ```sculta blocks; if the user asked for a
    // 3D model and the model did not include one, show the starter model.
    var mounted = countScultaInLastBubble();
    if (!mounted && /\b(sculta|3d\s*model|3d\s*print|hologram|\.stl|\.glb|cad)\b/i.test(text)) {
      addScultaCard(null, window.KyrosSculta ? window.KyrosSculta.demo() : "");
    }

    if (KyrosPipeline) {
      KyrosPipeline.log("BRAIN", result && result.provider ? ("success · " + result.provider) : "success",
        (result && result.steps ? result.steps + " step(s)" : "local reply") + " · " + text.slice(0, 80));
    }

    if (lastVoiceInput) speak(replyText);
    updateChips();
    if (input) input.focus();
  }

  function countScultaInLastBubble() {
    var log = chatLog();
    if (!log) return 0;
    var msgs = log.querySelectorAll(".msg.kyros .bubble");
    var last = msgs[msgs.length - 1];
    return last ? last.querySelectorAll(".sculta-card").length : 0;
  }
  function addScultaCard(holder, code) {
    var log = chatLog();
    var msgs = log ? log.querySelectorAll(".msg.kyros .bubble") : [];
    var target = holder || (msgs.length ? msgs[msgs.length - 1] : null);
    if (!target) return;
    var wrap = document.createElement("div");
    target.appendChild(wrap);
    try {
      if (window.KyrosSculta && window.KyrosSculta.available) window.KyrosSculta.mount(wrap, code);
    } catch (e) {
      wrap.textContent = "Sculta error: " + (e.message || e);
    }
    scrollChat();
  }
  function updateHistoryMeta() {
    var line = $("#chatStatusLine");
    if (line) line.textContent = (lastVoiceInput ? "VOICE MODE · SPEAKING" : "TEXT MODE · READY");
  }

  function speak(text) {
    Orb.set("speaking");
    Orb.fakeSpeaking(true);
    var ok = nativeTTS(text);
    var finish = function () { Orb.fakeSpeaking(false); Orb.set("idle"); };
    if (!ok) { setTimeout(finish, Math.min(9000, 900 + text.length * 35)); return; }
    // Estimate duration; the native TTS has no callback in this bridge.
    var ms = Math.min(18000, 1200 + text.length * 55);
    setTimeout(finish, ms);
  }

  /* ---------------- briefing ---------------- */
  async function runBriefing() {
    if (sending) return;
    sending = true;
    addMessage("user", "Morning briefing");
    convo.push({ role: "user", content: "Morning briefing" });
    Orb.set("executing");
    addTyping();
    try {
      if (window.KyrosBrain && window.KyrosBrain.compileBriefing) {
        var b = await window.KyrosBrain.compileBriefing();
        removeTyping();
        addMessage("kyros", b.content);
        convo.push({ role: "assistant", content: b.content });
        persistConversation();
        KyrosPipeline.log("MORNING_BRIEFING", "success", "news + clipper + study desk");
        if (lastVoiceInput) speak(b.content.slice(0, 1800));
      } else {
        removeTyping();
        addMessage("kyros", "Briefing module unavailable.");
      }
    } catch (e) {
      removeTyping();
      addMessage("kyros", "The briefing failed: " + (e.message || e));
      KyrosPipeline.log("MORNING_BRIEFING", "failed", e.message || String(e));
    }
    Orb.set("idle");
    sending = false;
  }

  /* ---------------- clipper ---------------- */
  async function clipStatus() {
    addMessage("user", "Check auto-shorts-clipper status");
    Orb.set("executing");
    addTyping();
    try {
      var r = await window.KyrosBrain.execTool("auto_shorts_status", {});
      removeTyping();
      var run = (r && r.run) || {};
      var msg = r && r.ok
        ? "Clipper " + (r.workflow || "sk_clipz.yml") + " latest run #" + (run.run_number || "?") + ": " + (run.status || "unknown") + "/" + (run.conclusion || "in progress") + (run.html_url ? "\n" + run.html_url : "")
        : "Clipper status unavailable: " + ((r && r.error) || "no GitHub token?");
      addMessage("kyros", msg);
      KyrosPipeline.log("CLIPPER_STATUS", r && r.ok ? "success" : "failed", msg.slice(0, 140));
    } catch (e) {
      removeTyping();
      addMessage("kyros", "Clipper status failed: " + (e.message || e));
      KyrosPipeline.log("CLIPPER_STATUS", "failed", e.message || String(e));
    }
    Orb.set("idle");
  }
  async function clipTrigger() {
    addMessage("user", "Trigger sk_clipz.yml");
    Orb.set("executing");
    addTyping();
    try {
      var r = await window.KyrosBrain.execTool("github_trigger_workflow", { workflow: "sk_clipz.yml", ref: "main" });
      removeTyping();
      addMessage("kyros", r && r.ok ? "Dispatch sent to sk_clipz.yml on main. Run queued." : "Dispatch failed: " + ((r && r.error) || "check the GitHub token."));
      KyrosPipeline.log("CLIPPER_DISPATCH", r && r.ok ? "success" : "failed", (r && (r.message || r.error)) || "sk_clipz.yml");
    } catch (e) {
      removeTyping();
      addMessage("kyros", "Dispatch failed: " + (e.message || e));
      KyrosPipeline.log("CLIPPER_DISPATCH", "failed", e.message || String(e));
    }
    Orb.set("idle");
  }

  /* ---------------- drawer ---------------- */
  function openDrawer() {
    $("#drawer").classList.add("open");
    $("#drawerScrim").classList.add("open");
    renderHistory(); renderPipeline();
  }
  function closeDrawer() {
    $("#drawer").classList.remove("open");
    $("#drawerScrim").classList.remove("open");
  }

  /* ---------------- views ---------------- */
  function switchView(name) {
    $$(".view").forEach(function (v) { v.classList.toggle("active", v.dataset.view === name); });
    $$(".nav-btn").forEach(function (b) { b.classList.toggle("on", b.dataset.nav === name); });
    document.dispatchEvent(new CustomEvent("kyros:view", { detail: name }));
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  /* ---------------- settings ---------------- */
  function loadSettings() {
    var B = window.KyrosBrain;
    if (!B) return;
    ["gemini", "openrouter", "groq"].forEach(function (p) {
      var el = $("#key" + p.charAt(0).toUpperCase() + p.slice(1));
      if (el) el.value = B.getKey(p) || "";
    });
    var gh = $("#ghToken"); if (gh) gh.value = B.getGhToken() || "";
    var voice = localStorage.getItem("kyros_voice") || "Charon";
    var sel = $("#voiceSel"); if (sel) sel.value = voice;
    var wake = localStorage.getItem("kyros_wake_word") !== "off";
    syncWakeToggles(wake);
  }
  function saveSettings() {
    var B = window.KyrosBrain;
    if (!B) return;
    ["gemini", "openrouter", "groq"].forEach(function (p) {
      var el = $("#key" + p.charAt(0).toUpperCase() + p.slice(1));
      if (el) B.setKey(p, el.value.trim());
    });
    var gh = $("#ghToken");
    if (gh) B.setGhToken(gh.value.trim());
    var sel = $("#voiceSel");
    if (sel) {
      localStorage.setItem("kyros_voice", sel.value);
      var t = bridge("KyrosTTS");
      if (t && typeof t.setVoice === "function") { try { t.setVoice(sel.value); } catch (e) {} }
    }
    $("#settingsOut").textContent = "Saved. Keys and voice stay on this device.";
    updateChips();
    setTimeout(closeSettings, 500);
  }
  function openSettings() { loadSettings(); $("#settingsPanel").classList.add("open"); }
  function closeSettings() { $("#settingsPanel").classList.remove("open"); }

  function syncWakeToggles(on) {
    ["#wakeToggle", "#wakeToggle2"].forEach(function (sel) {
      var t = $(sel);
      if (!t) return;
      t.classList.toggle("on", !!on);
      t.setAttribute("aria-checked", on ? "true" : "false");
    });
  }
  function setWake(on) {
    localStorage.setItem("kyros_wake_word", on ? "on" : "off");
    syncWakeToggles(on);
    var b = bridge("KyrosBridge");
    if (b) {
      try {
        if (typeof b.setWakeWordEnabled === "function") b.setWakeWordEnabled(on);
        else if (typeof b.setWake === "function") b.setWake(on);
      } catch (e) {}
    }
    KyrosPipeline.log("WAKE_WORD", "success", on ? "enabled · Hey Kyros / Kyros / Arise" : "disabled");
    updateChips();
  }

  /* ---------------- chips ---------------- */
  function updateChips() {
    var b = bridge("KyrosBridge");
    var micGranted = false;
    try { micGranted = !!(b && typeof b.micGranted === "function" && b.micGranted()); } catch (e) {}
    var accBound = false;
    try { accBound = !!(b && typeof b.accessibilityBound === "function" && b.accessibilityBound()); } catch (e) {}
    var key = providerAvailable();
    var wake = localStorage.getItem("kyros_wake_word") !== "off";
    var sunrise = !!supportsVoice();

    setChip("#chipMic", micGranted || sunrise, micGranted ? "ok" : (sunrise ? "ok" : "bad"));
    setChip("#chipKey", key, key ? "ok" : "bad");
    setChip("#chipPower", accBound, accBound ? "ok" : "bad");
    setChip("#chipWake", wake, wake ? "ok" : "bad");
    var net = $("#netStatus");
    if (net) {
      net.innerHTML = '<i class="dot ' + (key ? "" : "off") + '"></i><span>' + (key ? "BRAIN LINKED" : "LOCAL") + "</span>";
    }
  }
  function setChip(sel, ok, cls) {
    var el = $(sel);
    if (!el) return;
    el.classList.toggle("ok", !!ok);
    el.classList.toggle("bad", cls === "bad");
    var dot = $(".dot", el);
    if (dot) { dot.className = "dot " + (ok ? "" : "off"); }
  }

  /* ---------------- greeting ---------------- */
  function greeting() {
    var h = new Date().getHours();
    var part = h < 5 ? "Still awake" : h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : h < 22 ? "Good evening" : "Late night";
    var name = localStorage.getItem(STORE.name) || "";
    var el = $("#greeting");
    if (el) el.innerHTML = esc(part) + (name ? ", " + esc(name) : ", sir") + '. <em>Kyros online.</em>';
    var sub = $("#greetSub");
    if (sub) {
      var d = new Date();
      sub.textContent = d.toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "long" }).toUpperCase() + " · ALL SYSTEMS LISTENING";
    }
  }

  /* ---------------- boot wiring ---------------- */
  var booted = false;
  function boot() {
    if (booted) return;
    booted = true;
    // Nav + drawer
    $$(".nav-btn").forEach(function (b) {
      b.addEventListener("click", function () {
        try { window.KyrosSFX && window.KyrosSFX.play("UI_TICK"); } catch (e) {}
        switchView(b.dataset.nav);
      });
    });
    $("#menuBtn").addEventListener("click", openDrawer);
    $("#drawerClose").addEventListener("click", closeDrawer);
    $("#drawerScrim").addEventListener("click", closeDrawer);
    $("#historyList").addEventListener("click", function (ev) {
      var btn = ev.target.closest ? ev.target.closest("[data-chat]") : null;
      if (btn) loadConversation(btn.getAttribute("data-chat"));
    });

    // Settings
    $("#settingsBtn").addEventListener("click", openSettings);
    $("#settingsClose").addEventListener("click", closeSettings);
    $("#settingsSave").addEventListener("click", saveSettings);
    $("#openSettingsTile").addEventListener("click", openSettings);
    $("#openAccessTile").addEventListener("click", function () {
      var b = bridge("KyrosBridge");
      if (b && typeof b.openControlSettings === "function") { try { b.openControlSettings(); return; } catch (e) {} }
      addMessage("system", "Accessibility settings are opened from the native bridge.");
    });

    // Wake toggles
    ["#wakeToggle", "#wakeToggle2"].forEach(function (sel) {
      var t = $(sel);
      if (!t) return;
      t.addEventListener("click", function (ev) {
        ev.stopPropagation();
        setWake(localStorage.getItem("kyros_wake_word") === "off");
      });
    });
    $("#wakeTile").addEventListener("click", function (ev) {
      if (ev.target.closest(".toggle")) return;
      setWake(localStorage.getItem("kyros_wake_word") === "off");
    });

    // Chat
    $("#sendBtn").addEventListener("click", function () { sendMessage($("#chatInput").value); });
    $("#chatInput").addEventListener("keydown", function (ev) {
      if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); sendMessage($("#chatInput").value); }
    });
    $("#micBtn").addEventListener("click", startVoice);
    $("#clearChatBtn").addEventListener("click", function () {
      chatLog().innerHTML = ""; convo = []; chatId = null;
    });
    $("#mainOrb").addEventListener("click", startVoice);
    $("#mainOrb").addEventListener("keydown", function (ev) {
      if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); startVoice(); }
    });
    $("#chatOrb").addEventListener("click", startVoice);

    // Home actions
    $("#briefingBtn").addEventListener("click", runBriefing);
    $("#clipStatusBtn").addEventListener("click", clipStatus);
    $("#clipRunBtn").addEventListener("click", clipTrigger);
    $("#homeScultaBtn").addEventListener("click", function () {
      switchView("chat");
      addMessage("system", "Sculta viewer ready. Paste a ```sculta block or ask for a 3D model.");
      var demo = window.KyrosSculta ? window.KyrosSculta.demo() : "";
      addMessage("kyros", "```sculta\n" + demo + "\n```");
    });
    $("#aboutTile").addEventListener("click", function () {
      addMessage("system", "Kyros v2.0 · standalone Android client · Midnight Glass & Electric Cyan · no server.");
      switchView("chat");
    });

    // A.R.I.S.E. events -> pipeline + chat
    document.addEventListener("kyros:arise-open", function () {
      KyrosPipeline.log("ARISE_PROTOCOL", "success", "SYSTEM overlay active");
    });
    document.addEventListener("kyros:quest", function (ev) {
      var d = ev.detail || {};
      KyrosPipeline.log("QUEST", "success", (d.xp || 0) + " XP · " + (d.rank || "E") + "-Rank");
    });
    document.addEventListener("kyros:scan", function (ev) {
      var d = ev.detail || {};
      KyrosPipeline.log("SYLLABUS_SCAN", "success", "Indexed · " + (d.xp || 0) + " XP");
    });
    document.addEventListener("kyros:pipeline", function (ev) {
      var d = ev.detail || {};
      KyrosPipeline.log(d.name || "PIPELINE", d.status || "running", d.detail || "");
    });
    document.addEventListener("kyros:arise-brief", function () {
      switchView("chat");
      sendMessage("Give me a study plan for today based on my CBSE Class 10 syllabus.");
    });

    // Native wake word -> listen (or open A.R.I.S.E. for "Arise")
    window.onKyrosWakeWord = function (phrase) {
      switchView("chat");
      if (/arise/i.test(phrase || "")) {
        addMessage("system", "Wake word \"Arise\" · A.R.I.S.E. Protocol engaged.");
        if (window.KyrosArise) window.KyrosArise.open();
        return;
      }
      addMessage("system", "Wake word detected" + (phrase ? ": " + phrase : "") + ".");
      setTimeout(startVoice, 300);
    };
    if (window.KyrosBrain && window.KyrosBrain.setWakeWordCallback) {
      window.KyrosBrain.setWakeWordCallback(window.onKyrosWakeWord);
    }

    // JarvisBridge / KyrosBridge aliases (native names are injected).
    ["KyrosBridge", "KyrosSettings", "KyrosControl", "KyrosApps", "KyrosDevice", "KyrosNet", "KyrosOrb", "KyrosMic", "KyrosTTS", "KyrosSession"].forEach(function (n) {
      if (window[n] && !window["Jarvis" + n.replace(/^Kyros/, "")]) {
        window["Jarvis" + n.replace(/^Kyros/, "")] = window[n];
      }
    });
    if (window.KyrosBridge) {
      window.JarvisBridge = window.KyrosBridge;
    } else if (!window.JarvisBridge) {
      // Uniform façade over the native JS interfaces. Backed by
      // res/xml/jarvis_accessibility_config.xml (Full Power).
      window.JarvisBridge = {
        readScreen: function () { try { return window.KyrosControl.readScreen(); } catch (e) { return ""; } },
        tap: function (text, x, y) { try { return window.KyrosControl.tap(text, x, y); } catch (e) { return false; } },
        swipe: function (dir) { try { return window.KyrosControl.swipe(dir); } catch (e) { return false; } },
        typeText: function (text) { try { return window.KyrosControl.type(text); } catch (e) { return false; } },
        openApp: function (pkg) { try { window.KyrosApps.openApp(pkg); return true; } catch (e) { return false; } }
      };
    }

    // Initial state
    greeting();
    setInterval(greeting, 60000);
    updateChips();
    loadSettings();
    renderHistory();
    renderPipeline();
    const wakeOn = localStorage.getItem("kyros_wake_word") !== "off";
    syncWakeToggles(wakeOn);

    // Default landing view: Home. The chat is one tab away, full height.
    switchView("home");

    // Portrait/landscape: re-run any viewer sizing on nav.
    window.addEventListener("resize", function () {
      document.dispatchEvent(new CustomEvent("kyros:resize"));
    });

    // Poll native bridge state changed by permission screens.
    setInterval(updateChips, 4000);
  }

  document.addEventListener("DOMContentLoaded", boot);
  if (document.readyState !== "loading") boot();
})();
