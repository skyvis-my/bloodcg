// Browser gate for the bloodcg results page: every island hydrates into the markup the builder
// already rendered, animates, answers its controls, and never shows a figure the dataset does not
// support. bun verify.mjs  (CHROME_BIN overrides the Chrome path)
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const CHROME = process.env.CHROME_BIN || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const DIST = join(import.meta.dir, "target/site-dist");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const fails = [];
const notes = [];
const say = (k, v) => console.log(`${k}: ${v}`);

const server = Bun.serve({
  port: 0,
  fetch(req) {
    const u = new URL(req.url);
    if (!u.pathname.startsWith("/bloodcg/")) return new Response("nope", { status: 400 });
    const rel = u.pathname.slice("/bloodcg/".length) || "index.html";
    const dir = join(DIST, rel);
    const file = rel.endsWith("/") || (!rel.includes(".") && !rel.endsWith(".html")) ? join(dir, "index.html") : dir;
    const body = readFileSync(file);
    const type = file.endsWith(".wasm") ? "application/wasm" : file.endsWith(".js") ? "text/javascript"
      : file.endsWith(".css") ? "text/css" : file.endsWith(".html") ? "text/html" : "text/plain";
    return new Response(body, { headers: { "content-type": type } });
  },
});
const origin = `http://127.0.0.1:${server.port}`;

const chrome = Bun.spawn([CHROME, "--headless=new", "--no-sandbox", "--no-first-run", "--disable-gpu",
  "--remote-debugging-port=0", "about:blank"], { stderr: "pipe" });
let wsUrl = "";
const reader = chrome.stderr.getReader();
const td = new TextDecoder();
while (!wsUrl) {
  const { value, done } = await reader.read();
  if (done) break;
  const m = td.decode(value).match(/ws:\/\/\S+/);
  if (m) wsUrl = m[0].trim();
}
if (!wsUrl) { console.error("no CDP url"); process.exit(1); }

let mid = 0;
const pending = new Map();
const events = [];
const ws = new WebSocket(wsUrl);
await new Promise((r) => ws.addEventListener("open", r));
const send = (method, params = {}, sessionId) => {
  const id = ++mid;
  ws.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
  return new Promise((res, rej) => pending.set(id, { res, rej }));
};
ws.addEventListener("message", (ev) => {
  const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) {
    const p = pending.get(m.id);
    pending.delete(m.id);
    m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result);
  } else if (m.method) events.push(m);
});

