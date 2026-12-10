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
const reg = join(system, "System32", "reg.exe");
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
  const flags = "--remote-debugging-address=127.0.0.1 --remote-debugging-port=" + port;
  const profile = join(workingDir, "WebView2-" + port);
  const policy = "HKLM\\Software\\Policies\\Microsoft\\Edge\\WebView2";
  const appIds = [basename(exe).toLowerCase(), "app.roadscope.desktop"];
  const overrides = [];
  const runner = process.env.GITHUB_ACTIONS === "true";
  let app;
  let browser;
  let window;
  try {
    // Elevated WebView2 hosts accept machine policy but ignore the local environment.
    if (runner) {
      for (const [name, value] of [["AdditionalBrowserArguments", flags], ["UserDataFolder", profile]]) {
        for (const appId of appIds) {
          const key = policy + "\\" + name;
          await exec(reg, ["add", key, "/v", appId, "/t", "REG_SZ", "/d", value, "/f", "/reg:64"]);
          overrides.push([key, appId]);
        }
      }
    }
    const env = runner ? cleanEnv : {
      ...cleanEnv,
      WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: flags,
      WEBVIEW2_USER_DATA_FOLDER: profile,
    };
    app = spawn(exe, [], { cwd: workingDir, env: { ...env, ...extraEnv }, stdio: "ignore" });
    const exited = once(app, "exit");
    exited.catch(() => {});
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
    window.on("pageerror", error => console.error("WebView2:", error.message));
    window.on("console", message => {
      if (message.type() === "error") console.error("WebView2:", message.text());
    });
    await check(window);
    await exec(powershell, ["-NoProfile", "-NonInteractive", "-Command",
      `if (-not [Diagnostics.Process]::GetProcessById(${app.pid}).CloseMainWindow()) { exit 1 }`]);
    const result = await Promise.race([exited, delay(10000)]);
    assert.ok(result, "RoadScope.exe did not exit after closing its window");
    assert.equal(result[0], 0);
  } catch (error) {
    if (window) {
      console.error("WebView2 page:", new URL(window.url()).pathname,
        await window.locator("#startup-status").textContent({ timeout: 1000 }).catch(() => ""));
      await window.screenshot({ path: join(workingDir, "RoadScope-smoke-failure.png"), timeout: 3000 }).catch(() => {});
    }
    throw error;
  } finally {
    if (app?.exitCode === null) app.kill();
    await browser?.close().catch(() => {});
    for (const [key, appId] of overrides.reverse()) {
      await exec(reg, ["delete", key, "/v", appId, "/f", "/reg:64"]);
    }
  }
}

async function publicMapillaryToken() {
  // Meta intentionally ships this client test token as the CLI default.
  const source = await fetch("https://raw.githubusercontent.com/mapillary/mapillary_tools/664e42bf9998f4db66a7fab66db4c0c6c2fdcd91/mapillary_tools/api_v4.py",
    { signal: AbortSignal.timeout(15000) });
  if (!source.ok) throw new Error("Could not load the upstream public Mapillary test token.");
  const token = (await source.text()).match(/"MAPILLARY_CLIENT_TOKEN"\s*,\s*"(MLY\|[\w|.-]+)"/)?.[1];
  if (!token) throw new Error("The upstream Mapillary test token was not found.");
  return token;
}

async function openSettings(window) {
  await window.waitForURL("http://tauri.localhost/index.html", { timeout: 45000 });
  await window.getByText("Локальная база", { exact: true }).waitFor({ timeout: 10000 });
  await window.getByRole("button", { name: "Настройки", exact: true }).click();
}

async function verifyMapillaryImages(window) {
  return await window.evaluate(async () => {
    const { api } = await import("/client.js");
    const area = await api("/areas", {
      method: "POST", data: { name: "Mapillary CI", kind: "radius", center: [-73.9855, 40.758], radius: 250 },
    });
    const { images } = await api("/mapillary/images?area_id=" + area.id);
    if (!images.length) throw new Error("Mapillary returned no geolocated images for the NYC CI area.");
    const shot = await api("/mapillary/images/" + images[0].id);
    if (!shot.thumbnail) throw new Error("Mapillary did not return an image URL.");
    await new Promise((resolve, reject) => {
      const img = new Image();
      const timeout = setTimeout(() => reject(new Error("Mapillary image timed out.")), 15000);
      img.onload = () => { clearTimeout(timeout); resolve(); };
      img.onerror = () => { clearTimeout(timeout); reject(new Error("Mapillary image failed to load.")); };
      img.src = shot.thumbnail;
    });
    return images.length;
  });
}

