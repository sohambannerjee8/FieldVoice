import { expect, test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
const __dirname = path.dirname(fileURLToPath(import.meta.url));

const EVID = path.resolve(__dirname, "../../../evidence");

test("deployed: hero delivery by voice -> read-back -> hold-to-confirm -> verified receipt", async ({ page }) => {
  const pw = process.env.FV_WORKER_PASSWORD;
  test.skip(!pw, "FV_WORKER_PASSWORD not provided");
  const t0 = Date.now();
  const wsFrames: string[] = [];
  page.on("websocket", (ws) => ws.on("framereceived", (f) => {
    if (typeof f.payload === "string") wsFrames.push(f.payload.slice(0, 600));
  }));

  await page.goto("/");
  await page.getByLabel("Email").fill("fv-worker@fieldvoice-agentforge.test");
  await page.getByLabel("Password").fill(pw!);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("button", { name: /Speak/ })).toBeVisible({ timeout: 30_000 });
  await expect(page.locator(".mock-banner")).toHaveCount(0); // cloud mode: no MOCK banner

  await page.getByRole("button", { name: /Speak/ }).click();
  const approval = page.locator(".approval");
  await expect(approval).toBeVisible({ timeout: 150_000 });
  const readback = await page.locator(".readback").innerText();
  // wait for the scripted "Haan, confirm karo" to be evaluated by the server grammar (arm only)
  await page.locator(".arm.armed").waitFor({ timeout: 45_000 }).catch(() => {});
  const armText = await page.locator(".arm").innerText();
  // arming must not have executed anything: no receipt yet
  expect(await page.locator(".receipt").count()).toBe(0);
  const transcript = await page.locator(".transcript").innerText();

  // press-and-hold for longer than HOLD_DURATION_MS (touch pointer, as on a phone)
  const btn = page.getByLabel(/Press and hold/);
  await btn.dispatchEvent("pointerdown", { pointerId: 1, pointerType: "touch", isPrimary: true, bubbles: true });
  await page.waitForTimeout(1900);
  await btn.dispatchEvent("pointerup", { pointerId: 1, pointerType: "touch", isPrimary: true, bubbles: true });

  const receipt = page.locator(".receipt");
  await expect(receipt).toBeVisible({ timeout: 30_000 });
  await expect(page.locator(".act.pending, .act.running")).toHaveCount(0, { timeout: 60_000 });
  const rows = await page.locator(".act").allInnerTexts();
  const elapsed = (Date.now() - t0) / 1000;
  fs.mkdirSync(EVID, { recursive: true });
  const stamp = new Date().toISOString().replace(/[:.]/g, "-");
  await page.screenshot({ path: path.join(EVID, `a26-browser-receipt-${stamp}.png`), fullPage: true });
  fs.writeFileSync(path.join(EVID, `a26-browser-voice-${stamp}.json`), JSON.stringify({
    environment: "DEPLOYED Cloud Run, Chromium (Pixel 7 emulation) fake-mic with synthetic TTS speech, real gemini-3.8-live",
    elapsed_s_login_to_receipt: elapsed, readback, arm_indicator: armText, transcript, receipt_rows: rows,
    ws_server_events: wsFrames.filter((f) => /approval_required|arm_state|readback_spoken|draft|error/.test(f)),
  }, null, 2));
  expect(rows.length).toBe(4);
});