const { targetId } = await send("Target.createTarget", { url: "about:blank" });
const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
for (const m of ["Network.enable", "Page.enable", "Runtime.enable", "Log.enable"]) await send(m, {}, sessionId);
const evalIn = async (expr) => {
  const r = await send("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true }, sessionId);
  if (r.exceptionDetails) throw new Error(JSON.stringify(r.exceptionDetails));
  return r.result.value;
};

const static_html = readFileSync(join(DIST, "index.html"), "utf8");
const static_tags = (static_html.match(/<[a-z]/gi) || []).length;
const island_names = [...static_html.matchAll(/data-bw-island="([^"]+)"/g)].map((m) => m[1]);

// One read of every island: how far its reveal has got, and how wide its drawn bars are.
const PROBE = `JSON.stringify([...document.querySelectorAll('[data-bw-island]')].map(el => {
  const d = [...el.querySelectorAll('.d')];
  const ex = el.querySelector('.exhibit') || el;
  const bars = [...el.querySelectorAll('.wedge, .rfill, .lfill, .fill, .lit, .arc, .mark, .cell')].map(e => {
    const s = e.getAttribute('style') || '';
    return (s.match(/(?:width|--w):\\s*([\\d.]+)(%?)/) || [0, '', ''])[1];
  });
  return { n: el.dataset.bwIsland, on: d.filter(e => e.classList.contains('on')).length,
           total: d.length, p: getComputedStyle(ex).getPropertyValue('--p').trim(),
           reveal: (el.querySelector('[data-reveal]') || {}).dataset?.reveal || '',
           nodes: el.querySelectorAll('*').length, bars };
}))`;

await send("Page.navigate", { url: `${origin}/bloodcg/` }, sessionId);
await sleep(400);

const live = {};
const parse = (raw) => Object.fromEntries(JSON.parse(raw).map((s) => [s.n, s]));
for (const n of island_names) live[n] = { samples: [], final: null };

// Scroll each exhibit into view (the .Visible trigger arms it there), then watch it run.
for (const n of island_names) {
  await evalIn(`document.querySelector('[data-bw-island="${n}"]').scrollIntoView({block:'center',behavior:'instant'})`);
  await sleep(120);
  for (let i = 0; i < 10; i++) {
    const s = parse(await evalIn(PROBE))[n];
    live[n].samples.push(s);
    await sleep(90);
  }
  // and once more after it has certainly settled
  await sleep(900);
  live[n].final = parse(await evalIn(PROBE))[n];
}

const settled = parse(await evalIn(PROBE));
const liveTags = await evalIn(`document.querySelectorAll('*').length`);
const reqs = events.filter((e) => e.sessionId === sessionId && e.method === "Network.requestWillBeSent")
  .map((e) => e.params?.request?.url).filter(Boolean);
const wasmLoaded = reqs.filter((u) => u.endsWith(".wasm")).length;
const errs = events.filter((e) => e.sessionId === sessionId && (e.method === "Runtime.exceptionThrown" || e.method === "Log.entryAdded"))
  .map((e) => JSON.stringify(e.params).slice(0, 300));

say("islands", island_names.join(" "));
say("requests", `${reqs.length} (${wasmLoaded} wasm)`);
for (const n of island_names) {
  const f = settled[n];
  const path = live[n].samples.map((s) => s.on).join(",");
  say(`  ${n}`, `digits ${f.on}/${f.total} p=${f.p} reveal=${f.reveal || "-"} nodes=${f.nodes}`);
  say(`    reveal path`, path || "none");
}
say("static tags vs live nodes", `${static_tags} vs ${liveTags}`);
say("page errors", errs.length ? errs.join(" | ") : "none");
say("queue shim / bw_ready", `${await evalIn("typeof window.__bw_q")} / ${await evalIn("String(window.__bw_ready)")}`);

// ── per-island assertions ─────────────────────────────────────────────────────
if (!island_names.length) fails.push("no islands in the generated page");
if (island_names.length < 2) notes.push(`only ${island_names.length} island(s) mounted`);
for (const n of island_names) {
  const f = settled[n];
  if (!f) { fails.push(`island ${n} never appeared in the DOM`); continue; }
  if (f.total > 0 && f.on !== f.total) fails.push(`island ${n}: ${f.total - f.on} figure characters still hidden`);
  if (f.p && Number(f.p) < 0.999) fails.push(`island ${n} settled with --p=${f.p}`);
  const seen0 = live[n].samples;
  if (f.total > 0 && seen0.some((s) => s.on < f.total) && !seen0.some((s) => s.on > 0)) {
    fails.push(`island ${n} never animated (no partial reveal sampled)`);
  }
  // The page ships complete and the island rewinds when it first scrolls into view, so the only
  // backwards step allowed is that single arm. Past it, digits may only ever be added.
  const armedAt = seen0.findIndex((s) => s.on < f.total);
  const seen = armedAt < 0 ? seen0 : seen0.slice(armedAt);
  if (seen.some((s, i) => i > 0 && f.total > 0 && s.on < seen[i - 1].on)) {
    fails.push(`island ${n} reveal went backwards after arming`);
  }
  // A bar may only ever be shorter than its measured value, never longer.
  const fw = (f.bars || []).map(Number);
  seen.forEach((s, k) => (s.bars || []).forEach((w, i) => {
    if (fw[i] !== undefined && Number(w) > fw[i] + 0.02) {
      fails.push(`island ${n} sample ${k} drew bar ${i} at ${w}% past its measured ${fw[i]}%`);
    }
  }));
}

// The honesty rule is that a figure never travels alone: its scope qualifier sits in the same block,
// beside it. Layout is only real in a browser, so measure it there rather than trusting the markup.
const claimAudit = await evalIn(`JSON.stringify([...document.querySelectorAll('[data-bw-island] .claim')].map(c => {
  const n = c.querySelector('.claim-n'), q = c.querySelector('.claim-q');
  if (!n || !q) return { bad: (c.className || 'claim') + ' has no number or no qualifier' };
  if (!q.textContent.trim()) return { bad: 'empty qualifier under ' + n.textContent.trim() };
  const rn = n.getBoundingClientRect(), rq = q.getBoundingClientRect();
  const lh = parseFloat(getComputedStyle(q).lineHeight) || 20;
  const gap = rq.top - rn.bottom;
  return { gap: Math.round(gap), lh: Math.round(lh),
           beside: rq.left >= rn.left - 4 && rq.left <= rn.right + 260,
           q: q.textContent.trim().slice(0, 20) };
}).filter(x => x.bad || x.gap > 3 * x.lh || !x.beside))`);
const strays = JSON.parse(claimAudit);
say("claims audited", (await evalIn("document.querySelectorAll('[data-bw-island] .claim').length"))
  + `, ${strays.length} whose qualifier is pushed away from the figure`);
for (const s of strays) fails.push(`claim ${s.bad || s.q}: qualifier starts ${s.gap}px below the figure (line height ${s.lh}, beside: ${s.beside})`);


// The ratio exhibit's scrubber must change emphasis without removing a number.
const ratioText = async () => await evalIn(`document.querySelector('[data-bw-island="ratio"]').textContent.replace(/\\s+/g,' ')`);
const beforeScrub = await ratioText();
await evalIn(`[...document.querySelectorAll('[data-bw-island="ratio"] .mini')][1].click()`);
await sleep(250);
const afterScrub = await ratioText();
const dimmed = await evalIn(`document.querySelectorAll('[data-bw-island="ratio"] .rrow.dim').length`);
say("scrub dimmed rows", dimmed);
if (beforeScrub !== afterScrub) fails.push("scrubbing changed the text an island prints");
for (const num of ["45.7", "10.7", "120,732", "1,615,427", "5,519,551", "17,214,963"]) {
  if (!afterScrub.includes(num)) fails.push(`scrubbed ratio island lost ${num}`);
}
if (dimmed !== 1) fails.push(`scrub dimmed ${dimmed} rows, expected 1`);

// Replay must rewind and land again.
await evalIn(`[...document.querySelectorAll('[data-bw-island="ratio"] .mini')].at(-1).click()`);
await sleep(140);
const rewound = parse(await evalIn(PROBE))["ratio"];
await sleep(1600);
const relanded = parse(await evalIn(PROBE))["ratio"];
say("ratio replay", `${rewound.on} -> ${relanded.on}/${relanded.total}`);
if (rewound.on >= relanded.total) fails.push("ratio replay did not rewind");
if (relanded.on !== relanded.total) fails.push(`ratio replay did not finish (${relanded.on}/${relanded.total})`);

// Keyboard: every scrub control is a real button, reachable and operable without a pointer.
await send("Page.bringToFront", {}, sessionId);
for (const n of island_names) {
  const start = await evalIn(`document.querySelector('[data-bw-island="${n}"] .exhibit')?.getAttribute('data-focus') ?? null`);
  const landed = await evalIn(`(() => { const b = document.querySelector('[data-bw-island="${n}"] .scrub .mini:nth-of-type(3)')
      || document.querySelector('[data-bw-island="${n}"] .scrub .mini:nth-of-type(2)');
    if (!b) return 'none'; b.focus(); return document.activeElement === b ? 'focused' : 'focus did not land' })()`);
  if (landed === 'none') { notes.push(`${n} has no scrub control to keyboard-test`); continue }
  if (landed !== 'focused') { fails.push(`keyboard: ${n} — ${landed}`); continue }
  await send("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", text: "\r",
    windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 }, sessionId);
  await send("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter",
    windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 }, sessionId);
  await sleep(150);
  const after = await evalIn(`document.querySelector('[data-bw-island="${n}"] .exhibit')?.getAttribute('data-focus')`);
  const pressed = await evalIn(`document.activeElement?.getAttribute('aria-pressed')`);
  say(`  keyboard ${n}`, `data-focus ${start} -> ${after}, aria-pressed=${pressed}`);
  if (after === start) fails.push(`keyboard: ${n} ignored Enter on its scrub control (data-focus stayed ${start})`);
  if (pressed !== "true") fails.push(`keyboard: ${n} left aria-pressed=${pressed} on the activated control`);
}

