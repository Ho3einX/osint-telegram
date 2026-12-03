(function () {
  "use strict";
  var D = JSON.parse(document.getElementById("teleint-data").textContent);
  var F = D.findings || [];
  var STATUSES = ["Confirmed", "Observed", "Probable", "Unverified", "Unavailable"];
  var COLORS = { Confirmed: "#2f81f7", Observed: "#0b3d91", Probable: "#58a6ff", Unverified: "#8a97a8", Unavailable: "#30363d" };

  function esc(v) {
    if (v === null || v === undefined) return "";
    return String(v).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function safeUrl(u) {
    if (!u || typeof u !== "string") return null;
    return /^https?:\/\//i.test(u) ? u : null;
  }
  function link(u, label) {
    var s = safeUrl(u);
    return s ? '<a href="' + esc(s) + '" target="_blank" rel="noopener noreferrer">' + esc(label || s) + "</a>" : esc(label || u || "");
  }
  function pill(status, label) {
    var base = (status || "").split(" ")[0];
    return '<span class="pill st-' + esc(base) + '">' + esc(label || status) + "</span>";
  }
  function conf(c) {
    var p = Math.round((c || 0) * 100);
    return '<span class="conf"><span class="bar"><i style="width:' + p + '%"></i></span><small>' + p + "%</small></span>";
  }
  function fmtTime(t) {
    if (!t) return "";
    var d = new Date(t);
    return isNaN(d) ? esc(t) : esc(d.toISOString().replace("T", " ").slice(0, 19) + " UTC");
  }
  function show(v) {
    if (v === null || v === undefined) return '<span class="muted">none</span>';
    if (typeof v === "object") {
      if (Array.isArray(v) && v.every(function (x) { return typeof x !== "object"; })) {
        return v.map(function (x) { return safeUrl(x) ? link(x) : esc(x); }).join(", ") || '<span class="muted">empty</span>';
      }
      return "<pre>" + esc(JSON.stringify(v, null, 2)) + "</pre>";
    }
    if (typeof v === "string" && safeUrl(v)) return link(v);
    return esc(v);
  }
  function byCat(cat) { return F.filter(function (f) { return f.category === cat; }); }
  function statusText(f) {
    if (f.status === "Unavailable") return pill("Unavailable", "Unavailable");
    return pill(f.status, f.status_label) + (f.absent ? ' <span class="pill st-Unavailable">does not exist</span>' : "");
  }

  var tableId = 0;
  function table(rows, cols, opts) {
    opts = opts || {};
    if (!rows.length) return '<div class="empty">' + esc(opts.empty || "No data collected for this section.") + "</div>";
    var id = "t" + (++tableId);
    var head = cols.map(function (c, i) { return '<th data-i="' + i + '">' + esc(c.label) + "</th>"; }).join("");
    var body = rows.map(function (r) {
      return "<tr>" + cols.map(function (c) { return '<td class="' + (c.cls || "") + '">' + c.render(r) + "</td>"; }).join("") + "</tr>";
    }).join("");
    var tools = '<div class="tools"><input type="search" placeholder="Filter rows" data-filter="' + id + '">' +
      '<select data-status="' + id + '"><option value="">All statuses</option>' +
      STATUSES.map(function (s) { return "<option>" + s + "</option>"; }).join("") + "</select>" +
      '<span class="muted">' + rows.length + " rows</span></div>";
    return tools + '<div style="overflow:auto"><table id="' + id + '"><thead><tr>' + head + "</tr></thead><tbody>" + body + "</tbody></table></div>";
  }
  var findingCols = [
    { label: "Field", render: function (f) { return "<b>" + esc(f.field) + "</b>" + (f.association ? '<br><span class="muted">' + esc(f.association.replace(/_/g, " ")) + "</span>" : ""); } },
    { label: "Value", cls: "val", render: function (f) { return show(f.value) + (f.notes ? '<div class="muted">' + esc(f.notes) + "</div>" : ""); } },
    { label: "Status", render: statusText },
    { label: "Confidence", render: function (f) { return conf(f.confidence); } },
    { label: "Source", render: function (f) { return esc(f.source) + (f.url ? "<br>" + link(f.url, "reference") : ""); } },
    { label: "Collected", render: function (f) { return fmtTime(f.collected_at); } },
    { label: "Evidence", render: function (f) {
      if (!f.evidence || !f.evidence.length) return '<span class="muted">-</span>';
      return "<details><summary>" + f.evidence.length + " item(s)</summary><div>" + f.evidence.map(function (e) {
        return "<div>" + esc(e.description) + " <span class=\"muted\">(" + esc(e.source) + ")</span> " + (e.url ? link(e.url, "link") : "") + "</div>";
      }).join("") + "</div></details>";
    } }
  ];

  function donut(counts) {
    var total = STATUSES.reduce(function (a, s) { return a + (counts[s] || 0); }, 0) || 1;
    var r = 52, c = 2 * Math.PI * r, off = 0, arcs = "";
    STATUSES.forEach(function (s) {
      var v = counts[s] || 0; if (!v) return;
      var len = c * v / total;
      arcs += '<circle r="' + r + '" cx="70" cy="70" fill="none" stroke="' + COLORS[s] + '" stroke-width="18" stroke-dasharray="' + len + " " + (c - len) + '" stroke-dashoffset="' + (-off) + '" transform="rotate(-90 70 70)"><title>' + s + ": " + v + "</title></circle>";
      off += len;
    });
    var legend = STATUSES.map(function (s) { return '<tspan x="160" dy="18">' + s + ": " + (counts[s] || 0) + "</tspan>"; }).join("");
    return '<svg viewBox="0 0 300 140" width="100%" height="150" role="img" aria-label="Status distribution">' + arcs +
      '<text x="70" y="75" text-anchor="middle" style="fill:#fff;font-size:18px;font-weight:700">' + (total === 1 && !F.length ? 0 : total) + "</text>" +
      '<text x="160" y="22">' + legend + "</text></svg>";
  }
  function bars(items, color) {
    if (!items.length) return '<div class="empty">No data</div>';
    var max = Math.max.apply(null, items.map(function (x) { return x[1]; })) || 1;
    var h = items.length * 22 + 6, out = "";
    items.forEach(function (it, i) {
      var w = Math.max(2, 170 * it[1] / max);
      out += '<text x="0" y="' + (i * 22 + 15) + '">' + esc(String(it[0]).slice(0, 22)) + "</text>" +
        '<rect x="120" y="' + (i * 22 + 4) + '" width="' + w + '" height="14" rx="3" fill="' + (color || "#2f81f7") + '"><title>' + esc(it[0]) + ": " + it[1] + "</title></rect>" +
        '<text x="' + (126 + w) + '" y="' + (i * 22 + 15) + '">' + it[1] + "</text>";
    });
    return '<svg viewBox="0 0 330 ' + h + '" width="100%" height="' + h + '">' + out + "</svg>";
  }
  function histogram(bins) {
    var max = Math.max.apply(null, bins.concat([1])), out = "";
    bins.forEach(function (v, i) {
      var h = 100 * v / max;
      out += '<rect x="' + (i * 29 + 6) + '" y="' + (110 - h) + '" width="22" height="' + h + '" fill="#2f81f7" opacity="' + (0.35 + i * 0.065) + '"><title>' + (i * 10) + "-" + (i * 10 + 10) + "%: " + v + "</title></rect>" +
        '<text x="' + (i * 29 + 17) + '" y="126" text-anchor="middle">' + i * 10 + "</text>";
    });
    return '<svg viewBox="0 0 300 132" width="100%" height="140">' + out + "</svg>";
  }
  function timelineChart(events) {
    var pts = events.map(function (e) { return new Date(e.at).getTime(); }).filter(function (t) { return !isNaN(t); });
    if (pts.length < 2) return '<div class="empty">Not enough dated events</div>';
    var min = Math.min.apply(null, pts), max = Math.max.apply(null, pts), span = (max - min) || 1, out = "";
    events.forEach(function (e, i) {
      var t = new Date(e.at).getTime(); if (isNaN(t)) return;
      var x = 10 + 280 * (t - min) / span, y = 20 + (i % 5) * 16;
      out += '<circle cx="' + x + '" cy="' + y + '" r="4" fill="' + (COLORS[(e.status || "").split(" ")[0]] || "#58a6ff") + '"><title>' + esc(e.at + " " + e.label) + "</title></circle>";
    });
    return '<svg viewBox="0 0 300 120" width="100%" height="130"><line x1="10" y1="104" x2="290" y2="104" stroke="#1a2433"/>' + out +
      '<text x="10" y="118">' + esc(new Date(min).toISOString().slice(0, 10)) + '</text><text x="290" y="118" text-anchor="end">' + esc(new Date(max).toISOString().slice(0, 10)) + "</text></svg>";
  }

  var M = D.meta || {}, I = D.identity || {};
  var sections = [];
  function add(id, title, count, html) { sections.push({ id: id, title: title, count: count, html: html }); }

  var sourcesCount = {};
  F.forEach(function (f) { sourcesCount[f.source] = (sourcesCount[f.source] || 0) + 1; });
  var srcItems = Object.keys(sourcesCount).map(function (k) { return [k, sourcesCount[k]]; }).sort(function (a, b) { return b[1] - a[1]; }).slice(0, 10);
  var catCount = {};
  F.forEach(function (f) { catCount[f.category] = (catCount[f.category] || 0) + 1; });
  var catItems = Object.keys(catCount).map(function (k) { return [k.replace(/_/g, " "), catCount[k]]; });
  var okMods = (D.modules || []).filter(function (m) { return m.ok; }).length;
  add("overview", "Investigation Overview", F.length,
    '<div class="grid">' +
    [["Target", (M.target_kind === "username" ? "@" : "") + (M.target || "")], ["Depth", M.depth], ["Findings", F.length],
     ["Modules ok", okMods + " / " + (D.modules || []).length], ["Duration", (M.duration_seconds || 0) + " s"],
     ["HTTP calls", (D.resources || {}).http_calls || 0], ["Correlations", (D.correlations || []).length],
     ["Contradictions", (D.contradictions || []).length]].map(function (k) {
      return '<div class="kpi"><div class="l">' + esc(k[0]) + '</div><div class="v">' + esc(k[1]) + "</div></div>";
    }).join("") + "</div>" +
    '<div class="charts"><div class="chart"><h3>Verification status</h3>' + donut(D.status_counts || {}) + "</div>" +
    '<div class="chart"><h3>Confidence distribution (%)</h3>' + histogram(D.confidence_histogram || [0, 0, 0, 0, 0, 0, 0, 0, 0, 0]) + "</div>" +
    '<div class="chart"><h3>Findings by source</h3>' + bars(srcItems) + "</div>" +
    '<div class="chart"><h3>Findings by category</h3>' + bars(catItems, "#58a6ff") + "</div></div>" +
    '<div class="legend">' + STATUSES.map(function (s) { return pill(s) + " " + esc({ Confirmed: "returned by Telegram itself", Observed: "third-party dataset or TELEINT snapshot", Probable: "multiple independent evidence, not confirmed", Unverified: "search or name match only", Unavailable: "source not queried or failed" }[s]); }).join("") + "</div>" +
    "<details><summary>Run details</summary><div>" + show({ investigation_id: M.investigation_id, operator: M.operator, modules: M.modules, started_at: M.started_at, finished_at: M.finished_at, version: M.version, retention_days: M.retention_days, funstat_sensitive_opt_in: M.funstat_sensitive, resources: D.resources }) + "</div></details>");

  var prof = byCat("profile");
  var avatar = safeUrl(I.photo_url) ? '<img alt="public profile photo" src="' + esc(I.photo_url) + '" referrerpolicy="no-referrer" onerror="this.parentNode.textContent=\'photo not available offline\'">' : "no public photo";
  add("profile", "Telegram User Profile", prof.length,
    '<div class="profile"><div class="avatar">' + avatar + "</div><div>" +
    '<div class="grid">' + [["Display name", I.display_name], ["Username", I.username ? "@" + I.username : null], ["Numeric ID", I.id], ["Type", I.kind]].map(function (k) {
      return '<div class="kpi"><div class="l">' + esc(k[0]) + '</div><div class="v" style="font-size:16px">' + (k[1] === null || k[1] === undefined ? '<span class="muted">not collected</span>' : esc(k[1])) + "</div></div>";
    }).join("") + "</div>" + (I.bio ? "<pre>" + esc(I.bio) + "</pre>" : "") + "</div></div><br>" + table(prof, findingCols));

  add("username", "Username Intelligence", byCat("username").length, table(byCat("username"), findingCols));
  var groups = byCat("group_channel");
  add("groups", "Public Groups and Channels", groups.length,
    '<div class="legend"><span><b>is target</b>: the entity itself</span><span><b>observed membership</b>: FunStat index (opt-in), not confirmed</span><span><b>public association</b>: public description or record names the username</span><span><b>search match</b>: co-occurrence only, never membership</span></div>' + table(groups, findingCols));

  var posts = byCat("message").filter(function (f) { return f.field === "post"; });
  var msum = byCat("message").filter(function (f) { return f.field !== "post"; });
  add("messages", "Public Message Discoveries", posts.length, table(msum, findingCols, { empty: "No message search was run." }) +
    table(posts, [
      { label: "Channel", render: function (f) { return "@" + esc(f.value.channel); } },
      { label: "Post", cls: "val", render: function (f) { var v = f.value; return esc(v.text || "") + (v.hashtags && v.hashtags.length ? '<div class="muted">#' + v.hashtags.map(esc).join(" #") + "</div>" : "") + (v.mentions && v.mentions.length ? '<div class="muted">@' + v.mentions.map(esc).join(" @") + "</div>" : "") + (v.urls && v.urls.length ? "<div>" + v.urls.slice(0, 5).map(function (u) { return link(u); }).join("<br>") + "</div>" : "") + (v.duplicate_of ? '<div class="muted">duplicate of ' + esc(v.duplicate_of) + "</div>" : ""); } },
      { label: "Date", render: function (f) { return fmtTime(f.value.date); } },
      { label: "Views", render: function (f) { return esc(f.value.views); } },
      { label: "Rank", render: function (f) { return esc(f.value.rank_score); } },
      { label: "Status", render: statusText },
      { label: "Link", render: function (f) { return link(f.url, "open"); } }
    ], { empty: "No public posts matched." }));

  var changes = byCat("profile_change");
  add("changes", "Profile Change Timeline", changes.length,
    '<p class="muted">Changes labelled <b>TELEINT snapshot</b> were observed directly between TELEINT\'s own snapshots. <b>FunStat history</b> entries are third-party historical records that TELEINT cannot independently recover.</p>' +
    '<div class="chart"><h3>Event timeline</h3>' + timelineChart(D.timeline || []) + "</div><br>" +
    '<div class="tl">' + (D.timeline || []).map(function (e) {
      return '<div class="ev"><div class="at">' + fmtTime(e.at) + "</div>" + esc(e.label) + " " + pill(e.status) + ' <span class="muted">' + esc(e.source) + "</span> " + (e.url ? link(e.url, "ref") : "") + "</div>";
    }).join("") + "</div>" + table(changes, findingCols));

  add("footprint", "Public Digital Footprint", byCat("footprint").length, table(byCat("footprint"), findingCols));
  add("external", "External API Results", byCat("external_api").length,
    table(byCat("external_api"), findingCols) + "<h3>Source health</h3>" + table(D.health || [], [
      { label: "Source", render: function (h) { return esc(h.source); } },
      { label: "Configured", render: function (h) { return h.configured ? "yes" : '<span class="muted">no</span>'; } },
      { label: "State", render: function (h) { return esc(h.state); } },
      { label: "OK / failed / cached", render: function (h) { return esc((h.ok || 0) + " / " + (h.failed || 0) + " / " + (h.cached || 0)); } },
      { label: "Last error", render: function (h) { return esc(h.last_error || ""); } }
    ]) + "<h3>FunStat credits</h3>" + show(D.funstat_usage || {}) + "<details><summary>All requests (" + (D.calls || []).length + ")</summary><div>" + table(D.calls || [], [
      { label: "Source", render: function (c) { return esc(c.source); } },
      { label: "Operation", render: function (c) { return esc(c.operation); } },
      { label: "Result", render: function (c) { return c.ok ? "ok" : "failed"; } },
      { label: "HTTP", render: function (c) { return esc(c.status_code); } },
      { label: "ms", render: function (c) { return esc(c.duration_ms); } },
      { label: "Cached", render: function (c) { return c.cached ? "yes" : ""; } },
      { label: "Cost", render: function (c) { return esc(c.cost); } },
      { label: "Error", render: function (c) { return esc(c.error || ""); } }
    ]) + "</div></details>");

  add("related", "Related Public Accounts", byCat("related_account").length,
    '<p class="muted">A shared username or display name is never treated as the same person. Matches stay <b>Unverified</b> unless independent evidence makes them <b>Probable</b>.</p>' + table(byCat("related_account"), findingCols));

  var corr = D.correlations || [], contra = D.contradictions || [];
  add("correlations", "Intelligence Correlations", corr.length + contra.length,
    "<h3>Correlations</h3>" + (corr.length ? corr.map(function (c) {
      return "<details><summary>" + pill(c.status) + " " + esc(c.description) + " " + conf(c.confidence) + "</summary><div>" + show(c) + "</div></details>";
    }).join("") : '<div class="empty">No cross-source correlations.</div>') +
    "<h3>Contradictions</h3>" + (contra.length ? contra.map(function (c) {
      return "<details open><summary>" + esc(c.field) + ": " + c.values.length + " differing values</summary><div>" + show(c.values) + '<div class="muted">' + esc(c.note) + "</div></div></details>";
    }).join("") : '<div class="empty">No contradictions between sources.</div>') +
    "<h3>Resolved entities</h3>" + table(D.entities || [], [
      { label: "Entity", render: function (e) { return esc(e.id) + (e.is_target ? " " + pill("Confirmed", "target") : ""); } },
      { label: "Keys", render: function (e) { return esc(e.keys.join(", ")); } },
      { label: "Sources", render: function (e) { return esc(e.sources.join(", ")); } },
      { label: "Findings", render: function (e) { return esc(e.findings); } }
    ]) + '<h3>Unavailable vs does not exist</h3><div class="gapbox"><div><h4>Unavailable (not collected)</h4>' +
    table((D.gaps || {}).unavailable || [], [
      { label: "Field", render: function (g) { return esc(g.field); } },
      { label: "Source", render: function (g) { return esc(g.source); } },
      { label: "Reason", render: function (g) { return esc(g.reason); } }
    ], { empty: "Every configured source answered." }) + "</div><div><h4>Checked: does not exist</h4>" +
    table((D.gaps || {}).does_not_exist || [], [
      { label: "Field", render: function (g) { return esc(g.field); } },
      { label: "Source", render: function (g) { return esc(g.source) + (g.url ? "<br>" + link(g.url, "ref") : ""); } },
      { label: "Note", render: function (g) { return esc(g.note); } }
    ], { empty: "No checked-and-absent values." }) + "</div></div>");

  add("sources", "Source References", (D.sources || []).length, table(D.sources || [], [
    { label: "Source", render: function (s) { return "<b>" + esc(s.source) + "</b>"; } },
    { label: "Reliability", render: function (s) { return conf(s.reliability) + " " + esc(s.reliability_band); } },
    { label: "Findings", render: function (s) { return esc(s.findings); } },
    { label: "Statuses", render: function (s) { return Object.keys(s.statuses).map(function (k) { return pill(k, k + " " + s.statuses[k]); }).join(" "); } },
    { label: "References", cls: "val", render: function (s) { return s.urls.length ? "<details><summary>" + s.urls.length + " URL(s)</summary><div>" + s.urls.map(function (u) { return "<div>" + link(u) + "</div>"; }).join("") + "</div></details>" : '<span class="muted">-</span>'; } }
  ]));

  add("logs", "Investigation Logs", (D.logs || []).length,
    "<h3>Audit trail</h3>" + table(D.audit || [], [
      { label: "Time", render: function (a) { return fmtTime(a.at); } },
      { label: "Actor", render: function (a) { return esc(a.actor); } },
      { label: "Action", render: function (a) { return esc(a.action); } },
      { label: "Details", cls: "val", render: function (a) { return show(a.details); } }
    ], { empty: "No audit entries in this report." }) + "<h3>Module results</h3>" + table(D.modules || [], [
      { label: "Module", render: function (m) { return esc(m.module) + ' <span class="muted">v' + esc(m.version) + "</span>"; } },
      { label: "Result", render: function (m) { return m.ok ? pill("Confirmed", "ok") : pill("Unavailable", m.skipped_reason ? "skipped" : "failed"); } },
      { label: "Findings", render: function (m) { return esc(m.findings); } },
      { label: "Requests", render: function (m) { return esc(m.calls); } },
      { label: "ms", render: function (m) { return esc(m.duration_ms); } },
      { label: "Detail", render: function (m) { return esc(m.error || m.skipped_reason || ""); } }
    ]) + "<h3>Log</h3>" + table(D.logs || [], [
      { label: "Time", render: function (l) { return fmtTime(l.at); } },
      { label: "Level", render: function (l) { return esc(l.level); } },
      { label: "Module", render: function (l) { return esc(l.module); } },
      { label: "Message", cls: "val", render: function (l) { return esc(l.message); } }
    ]));

  var nav = document.getElementById("nav"), main = document.getElementById("main");
  nav.innerHTML = sections.map(function (s, i) { return '<a href="#' + s.id + '"><span>' + (i + 1) + ". " + esc(s.title) + '</span><span class="n">' + s.count + "</span></a>"; }).join("");
  main.innerHTML = sections.map(function (s, i) { return '<section class="card" id="' + s.id + '"><h2><span class="idx">' + String(i + 1).padStart(2, "0") + "</span>" + esc(s.title) + '</h2><div class="body">' + s.html + "</div></section>"; }).join("");

  function applyFilter(id) {
    var t = document.getElementById(id); if (!t) return;
    var q = (document.querySelector('[data-filter="' + id + '"]').value || "").toLowerCase();
    var st = document.querySelector('[data-status="' + id + '"]').value;
    Array.prototype.forEach.call(t.tBodies[0].rows, function (r) {
      var txt = r.textContent.toLowerCase();
      r.style.display = (!q || txt.indexOf(q) >= 0) && (!st || txt.indexOf(st.toLowerCase()) >= 0) ? "" : "none";
    });
  }
  document.addEventListener("input", function (e) {
    var id = e.target.getAttribute("data-filter") || e.target.getAttribute("data-status");
    if (id) applyFilter(id);
    if (e.target.id === "global") {
      var q = e.target.value.toLowerCase();
      Array.prototype.forEach.call(document.querySelectorAll("section.card"), function (s) {
        s.style.display = !q || s.textContent.toLowerCase().indexOf(q) >= 0 ? "" : "none";
      });
    }
  });
  document.addEventListener("change", function (e) { var id = e.target.getAttribute("data-status"); if (id) applyFilter(id); });
  document.addEventListener("click", function (e) {
    if (e.target.tagName !== "TH") return;
    var th = e.target, t = th.closest("table"), i = +th.getAttribute("data-i"), asc = th.getAttribute("data-asc") !== "1";
    th.setAttribute("data-asc", asc ? "1" : "0");
    var rows = Array.prototype.slice.call(t.tBodies[0].rows);
    rows.sort(function (a, b) {
      var x = a.cells[i].textContent.trim(), y = b.cells[i].textContent.trim();
      var nx = parseFloat(x), ny = parseFloat(y);
      var r = !isNaN(nx) && !isNaN(ny) ? nx - ny : x.localeCompare(y);
      return asc ? r : -r;
    });
    rows.forEach(function (r) { t.tBodies[0].appendChild(r); });
  });
})();
