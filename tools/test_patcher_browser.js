// The patcher page in real browsers, driven like a person would: files picked into its two file fields, the result
// read off the page and the file behind its Save link compared with the expected one.
//
//     node tools/test_patcher_browser.js [--browser all|edge|chrome|firefox] [--choice TEXT] [--forced VERSION FORCED.upp] PAGE.html Scope.upp PATCH|- EXPECTED.upp
//
// PATCH "-": the patches are inside the page (made by `fwpatch.py page`). --choice: OWON's file fits more than one patch
// in the page (the HDS272 V8 file: HDS272 and HDS272S); the page must ask instead of guessing, and then make the one
// whose name holds TEXT. --forced: after the normal run, the forced option is tried: no version, a version of another
// first number (both refused in words), then VERSION, which must give FORCED.upp (made by `fwpatch.py apply --forced`),
// and the option switched off again gives the normal file. Each browser runs without a window and with
// its own empty profile folder. Edge and Chrome are driven through the Chrome DevTools Protocol, Firefox through
// WebDriver BiDi (its own remote protocol). --browser all (the default) runs every one that is installed: one of
// Edge / Chrome, and Firefox. Prints `skipped` (exit 0) if none is installed. Needs Node 22 or newer.
"use strict";
const fs = require("fs"), os = require("os"), path = require("path"), crypto = require("crypto");
const { spawn, execFileSync } = require("child_process");
const { pathToFileURL } = require("url");

const CHROMIUM = [
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
  "C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe",
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "/usr/bin/chromium", "/usr/bin/google-chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
];
const FIREFOX = [
  "C:\\Program Files\\Mozilla Firefox\\firefox.exe", "C:\\Program Files (x86)\\Mozilla Firefox\\firefox.exe",
  "/usr/bin/firefox", "/Applications/Firefox.app/Contents/MacOS/firefox",
];
const argv = process.argv.slice(2);
let want = "all";
let choice = null;
let forced = null;                                    // [version on the scope, the expected forced file]
for (;;) {
  if (argv[0] === "--browser") { want = argv[1]; argv.splice(0, 2); }
  else if (argv[0] === "--choice") { choice = argv[1]; argv.splice(0, 2); }
  else if (argv[0] === "--forced") { forced = [argv[1], path.resolve(argv[2])]; argv.splice(0, 3); }
  else break;
}
const [page, stockPath, patchPath, expectedPath] = argv.map((a) => (a === "-" ? a : path.resolve(a)));
if (!expectedPath) {
  console.log("usage: node test_patcher_browser.js [--browser all|edge|chrome|firefox] [--choice TEXT] [--forced VERSION FORCED.upp] PAGE.html Scope.upp PATCH|- EXPECTED.upp");
  process.exit(2);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const sha = (buf) => crypto.createHash("sha256").update(buf).digest("hex");
const freePort = () => new Promise((resolve) => {
  const srv = require("net").createServer().listen(0, "127.0.0.1", () => { const n = srv.address().port; srv.close(() => resolve(n)); });
});

function socket(url) {                                // a JSON-over-WebSocket client: send(msg) -> the reply with its id
  const ws = new WebSocket(url);
  let next = 1;
  const waiting = new Map();
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.id && waiting.has(msg.id)) {
      const { resolve, reject } = waiting.get(msg.id);
      waiting.delete(msg.id);
      msg.error ? reject(new Error(typeof msg.error === "string" ? `${msg.error}: ${msg.message}` : msg.error.message)) : resolve(msg.result);
    }
  };
  const ready = new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = () => reject(new Error("no connection to " + url)); });
  const send = (body) => new Promise((resolve, reject) => {
    const id = next++;
    waiting.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, ...body }));
  });
  return { ready, send, close: () => { try { ws.close(); } catch (e) { /* gone */ } } };
}

