import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createRequire } from "node:module";
import { mkdir, mkdtemp, rm } from "node:fs/promises";
import path from "node:path";
import readline from "node:readline";
import { tmpdir } from "node:os";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.ROADSCOPE_PLAYWRIGHT || "playwright");
const [python, browserPath, screenshots, ...photos] = process.argv.slice(2);
assert.ok(python && browserPath && screenshots, "Pass Python, browser executable and screenshots directory");
const data = await mkdtemp(path.join(tmpdir(), "roadscope-"));
const pipe = process.env.ROADSCOPE_TEST_TRANSPORT === "pipe";
const backend = spawn(python, pipe ? ["-m", "backend.tests.http_transport", data]
  : ["-m", "backend.app.server", "--data", data], {
  env: { ...process.env, YOLO_CONFIG_DIR: path.join(data, "ultralytics") },
  stdio: [pipe ? "pipe" : "ignore", "pipe", "inherit"],
});
const lines = readline.createInterface({ input: backend.stdout });
let browser;
try {
  const [line] = await Promise.race([
    new Promise((resolve, reject) => {
      lines.once("line", value => resolve([value]));
      backend.once("error", reject);
      backend.once("exit", code => reject(new Error(`Backend exited: ${code}`)));
    }),
    new Promise((_, reject) => setTimeout(() => reject(new Error("Backend startup timed out")), 10000).unref()),
  ]);
  const { url } = JSON.parse(line);
  browser = await chromium.launch({ executablePath: browserPath, headless: true });
  const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
  if (pipe) {
    const origin = new URL(url).origin;
    const pending = new Map();
    let id = 0;
    lines.on("line", line => {
      const result = JSON.parse(line);
      pending.get(result.id)?.(result);
      pending.delete(result.id);
    });
    await page.route(origin + "/**", async route => {
      const req = route.request(), location = new URL(req.url()), requestId = ++id;
      const response = await new Promise(resolve => {
        pending.set(requestId, resolve);
        backend.stdin.write(JSON.stringify({ id: requestId, method: req.method(), target: location.pathname + location.search,
          headers: req.headers(), body: req.postDataBuffer()?.toString("base64") }) + "\n");
      });
      await route.fulfill({ status: response.status, headers: response.headers, body: Buffer.from(response.body, "base64") });
    });
  }
  const pageErrors = [];
  page.on("pageerror", err => pageErrors.push(err.message));
  await page.goto(url);
  await page.getByText("Локальная база", { exact: true }).waitFor();
  assert.equal(await page.getByRole("heading", { name: "Карта дорог" }).count(), 1);
  const anonymous = await page.evaluate(async () => (await fetch("/api/v1/health")).status);
  assert.equal(anonymous, 401);
  await page.keyboard.press("Control+f");
  assert.equal(await page.evaluate(() => document.activeElement.id), "place-search");
  await page.locator("#place-search").fill("56.1291, 40.4066");
  await page.locator("#place-search").press("Enter");
  await page.locator("[data-place]").first().click();
  await page.locator("#area-name").fill("Владимир · проверка");
  await page.locator("#save-area").click();
  await page.getByRole("button", { name: "Владимир · проверка" }).waitFor();
  await page.reload();
  await page.getByRole("button", { name: "Владимир · проверка" }).click();
  await page.locator('[data-mode="polygon"]').click();
  const map = page.locator("canvas");
  await map.click({ position: { x: 250, y: 210 } });
  await map.click({ position: { x: 380, y: 210 } });
  await map.click({ position: { x: 380, y: 340 } });
  await page.locator("#area-name").fill("Полигон · проверка");
  await page.locator("#save-area").click();
  await page.getByRole("button", { name: "Полигон · проверка" }).waitFor();
  if (photos.length) {
    await page.getByRole("button", { name: "Настройки", exact: true }).click();
    await page.getByText("0 — Pothole", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Обзор", exact: true }).click();
    await page.locator("#local-files").setInputFiles(photos);
    await page.getByRole("button", { name: "Запустить анализ" }).click();
    await page.getByRole("heading", { name: "Результаты обследования" }).waitFor({ timeout: 120000 });
    await page.getByRole("heading", { name: "Завершено", exact: true }).waitFor();
    const filePromise = page.waitForEvent("download");
    await page.getByRole("button", { name: "CSV", exact: true }).click();
    assert.match((await filePromise).suggestedFilename(), /^roadscope-[a-z0-9]+\.csv$/);
    await page.locator("[data-local]").filter({ hasText: /[1-9]\d* детекций/ }).first().click();
    await page.getByRole("dialog").waitFor();
    await page.locator("[data-box][aria-pressed=true]").filter({hasText: /Pothole.*%/}).waitFor();
    await page.waitForFunction(() => {
      const canvas = document.querySelector("#local-image");
      const pixels = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
      for (let i = 0; i < pixels.length; i += 4)
        if (pixels[i] === 131 && pixels[i + 1] === 185 && pixels[i + 2] === 244) return true;
      return false;
    });
    await page.keyboard.press("Escape");
  }
  await mkdir(screenshots, { recursive: true });
  for (const [width, height] of [[1920, 1080], [1366, 768]]) {
    await page.setViewportSize({ width, height });
    for (const [id, title] of [["map", "Карта"], ["overview", "Обзор"], ["history", "История"], ["settings", "Настройки"]]) {
      await page.getByRole("button", { name: title, exact: true }).click();
      if (id === "map") {
        await page.waitForFunction(() => !document.querySelector("#tile-status").textContent.includes("Загрузка"), { timeout: 10000 }).catch(() => {});
      }
      if (id === "history" && photos.length) await page.locator("tbody tr").first().waitFor();
      const overflows = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth);
      assert.equal(overflows, false, `${id} overflows at ${width}`);
      await page.screenshot({ path: path.join(screenshots, `${id}-${width}x${height}.png`) });
    }
  }
  assert.deepEqual(pageErrors, []);
  console.log(photos.length ? "Playwright: fixed model, analysis, export and rendered detection verified."
    : "Playwright: territory, persistence, keyboard and screens verified.");
} finally {
  await browser?.close();
  lines.close();
  const closed = new Promise(resolve => backend.once("exit", resolve));
  if (backend.exitCode === null && backend.signalCode === null && backend.kill()) await closed;
  await rm(data, { recursive: true, force: true, maxRetries: 4 });
}
