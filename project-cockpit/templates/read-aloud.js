/* read-aloud: a READ button for any HTML page.

   <script src="read-aloud.js" defer></script>

   Uses the browser's own voice (Web Speech API): free, no account, no server.
   READ starts from the top, or from the first paragraph on screen if you have
   scrolled down. PAUSE / RESUME, STOP, and a speed button (0.75x to 2x, kept
   per browser). The paragraph being read is highlighted and kept on screen.
   Only text that is showing is read: closed <details> and hidden parts are not.

   Options, all optional, as attributes on the script tag:
     data-root="main"      what to read (default: main, article, then body)
     data-skip=".log,.ad"  extra things never to read
     data-mount="header"   put the buttons inside this element
                           (default: floating, top right)
     data-lang="fr"        voice language (default: <html lang>, then the browser)
   One element can opt out with the attribute data-read-aloud="off".

   Two browser quirks are handled on purpose. Pause is "cancel and remember",
   because speechSynthesis.pause() is unreliable on iPhone Safari. Text goes
   out in short pieces, because Chrome silently stops long ones after about
   15 seconds. */
(function () {
  if (!("speechSynthesis" in window) || !window.SpeechSynthesisUtterance) return;
  var synth = window.speechSynthesis;
  var tag = document.currentScript;
  function opt(name) { return (tag && tag.getAttribute("data-" + name)) || ""; }

  var BLOCKS = "h1,h2,h3,h4,h5,h6,p,li,dt,dd,th,td,summary,figcaption,blockquote,div,section,article,main";
  var SKIP = "pre,.mermaid,script,style,noscript,template,svg,nav,footer,aside,button,input,select,textarea," +
             "[aria-hidden=true],[data-read-aloud=off]" + (opt("skip") ? "," + opt("skip") : "");
  var MAX = 220; // characters per utterance

  var queue = [];   // [{el, parts:[text...]}]
  var idx = 0;      // block index
  var part = 0;     // part index inside the block
  var state = "idle"; // idle | reading | paused
  var token = 0;    // bumps on every cancel, so stale onend events are ignored
  var voice = null;
  var wrap, mainBtn, stopBtn, speedBtn;
  var RATES = [0.75, 1, 1.25, 1.5, 1.75, 2];
  var RATE_KEY = "read-aloud-rate";
  var rate = 1;
  try { rate = parseFloat(localStorage.getItem(RATE_KEY)) || 1; } catch (e) {}
  if (RATES.indexOf(rate) < 0) rate = 1;

  function lang() {
    return opt("lang") || document.documentElement.lang || navigator.language || "en";
  }

  function pickVoice() {
    var want = lang().toLowerCase().replace("_", "-");
    var base = want.split("-")[0];
    var vs = (synth.getVoices() || []).filter(function (v) {
      return v.lang.toLowerCase().split(/[-_]/)[0] === base;
    });
    // on-device voices first, so the text stays on this computer
    var local = vs.filter(function (v) { return v.localService; });
    if (local.length) vs = local;
    var prefs = [/premium/i, /enhanced/i, /natural/i, /neural/i, /samantha/i];
    for (var i = 0; i < prefs.length; i++) {
      for (var j = 0; j < vs.length; j++) if (prefs[i].test(vs[j].name)) return vs[j];
    }
    var exact = vs.filter(function (v) { return v.lang.toLowerCase().replace("_", "-") === want; });
    return exact[0] || vs[0] || null;
  }

  // The text of this element only: nested blocks speak for themselves, and
  // anything skipped or hidden is left out. A space goes around every inner
  // tag, so "<b>Step 1</b><span>Title</span>" reads as separate words.
  function ownText(el) {
    var out = [];
    (function walk(node) {
      for (var c = node.firstChild; c; c = c.nextSibling) {
        if (c.nodeType === 3) { out.push(c.nodeValue); continue; }
        if (c.nodeType !== 1 || c.matches(SKIP) || c.matches(BLOCKS)) continue;
        var cs = getComputedStyle(c);
        if (cs.display === "none" || cs.visibility === "hidden") continue;
        out.push(" "); walk(c); out.push(" ");
      }
    })(el);
    return clean(out.join(""));
  }

  function clean(t) {
    return (t || "")
      .replace(/[\u{1F000}-\u{1FAFF}\u{2300}-\u{23FF}\u{25A0}-\u{25FF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}\u{FE0F}\u{200D}]/gu, " ")
      .replace(/https?:\/\/\S+/g, "link")
      .replace(/[|#*_`>]+/g, " ")
      .replace(/\s+([.,;:!?])(?=\s|$)/g, "$1")
      .replace(/\s+/g, " ")
      .trim();
  }

  function split(t) {
    if (t.length <= MAX) return [t];
    var out = [], buf = "";
    var bits = t.match(/[^.!?;:]+[.!?;:]*\s*/g) || [t];
    bits.forEach(function (b) {
      if ((buf + b).length > MAX && buf) { out.push(buf.trim()); buf = ""; }
      while (b.length > MAX) { // one huge sentence: cut on a space
        var cut = b.lastIndexOf(" ", MAX);
        if (cut < 40) cut = MAX;
        out.push(b.slice(0, cut).trim());
        b = b.slice(cut);
      }
      buf += b;
    });
    if (buf.trim()) out.push(buf.trim());
    return out;
  }

  function build() {
    var root = (opt("root") && document.querySelector(opt("root"))) ||
               document.querySelector("main") || document.querySelector("article") || document.body;
    var els = [root].concat(Array.prototype.slice.call(root.querySelectorAll(BLOCKS)));
    var q = [];
    for (var i = 0; i < els.length; i++) {
      var el = els[i];
      if (el.closest(SKIP)) continue;
      if (!onPage(el)) continue;
      var t = ownText(el);
      if (!/[\p{L}\p{N}]/u.test(t)) continue; // nothing to say
      q.push({ el: el, parts: split(t) });
    }
    return q;
  }

  // Is it really showing? (not hidden, and not inside a closed <details>,
  // except that details' own summary)
  function onPage(el) {
    if (!el.getClientRects().length || getComputedStyle(el).visibility === "hidden") return false;
    for (var d = el.closest("details"); d; d = d.parentElement && d.parentElement.closest("details")) {
      var s = el.closest("summary");
      if (!d.open && !(s && s.parentElement === d)) return false;
    }
    return true;
  }

  function firstOnScreen() {
    if ((window.scrollY || 0) < 200) return 0;
    for (var i = 0; i < queue.length; i++) {
      var r = queue[i].el.getBoundingClientRect();
      if (r.height > 0 && r.bottom > 80) return i;
    }
    return 0;
  }

  function mark(el) {
    var old = document.querySelectorAll(".ra-reading");
    for (var i = 0; i < old.length; i++) old[i].classList.remove("ra-reading");
    if (!el) return;
    el.classList.add("ra-reading");
    var r = el.getBoundingClientRect();
    if (r.top < 70 || r.bottom > window.innerHeight - 90) {
      el.scrollIntoView({ block: r.height > window.innerHeight - 160 ? "start" : "center", behavior: "smooth" });
    }
  }

  function speakNext() {
    if (state !== "reading") return;
    if (idx >= queue.length) { stop(); return; }
    var blk = queue[idx];
    if (part === 0) mark(blk.el);
    var u = new SpeechSynthesisUtterance(blk.parts[part]);
    if (voice) { u.voice = voice; u.lang = voice.lang; } else { u.lang = lang(); }
    u.rate = rate;
    var my = token;
    u.onend = function () {
      if (my !== token) return;
      part++;
      if (part >= blk.parts.length) { idx++; part = 0; }
      speakNext();
    };
    u.onerror = u.onend;
    synth.speak(u);
  }

  function cancel() { token++; synth.cancel(); }

  function start() {
    voice = voice || pickVoice();
    if (state === "idle") {
      queue = build();
      if (!queue.length) return;
      idx = firstOnScreen();
      part = 0;
    }
    cancel();
    state = "reading";
    paint();
    speakNext();
  }

  function cycleRate() {
    rate = RATES[(RATES.indexOf(rate) + 1) % RATES.length];
    try { localStorage.setItem(RATE_KEY, String(rate)); } catch (e) {}
    if (state === "reading") { cancel(); speakNext(); } // redo this bit at the new speed
    paint();
  }

  function pause() { cancel(); part = 0; state = "paused"; paint(); }

  function stop() { cancel(); state = "idle"; idx = 0; part = 0; mark(null); paint(); }

  function paint() {
    if (!mainBtn) return;
    mainBtn.textContent = state === "reading" ? "PAUSE" : state === "paused" ? "RESUME" : "READ";
    mainBtn.setAttribute("aria-label", state === "reading" ? "Pause reading" : "Read this page aloud");
    stopBtn.hidden = state === "idle";
    speedBtn.hidden = state === "idle";
    speedBtn.textContent = rate + "x";
    speedBtn.setAttribute("aria-label", "Reading speed " + rate + " times. Tap to change.");
  }

  function addStyles() {
    var st = document.createElement("style");
    st.textContent =
      ".ra{display:inline-flex;gap:6px}" +
      ".ra--float{position:fixed;top:calc(8px + env(safe-area-inset-top));" +
      "right:max(8px,env(safe-area-inset-right));z-index:9999}" +
      ".ra__btn{min-height:36px;min-width:52px;padding:0 12px;font:700 13px/1 system-ui,sans-serif;" +
      "letter-spacing:.04em;color:#fff;background:#00796b;border:1px solid rgba(255,255,255,.35);" +
      "border-radius:8px;cursor:pointer}" +
      ".ra__stop{background:#b71c1c}.ra__speed{background:#37474f}" +
      ".ra__btn[hidden]{display:none}" +
      ".ra-reading{background:rgba(255,213,79,.35)!important;outline:2px solid #f9a825;outline-offset:2px}" +
      "@media print{.ra{display:none}}";
    document.head.appendChild(st);
  }

  function mount() {
    if (document.querySelector(".ra")) return;
    addStyles();
    wrap = document.createElement("div");
    wrap.className = "ra";
    mainBtn = document.createElement("button");
    mainBtn.type = "button";
    mainBtn.className = "ra__btn";
    mainBtn.addEventListener("click", function () {
      if (state === "reading") pause(); else start();
    });
    stopBtn = document.createElement("button");
    stopBtn.type = "button";
    stopBtn.className = "ra__btn ra__stop";
    stopBtn.textContent = "STOP";
    stopBtn.setAttribute("aria-label", "Stop reading");
    stopBtn.addEventListener("click", stop);
    speedBtn = document.createElement("button");
    speedBtn.type = "button";
    speedBtn.className = "ra__btn ra__speed";
    speedBtn.addEventListener("click", cycleRate);
    wrap.appendChild(speedBtn);
    wrap.appendChild(stopBtn);
    wrap.appendChild(mainBtn); // last, so READ and PAUSE sit in the same spot
    var home = opt("mount") && document.querySelector(opt("mount"));
    if (!home) wrap.classList.add("ra--float");
    (home || document.body).appendChild(wrap);
    paint();
  }

  if (synth.onvoiceschanged !== undefined) {
    synth.addEventListener("voiceschanged", function () { voice = pickVoice(); });
  }
  window.addEventListener("pagehide", function () { cancel(); });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mount);
  } else {
    mount();
  }
})();
