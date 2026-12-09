/* =====================================================================
   KyrosArise — A.R.I.S.E. Protocol (Solo Leveling study system)
   ---------------------------------------------------------------------
   * Auto-opens from the STUDY MODE pill or from the command regex.
   * Procedural Web Audio SFX via KyrosSFX.
   * CBSE Class 10 boards countdown (next 15 February, 10:30 IST).
   * Daily quests with XP checkboxes persisted in localStorage.
   * S-Rank progress bar + Scan Syllabus.
   ===================================================================== */
(function () {
  var STORE = "kyros_arise_quests";
  var SCAN_KEY = "kyros_arise_last_scan";
  var XP_UNLOCK_KEY = "kyros_arise_xp_bonus";

  var QUESTS = [
    { id: "math",    subject: "Basic Mathematics 241", task: "30 questions · PYQ set 1",       xp: 120 },
    { id: "science", subject: "Science",               task: "NCERT ch. 1–3 revision + 10 MCQ", xp: 100 },
    { id: "sst",     subject: "Social Science",        task: "Map work · 5 questions",            xp: 80  },
    { id: "english", subject: "English",               task: "First Flight · ch. 1 notes",        xp: 60  },
    { id: "hindi",   subject: "Hindi",                 task: "Kshitij · kavya yaad karo",         xp: 60  }
  ];

  var RANKS = [
    { rank: "E", min: 0 },
    { rank: "D", min: 150 },
    { rank: "C", min: 300 },
    { rank: "B", min: 500 },
    { rank: "A", min: 800 },
    { rank: "S", min: 1200 }
  ];

  var containers = [];
  var scanTimer = null;
  var tickTimer = null;

  function $(id) { return document.getElementById(id); }
  function sfx(name) {
    if (window.KyrosSFX) window.KyrosSFX.play(name);
  }

  function load() {
    var done = {};
    try { done = JSON.parse(localStorage.getItem(STORE) || "{}") || {}; } catch (e) { done = {}; }
    return done;
  }
  function save(done) {
    localStorage.setItem(STORE, JSON.stringify(done));
  }
  function bonusXp() {
    return parseInt(localStorage.getItem(XP_UNLOCK_KEY) || "0", 10) || 0;
  }

  function state() {
    var done = load();
    var xp = bonusXp();
    QUESTS.forEach(function (q) { if (done[q.id]) xp += q.xp; });
    var max = RANKS[RANKS.length - 1].min;
    var rank = RANKS[0], next = RANKS[1];
    for (var i = 0; i < RANKS.length; i++) {
      if (xp >= RANKS[i].min) rank = RANKS[i];
    }
    for (var j = 0; j < RANKS.length; j++) {
      if (RANKS[j].min > xp) { next = RANKS[j]; break; }
      next = RANKS[j];
    }
    var pct;
    if (xp >= max) pct = 100;
    else pct = Math.round(((xp - rank.min) / Math.max(1, next.min - rank.min)) * 100);
    pct = Math.max(0, Math.min(100, pct));
    return { done: done, xp: xp, rank: rank.rank, next: next.rank, pct: pct, max: max };
  }

  /* ---------------- CBSE countdown ---------------- */
  function examDate() {
    var now = new Date();
    var year = now.getFullYear();
    var d = new Date(year, 1, 15, 10, 30, 0); // 15 Feb, 10:30 local
    if (d.getTime() <= now.getTime()) d = new Date(year + 1, 1, 15, 10, 30, 0);
    return d;
  }
  function countdownText() {
    var diff = Math.max(0, examDate().getTime() - Date.now());
    var days = Math.floor(diff / 86400000);
    var hrs = Math.floor((diff % 86400000) / 3600000);
    var mins = Math.floor((diff % 3600000) / 60000);
    var secs = Math.floor((diff % 60000) / 1000);
    return days + "D " + pad(hrs) + ":" + pad(mins) + ":" + pad(secs);
  }
  function pad(n) { return (n < 10 ? "0" : "") + n; }

  /* ---------------- rendering ---------------- */
  function questRow(q, done) {
    return '' +
      '<label class="quest' + (done[q.id] ? ' done' : '') + '" data-quest-row="' + q.id + '">' +
        '<input class="q-check" type="checkbox" data-quest="' + q.id + '"' + (done[q.id] ? ' checked' : '') + '>' +
        '<span class="q-body"><b>' + q.subject + '</b><small>' + q.task + '</small></span>' +
        '<span class="xp">+' + q.xp + ' XP</span>' +
      '</label>';
  }

  function template() {
    var s = state();
    var rows = QUESTS.map(function (q) { return questRow(q, s.done); }).join("");
    var scanned = localStorage.getItem(SCAN_KEY);
    return '' +
      '<div class="arise-count">' +
        '<div><small>CBSE CLASS 10 BOARDS</small><span class="cd" data-countdown>' + countdownText() + '</span></div>' +
        '<div style="margin-left:auto;text-align:right"><small>EXAM</small><span class="mono" style="font-size:12px;color:var(--text-primary)">15 FEB</span></div>' +
      '</div>' +
      '<div class="rank-row">' +
        '<span class="rank">' + s.rank + '-RANK</span>' +
        '<span class="rank-bar"><i data-rank-bar style="width:' + s.pct + '%"></i></span>' +
        '<span class="rank-xp"><span data-xp>' + s.xp + '</span> XP</span>' +
      '</div>' +
      '<div class="arise-actions">' +
        '<button class="btn primary" data-arise-scan>SCAN SYLLABUS</button>' +
        '<button class="btn ghost" data-arise-brief>ASK KYROS</button>' +
      '</div>' +
      '<div class="scan-status" data-scan-status>' + (scanned ? 'Syllabus indexed · last scan ' + new Date(scanned).toLocaleDateString("en-IN") : 'Syllabus not scanned yet.') + '</div>' +
      '<div style="margin-top:14px">' + rows + '</div>' +
      '<p class="hint" style="margin-top:14px">Daily quests reset intent, not progress. XP is stored locally on this device.</p>';
  }

  function updateStatic() {
    var s = state();
    containers.forEach(function (el) {
      if (!el) return;
      var cd = el.querySelector("[data-countdown]");
      if (cd) cd.textContent = countdownText();
      var bar = el.querySelector("[data-rank-bar]");
      if (bar) bar.style.width = s.pct + "%";
      var xp = el.querySelector("[data-xp]");
      if (xp) xp.textContent = s.xp;
      var rank = el.querySelector(".rank");
      if (rank) rank.textContent = s.rank + "-RANK";
    });
  }

  function renderAll() {
    containers.forEach(function (el) {
      if (!el) return;
      el.innerHTML = template();
    });
    updateStatic();
  }

  function register(el) {
    if (!el || containers.indexOf(el) >= 0) return;
    containers.push(el);
    el.innerHTML = template();
    el.addEventListener("change", function (ev) {
      var input = ev.target.closest ? ev.target.closest("input[data-quest]") : null;
      if (!input) return;
      var done = load();
      if (input.checked) done[input.dataset.quest] = true;
      else delete done[input.dataset.quest];
      save(done);
      if (input.checked) sfx("QUEST_COMPLETE"); else sfx("UI_TICK");
      renderAll();
      document.dispatchEvent(new CustomEvent("kyros:quest", { detail: state() }));
    });
    el.addEventListener("click", function (ev) {
      var btn = ev.target.closest ? ev.target.closest("button") : null;
      if (!btn) return;
      if (btn.hasAttribute("data-arise-scan")) scanSyllabus();
      if (btn.hasAttribute("data-arise-brief")) {
        closeOverlay();
        document.dispatchEvent(new CustomEvent("kyros:arise-brief"));
      }
    });
  }

  function scanSyllabus() {
    var statusEls = containers.map(function (el) { return el.querySelector("[data-scan-status]"); });
    sfx("SCAN_SYLLABUS");
    var pct = 0;
    if (scanTimer) clearInterval(scanTimer);
    scanTimer = setInterval(function () {
      pct += 7 + Math.floor(Math.random() * 9);
      if (pct > 100) pct = 100;
      statusEls.forEach(function (el) {
        if (el) el.textContent = "Scanning CBSE syllabus ... " + pct + "%";
      });
      if (pct >= 100) {
        clearInterval(scanTimer);
        scanTimer = null;
        localStorage.setItem(SCAN_KEY, new Date().toISOString());
        // Scanning reveals the daily quest deck and grants a small XP bonus once.
        if (!bonusXp()) localStorage.setItem(XP_UNLOCK_KEY, "40");
        statusEls.forEach(function (el) {
          if (el) el.textContent = "Scan complete · 5 subjects · 5 daily quests indexed (+40 XP)";
        });
        sfx("SYSTEM_ACTIVATE");
        renderAll();
        document.dispatchEvent(new CustomEvent("kyros:scan", { detail: state() }));
      }
    }, 130);
    document.dispatchEvent(new CustomEvent("kyros:pipeline", {
      detail: { name: "SYLLABUS_SCAN", status: "running", detail: "CBSE Class 10 syllabus indexing" }
    }));
  }

  /* ---------------- overlay ---------------- */
  function overlayEl() { return $("ariseOverlay"); }
  function overlayBody() { return $("ariseBody"); }

  function openOverlay() {
    var ov = overlayEl();
    if (!ov) return;
    register(overlayBody());
    ov.classList.add("open");
    sfx("SYSTEM_ACTIVATE");
    document.dispatchEvent(new CustomEvent("kyros:arise-open"));
  }
  function closeOverlay() {
    var ov = overlayEl();
    if (ov) ov.classList.remove("open");
  }

  var OPEN_RE = /\b(arise|let'?s cook|cook kyros|study mode|study system|finish(ing)? syllabus|syllabus|boards? prep)\b/i;

  function detect(text) {
    return OPEN_RE.test(String(text || ""));
  }

  function handleUserText(text) {
    if (!detect(text)) return false;
    openOverlay();
    return true;
  }

  /* ---------------- boot ---------------- */
  var booted = false;
  function boot() {
    if (booted) return;
    booted = true;
    register($("ariseInline"));
    if (tickTimer) clearInterval(tickTimer);
    tickTimer = setInterval(updateStatic, 1000);

    var close = $("ariseClose");
    if (close) close.addEventListener("click", function () { sfx("UI_TICK"); closeOverlay(); });
    var scrim = $("ariseScrim");
    if (scrim) scrim.addEventListener("click", closeOverlay);
    var pill = $("studyPill");
    if (pill) pill.addEventListener("click", function () { openOverlay(); });
    var homeStudy = $("homeStudyBtn");
    if (homeStudy) homeStudy.addEventListener("click", function () { openOverlay(); });
    var tile = $("openAriseTile");
    if (tile) tile.addEventListener("click", function () { openOverlay(); });

    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") closeOverlay();
    });
  }

  document.addEventListener("DOMContentLoaded", boot);
  if (document.readyState !== "loading") boot();

  window.KyrosArise = {
    open: openOverlay,
    close: closeOverlay,
    detect: detect,
    handleUserText: handleUserText,
    scanSyllabus: scanSyllabus,
    getState: state,
    quests: QUESTS,
    rankThresholds: RANKS
  };
  // Alias kept for any older wiring that expects the full name.
  window.AriseSystem = window.KyrosArise;
})();