const external = reqs.filter((u) => !u.startsWith(origin));
if (external.length) fails.push(`external fetches: ${external.join(" ")}`);
if (!wasmLoaded) fails.push("page.wasm never fetched — islands did not boot");
if (errs.length) fails.push("page threw errors during boot");
if (liveTags > static_tags + 8) fails.push(`hydration created nodes (${static_tags} -> ${liveTags})`);

// ── visual pass: three widths, motion on and off, with a screenshot each ──────
const SHOTS = join(import.meta.dir, "target/shots");
mkdirSync(SHOTS, { recursive: true });
for (const w of [1440, 768, 390]) {
  for (const motion of ["no-preference", "reduce"]) {
    await send("Emulation.setDeviceMetricsOverride",
      { width: w, height: 900, deviceScaleFactor: 1, mobile: w <= 480 }, sessionId);
    await send("Emulation.setEmulatedMedia",
      { features: [{ name: "prefers-reduced-motion", value: motion }] }, sessionId);
    await send("Page.navigate", { url: `${origin}/bloodcg/` }, sessionId);
    await sleep(600);
    for (const n of island_names) {
      await evalIn(`document.querySelector('[data-bw-island="${n}"]').scrollIntoView({block:'center',behavior:'instant'})`);
      // Poll to rest rather than sleeping blind. Under prefers-reduced-motion the first sample must
      // already be complete; a partial frame there means motion the reader asked not to see.
      const label = `${n}-${w}-${motion}`;
      let st = null;
      let partial = false;
      let armed = false;
      const t0 = Date.now();
      // Rest means the reveal is complete *and* the pose is back at 1. An island rewinds when it first
      // scrolls into view, so the SSR state alone is not rest: screenshotting there captures a field at
      // zero and the review sees an exhibit that was never drawn.
      for (let i = 0; i < (motion === "reduce" ? 1 : 24); i++) {
        st = parse(await evalIn(PROBE))[n];
        const pose = st.p === "" ? null : Number(st.p);
        if (pose !== null && pose < 0.999) armed = true;
        if (st.total > 0 && st.on < st.total) partial = true;
        const atRest = (st.total === 0 || st.on === st.total) && (pose === null || pose >= 0.999);
        if (motion === "reduce" || (atRest && (armed || pose === null))) break;
        await sleep(200);
      }
      const settleMs = Date.now() - t0;
      const over = await evalIn(
        `(() => { const e = document.querySelector('[data-bw-island="${n}"]'); return Math.max(e.scrollWidth - e.clientWidth, 0) })()`);
      const inview = await evalIn(
        `(() => { const r = document.querySelector('[data-bw-island="${n}"]').getBoundingClientRect(); return r.top < innerHeight - 40 && r.bottom > 40 })()`);
      say(`  ${label}`, `digits ${st.on}/${st.total} in ${settleMs}ms p=${st.p || "-"} overflow=${over}px y=${await evalIn("Math.round(window.scrollY)")}`);
      if (!inview) fails.push(`${label}: exhibit never came into view, screenshot is not a review of it`);
      if (st.total > 0 && st.on !== st.total) fails.push(`${label}: ${st.total - st.on} characters still hidden after 4s`);
      if (st.p !== "" && Number(st.p) < 0.999) fails.push(`${label}: pose at ${st.p} when the screenshot was taken`);
      if (motion !== "reduce" && st.p !== "" && !armed) notes.push(`${label}: never rewound — already at rest when scrolled in`);
      if (over > 0) fails.push(`${label}: ${over}px of sideways overflow inside the exhibit`);
      if (motion === "reduce" && partial) fails.push(`${label}: revealed progressively under prefers-reduced-motion`);
      if (motion === "reduce" && st.p && Number(st.p) < 0.999) fails.push(`${label}: pose at ${st.p} under prefers-reduced-motion`);
      if (motion !== "reduce" && st.total > 0 && !partial) notes.push(`${label}: no partial frame sampled`);
      const shot = await send("Page.captureScreenshot", {
        format: "png", captureBeyondViewport: true,
        clip: await evalIn(`(() => { const r = document.querySelector('[data-bw-island="${n}"]').getBoundingClientRect();
          return { x: 0, y: r.top + window.scrollY, width: innerWidth, height: Math.min(r.height, 1400), scale: 1 } })()`),
      }, sessionId);
      writeFileSync(join(SHOTS, `${label}.png`), Buffer.from(shot.data, "base64"));
    }
    const pageOver = await evalIn("document.documentElement.scrollWidth - document.documentElement.clientWidth");
    say(`  page at ${w}px`, `sideways overflow ${pageOver}px`);
    if (pageOver > 0) fails.push(`page scrolls sideways at ${w}px (${pageOver}px)`);
  }
}
const lateErrs = events.filter((e) => e.sessionId === sessionId && (e.method === "Runtime.exceptionThrown" || e.method === "Log.entryAdded")).length;
if (lateErrs > errs.length) fails.push(`${lateErrs - errs.length} new page errors during the visual pass`);

