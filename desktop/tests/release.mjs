import assert from "node:assert/strict";
import { execFile, spawn } from "node:child_process";
import { once } from "node:events";
import { readFile } from "node:fs/promises";
import { createServer } from "node:net";
import { basename, join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { promisify } from "node:util";
import { chromium } from "playwright";

const [exe, workingDir] = process.argv.slice(2);
const data = join(workingDir, "data");
const system = process.env.SystemRoot;
const powershell = join(system, "System32", "WindowsPowerShell", "v1.0", "powershell.exe");
const exec = promisify(execFile);
const cleanEnv = Object.fromEntries(Object.entries(process.env).filter(([key]) =>
  !/^(path|python.*|virtual_env|conda.*|roadscope_python)$/i.test(key)));
cleanEnv.PATH = [join(system, "System32"), system].join(";");
cleanEnv.ROADSCOPE_DATA_DIR = data;

async function debugPort() {
  const probe = createServer().listen(0, "127.0.0.1");
  await once(probe, "listening");
  const { port } = probe.address();
  await new Promise((resolve, reject) => probe.close(error => error ? reject(error) : resolve()));
  return port;
}

async function run(extraEnv, check) {
  const port = await debugPort();
  const origin = "http://127.0.0.1:" + port;
  const process = spawn(exe, [], {
    cwd: workingDir,
    env: {
      ...cleanEnv,
      ...extraEnv,
      WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: "--remote-debugging-port=" + port,
    },
    stdio: "ignore",
  });

  const exited = Promise.race([
    once(process, "exit"),
    once(process, "error").then(([error]) => { throw error; }),
  ]);
  exited.catch(() => {});
  let browser;
  let window;
  let exitCode;
  try {
    for (let attempt = 0; attempt < 120; attempt++) {
      const version = await fetch(origin + "/json/version", { signal: AbortSignal.timeout(500) }).catch(() => null);
      if (version?.ok) break;
      await Promise.race([delay(500), exited.then(([code]) => {
        throw new Error("RoadScope.exe exited before WebView2 was ready: " + code);
      })]);
    }
    browser = await chromium.connectOverCDP(origin, { timeout: 10000 });
    const [context] = browser.contexts();
    window = context.pages()[0] ?? await context.waitForEvent("page", { timeout: 10000 });
    await check(window);
    await exec(powershell, ["-NoProfile", "-NonInteractive", "-Command",
      `if (-not [Diagnostics.Process]::GetProcessById(${process.pid}).CloseMainWindow()) { exit 1 }`]);
    const result = await Promise.race([exited, delay(10000)]);
    assert.ok(result, "RoadScope.exe did not exit after closing its window");
    [exitCode] = result;
    assert.equal(exitCode, 0);
  } finally {
    if (process.exitCode === null) process.kill();
    await browser?.close().catch(() => {});
  }
}

try {
  let backend;
  await run({}, async window => {
    await window.waitForURL("http://tauri.localhost/index.html", { timeout: 45000 });
    await window.getByText("Локальная база", { exact: true }).waitFor({ timeout: 10000 });
    assert.equal(await window.title(), "RoadScope");
    const result = await window.evaluate(async () => {
      const connection = JSON.parse(sessionStorage.getItem("roadscope-desktop"));
      const { api } = await import("/client.js");
      return {
        backend: connection.origin,
        status: await api("/system/status"),
        areas: await api("/areas"),
      };
    });
    backend = result.backend;
    assert.match(backend, /^http:\/\/127\.0\.0\.1:\d+$/);
    assert.equal(result.status.database, "ok");
    assert.equal(result.status.model.name, "samdutse.pt");
    assert.deepEqual(result.areas, []);
    for (const [width, height] of [[1366, 768], [1920, 1080]]) {
      await window.setViewportSize({ width, height });
      await window.screenshot({ path: join(workingDir, "RoadScope-" + width + "x" + height + ".png") });
    }
  });
  const response = await fetch(backend + "/api/v1/health", { signal: AbortSignal.timeout(3000) }).catch(() => null);
  assert.equal(response, null, "Backend was still listening after the app closed");

  await run({ ROADSCOPE_PYTHON: join(workingDir, "missing.exe") }, async window => {
    await window.getByRole("alert").filter({ hasText: "Не удалось запустить локальный сервис" }).waitFor();
    assert.equal(new URL(window.url()).origin, "http://tauri.localhost");
    assert.match(await window.locator("#startup-log").textContent(), /startup\.log$/);
    await window.screenshot({ path: join(workingDir, "RoadScope-startup-error.png") });
  });
  console.log(basename(exe) + ": embedded UI, ready API, model, backend shutdown and startup diagnostics verified");
} catch (error) {
  const log = await readFile(join(data, "startup.log"), "utf8").catch(() => "");
  if (log) console.error(log);
  throw error;
}
