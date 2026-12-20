/* ============================================================================
   کلاد فارسی usage heartbeat (bead pcg-hcr).

   The app's server.py POSTs /ping once at start and every 24 h while it runs:
     {"id": "<32 hex, random per install>", "v": "1.17.0", "ed": "web"|"terminal",
      "os": "windows"|"linux"|"mac"|"other", "mode": "window"|"serve"}
   Nothing else is accepted and nothing else is stored: no IP, no headers, no
   timestamp finer than the day. This Worker never calls console.log, so the
   request is not written to Workers logs by us either.

   GET /stats?key=<STATS_KEY> draws the counts. STATS_KEY is a Worker secret.
   Bindings: DB (D1, schema.sql), STATS_KEY (secret).
   ========================================================================= */

const ID = /^[0-9a-f]{32}$/;
const VERSION = /^\d{1,3}\.\d{1,3}\.\d{1,3}$/;
const EDITIONS = new Set(["web", "terminal"]);
const SYSTEMS = new Set(["windows", "linux", "mac", "other"]);
const MODES = new Set(["window", "serve"]);

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/ping" && request.method === "POST") return ping(request, env);
    if (url.pathname === "/stats" && request.method === "GET") return stats(url, env);
    return new Response("not found", { status: 404 });
  },
};

const today = (offset = 0) =>
  new Date(Date.now() - offset * 86400000).toISOString().slice(0, 10);

async function ping(request, env) {
  let body;
  try {
    const text = await request.text();
    if (text.length > 512) throw new Error("too long");
    body = JSON.parse(text);
  } catch (err) {
    return new Response(null, { status: 400 });
  }
  if (!body || !ID.test(body.id) || !VERSION.test(body.v) || !EDITIONS.has(body.ed)
      || !SYSTEMS.has(body.os) || !MODES.has(body.mode)) {
    return new Response(null, { status: 400 });
  }
  const day = today();
  await env.DB.batch([
    env.DB.prepare(
      "INSERT INTO pings (day, id, ed, v, os, mode) VALUES (?, ?, ?, ?, ?, ?) "
      + "ON CONFLICT (day, id, ed) DO UPDATE SET v = excluded.v, os = excluded.os, "
      + "mode = excluded.mode",
    ).bind(day, body.id, body.ed, body.v, body.os, body.mode),
    env.DB.prepare(
      "INSERT INTO installs (id, first_day, last_day) VALUES (?, ?, ?) "
      + "ON CONFLICT (id) DO UPDATE SET last_day = excluded.last_day",
    ).bind(body.id, day, day),
  ]);
  return new Response(null, { status: 204 });
}

function sameKey(given, wanted) {
  if (typeof given !== "string" || typeof wanted !== "string" || !wanted) return false;
  const a = new TextEncoder().encode(given);
  const b = new TextEncoder().encode(wanted);
  if (a.length !== b.length) return false;
  return crypto.subtle.timingSafeEqual(a, b);
}

const fa = (n) => Number(n ?? 0).toLocaleString("fa-IR");
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