// ── the same page with scripting off ──────────────────────────────────────────
const s2 = await send("Target.createTarget", { url: "about:blank" });
const { sessionId: sid2 } = await send("Target.attachToTarget", { targetId: s2.targetId, flatten: true });
await send("Network.enable", {}, sid2);
await send("Page.enable", {}, sid2);
await send("Emulation.setScriptExecutionDisabled", { value: true }, sid2);
await send("Page.navigate", { url: `${origin}/bloodcg/` }, sid2);
await sleep(400);
const evalJsOff = async (expr) => (await send("Runtime.evaluate", { expression: expr, returnByValue: true }, sid2)).result.value;
const offHidden = await evalJsOff(`[...document.querySelectorAll('[data-bw-island]')].filter(el => [...el.querySelectorAll('.d')].some(e => !e.classList.contains('on'))).map(e => e.dataset.bwIsland)`);
const offPose = await evalJsOff(`[...document.querySelectorAll('[data-bw-island]')].filter(el => (el.getAttribute('style')||'').includes('--p:1.000') === false && (el.getAttribute('style')||'').includes('--p')).map(e => e.dataset.bwIsland)`);
const offText = await evalJsOff(`[...document.querySelectorAll('[data-bw-island]')].map(e=>e.textContent.replace(/\\s+/g,' ')).join(' | ')`);
say("JS off: incomplete islands", offHidden.length || "none");
say("JS off: paused poses", offPose.length || "none");
say("JS off: island text", `${offText.length} chars`);
if (offHidden.length) fails.push(`with scripting off these islands hide figures: ${offHidden.join(",")}`);
if (offPose.length) fails.push(`with scripting off these islands are mid-motion: ${offPose.join(",")}`);
for (const num of ["45.7", "10.7", "120,732", "5,519,551"]) {
  if (!offText.includes(num)) fails.push(`with scripting off ${num} is missing`);
}

