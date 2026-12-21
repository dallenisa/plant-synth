"use strict";
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var settings = [];          // as served by /api/settings
  var saved = {};             // key -> value last saved on the Pi
  var engine = null;          // "bowl" | "classic" | null
  var busy = false;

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

  // Apply = restart the bowl engine so it re-reads the file. Only meaningful if it is the one running.
  function apply(what) {
    if (engine === "classic") return Promise.resolve(what + " (classic engine is running; it has no bowl settings)");
    return api("POST", "/api/restart", { engine: "bowl" }).then(function () {
      return what + " and applied";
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
        return (name === "bowl" ? "Bowl" : "Classic") + " engine started";
      }), "Switch failed");
    });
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

  // ---------------------------------------------------------------- logs
  var logTimer = null, logPaused = false, logBusy = false, logText = "";

  function showView(v) {
    var logs = v === "logs";
    $("view-controls").hidden = logs;
    $("view-logs").hidden = !logs;
    document.body.classList.toggle("view-logs", logs);
    ["controls", "logs"].forEach(function (n) { $("tab-" + n).setAttribute("aria-selected", n === v ? "true" : "false"); });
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
