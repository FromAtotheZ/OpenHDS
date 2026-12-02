// The patcher page in a real browser, driven like a person would: files picked into its two file fields, the result
// read off the page and the file behind its Save link compared with the expected one.
//
//     node tools/test_patcher_browser.js PAGE.html Scope.upp PATCH|- EXPECTED.upp
//
// PATCH "-": the page has the patch inside (made by `fwpatch.py page`). Uses Edge or Chrome without a window and
// with its own empty profile folder; prints `skipped` (exit 0) if neither is installed. Needs Node 22 or newer.
"use strict";
const fs = require("fs"), os = require("os"), path = require("path"), crypto = require("crypto");
const { spawn } = require("child_process");
const { pathToFileURL } = require("url");

const BROWSERS = [
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
  "C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe",
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "/usr/bin/chromium", "/usr/bin/google-chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
];
const [page, stockPath, patchPath, expectedPath] = process.argv.slice(2).map((a) => (a === "-" ? a : path.resolve(a)));
if (!expectedPath) {
  console.log("usage: node test_patcher_browser.js PAGE.html Scope.upp PATCH|- EXPECTED.upp");
  process.exit(2);
}
const exe = BROWSERS.find((p) => fs.existsSync(p));
if (!exe) {
  console.log("skipped: no Edge or Chrome found");
  process.exit(0);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const sha = (buf) => crypto.createHash("sha256").update(buf).digest("hex");

(async () => {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "patcher-browser-"));
  const proc = spawn(exe, ["--headless=new", "--disable-gpu", "--no-first-run", "--remote-debugging-port=0",
                           "--user-data-dir=" + profile, "about:blank"], { stdio: ["ignore", "ignore", "pipe"] });
  let failed = [];
  const check = (ok, what) => { if (!ok) failed.push(what); console.log((ok ? "ok      " : "FAILED  ") + what); };
  try {
    const wsUrl = await new Promise((resolve, reject) => {
      let err = "";
      proc.stderr.on("data", (d) => {
        err += d;
        const m = /DevTools listening on (ws:\/\/\S+)/.exec(err);
        if (m) resolve(m[1]);
      });
      proc.on("exit", () => reject(new Error("the browser ended before it listened: " + err.slice(-300))));
      setTimeout(() => reject(new Error("the browser did not listen within 20 s")), 20000);
    });
    const ws = new WebSocket(wsUrl);
    await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = () => reject(new Error("no connection to the browser")); });
    let next = 1;
    const waiting = new Map();
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.id && waiting.has(msg.id)) {
        const { resolve, reject } = waiting.get(msg.id);
        waiting.delete(msg.id);
        msg.error ? reject(new Error(msg.error.message)) : resolve(msg.result);
      }
    };
    const send = (method, params = {}, sessionId) => new Promise((resolve, reject) => {
      const id = next++;
      waiting.set(id, { resolve, reject });
      ws.send(JSON.stringify({ id, method, params, sessionId }));
    });

    async function openPage() {
      const { targetId } = await send("Target.createTarget", { url: pathToFileURL(page).href });
      const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
      const cmd = (method, params) => send(method, params, sessionId);
      const js = async (expression) => {
        const r = await cmd("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
        if (r.exceptionDetails) throw new Error("the page threw: " + JSON.stringify(r.exceptionDetails).slice(0, 300));
        return r.result.value;
      };
      await cmd("Runtime.enable");
      await cmd("DOM.enable");
      for (let i = 0; i < 100 && (await js("document.readyState")) !== "complete"; i++) await sleep(100);
      const pick = async (selector, file) => {
        const { root } = await cmd("DOM.getDocument", {});
        const { nodeId } = await cmd("DOM.querySelector", { nodeId: root.nodeId, selector });
        await cmd("DOM.setFileInputFiles", { files: [file], nodeId });
      };
      const result = async () => {
        for (let i = 0; i < 150; i++) {
          const t = await js("document.getElementById('result-card').hidden ? '' : document.getElementById('result').textContent");
          if (t) return t;
          await sleep(100);
        }
        return "";
      };
      return { js, pick, result };
    }

    // 1. the right files
    let p = await openPage();
    if (patchPath === "-") {
      check(await p.js("document.getElementById('patch-pick').hidden"), "the page with a patch inside does not ask for a patch file");
    } else await p.pick("#patch-file", patchPath);
    for (let i = 0; i < 50 && (await p.js("document.getElementById('patch-info').hidden")); i++) await sleep(100);
    const info = await p.js("document.getElementById('patch-info').hidden ? '' : document.getElementById('patch-info').textContent");
    check(/needs: +OWON's update file for \S+ V[\d.]+/.test(info), "the page shows what the patch needs: " + (info.split("\n")[1] || "(nothing)").trim());
    await p.pick("#stock-file", stockPath);
    const text = await p.result();
    check(text.startsWith("Done"), "the page says: " + text);
    check(await p.js("!document.getElementById('save').hidden && document.getElementById('save').download === 'Scope.upp'"),
          "the Save link is there and saves as Scope.upp");
    const got = await p.js(`(async () => {
      const b = new Uint8Array(await (await fetch(document.getElementById('save').href)).arrayBuffer());
      const h = new Uint8Array(await crypto.subtle.digest('SHA-256', b));
      return b.length + ' ' + Array.from(h, (x) => x.toString(16).padStart(2, '0')).join('');
    })()`);
    const expected = fs.readFileSync(expectedPath);
    check(got === expected.length + " " + sha(expected), "the file behind the Save link is the expected one (" + got.split(" ")[0] + " bytes, same SHA-256)");

    // 2. a wrong file: the patched file given as OWON's
    p = await openPage();
    if (patchPath !== "-") await p.pick("#patch-file", patchPath);
    await p.pick("#stock-file", expectedPath);
    const refused = await p.result();
    check(refused.startsWith("Not done.") && /already/.test(refused), "a wrong file is refused in words: " + refused.slice(0, 60) + "...");
    check(await p.js("document.getElementById('save').hidden"), "no Save link after a refusal");

    await send("Browser.close").catch(() => {});
  } catch (e) {
    failed.push(String(e));
    console.log("FAILED  " + e);
  } finally {
    proc.kill();
    await sleep(500);
    try { fs.rmSync(profile, { recursive: true, force: true }); } catch (e) { /* the browser may still hold a file */ }
  }
  console.log(failed.length ? failed.length + " FAILED" : "browser check passed (" + path.basename(exe) + ")");
  process.exit(failed.length ? 1 : 0);
})();
