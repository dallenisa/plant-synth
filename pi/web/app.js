"use strict";
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var settings = [];          // as served by /api/settings
  var saved = {};             // key -> value last saved on the Pi
  var engine = null;          // "bowl" | "classic" | null
  var busy = false;
  var lastStatus = null;      // the engine's status.json from the last poll

  function api(method, url, body) {
    return fetch(url, {
      method: method,
      headers: { "Content-Type": "application/json" },
      body: method === "GET" ? undefined : JSON.stringify(body || {}),
      cache: "no-store"
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) {
        if (!r.ok || j.ok === false) throw new Error(j.error || ("HTTP " + r.status));
        return j;
      });
    });
  }

  var toastTimer;
  function toast(msg, bad) {
    var t = $("toast");
    t.textContent = msg;
    t.className = "show" + (bad ? " bad" : "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.className = ""; }, bad ? 5000 : 2800);
  }

  function fmt(s, v) { return Number(v).toFixed(s.decimals); }

  // ---------------------------------------------------------------- settings
  function build(data) {
    var root = $("groups");
    root.textContent = "";
    settings = data.settings;
    data.groups.forEach(function (g) {
      var box = document.createElement("section");
      box.className = "card group";
      var h = document.createElement("h2");
      h.textContent = g.title;
      box.appendChild(h);
      settings.filter(function (s) { return s.group === g.id; }).forEach(function (s) {
        var wrap = document.createElement("div");
        wrap.className = "setting";
        wrap.id = "set-" + s.key;
        var row = document.createElement("div");
        row.className = "row";
        var lab = document.createElement("label");
        lab.htmlFor = "in-" + s.key;
        lab.textContent = s.key;
        var val = document.createElement("output");
        val.className = "val";
        val.htmlFor = "in-" + s.key;
        row.appendChild(lab);
        row.appendChild(val);
        var inp = document.createElement("input");
        inp.type = "range";
        inp.id = "in-" + s.key;
        inp.min = s.min; inp.max = s.max; inp.step = s.step; inp.value = s.value;
        s.el = { wrap: wrap, inp: inp, val: val };
        inp.addEventListener("input", function () { refresh(s); });
        var help = document.createElement("p");
        help.className = "help";
        help.textContent = s.help + " (default " + fmt(s, s.default) + ")";
        wrap.appendChild(row);
        wrap.appendChild(inp);
        wrap.appendChild(help);
        box.appendChild(wrap);
        saved[s.key] = s.value;
        refresh(s);
      });
      root.appendChild(box);
    });
    $("undo").disabled = !data.can_undo;
  }

  function refresh(s) {
    var v = parseFloat(s.el.inp.value);
    s.el.val.textContent = fmt(s, v);
    s.el.wrap.classList.toggle("changed", Math.abs(v - saved[s.key]) > s.step / 2);
  }

  function collect() {
    var out = {};
    settings.forEach(function (s) { out[s.key] = parseFloat(s.el.inp.value); });
    return out;
  }

  function setBusy(b) {
    busy = b;
    ["save", "reset"].forEach(function (id) { $(id).disabled = b; });
    $("undo").disabled = b || !$("undo").dataset.can;
  }

  function adopt(data) {
    build(data);
    $("undo").dataset.can = data.can_undo ? "1" : "";
    $("undo").disabled = !data.can_undo;
  }

  // The bowl engine re-reads bowl_settings.txt about once a second, so nothing needs restarting.
  // (An older engine that doesn't report live_reload still gets the restart.)
  function apply(what) {
    if (engine === "classic") return Promise.resolve(what + " (classic engine is running; it has no bowl settings)");
    if (lastStatus && lastStatus.live_reload) return Promise.resolve(what + " and applied live");
    return api("POST", "/api/restart", { engine: "bowl" }).then(function () {
      return what + " and applied (engine restarted)";
    });
  }

  function run(promise, fail) {
    setBusy(true);
    return promise.then(function (msg) { toast(msg); })
      .catch(function (e) { toast((fail || "Failed") + ": " + e.message, true); })
      .then(function () { setBusy(false); });
  }

  $("save").addEventListener("click", function () {
    if (busy) return;
    run(api("PUT", "/api/settings", { settings: collect() }).then(function (d) {
      adopt(d);
      var note = d.clamped && d.clamped.length ? " (adjusted: " + d.clamped.join(", ") + ")" : "";
      return apply("Saved").then(function (m) { return m + note; });
    }), "Save failed");
  });

  $("undo").addEventListener("click", function () {
    if (busy) return;
    run(api("POST", "/api/settings/undo").then(function (d) {
      adopt(d);
      return apply("Restored the previous settings");
    }), "Undo failed");
  });

  $("reset").addEventListener("click", function () {
    if (busy) return;
    if (!window.confirm("Reset all settings to their defaults?")) return;
    run(api("POST", "/api/settings/reset").then(function (d) {
      adopt(d);
      return apply("Defaults restored");
    }), "Reset failed");
  });

  Array.prototype.forEach.call(document.querySelectorAll(".engine button"), function (b) {
    b.addEventListener("click", function () {
      var name = b.dataset.engine;
      if (busy || name === engine) return;
      run(api("POST", "/api/engine", { engine: name }).then(function () {
        engine = name;
        markEngine();
        return (name === "bowl" ? "Bowl" : "Classic") + " engine started, and it will start at boot";
      }), "Switch failed");
    });
  });

  $("restart").addEventListener("click", function () {
    if (busy) return;
    run(api("POST", "/api/restart", { engine: engine || "bowl" }).then(function () {
      return "Engine restarting…";
    }), "Restart failed");
  });

  function markEngine() {
    Array.prototype.forEach.call(document.querySelectorAll(".engine button"), function (b) {
      b.setAttribute("aria-pressed", b.dataset.engine === engine ? "true" : "false");
    });
  }

  // ---------------------------------------------------------------- status
  function ago(ts) {
    var s = Math.max(0, Date.now() / 1000 - ts);
    return s < 90 ? Math.round(s) + " s ago" : Math.round(s / 60) + " min ago";
  }

  function paint(j) {
    var dot = $("dot"), st = j.status;
    engine = j.engine;
    lastStatus = st;
    $("boot-note").textContent = j.boot ? "Starts at boot: " + (j.boot === "bowl" ? "Bowl" : "Classic") + " engine." : "";
    markEngine();
    $("age").textContent = "";
    if (!j.engine) {
      dot.className = "dot bad";
      $("state").textContent = "No engine running";
    } else if (j.engine === "classic") {
      dot.className = "dot ok";
      $("state").textContent = "Classic engine running";
    } else if (!st) {
      dot.className = "dot warn";
      $("state").textContent = "Bowl engine starting…";
    } else if (!st.connected) {
      dot.className = "dot warn";
      $("state").textContent = st.input && st.input.indexOf("live") !== 0 ? "Bowl running (" + st.input.split(" (")[0].toLowerCase() + ")" : "Bowl running – no plant signal";
    } else {
      dot.className = "dot ok";
      $("state").textContent = "Bowl running";
    }
    var live = j.engine === "bowl" && st;
    $("s-reading").textContent = live && st.reading != null ? st.reading.toFixed(3) : "–";
    $("s-range").textContent = live && st.range ? "range " + st.range[0].toFixed(3) + "–" + st.range[1].toFixed(3) : "";
    $("s-preset").textContent = live ? st.preset : "–";
    $("s-pname").textContent = live ? st.preset_name : "";
    $("s-rub").textContent = live ? st.rub.toFixed(2) : "–";
    $("m-rub").style.width = live ? Math.round(100 * Math.min(1, st.rub)) + "%" : "0";
    $("s-bri").textContent = live ? st.brightness.toFixed(2) : "–";
    $("m-bri").style.width = live ? Math.round(100 * Math.min(1, st.brightness)) + "%" : "0";
    $("s-cpu").textContent = live ? Math.round(st.cpu) + " %" : "–";
    $("s-event").textContent = live && st.last_event ? st.last_event.kind + " " + ago(st.last_event.at) : "–";
    if (live) $("age").textContent = "";
  }

  function poll() {
    if (document.hidden) return;
    fetch("/api/status", { cache: "no-store" })
      .then(function (r) { return r.json(); })
      .then(paint)
      .catch(function () {
        $("dot").className = "dot bad";
        $("state").textContent = "Can't reach the Pi";
      });
  }


  // ---------------------------------------------------------------- presets
  var P = null;               // as served by /api/presets: {presets, defaults, can_undo, file, problem}
  var inst = null;            // /api/instruments
  var editing = null;         // index of the preset being edited, or null for the list
  var draft = null;           // the edited copy
  var NOTES = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"];
  var INTERVALS = ["unison", "minor 2nd", "major 2nd", "minor 3rd", "major 3rd", "fourth", "tritone", "fifth",
    "minor 6th", "major 6th", "minor 7th", "major 7th", "octave", "octave + minor 2nd", "ninth",
    "octave + minor 3rd", "octave + major 3rd", "octave + fourth", "octave + tritone", "twelfth",
    "octave + minor 6th", "octave + major 6th", "octave + minor 7th", "octave + major 7th", "two octaves"];
  var BOWL_NAMES = ["Crystal bowl", "Tibetan bowl", "Crystal drone", "Tibetan drone", "Binaural drone"];

  function clone(o) { return JSON.parse(JSON.stringify(o)); }
  function same(a, b) { return JSON.stringify(a) === JSON.stringify(b); }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function interval(n) { return INTERVALS[n] + " (+" + n + ")"; }

  function instName(spec) {
    if (!spec) return "No drone";
    if (spec.font === "gm") {
      if (spec.bank === 128) return spec.program === 0 ? "Standard drum kit" : "Drum kit, program " + spec.program;
      return inst ? inst.gm[spec.program] : "GM program " + spec.program;
    }
    var hit = inst && inst.bowls.filter(function (b) { return b.bank === spec.bank && b.program === spec.program; })[0];
    return hit ? hit.name : (BOWL_NAMES[spec.program] || "Bowls program " + spec.program);
  }

  function bowlSummary(p) {
    var b = p.bowl;
    var pitch = b.pitch_class === null ? "follows root" : NOTES[b.pitch_class];
    var comp = b.companions.length ? " + " + b.companions.map(function (c) { return INTERVALS[c]; }).join(", ") : "";
    return (b.material === "metal" ? "Metal" : "Crystal") + " · " + pitch + comp + (b.binaural ? " · binaural" : "");
  }

  function openPresets() {
    if (!inst) {
      api("GET", "/api/instruments").then(function (d) { inst = d; buildPanels(); if (P) renderList(); if (editing !== null) fillEditor(); })
        .catch(function (e) { toast("Couldn't load instrument names: " + e.message, true); });
    }
    if (!P) {
      api("GET", "/api/presets").then(adoptPresets).catch(function (e) { toast("Couldn't load presets: " + e.message, true); });
    }
  }

  function adoptPresets(d) {
    P = d;
    var pb = $("p-problem");
    pb.hidden = !d.problem;
    pb.textContent = d.problem ? "presets.json can't be used (" + d.problem + "). The engines are using their built-in presets until you save here." : "";
    $("p-undo").disabled = !d.can_undo;
    $("ed-undo").disabled = !d.can_undo;
    renderList();
    if (editing !== null) { draft = clone(P.presets[editing]); fillEditor(); }
  }

  function renderList() {
    var box = $("p-cards");
    box.textContent = "";
    P.presets.forEach(function (p, i) {
      var b = el("button", "pcard");
      b.type = "button";
      var n = el("span", "num", String(i + 1));
      n.style.background = p.colour;
      b.appendChild(n);
      b.appendChild(el("b", null, p.name));
      b.appendChild(el("small", null, bowlSummary(p) + " · " + instName(p.classic.melody)));
      b.addEventListener("click", function () { openEditor(i); });
      box.appendChild(b);
    });
  }

  // ---- the editor
  function openEditor(i) {
    editing = i;
    draft = clone(P.presets[i]);
    $("p-list").hidden = true;
    $("p-editor").hidden = false;
    document.body.classList.add("editing");
    ["melody", "drone"].forEach(function (w) { $("panel-" + w).hidden = true; $("pick-" + w).setAttribute("aria-expanded", "false"); });
    fillEditor();
    window.scrollTo(0, 0);
  }

  function closeEditor() {
    if (draft && !same(draft, P.presets[editing]) && !window.confirm("Discard your unsaved changes to this preset?")) return;
    editing = null;
    draft = null;
    $("p-editor").hidden = true;
    $("p-list").hidden = false;
    document.body.classList.remove("editing");
  }

  function dirty() { return editing !== null && !same(draft, P.presets[editing]); }

  function fillEditor() {
    if (editing === null) return;
    $("ed-title").textContent = "Preset " + (editing + 1);
    $("ed-swatch").style.background = draft.colour;
    $("ed-name").value = draft.name;
    $("ed-colour").value = draft.colour;
    Array.prototype.forEach.call($("ed-material").children, function (b) {
      b.setAttribute("aria-pressed", b.dataset.v === draft.bowl.material ? "true" : "false");
    });
    $("ed-pitch").value = draft.bowl.pitch_class === null ? "" : String(draft.bowl.pitch_class);
    $("ed-binaural").checked = draft.bowl.binaural;
    fillComps();
    ["melody", "drone"].forEach(function (w) { $("pick-" + w).textContent = instName(draft.classic[w]); });
    $("ed-save").textContent = dirty() ? "Save •" : "Save";
    $("ed-note").textContent = inst && inst.bowls_note && ["melody", "drone"].some(function (w) {
      return draft.classic[w] && draft.classic[w].font === "bowls"; }) ? "Bowls: " + inst.bowls_note + "." : "";
  }

  function touched() {
    $("ed-save").textContent = dirty() ? "Save •" : "Save";
    $("ed-swatch").style.background = draft.colour;
  }

  function fillComps() {
    var box = $("ed-comps");
    box.textContent = "";
    draft.bowl.companions.forEach(function (c, k) {
      var row = el("div", "comp");
      var sel = el("select");
      sel.setAttribute("aria-label", "Companion bowl " + (k + 1) + " interval above the main bowl");
      INTERVALS.forEach(function (_, n) { var o = el("option", null, interval(n)); o.value = n; sel.appendChild(o); });
      sel.value = c;
      sel.addEventListener("change", function () { draft.bowl.companions[k] = parseInt(sel.value, 10); touched(); });
      var rm = el("button", "ghost", "✕");
      rm.type = "button";
      rm.setAttribute("aria-label", "Remove companion bowl " + (k + 1));
      rm.addEventListener("click", function () { draft.bowl.companions.splice(k, 1); fillComps(); touched(); });
      row.appendChild(sel);
      row.appendChild(rm);
      box.appendChild(row);
    });
    $("ed-addcomp").disabled = draft.bowl.companions.length >= 3;
  }

  // ---- instrument pickers: search + groups (GM families, Drums, Bowls)
  function groups(w) {
    var out = [];
    if (w === "drone") out.push({ title: "", items: [{ name: "No drone", num: "", spec: null }] });
    inst.families.forEach(function (f, i) {
      var end = i + 1 < inst.families.length ? inst.families[i + 1].start : 128;
      var items = [];
      for (var n = f.start; n < end; n++) items.push({ name: inst.gm[n], num: n, spec: { font: "gm", bank: 0, program: n } });
      out.push({ title: f.name, items: items });
    });
    out.push({ title: "Drums", items: [{ name: inst.drums.name, num: "", spec: { font: "gm", bank: inst.drums.bank, program: inst.drums.program } }] });
    out.push({ title: "Bowls", items: inst.bowls.map(function (b) {
      return { name: b.name, num: b.program, spec: { font: "bowls", bank: b.bank, program: b.program } };
    }) });
    return out.filter(function (g) { return g.items.length; });
  }

  function buildPanels() {
    ["melody", "drone"].forEach(function (w) {
      var panel = $("panel-" + w);
      panel.textContent = "";
      var search = el("input");
      search.type = "search";
      search.placeholder = "Search instruments";
      search.setAttribute("aria-label", "Search " + w + " instruments");
      var list = el("div", "list");
      var none = el("p", "none", "No instrument matches.");
      none.hidden = true;
      var gs = [];                                   // {h: heading, members: [{b, text, spec}]}
      groups(w).forEach(function (g) {
        var rec = { h: el("h3", null, g.title || "Off"), members: [] };
        list.appendChild(rec.h);
        g.items.forEach(function (it) {
          var b = el("button", "item");
          b.type = "button";
          b.appendChild(el("span", null, it.name));
          b.appendChild(el("span", null, it.num === "" ? "" : String(it.num)));
          b.addEventListener("click", function () {
            draft.classic[w] = it.spec ? clone(it.spec) : null;
            panel.hidden = true;
            $("pick-" + w).setAttribute("aria-expanded", "false");
            fillEditor();
          });
          list.appendChild(b);
          rec.members.push({ b: b, text: (it.name + " " + g.title).toLowerCase(), spec: it.spec });
        });
        gs.push(rec);
      });
      panel._groups = gs;
      panel._search = search;
      panel._none = none;
      search.addEventListener("input", function () { filterPanel(panel); });
      panel.appendChild(search);
      panel.appendChild(list);
      panel.appendChild(none);
    });
  }

  function filterPanel(panel) {
    var q = panel._search.value.trim().toLowerCase(), any = false;
    panel._groups.forEach(function (g) {
      var shown = 0;
      g.members.forEach(function (m) {
        var ok = !q || m.text.indexOf(q) >= 0;
        m.b.hidden = !ok;
        if (ok) shown++;
      });
      g.h.hidden = !shown;
      if (shown) any = true;
    });
    panel._none.hidden = any;
  }

  function togglePanel(w) {
    var panel = $("panel-" + w);
    var open = panel.hidden;
    ["melody", "drone"].forEach(function (x) { $("panel-" + x).hidden = true; $("pick-" + x).setAttribute("aria-expanded", "false"); });
    if (!open) return;
    if (!inst || !panel._groups) { toast("Instrument names are still loading…", true); return; }
    var cur = draft.classic[w], now = null;
    panel._groups.forEach(function (g) {
      g.members.forEach(function (m) {
        var on = (!m.spec && !cur) || (m.spec && cur && m.spec.font === cur.font && m.spec.bank === cur.bank && m.spec.program === cur.program);
        m.b.setAttribute("aria-current", on ? "true" : "false");
        if (on) now = m.b;
      });
    });
    panel._search.value = "";
    filterPanel(panel);
    panel.hidden = false;
    $("pick-" + w).setAttribute("aria-expanded", "true");
    if (now) panel.querySelector(".list").scrollTop = Math.max(0, now.offsetTop - 80);
    if (window.matchMedia && window.matchMedia("(hover: hover)").matches) panel._search.focus();
  }

  // ---- editor controls
  $("ed-name").addEventListener("input", function () { draft.name = this.value; touched(); });
  $("ed-colour").addEventListener("input", function () { draft.colour = this.value; touched(); });
  Array.prototype.forEach.call($("ed-material").children, function (b) {
    b.addEventListener("click", function () {
      draft.bowl.material = b.dataset.v;
      Array.prototype.forEach.call($("ed-material").children, function (x) {
        x.setAttribute("aria-pressed", x === b ? "true" : "false");
      });
      touched();
    });
  });
  (function () {
    var sel = $("ed-pitch"), o = el("option", null, "Follow the root setting");
    o.value = "";
    sel.appendChild(o);
    NOTES.forEach(function (n, i) { var x = el("option", null, n + "  (the octave nearest the root)"); x.value = i; sel.appendChild(x); });
    sel.addEventListener("change", function () { draft.bowl.pitch_class = sel.value === "" ? null : parseInt(sel.value, 10); touched(); });
  })();
  $("ed-addcomp").addEventListener("click", function () {
    if (draft.bowl.companions.length < 3) { draft.bowl.companions.push(7); fillComps(); touched(); }
  });
  $("ed-binaural").addEventListener("change", function () { draft.bowl.binaural = this.checked; touched(); });
  $("pick-melody").addEventListener("click", function () { togglePanel("melody"); });
  $("pick-drone").addEventListener("click", function () { togglePanel("drone"); });
  $("ed-back").addEventListener("click", closeEditor);

  function savePresets() {
    var list = clone(P.presets);
    list[editing] = clone(draft);
    return api("PUT", "/api/presets", { presets: list }).then(function (d) { adoptPresets(d); return d; });
  }

  $("ed-save").addEventListener("click", function () {
    if (busy) return;
    run(savePresets().then(function () { return "Saved: the engine picks it up within a second or two"; }), "Save failed");
  });

  $("ed-preview").addEventListener("click", function () {
    if (busy) return;
    var n = editing + 1;
    var saved = dirty();       // the engine plays what is saved, so unsaved edits are saved first (Undo brings the old ones back)
    run((saved ? savePresets() : Promise.resolve()).then(function () {
      return api("POST", "/api/preview", { preset: n });
    }).then(function () {
      return (saved ? "Saved. " : "") + "Previewing preset " + n + " for 20 s, then the board's preset returns";
    }), "Preview failed");
  });

  $("ed-reset").addEventListener("click", function () {
    draft = clone(P.defaults[editing]);
    fillEditor();
    toast("Preset " + (editing + 1) + " is back to its default: press Save to keep it");
  });

  function undoPresets() {
    if (busy) return;
    run(api("POST", "/api/presets/undo").then(function (d) { adoptPresets(d); return "Restored the previous presets"; }), "Undo failed");
  }
  $("ed-undo").addEventListener("click", undoPresets);
  $("p-undo").addEventListener("click", undoPresets);
  $("p-reset-all").addEventListener("click", function () {
    if (busy) return;
    if (!window.confirm("Put all six presets back to their defaults?")) return;
    run(api("POST", "/api/presets/reset").then(function (d) { adoptPresets(d); return "All presets reset (Undo brings yours back)"; }), "Reset failed");
  });

  // ---------------------------------------------------------------- logs
  var logTimer = null, logPaused = false, logBusy = false, logText = "";

  function showView(v) {
    var logs = v === "logs";
    ["controls", "presets", "logs"].forEach(function (n) {
      $("view-" + n).hidden = n !== v;
      document.body.classList.toggle("view-" + n, n === v);
      $("tab-" + n).setAttribute("aria-selected", n === v ? "true" : "false");
    });
    document.body.classList.toggle("editing", v === "presets" && editing !== null);
    if (v === "presets") openPresets();
    clearInterval(logTimer);
    logTimer = null;
    if (logs) {
      loadLogs(true);
      logTimer = setInterval(function () { if (!logPaused && !document.hidden) loadLogs(false); }, 2000);
    }
  }

  function loadLogs(force) {
    if (logBusy) return;
    logBusy = true;
    var box = $("log-box");
    fetch("/api/logs?lines=300&unit=" + encodeURIComponent($("log-unit").value), { cache: "no-store" })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) {
        if (!r.ok || j.ok === false) throw new Error(j.error || ("HTTP " + r.status));
        return j;
      }); })
      .then(function (j) {
        var text = j.lines.join("\n");
        if (!force && text === logText) return;
        logText = text;
        var atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 24;
        var top = box.scrollTop;
        box.textContent = "";
        if (!j.lines.length) box.textContent = "(no log lines yet)";
        j.lines.forEach(function (l, i) {
          var span = document.createElement("span");
          if (/error|failed/i.test(l)) span.className = "err";
          span.textContent = l + (i < j.lines.length - 1 ? "\n" : "");
          box.appendChild(span);
        });
        box.scrollTop = atBottom || force ? box.scrollHeight : top;   // stick to the bottom unless scrolled up
        $("log-note").textContent = "This boot only; the log lives in RAM and is erased on reboot.";
      })
      .catch(function (e) {
        var hint = /permission|not seen|no journal|access/i.test(e.message) ? " (is the service user in the systemd-journal group?)" : "";
        $("log-note").textContent = "Couldn't read logs: " + e.message + hint;
      })
      .then(function () { logBusy = false; });
  }

  Array.prototype.forEach.call(document.querySelectorAll(".tabs button"), function (b) {
    b.addEventListener("click", function () { showView(b.dataset.view); });
  });
  $("log-unit").addEventListener("change", function () { loadLogs(true); });
  $("log-pause").addEventListener("click", function () {
    logPaused = !logPaused;
    $("log-pause").setAttribute("aria-pressed", logPaused ? "true" : "false");
    $("log-pause").textContent = logPaused ? "Resume" : "Pause";
    if (!logPaused) loadLogs(false);
  });
  $("log-copy").addEventListener("click", function () {
    var done = function () { toast("Copied"); };
    var fallback = function () {
      var ta = document.createElement("textarea");
      ta.value = logText;
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand("copy") ? done() : toast("Copy failed", true); } catch (e) { toast("Copy failed", true); }
      document.body.removeChild(ta);
    };
    if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(logText).then(done, fallback);
    else fallback();       // plain http://<pi>:9999 isn't a secure context
  });

  api("GET", "/api/settings").then(adopt).catch(function (e) { toast("Couldn't load settings: " + e.message, true); });
  poll();
  setInterval(poll, 1000);
  document.addEventListener("visibilitychange", poll);
})();