async function stats(url, env) {
  if (!sameKey(url.searchParams.get("key"), env.STATS_KEY)) {
    return new Response("not found", { status: 404 });
  }
  const one = (sql, ...args) => env.DB.prepare(sql).bind(...args).first("n");
  const [d1, d7, d30, installs, fresh7] = await Promise.all([
    one("SELECT COUNT(DISTINCT id) AS n FROM pings WHERE day >= ?", today()),
    one("SELECT COUNT(DISTINCT id) AS n FROM pings WHERE day >= ?", today(6)),
    one("SELECT COUNT(DISTINCT id) AS n FROM pings WHERE day >= ?", today(29)),
    one("SELECT COUNT(*) AS n FROM installs"),
    one("SELECT COUNT(*) AS n FROM installs WHERE first_day >= ?", today(6)),
  ]);
  const { results: daily } = await env.DB.prepare(
    "SELECT day, COUNT(DISTINCT id) AS n FROM pings WHERE day >= ? GROUP BY day ORDER BY day",
  ).bind(today(29)).all();
  const { results: versions } = await env.DB.prepare(
    "SELECT ed, v, COUNT(DISTINCT id) AS n FROM pings WHERE day >= ? "
    + "GROUP BY ed, v ORDER BY n DESC, v DESC",
  ).bind(today(6)).all();
  const { results: systems } = await env.DB.prepare(
    "SELECT os, mode, COUNT(DISTINCT id) AS n FROM pings WHERE day >= ? "
    + "GROUP BY os, mode ORDER BY n DESC",
  ).bind(today(6)).all();

  const peak = Math.max(1, ...daily.map((r) => r.n));
  const bars = daily.map((r) => `<tr><td dir="ltr">${esc(r.day)}</td><td>`
    + `<span class="bar" style="inline-size:${Math.round((r.n / peak) * 100)}%"></span>`
    + `</td><td>${fa(r.n)}</td></tr>`).join("");
  const rows = (list, cells) => list.map((r) => `<tr>${cells(r)}</tr>`).join("")
    || `<tr><td colspan="3">هنوز چیزی نیست</td></tr>`;
  const edName = { web: "وب", terminal: "ترمینال" };

  const html = `<!doctype html><html dir="rtl" lang="fa"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>آمار کلاد فارسی</title>
<style>
body{font-family:Vazirmatn,Tahoma,sans-serif;background:#1e1e1e;color:#ddd;margin:24px;line-height:1.9}
h1{font-size:20px;margin:0 0 16px} h2{font-size:15px;margin:24px 0 8px;color:#bbb}
.cards{display:flex;gap:12px;flex-wrap:wrap}
.card{background:#2b2b2b;border-radius:8px;padding:12px 16px;min-inline-size:120px}
.card b{display:block;font-size:24px;color:#fff} .card span{color:#aaa;font-size:13px}
table{border-collapse:collapse;inline-size:100%;max-inline-size:640px}
td,th{padding:4px 8px;text-align:start;font-size:13px;border-block-end:1px solid #333}
td:nth-child(2){inline-size:60%} .bar{display:block;block-size:10px;background:#d97757;border-radius:3px}
</style>
<h1>آمار استفاده از کلاد فارسی</h1>
<div class="cards">
<div class="card"><b>${fa(d1)}</b><span>امروز</span></div>
<div class="card"><b>${fa(d7)}</b><span>۷ روز گذشته</span></div>
<div class="card"><b>${fa(d30)}</b><span>۳۰ روز گذشته</span></div>
<div class="card"><b>${fa(installs)}</b><span>همهٔ نصب‌ها</span></div>
<div class="card"><b>${fa(fresh7)}</b><span>نصب تازه در ۷ روز</span></div>
</div>
<h2>کاربران فعال هر روز (۳۰ روز)</h2>
<table>${daily.length ? bars : rows([], () => "")}</table>
<h2>نسخه‌ها در ۷ روز گذشته</h2>
<table><tr><th>نسخه</th><th>شماره</th><th>کاربر</th></tr>
${rows(versions, (r) => `<td>${esc(edName[r.ed] ?? r.ed)}</td><td dir="ltr">${esc(r.v)}</td><td>${fa(r.n)}</td>`)}</table>
<h2>سیستم در ۷ روز گذشته</h2>
<table><tr><th>سیستم</th><th>اجرا</th><th>کاربر</th></tr>
${rows(systems, (r) => `<td dir="ltr">${esc(r.os)}</td><td>${r.mode === "serve" ? "سرور" : "پنجره"}</td><td>${fa(r.n)}</td>`)}</table>
<p style="color:#888;font-size:12px">هر «کاربر» یک نصب است: یک شناسهٔ تصادفی که برنامه روی همان کامپیوتر می‌سازد. روزها به وقت UTC‌اند.</p>`;
  return new Response(html, {
    headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store",
               "X-Robots-Tag": "noindex", "Referrer-Policy": "no-referrer" },
  });
}