// ── the same page when the wasm module never arrives ──────────────────────────
// A blocked or missing module is the failure mode a visitor actually hits, so the server-rendered
// figures have to survive it: the island wrapper keeps its content rather than emptying.
const s3 = await send("Target.createTarget", { url: "about:blank" });
const { sessionId: sid3 } = await send("Target.attachToTarget", { targetId: s3.targetId, flatten: true });
await send("Page.enable", {}, sid3);
ws.addEventListener("message", (ev) => {
  const m = JSON.parse(ev.data);
  if (m.method === "Fetch.requestPaused" && m.params?.sessionId === sid3) {
    send("Fetch.failRequest", { requestId: m.params.requestId, errorReason: "Failed" }, sid3).catch(() => {});
  }
});
await send("Fetch.enable", { patterns: [{ urlPattern: "*.wasm", requestStage: "Request" }] }, sid3);
await send("Page.navigate", { url: `${origin}/bloodcg/` }, sid3);
await sleep(1400);
const evalDead = async (expr) => (await send("Runtime.evaluate", { expression: expr, returnByValue: true }, sid3)).result.value;
const deadText = await evalDead(`[...document.querySelectorAll('[data-bw-island]')].map(e=>e.textContent.replace(/\\s+/g,' ')).join(' | ')`);
const deadEmpty = await evalDead(`[...document.querySelectorAll('[data-bw-island]')].filter(el => !el.textContent.trim()).map(e=>e.dataset.bwIsland)`);
say("dead wasm: island text", `${deadText.length} chars, empty islands: ${deadEmpty.length ? deadEmpty.join(",") : "none"}`);
if (deadEmpty.length) fails.push(`with the module unreachable these islands are empty: ${deadEmpty.join(",")}`);
for (const num of ["45.7", "10.7", "120,732", "5,519,551"]) {
  if (!deadText.includes(num)) fails.push(`with the module unreachable ${num} is missing`);
}

// ── base-path plumbing ────────────────────────────────────────────────────────
if (!/href="\/bloodcg\/assets\//.test(static_html)) fails.push("assets are not emitted under the /bloodcg base path");
if (/"https?:\/\/(?!skyvis-my\.github\.io|github\.com)/.test(static_html.replace(/<a [^>]*href="[^"]*"/g, ""))) {
  fails.push("absolute external URL in a fetched attribute");
}

chrome.kill();
server.stop();
for (const n of notes) console.log(`note: ${n}`);
console.log(fails.length ? "\nFAIL\n  " + fails.join("\n  ") : "\nRESULT: PASS");
process.exit(fails.length ? 1 : 0);