async function verifyTerritory(window) {
  await window.reload();
  await window.getByText("Локальная база", { exact: true }).waitFor({ timeout: 15000 });
  await window.getByRole("button", { name: "Mapillary CI", exact: true }).click();
  await window.getByRole("button", { name: "Анализировать территорию" }).click();
  const result = await window.evaluate(async () => {
    const { api } = await import("/client.js");
    for (let attempt = 0; attempt < 150; attempt++) {
      const [run] = await api("/analyses");
      if (run?.source === "mapillary" && ["COMPLETED", "FAILED", "CANCELLED"].includes(run.status)) {
        if (run.status !== "COMPLETED") throw new Error("Territory run: " + run.error_message);
        const report = await api("/analyses/" + run.id + "/summary");
        if (!report.valid_images || !report.observed_length_m || !report.capture_dates.length)
          throw new Error("Territory run had no usable, geolocated and dated frames.");
        return { count: report.valid_images, coverage: report.coverage };
      }
      await new Promise(resolve => setTimeout(resolve, 1000));
    }
    throw new Error("Territory run did not complete in 150 seconds.");
  });
  await window.getByRole("button", { name: "Все результаты" }).click({ timeout: 15000 });
  await window.getByRole("heading", { name: "Результаты обследования" }).waitFor({ timeout: 15000 });
  for (const [width, height] of [[1366, 768], [1920, 1080]]) {
    await window.setViewportSize({ width, height });
    await window.screenshot({ path: join(workingDir, "RoadScope-territory-" + width + "x" + height + ".png") });
  }
  console.log("Live territory survey verified: " + result.count + " frames, estimated road coverage=" + result.coverage);
}

try {
  const liveToken = process.env.ROADSCOPE_MAPILLARY_LIVE === "1" ? await publicMapillaryToken() : null;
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
    if (liveToken) {
      await openSettings(window);
      await window.locator("#mapillary-source-status").filter({ hasText: /Токен не установлен/ }).waitFor({ timeout: 10000 });
      const field = window.getByLabel("Mapillary Access Token");
      await field.evaluate((input, token) => { input.value = token; }, liveToken);
      await window.getByRole("button", { name: "Проверить и сохранить" }).click();
      await window.locator("#token-feedback").filter({ hasText: /Подключено/ }).waitFor({ timeout: 40000 });
      await window.locator("#mapillary-source-status").filter({ hasText: /Подключено/ }).waitFor();
      await window.locator("#inspector").getByText("Подключено", { exact: true }).waitFor();
      const count = await verifyMapillaryImages(window);
      const encrypted = await readFile(join(data, "mapillary.secret"));
      assert.ok(!encrypted.includes(Buffer.from(liveToken)), "Stored Mapillary token was plaintext");
      for (const [width, height] of [[1366, 768], [1920, 1080]]) {
        await window.setViewportSize({ width, height });
        await window.screenshot({ path: join(workingDir, "RoadScope-Mapillary-" + width + "x" + height + ".png") });
      }
      console.log("Mapillary Graph API: token saved, real geolocated images received (" + count + "), thumbnail loaded in WebView2");
      await verifyTerritory(window);
    }
  });
  const response = await fetch(backend + "/api/v1/health", { signal: AbortSignal.timeout(3000) }).catch(() => null);
  assert.equal(response, null, "Backend was still listening after the app closed");

  if (liveToken) {
    await run({}, async window => {
      await openSettings(window);
      await window.locator("#token-feedback").filter({ hasText: /Токен сохранён/ }).waitFor({ timeout: 10000 });
      await window.getByRole("button", { name: "Проверить сохранённый токен" }).click();
      await window.locator("#token-feedback").filter({ hasText: /Подключено/ }).waitFor({ timeout: 40000 });
    });
    assert.ok(!(await readFile(join(data, "startup.log"), "utf8")).includes(liveToken), "Mapillary token leaked to startup.log");
    console.log("Mapillary DPAPI: token read and checked again after a full application restart");
  }

  await run({ ROADSCOPE_PYTHON: join(workingDir, "missing.exe") }, async window => {
    await window.getByRole("alert").filter({ hasText: "Не удалось запустить локальный сервис" }).waitFor({ timeout: 15000 });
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
