"use strict";
/* REFRESH button in the top bar: after the Mac slept or was closed, re-run every research data job at once
   (predictions scrape, rotations finals / corrections, line / article / news / props pollers) and reload this page.
   POST /api/refresh (desk token); the desk runs an allowlist only and places nothing. The button turns yellow when
   this page notices it was asleep (the clock jumped). */
(() => {
const TOKEN = document.querySelector('meta[name="desk-token"]').content;
let btn = null, poll = null, lastTick = Date.now();
const fmt = t => new Date(t).toLocaleTimeString("en-US", { timeZone: "America/Los_Angeles", hour: "numeric", minute: "2-digit" });

function mount() {
  const right = document.querySelector(".top-right");
  if (!right || document.getElementById("refreshall")) return;
  btn = document.createElement("button");
  btn.id = "refreshall";
  btn.className = "btn s ghost rf-btn";
  btn.title = "re-run every data job now (predictions, rotations, lines, articles, news, props) and reload this page";
  btn.textContent = "⟳ refresh";
  btn.onclick = start;
  right.insertBefore(btn, right.firstChild);
}

async function start() {
  if (!btn || btn.disabled) return;
  btn.disabled = true; btn.classList.remove("rf-stale"); btn.textContent = "⟳ starting…";
  try {
    const r = await fetch("/api/refresh", { method: "POST", headers: { "Content-Type": "application/json", "X-Desk-Token": TOKEN }, body: "{}" });
    if (r.status === 404) { btn.textContent = "⟳ needs desk restart"; btn.disabled = false; return; }
    show(await r.json());
    clearInterval(poll); poll = setInterval(check, 3000);
  } catch (e) { btn.textContent = "⟳ refresh failed"; btn.disabled = false; }
}

async function check() {
  try { show(await (await fetch("/api/refresh")).json()); } catch {}
}

function show(s) {
  const jobs = Object.entries(s.jobs || {}), done = jobs.filter(([, v]) => v !== "running").length;
  btn.title = jobs.map(([k, v]) => `${k}: ${v}`).join("\n") + "\n" + (s.kicked || []).map(k => `${k.label}: ${k.ok ? (k.restart ? "restarted" : "started") : "not started"}`).join("\n");
  if (s.running) { btn.textContent = `⟳ refreshing ${done}/${jobs.length}`; return; }
  clearInterval(poll);
  const bad = jobs.filter(([, v]) => v !== "ok" && v !== "running");
  btn.disabled = false;
  btn.textContent = bad.length ? `⟳ ${bad.length} failed · retry` : `✓ refreshed ${fmt(Date.now())}`;
  if (typeof route === "function") route();   // redraw the current page from the new data
}

// sleep detection: a 15 s timer that fires minutes late means the Mac was asleep / closed
setInterval(() => {
  const now = Date.now(), gap = now - lastTick;
  lastTick = now;
  if (btn && gap > 120000 && !btn.disabled) {
    btn.classList.add("rf-stale");
    btn.textContent = `⟳ refresh (asleep ${Math.round(gap / 60000)} min)`;
  }
}, 15000);

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", mount); else mount();
})();
