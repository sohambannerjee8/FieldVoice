import { expect, test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
const __dirname = path.dirname(fileURLToPath(import.meta.url));
const EVID = path.resolve(__dirname, "../../../evidence");

// Opens the workflow created by Gemini Enterprise in the real PWA as the worker, answers the reminder
// question, presents the read-back and authorizes with the explicit accessible Confirm button.
test("deployed: approve the Enterprise-created draft in the PWA", async ({ page }) => {
  const pw = process.env.FV_WORKER_PASSWORD, wid = process.env.FV_WORKFLOW_ID;
  test.skip(!pw || !wid, "FV_WORKER_PASSWORD and FV_WORKFLOW_ID required");
  await page.goto(`/w/${wid}`);
  await page.getByLabel("Email").fill("fv-worker@fieldvoice-agentforge.test");
  await page.getByLabel("Password").fill(pw!);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: /Draft · v/ })).toBeVisible({ timeout: 30_000 });
  const before = await page.locator(".worker").innerText();
  expect(await page.locator(".receipt").count()).toBe(0); // nothing executed before approval
  if (await page.locator(".clarify").count()) {
    await page.locator("select").selectOption("reminder_time");
    await page.getByPlaceholder("new value").fill("09:00");
    await page.getByRole("button", { name: "Edit" }).click();
    await expect(page.getByRole("heading", { name: /VALIDATED/ })).toBeVisible({ timeout: 15_000 });
  }
  await page.getByRole("button", { name: /Review & read back/ }).click();
  await expect(page.locator(".approval")).toBeVisible({ timeout: 15_000 });
  const readback = await page.locator(".readback").innerText();
  await page.getByRole("button", { name: "Confirm (accessible)" }).click();
  await expect(page.locator(".receipt")).toBeVisible({ timeout: 30_000 });
  await expect(page.locator(".act.pending, .act.running")).toHaveCount(0, { timeout: 60_000 });
  const rows = await page.locator(".act").allInnerTexts();
  const stamp = new Date().toISOString().replace(/[:.]/g, "-");
  await page.screenshot({ path: path.join(EVID, `a25-pwa-approval-${stamp}.png`), fullPage: true });
  fs.writeFileSync(path.join(EVID, `a25-pwa-approval-${stamp}.json`), JSON.stringify({
    environment: "DEPLOYED PWA (Chromium, Pixel 7 emulation), worker login, accessible explicit confirm",
    workflow_id: wid, before_approval_screen: before.slice(0, 1200), readback, receipt_rows: rows }, null, 2));
  expect(rows.length).toBe(4);
});
