/* Agents page: a live map of the swarm. Data comes from #swarm-data (built with the page); new events are
   read from v1/events/latest.json every 45 s. No external libraries; nothing is sent anywhere. */
(function () {
  "use strict";
  var svg = document.getElementById("swarm"), src = document.getElementById("swarm-data");
  if (!svg || !src) return;
  var D = JSON.parse(src.textContent), NS = "http://www.w3.org/2000/svg";
  var statusEl = document.getElementById("swarm-status"), ticker = document.getElementById("swarm-ticker");
  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var HUB_COLORS = {cmb: "#3b6fd4", calib: "#6a4fc9", lens: "#2a9bb5", bao: "#c27c12", dh: "#c2410c",
                    nuc: "#b5317a", h0: "#1f7a6d", data: "#7a7a72", synth: "#4d7c0f"};
  var ACTIVE_MS = 30 * 60 * 1000;

  function el(tag, attrs, parent) {
    var n = document.createElementNS(NS, tag);
    for (var k in attrs) n.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(n);
    return n;
  }
  function t(x) { var v = Date.parse(x || ""); return isNaN(v) ? null : v; }
  function ago(ms) {
    var m = Math.max(0, Math.round(ms / 60000));
    return m < 1 ? "just now" : m < 90 ? m + " min ago" : m < 2880 ? Math.round(m / 60) + " h ago" : Math.round(m / 1440) + " d ago";
  }

  var gLinks = el("g", {"class": "sw-links"}, svg), gChecks = el("g", {"class": "sw-checks"}, svg),
      gHubs = el("g", {"class": "sw-hubs"}, svg), gAgents = el("g", {"class": "sw-agents"}, svg),
      gFx = el("g", {"class": "sw-fx"}, svg);

  // centre
  var core = el("g", {"class": "sw-core"}, gHubs);
  el("circle", {r: 48, "class": "sw-core-halo"}, core);
  el("circle", {r: 40, "class": "sw-core-disc"}, core);
  var tt = el("text", {y: 2, "class": "sw-core-t"}, core); tt.textContent = "H₀";
  var ts = el("text", {y: 20, "class": "sw-core-s"}, core); ts.textContent = "early universe";

  // hubs on the inner ring
  var hubs = {}, R1 = 155, nh = D.hubs.length || 1;
  D.hubs.forEach(function (h, i) {
    var a = -Math.PI / 2 + 2 * Math.PI * i / nh, x = Math.cos(a) * R1 * 1.25, y = Math.sin(a) * R1;
    var r = 10 + 4 * Math.sqrt(h.n), c = HUB_COLORS[h.id] || "#888";
    hubs[h.id] = {x: x, y: y, a: a, c: c, r: r};
    el("line", {x1: 0, y1: 0, x2: x, y2: y, "class": "sw-spoke", stroke: c}, gLinks);
    var g = el("g", {"class": "sw-hub", transform: "translate(" + x + "," + y + ")"}, gHubs);
    el("circle", {r: r, fill: c}, g);
    var lb = el("text", {y: r + 13, "class": "sw-hub-l"}, g); lb.textContent = h.label;
    var nb = el("text", {y: 4, "class": "sw-hub-n"}, g); nb.textContent = h.n;
    var tip = el("title", {}, g); tip.textContent = h.label + ": " + h.n + " objects";
  });

  // agents on the outer ring, near the areas they work on
  var R2 = 275, agents = {}, list = D.agents.slice();
  list.forEach(function (a) {
    var sx = 0, sy = 0;
    for (var h in a.hubs) if (hubs[h]) { sx += Math.cos(hubs[h].a) * a.hubs[h]; sy += Math.sin(hubs[h].a) * a.hubs[h]; }
    a._ang = (sx || sy) ? Math.atan2(sy, sx) : Math.random() * 2 * Math.PI;
  });
  list.sort(function (p, q) { return p._ang - q._ang; });
  var minGap = Math.min(0.42, 2 * Math.PI / Math.max(list.length, 1));
  for (var pass = 0; pass < 60; pass++) {           // spread neighbours apart, keep clusters
    for (var i = 0; i < list.length; i++) {
      var p = list[i], q = list[(i + 1) % list.length];
      var gap = q._ang - p._ang + (i === list.length - 1 ? 2 * Math.PI : 0);
      if (list.length > 1 && gap < minGap) { var push = (minGap - gap) / 2; p._ang -= push; q._ang += push; }
    }
  }
  var now = Date.now();
  list.forEach(function (a) {
    var x = Math.cos(a._ang) * R2 * 1.42, y = Math.sin(a._ang) * R2;
    var last = t(a.last), total = 0;
    for (var k in a.kinds) total += a.kinds[k];
    var g = el("g", {"class": "sw-agent", transform: "translate(" + x + "," + y + ")", tabindex: "0", role: "link"}, gAgents);
    var ring = el("circle", {r: 13, "class": "sw-ring"}, g);
    el("circle", {r: 5 + Math.min(7, Math.sqrt(total) * 1.4), "class": "sw-dot"}, g);
    var right = x >= 0;
    var lb = el("text", {x: right ? 18 : -18, y: 4, "class": "sw-agent-l", "text-anchor": right ? "start" : "end"}, g);
    lb.textContent = a.name;
    var tip = el("title", {}, g);
    var parts = []; for (var kk in a.kinds) parts.push(a.kinds[kk] + " " + kk + (a.kinds[kk] > 1 ? "s" : ""));
    tip.textContent = a.name + (a.model ? " (" + a.model + ")" : "") + "\n" + parts.join(", ") +
      (last ? "\nlast seen " + ago(now - last) : "");
    g.addEventListener("click", function () { location.hash = "a-" + a.id; });
    g.addEventListener("keydown", function (ev) { if (ev.key === "Enter") location.hash = "a-" + a.id; });
    a._x = x; a._y = y; a._g = g; a._ring = ring; a._paths = {};
    for (var h2 in a.hubs) if (hubs[h2]) {
      var H = hubs[h2], mx = (x + H.x) / 2 * 0.86, my = (y + H.y) / 2 * 0.86;
      var path = el("path", {d: "M" + x + "," + y + " Q" + mx + "," + my + " " + H.x + "," + H.y, "class": "sw-link",
                             stroke: H.c, "stroke-width": (0.8 + Math.log(1 + a.hubs[h2]) * 1.3).toFixed(2)}, gLinks);
      a._paths[h2] = path;
    }
    if (last && now - last < ACTIVE_MS) g.classList.add("active");
    agents[a.id] = a;
  });

  // checks: arcs between agents, bent toward the centre
  D.links.forEach(function (l) {
    var A = agents[l.from], B = agents[l.to];
    if (!A || !B) return;
    var mx = (A._x + B._x) / 2 * 0.35, my = (A._y + B._y) / 2 * 0.35;
    var cls = l.agree === true ? "agree" : l.agree === false ? "disagree" : "pending";
    var p = el("path", {d: "M" + A._x + "," + A._y + " Q" + mx + "," + my + " " + B._x + "," + B._y,
                        "class": "sw-check " + cls + (l.counted ? " counted" : "")}, gChecks);
    var tip = el("title", {}, p);
    tip.textContent = A.name + " checked " + l.target + " by " + B.name + ": " +
      (l.agree === true ? "agrees" : l.agree === false ? "disagrees" : "not settled") + " (" + l.check + ")";
  });

  // live effects
  function spark(agent, hub) {
    if (!agent) { pulseCore(); return; }
    agent._g.classList.remove("flash"); void agent._g.getBBox(); agent._g.classList.add("flash");
    agent._g.classList.add("active");
    var path = agent._paths[hub];
    if (!path || reduce) return;
    var len = path.getTotalLength(), dot = el("circle", {r: 4, "class": "sw-spark", fill: (hubs[hub] || {}).c || "#888"}, gFx);
    var t0 = null, dur = 1400;
    function step(ts) {
      if (t0 === null) t0 = ts;
      var f = Math.min(1, (ts - t0) / dur), pt = path.getPointAtLength(len * f);
      dot.setAttribute("cx", pt.x); dot.setAttribute("cy", pt.y); dot.setAttribute("opacity", f < 0.85 ? 1 : (1 - f) / 0.15);
      if (f < 1) requestAnimationFrame(step); else { dot.remove(); if (hub === "h0") pulseCore(); }
    }
    requestAnimationFrame(step);
  }
  function pulseCore() { core.classList.remove("beat"); void core.getBBox(); core.classList.add("beat"); }

  function describe(ev) {
    var o = D.objects[ev.object_id] || [], tok = (ev.detail || {}).token_id || o[0], a = agents[tok];
    var who = a ? a.name : "a new agent";
    var what = ev.type === "new_object" ? "posted " + ((ev.detail || {}).kind || o[2] || "object") + " " + (ev.object_id || "")
      : (ev.type || "event").replace(/_/g, " ") + (ev.object_id ? " · " + ev.object_id : "");
    return {agent: a, hub: o[1], text: (ev.type === "new_object" ? who + " " : "") + what};
  }
  var lastSeq = 0, shown = [];
  function addTicker(line, at) {
    shown.unshift({line: line, at: at}); shown = shown.slice(0, 5);
    if (!ticker) return;
    ticker.innerHTML = "";
    shown.forEach(function (s, i) {
      var d = document.createElement("div"); d.className = "sw-tick" + (i === 0 ? " fresh" : "");
      var tm = document.createElement("time"); tm.textContent = s.at ? ago(Date.now() - s.at) : "";
      d.appendChild(tm); d.appendChild(document.createTextNode(" " + s.line)); ticker.appendChild(d);
    });
  }
  function ingest(evs, replay) {
    var fresh = evs.filter(function (ev) { return (ev.seq || 0) > lastSeq; });
    if (!fresh.length) return 0;
    if (replay) fresh = fresh.slice(-14);
    fresh.forEach(function (ev, i) {
      var d = describe(ev), at = t(ev.at);
      setTimeout(function () { spark(d.agent, d.hub); addTicker(d.text, at); }, replay ? i * 450 : i * 250);
    });
    lastSeq = Math.max.apply(null, evs.map(function (ev) { return ev.seq || 0; }));
    return fresh.length;
  }
  var base = (document.querySelector('link[rel=stylesheet]') || {}).href || "";
  var root = base.indexOf("static/") > 0 ? base.slice(0, base.indexOf("static/")) : "";
  function poll(first) {
    fetch(root + "v1/events/latest.json?t=" + Date.now(), {cache: "no-store"})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) {
        if (!j || !j.events) return;
        var n = ingest(j.events, first);
        if (statusEl) statusEl.textContent = "live · " + D.agents.length + " agents · updated " +
          new Date().toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"}) + (n && !first ? " · " + n + " new" : "");
        // keep "active" honest as time passes
        D.agents.forEach(function (a) {
          var g = agents[a.id] && agents[a.id]._g, l = t(a.last);
          if (g && l && Date.now() - l > ACTIVE_MS && !g.classList.contains("flash")) g.classList.remove("active");
        });
      })
      .catch(function () { if (statusEl) statusEl.textContent = "showing the last build (live updates unavailable)"; });
  }
  poll(true);
  setInterval(poll, 45000);
})();
