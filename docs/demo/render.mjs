// Steps demo.html through time in headless Chromium and writes one PNG per frame.
// render.sh calls this: node render.mjs <output folder> <frames per second> [seconds...]
// With seconds given, it shoots only those moments, for checking a change quickly.
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [out, fps, ...moments] = process.argv.slice(2);
const profile = mkdtempSync(join(tmpdir(), "belay-demo-"));
const page = new URL("demo.html", import.meta.url).href + "#render";
const chrome = spawn(process.env.CHROME || "chromium", ["--headless", "--disable-gpu", "--hide-scrollbars",
  "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--window-size=1200,660", "about:blank"], { stdio: ["ignore", "ignore", "pipe"] });

try {
  const browser = await new Promise((resolve, reject) => {
    let log = "";
    chrome.stderr.on("data", d => { const m = (log += d).match(/ws:\/\/[^\s]+/); if (m) resolve(m[0]); });
    chrome.on("error", reject);
    chrome.on("exit", () => reject(new Error("Chromium stopped:\n" + log)));
  });
  const tabs = await (await fetch(`http://${new URL(browser).host}/json`)).json();
  const ws = new WebSocket(tabs.find(t => t.type === "page").webSocketDebuggerUrl);
  await new Promise(r => ws.addEventListener("open", r, { once: true }));
  let id = 0; const waiting = new Map();
  ws.addEventListener("message", e => { const m = JSON.parse(e.data); waiting.get(m.id)?.(m); waiting.delete(m.id); });
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    waiting.set(++id, m => m.error ? reject(new Error(m.error.message)) : resolve(m.result));
    ws.send(JSON.stringify({ id, method, params }));
  });
  const run = async expression => {
    const r = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text);
    return r.result.value;
  };
  await send("Emulation.setDeviceMetricsOverride", { width: 1200, height: 660, deviceScaleFactor: 1, mobile: false });
  await send("Page.navigate", { url: page });
  while (!await run("document.readyState === 'complete' && !!window.DURATION")) await new Promise(r => setTimeout(r, 100));
  // A missing web font falls back silently and changes every line break.
  const loaded = await run(`Promise.all(["750 46px Archivo", "400 20px 'JetBrains Mono'", "600 20px 'JetBrains Mono'"].map(f => document.fonts.load(f))).then(a => a.every(f => f.length))`);
  if (!loaded) throw new Error("The web fonts didn't load. Check the connection and run it again.");
  const times = moments.length ? moments.map(Number) : Array.from({ length: Math.round(await run("DURATION") * fps) }, (_, i) => i / fps);
  for (const [i, t] of times.entries()) {
    await run(`seek(${t})`);
    const { data } = await send("Page.captureScreenshot", { format: "png" });
    writeFileSync(join(out, String(i).padStart(4, "0") + ".png"), Buffer.from(data, "base64"));
  }
  ws.close();
} finally {
  chrome.removeAllListeners("exit");
  const stopped = new Promise(r => chrome.once("exit", r));
  chrome.kill();
  await stopped;
  rmSync(profile, { recursive: true, force: true, maxRetries: 5 });
}