// ---- Edge / Chrome: Chrome DevTools Protocol -----------------------------------------------------------------------
async function chromium(exe, profile) {
  const port = await freePort();
  const proc = spawn(exe, ["--headless=new", "--disable-gpu", "--no-first-run", "--remote-debugging-port=" + port,
                           "--user-data-dir=" + profile, "about:blank"], { stdio: "ignore" });
  proc.on("error", () => {});
  // the first process may hand over to another one and end: ask the debugging port until the browser answers
  let wsUrl = null;
  for (let i = 0; i < 100 && !wsUrl; i++) {
    try { wsUrl = (await (await fetch(`http://127.0.0.1:${port}/json/version`)).json()).webSocketDebuggerUrl; } catch (e) { await sleep(200); }
  }
  if (!wsUrl) throw new Error("the browser did not answer on its debugging port within 20 s");
  const s = socket(wsUrl);
  await s.ready;
  return {
    async open(url) {
      const { targetId } = await s.send({ method: "Target.createTarget", params: { url } });
      const { sessionId } = await s.send({ method: "Target.attachToTarget", params: { targetId, flatten: true } });
      const cmd = (method, params = {}) => s.send({ method, params, sessionId });
      const js = async (expression) => {
        const r = await cmd("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
        if (r.exceptionDetails) throw new Error("the page threw: " + JSON.stringify(r.exceptionDetails).slice(0, 300));
        return r.result.value;
      };
      await cmd("Runtime.enable");
      await cmd("DOM.enable");
      for (let i = 0; i < 100 && (await js("document.readyState")) !== "complete"; i++) await sleep(100);
      // (the new tab's about:blank is "complete" too, before the page is there: wait for the page's own file field, which a
      // slow machine showed as a TypeError on result-card in 3 runs of 20, 2026-12-20)
      for (let i = 0; i < 100 && !(await js("location.protocol === 'file:' && !!document.getElementById('stock-file') && !!document.getElementById('result-card')")); i++) await sleep(100);
      const pick = async (selector, file) => {
        const { root } = await cmd("DOM.getDocument", {});
        const { nodeId } = await cmd("DOM.querySelector", { nodeId: root.nodeId, selector });
        await cmd("DOM.setFileInputFiles", { files: [file], nodeId });
      };
      return { js, pick };
    },
    async stop() { await s.send({ method: "Browser.close" }).catch(() => {}); s.close(); try { proc.kill(); } catch (e) { /* gone */ } },
  };
}

// ---- Firefox: WebDriver BiDi ---------------------------------------------------------------------------------------
async function firefox(exe, profile) {
  const port = await freePort();
  const proc = spawn(exe, ["--headless", "--no-remote", "--profile", profile, "--remote-debugging-port=" + port, "about:blank"],
                     { stdio: "ignore" });
  proc.on("error", () => {});
  let s = null;
  for (let i = 0; i < 150 && !s; i++) {
    const t = socket(`ws://127.0.0.1:${port}/session`);
    try { await t.ready; s = t; } catch (e) { await sleep(200); }
  }
  if (!s) throw new Error("Firefox did not open its WebDriver BiDi socket within 30 s");
  await s.send({ method: "session.new", params: { capabilities: {} } });
  const value = (v) => (v && "value" in v ? v.value : v && v.type === "undefined" ? undefined : v && v.type === "null" ? null : v);
  return {
    async open(url) {
      const { context } = await s.send({ method: "browsingContext.create", params: { type: "tab" } });
      await s.send({ method: "browsingContext.navigate", params: { context, url, wait: "complete" } });
      const evaluate = async (expression) => {
        const r = await s.send({ method: "script.evaluate", params: { expression, target: { context }, awaitPromise: true } });
        if (r.type === "exception") throw new Error("the page threw: " + JSON.stringify(r.exceptionDetails).slice(0, 300));
        return r.result;
      };
      const js = async (expression) => value(await evaluate(expression));
      const pick = async (selector, file) => {
        const node = await evaluate(`document.querySelector(${JSON.stringify(selector)})`);
        await s.send({ method: "input.setFiles", params: { context, element: { sharedId: node.sharedId }, files: [file] } });
      };
      return { js, pick };
    },
    async stop() {
      await s.send({ method: "browser.close", params: {} }).catch(() => {});
      s.close();
      try { proc.kill(); } catch (e) { /* gone */ }
    },
  };
}

function endProfile(profile) {
  // Every process of this run's own profile: on Windows the first process may be long gone and its children are not
  // ended with it. Matched by the profile folder, so no other browser window is touched.
  if (process.platform !== "win32") return;
  const leaf = path.basename(profile).replace(/[^A-Za-z0-9-]/g, "");
  try {
    execFileSync("powershell", ["-NoProfile", "-Command",
      `Get-CimInstance Win32_Process -Filter "Name = 'msedge.exe' or Name = 'chrome.exe' or Name = 'firefox.exe'" | ` +
      `Where-Object { $_.CommandLine -like '*${leaf}*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }`],
      { stdio: "ignore" });
  } catch (e) { /* nothing left */ }
}

async function run(name, start, exe) {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "patcher-browser-"));
  const failed = [];
  const check = (ok, what) => { if (!ok) failed.push(what); console.log(`${(ok ? "ok      " : "FAILED  ")}[${name}] ${what}`); };
  let b = null;
  try {
    b = await start(exe, profile);
    const url = pathToFileURL(page).href;
    const result = async (p) => {
      for (let i = 0; i < 150; i++) {
        const t = await p.js("document.getElementById('result-card').hidden ? '' : document.getElementById('result').textContent");
        if (t) return t;
        await sleep(100);
      }
      return "";
    };
    // 1. the right files
    let p = await b.open(url);
    if (patchPath !== "-") await p.pick("#patch-file", patchPath);
    for (let i = 0; i < 50 && (await p.js("!document.getElementById('patch-info') || document.getElementById('patch-info').hidden")); i++) await sleep(100);
    // (after the page has read its patches: before that, its script may not have hidden the field yet - seen once in 20, 2026-12-20)
    if (patchPath === "-") check(await p.js("document.getElementById('patch-pick').hidden"), "the page with patches inside does not ask for a patch file");
    const info = await p.js("document.getElementById('patch-info').hidden ? '' : document.getElementById('patch-info').textContent");
    // (a page can also hold patches for stock packages made from a backup: "... OWON files and 1 stock package ...")
    const several = /^This page holds patches for (\d+) OWON files(?: and (\d+) stock package)?/.exec(info);
    const listed = several ? Number(several[1]) + Number(several[2] || 0) : 0;
    check(several ? info.split("\n").length === listed + 1 : /needs: +OWON's update file for \S+ V[\d.]+/.test(info),
          "the page shows what it needs: " + (several ? `${listed} files listed` : (info.split("\n")[1] || "(nothing)").trim()));
    await p.pick("#stock-file", stockPath);
    let text = await result(p);
    if (choice !== null) {
      const labels = await p.js("Array.from(document.querySelectorAll('#choice label'), (l) => l.textContent).join('|')");
      check(!text.startsWith("Done") && await p.js("!document.getElementById('choice').hidden && document.getElementById('save').hidden"),
            `the page asks which to make instead of guessing (choices: ${labels}) and offers no file yet`);
      const picked = await p.js(`(() => {
        const l = Array.from(document.querySelectorAll('#choice label')).filter((x) => x.textContent.includes(${JSON.stringify(choice)}));
        if (l.length !== 1) return l.length + ' choices hold it';
        l[0].click();
        return 'ok';
      })()`);
      check(picked === "ok", `one choice holds ${JSON.stringify(choice)}: ${picked}`);
      for (let i = 0; i < 150 && !(text = await result(p)).startsWith("Done"); i++) await sleep(100);
    }
    check(text.startsWith("Done"), "the page says: " + text);
    check(await p.js("!document.getElementById('save').hidden && document.getElementById('save').download === 'Scope.upp'"),
          "the Save link is there and saves as Scope.upp");
    const saved = () => p.js(`(async () => {
      const b = new Uint8Array(await (await fetch(document.getElementById('save').href)).arrayBuffer());
      const h = new Uint8Array(await crypto.subtle.digest('SHA-256', b));
      return b.length + ' ' + Array.from(h, (x) => x.toString(16).padStart(2, '0')).join('');
    })()`);
    const got = await saved();
    const expected = fs.readFileSync(expectedPath);
    check(got === expected.length + " " + sha(expected), "the file behind the Save link is the expected one (" + String(got).split(" ")[0] + " bytes, same SHA-256)");
    if (forced) {
      const until = async (re) => {
        let t = "";
        for (let i = 0; i < 100 && !re.test(t = await result(p)); i++) await sleep(100);
        return t;
      };
      const type = (v) => p.js(`(() => { const e = document.getElementById('forced-version'); e.value = ${JSON.stringify(v)}; e.dispatchEvent(new Event('input')); return 1; })()`);
      check(await p.js("document.getElementById('forced-more').hidden"), "the forced option's version field is hidden until the box is ticked");
      await p.js("(document.getElementById('forced-on').click(), 1)");
      text = await until(/^Not done\./);
      check(/About page/.test(text) && await p.js("document.getElementById('save').hidden && !document.getElementById('forced-more').hidden"),
            "forced without a version: asked for it, no Save link: " + text.slice(0, 60) + "...");
      await type("V99.0.0");
      text = await until(/first number/);
      check(/^Not done\./.test(text) && await p.js("document.getElementById('save').hidden"), "a version of another first number is refused: " + text.slice(0, 60) + "...");
      await type(forced[0]);
      text = await until(/^Done: forced/);
      check(/^Done: forced/.test(text) && /zz\)/.test(text), "the page says: " + text);
      const want = fs.readFileSync(forced[1]);
      const gotForced = await saved();
      check(gotForced === want.length + " " + sha(want), "the forced file behind the Save link is the expected one (same SHA-256)");
      await p.js("(document.getElementById('forced-on').click(), 1)");
      text = await until(/^Done: Scope/);
      check(await saved() === got, "with the box unticked again the normal file is back: " + text.slice(0, 50) + "...");
    }
    // 2. a wrong file: the patched file given as OWON's
    p = await b.open(url);
    if (patchPath !== "-") await p.pick("#patch-file", patchPath);
    for (let i = 0; i < 50 && (await p.js("!document.getElementById('patch-info') || document.getElementById('patch-info').hidden")); i++) await sleep(100);   // the patches are read
    await p.pick("#stock-file", expectedPath);
    const refused = await result(p);
    check(refused.startsWith("Not done.") && /already/.test(refused), "a wrong file is refused in words: " + refused.slice(0, 60) + "...");
    check(await p.js("document.getElementById('save').hidden"), "no Save link after a refusal");
  } catch (e) {
    failed.push(String(e));
    console.log(`FAILED  [${name}] ${e}`);
  } finally {
    if (b) await b.stop().catch(() => {});
    endProfile(profile);
    await sleep(500);
    try { fs.rmSync(profile, { recursive: true, force: true }); } catch (e) { /* the browser may still hold a file */ }
  }
  return failed.length;
}

(async () => {
  const runs = [];
  const chrome = CHROMIUM.find((p) => fs.existsSync(p) && (want === "all" || p.toLowerCase().includes(want === "edge" ? "msedge" : want)));
  const fox = FIREFOX.find((p) => fs.existsSync(p));
  if (chrome && (want === "all" || want === "edge" || want === "chrome")) runs.push([path.basename(chrome, ".exe"), chromium, chrome]);
  if (fox && (want === "all" || want === "firefox")) runs.push(["firefox", firefox, fox]);
  if (!runs.length) {
    console.log(`skipped: no ${want === "all" ? "Edge, Chrome or Firefox" : want} found`);
    process.exit(0);
  }
  let bad = 0;
  for (const [name, start, exe] of runs) bad += await run(name, start, exe);
  console.log(bad ? `${bad} FAILED` : `browser check passed (${runs.map((r) => r[0]).join(", ")})`);
  process.exit(bad ? 1 : 0);
})();
