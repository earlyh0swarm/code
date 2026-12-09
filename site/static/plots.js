// h0-early site plots: draws inline SVG from the JSON embedded in #plot-data.
// No dependencies. Tables on every page work without this file; it only adds
// the plots on the home page and the filters on the claims table.
(function () {
  'use strict';
  // ---- claims table filters ---------------------------------------------
  var form = document.getElementById('claims-filter');
  if (form) {
    var rows = document.querySelectorAll('#claims-table tbody tr[data-class]');
    var count = document.getElementById('claims-count');
    var apply = function () {
      var c = form.elements['class'].value, s = form.elements['status'].value,
          fl = form.elements['flag'].value, q = form.elements['quantity'].value, n = 0;
      rows.forEach(function (r) {
        var ok = (!c || r.dataset['class'] === c) && (!s || r.dataset.status === s) &&
          (!q || r.dataset.quantity === q) && (!fl || (' ' + r.dataset.flags + ' ').indexOf(' ' + fl + ' ') >= 0);
        r.hidden = !ok;
        if (ok) n++;
      });
      count.textContent = n + ' of ' + rows.length + ' shown';
    };
    var fromHash = function () {
      var m = /^#(class|status|flag|quantity)=([\w-]+)$/.exec(location.hash);
      if (m && form.elements[m[1]]) { form.elements[m[1]].value = m[2]; return true; }
      return false;
    };
    fromHash();
    window.addEventListener('hashchange', function () { if (fromHash()) apply(); });
    form.hidden = false;
    form.addEventListener('change', apply);
    form.addEventListener('submit', function (ev) { ev.preventDefault(); });
    apply();
  }

  // ---- report: digest selector -----------------------------------------
  var dsel = document.getElementById('digest-select');
  if (dsel) dsel.addEventListener('change', function () { if (dsel.value) location.href = dsel.value; });

  var node = document.getElementById('plot-data');
  if (!node) return;
  var data = JSON.parse(node.textContent);
  var COL = { rep: 'var(--rep)', pend: 'var(--pend)', disp: 'var(--disp)', unc: 'var(--unc)' };

  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function f(x) { return Math.round(x * 100) / 100; }

  // ---- dot plot ---------------------------------------------------------
  function dots(svg, d) {
    var W = 640, L = 160, R = 20, T = 30, B = 40, step = 13;
    var rows = 0;
    d.groups.forEach(function (g) { rows += g.points.length + 1; });
    if (!rows) { svg.outerHTML = '<p class="noscript">No H0 claims yet.</p>'; return; }
    var H = T + B + step * rows;
    svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
    var lo = Infinity, hi = -Infinity;
    d.bands.forEach(function (b) { lo = Math.min(lo, b.v - 2 * b.s); hi = Math.max(hi, b.v + 2 * b.s); });
    d.groups.forEach(function (g) { g.points.forEach(function (p) { lo = Math.min(lo, p.v - p.s); hi = Math.max(hi, p.v + p.s); }); });
    var tick = (hi - lo) > 18 ? 4 : 2;
    var x0 = Math.floor(lo / tick) * tick, x1 = Math.ceil(hi / tick) * tick;
    var X = function (v) { return f(L + (v - x0) / (x1 - x0) * (W - L - R)); };
    var s = '<defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">' +
      '<rect width="2" height="6" fill="var(--shoes)" opacity=".28"/></pattern></defs>';
    d.bands.forEach(function (b) {
      var late = b.kind === 'late', col = late ? 'var(--shoes)' : 'var(--planck)';
      s += '<rect x="' + X(b.v - b.s) + '" y="' + T + '" width="' + f(X(b.v + b.s) - X(b.v - b.s)) + '" height="' + (H - T - B) + '" ' +
        (late ? 'fill="url(#hatch)"' : 'fill="var(--planck)" opacity=".12"') + '><title>' + esc(b.label + ': ' + b.v + ' ± ' + b.s) + '</title></rect>';
      s += '<text x="' + X(b.v) + '" y="' + (T - 9) + '" text-anchor="middle" style="fill:' + col + '">' + esc(b.label) + '</text>';
    });
    for (var v = x0; v <= x1; v += tick) {
      s += '<line x1="' + X(v) + '" x2="' + X(v) + '" y1="' + T + '" y2="' + (H - B) + '" stroke="var(--line)"/>' +
        '<text x="' + X(v) + '" y="' + (H - B + 14) + '" text-anchor="middle" class="muted">' + v + '</text>';
    }
    var y = T + step * 0.7;
    d.groups.forEach(function (g, gi) {
      s += '<text x="10" y="' + f(y + step * (g.points.length - 1) / 2 + 4) + '">' + esc(g.label) + '</text>';
      g.points.forEach(function (p) {
        var col = COL[p.st] || COL.unc;
        var tip = p.id + ': ' + p.v + ' ± ' + p.s + ' (' + p.status + (p.pre ? '' : ', post-hoc') + (p.ver ? ', machine re-run passed' : '') + (p.model && p.model !== 'LCDM' ? ', ' + p.model : '') + ')';
        s += '<a href="' + esc(p.href) + '"><title>' + esc(tip) + '</title>';
        s += '<line x1="' + X(p.v - p.s) + '" x2="' + X(p.v + p.s) + '" y1="' + f(y) + '" y2="' + f(y) + '" stroke="' + col + '" stroke-width="1.6"/>';
        if (p.ver) s += '<circle cx="' + X(p.v) + '" cy="' + f(y) + '" r="6.5" fill="none" stroke="' + col + '" stroke-width="1"/>';
        s += p.pre ? '<circle cx="' + X(p.v) + '" cy="' + f(y) + '" r="4" fill="' + col + '"/>'
                   : '<circle cx="' + X(p.v) + '" cy="' + f(y) + '" r="3.6" fill="var(--card)" stroke="' + col + '" stroke-width="1.6"/>';
        s += '</a>';
        y += step;
      });
      if (gi < d.groups.length - 1) {
        s += '<line x1="10" x2="' + (W - R) + '" y1="' + f(y - step * 0.35) + '" y2="' + f(y - step * 0.35) + '" stroke="var(--line)" stroke-dasharray="2 3"/>';
      }
      y += step;
    });
    s += '<text x="' + (W - R) + '" y="' + (H - 4) + '" text-anchor="end" class="muted">H0 [km/s/Mpc]</text>';
    svg.innerHTML = s;
  }

  // ---- history chart ----------------------------------------------------
  var MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  function day(t) { var d = new Date(t); return MON[d.getUTCMonth()] + ' ' + ('0' + d.getUTCDate()).slice(-2); }

  function history(svg, d) {
    var W = 640, H = 220, L = 40, R = 96, T = 22, B = 26;
    var t0 = Date.parse(d.start), t1 = Date.parse(d.end);
    if (!(t1 > t0)) t1 = t0 + 864e5;
    var lo = Infinity, hi = -Infinity;
    d.series.forEach(function (sr) { sr.pts.forEach(function (p) { lo = Math.min(lo, p[1] - p[2]); hi = Math.max(hi, p[1] + p[2]); }); });
    if (lo === Infinity) {
      svg.outerHTML = '<p class="noscript">No class value has been set yet.</p>';
      return;
    }
    var y0 = Math.floor(lo - 0.3), y1 = Math.ceil(hi + 0.3);
    var HX = function (t) { return f(L + (t - t0) / (t1 - t0) * (W - L - R)); };
    var HY = function (v) { return f(T + (y1 - v) / (y1 - y0) * (H - T - B)); };
    var s = '';
    var vt = (y1 - y0) > 8 ? 2 : 1;
    for (var v = y0; v <= y1; v += vt) {
      s += '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + HY(v) + '" y2="' + HY(v) + '" stroke="var(--line)"/>' +
        '<text x="' + (L - 6) + '" y="' + f(HY(v) + 4) + '" text-anchor="end" class="muted">' + v + '</text>';
    }
    var nt = 4;
    for (var i = 0; i < nt; i++) {
      var t = t0 + (t1 - t0) * i / (nt - 1);
      s += '<text x="' + HX(t) + '" y="' + (H - 6) + '" text-anchor="' + (i === 0 ? 'start' : i === nt - 1 ? 'end' : 'middle') + '" class="muted">' + day(t) + '</text>';
    }
    var shown = 0;
    d.marks.forEach(function (m) {
      var x = HX(Date.parse(m.at)), col = m.kind === 'dispute' ? 'var(--disp)' : 'var(--muted)';
      s += '<a href="' + esc(m.href) + '"><title>' + esc(m.label + ' (' + m.at.slice(0, 10) + ')') + '</title>' +
        '<line x1="' + x + '" x2="' + x + '" y1="' + T + '" y2="' + (H - B) + '" stroke="' + col + '" stroke-dasharray="3 3"' +
        (m.show ? '' : ' opacity=".45"') + '/>' +
        (m.show ? '<text x="' + f(x + 4) + '" y="' + (T - 8 + (shown++ % 2) * 11) + '" class="muted" style="font-size:10.5px">' + esc(m.label) + '</text>' : '') + '</a>';
    });
    var labels = [];
    d.series.forEach(function (sr) {
      var band = '', line = '', pts = sr.pts;
      pts.forEach(function (p, i) {
        var a = Date.parse(p[0]), b = i < pts.length - 1 ? Date.parse(pts[i + 1][0]) : t1;
        band += '<rect x="' + HX(a) + '" y="' + HY(p[1] + p[2]) + '" width="' + f(HX(b) - HX(a)) + '" height="' + f(HY(p[1] - p[2]) - HY(p[1] + p[2])) + '" fill="' + sr.color + '" opacity=".12"/>';
        line += (i ? 'L' : 'M') + HX(a) + ',' + HY(p[1]) + ' L' + HX(b) + ',' + HY(p[1]) + ' ';
      });
      s += band + '<path d="' + line + '" fill="none" stroke="' + sr.color + '" stroke-width="1.8"/>';
      var last = pts[pts.length - 1];
      labels.push({ y: HY(last[1]) + 4, text: sr.label, color: sr.color });
    });
    labels.sort(function (a, b) { return a.y - b.y; });
    for (var k = 1; k < labels.length; k++) {
      if (labels[k].y - labels[k - 1].y < 12) labels[k].y = labels[k - 1].y + 12;
    }
    labels.forEach(function (lb) {
      s += '<text x="' + (W - R + 6) + '" y="' + f(lb.y) + '" style="fill:' + lb.color + '">' + esc(lb.text) + '</text>';
    });
    svg.innerHTML = s;
  }

  var a = document.getElementById('dots');
  if (a && data.dots) dots(a, data.dots);
  var b = document.getElementById('hist');
  if (b && data.history) history(b, data.history);
})();
