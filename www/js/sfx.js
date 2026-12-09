/* =====================================================================
   KyrosSFX — procedural sci-fi sound effects with the Web Audio API.
   Zero external audio files. One lazily-created AudioContext, resumed
   on the first user gesture (Android WebView autoplay policy).
   Cues: SYSTEM_ACTIVATE, SCAN_SYLLABUS, QUEST_COMPLETE (plus UI ticks).
   ===================================================================== */
(function () {
  var ctx = null;
  var master = null;

  function ensure() {
    if (ctx) return ctx;
    var AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return null;
    ctx = new AC();
    master = ctx.createGain();
    master.gain.value = 0.22;
    master.connect(ctx.destination);
    return ctx;
  }

  function resume() {
    var c = ensure();
    if (c && c.state === "suspended") c.resume().catch(function () {});
    return c;
  }

  // A single enveloped oscillator note.
  function tone(c, opts) {
    var t0 = opts.at || c.currentTime;
    var osc = c.createOscillator();
    var gain = c.createGain();
    osc.type = opts.type || "sine";
    osc.frequency.setValueAtTime(opts.from || 440, t0);
    if (opts.to != null) {
      osc.frequency.exponentialRampToValueAtTime(Math.max(1, opts.to), t0 + (opts.dur || 0.2));
    }
    var peak = opts.peak == null ? 0.5 : opts.peak;
    gain.gain.setValueAtTime(0.0001, t0);
    gain.gain.exponentialRampToValueAtTime(peak, t0 + (opts.attack || 0.01));
    gain.gain.exponentialRampToValueAtTime(0.0001, t0 + (opts.dur || 0.2));
    osc.connect(gain);
    var node = gain;
    if (opts.filterTo && c.createBiquadFilter) {
      var filter = c.createBiquadFilter();
      filter.type = "lowpass";
      filter.frequency.setValueAtTime(opts.filterFrom || 2400, t0);
      filter.frequency.exponentialRampToValueAtTime(opts.filterTo, t0 + (opts.dur || 0.2));
      gain.connect(filter);
      node = filter;
    }
    node.connect(master);
    osc.start(t0);
    osc.stop(t0 + (opts.dur || 0.2) + 0.05);
  }

  // Filtered noise burst, useful for scan sweeps.
  function noise(c, dur, opts) {
    opts = opts || {};
    var len = Math.max(1, Math.floor(c.sampleRate * dur));
    var buf = c.createBuffer(1, len, c.sampleRate);
    var data = buf.getChannelData(0);
    for (var i = 0; i < len; i++) {
      var env = Math.pow(1 - i / len, opts.decay || 2);
      data[i] = (Math.random() * 2 - 1) * env;
    }
    var src = c.createBufferSource();
    src.buffer = buf;
    var filter = c.createBiquadFilter();
    filter.type = "bandpass";
    filter.Q.value = opts.q || 4;
    filter.frequency.setValueAtTime(opts.from || 400, c.currentTime);
    filter.frequency.exponentialRampToValueAtTime(opts.to || 3000, c.currentTime + dur);
    var g = c.createGain();
    g.gain.value = opts.gain == null ? 0.5 : opts.gain;
    src.connect(filter);
    filter.connect(g);
    g.connect(master);
    src.start();
  }

  var BANKS = {
    SYSTEM_ACTIVATE: function (c) {
      var t = c.currentTime;
      tone(c, { type: "sine", from: 180, to: 720, dur: 0.42, peak: 0.55, at: t });
      tone(c, { type: "triangle", from: 360, to: 1440, dur: 0.5, peak: 0.28, at: t + 0.06 });
      tone(c, { type: "sine", from: 90, to: 60, dur: 0.6, peak: 0.4, at: t });
    },
    SCAN_SYLLABUS: function (c) {
      var t = c.currentTime;
      for (var i = 0; i < 7; i++) {
        tone(c, { type: "square", from: 900 + i * 90, to: 1200 + i * 140, dur: 0.09, peak: 0.16, at: t + i * 0.09 });
      }
      noise(c, 0.9, { from: 300, to: 4200, gain: 0.25, q: 6 });
    },
    QUEST_COMPLETE: function (c) {
      var t = c.currentTime;
      var notes = [523.25, 659.25, 783.99, 1046.5];
      notes.forEach(function (f, i) {
        tone(c, { type: "triangle", from: f, to: f, dur: 0.3, peak: 0.4, at: t + i * 0.11 });
        tone(c, { type: "sine", from: f * 2, to: f * 2, dur: 0.26, peak: 0.12, at: t + i * 0.11 });
      });
      tone(c, { type: "sine", from: 261.63, to: 523.25, dur: 0.7, peak: 0.18, at: t + 0.44 });
    },
    UI_TICK: function (c) {
      tone(c, { type: "square", from: 1300, to: 900, dur: 0.045, peak: 0.1 });
    },
    ERROR: function (c) {
      tone(c, { type: "sawtooth", from: 220, to: 110, dur: 0.3, peak: 0.18 });
    }
  };

  function play(name) {
    var c = resume();
    if (!c) return false;
    var bank = BANKS[name] || BANKS.UI_TICK;
    try { bank(c); return true; } catch (e) { return false; }
  }

  window.KyrosSFX = { play: play, resume: resume };
})();
