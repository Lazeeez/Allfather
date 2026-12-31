import { expect, test } from "@playwright/test";
import { REPO, serveFixture } from "./fixture.ts";

test.beforeEach(async ({ page }) => { await serveFixture(page); });
test("investigation stays local, persists only when requested, and round trips an export", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.goto(`./#/search?repo=${encodeURIComponent(REPO)}`);
  await expect(page.locator(".repo-pill")).toContainText(REPO);
  await page.locator(".toolbar .switch", { hasText: "Language-model" }).click();
  await page.locator("#demo-query").fill("load_config fails when the settings file is missing");
  await expect(page.locator("ol.hits .qual").first()).toHaveText("load_config");
  await page.getByRole("button", { name: "Add to investigation" }).first().click();
  const board = page.getByRole("region", { name: "Investigation", exact: true });
  await expect(board.getByLabel("Issue being investigated")).toHaveValue(/load_config/);
  await board.getByLabel("Check to perform").fill("Compare a missing file with a valid config.");
  await board.getByLabel("Observed outcome").fill("Only the missing file fails.");
  await board.getByLabel("Evidence for this candidate").selectOption("supports");
  expect(await page.evaluate(() => Object.keys(localStorage).filter(k => k.startsWith("allfather:investigation:")))).toEqual([]);
  await board.getByLabel("Remember this investigation on this device").check();
  await page.reload();
  await expect(board.getByLabel("Observed outcome")).toHaveValue("Only the missing file fails.");
  const exported = page.waitForEvent("download");
  await board.getByRole("button", { name: "Export investigation" }).click();
  const path = await (await exported).path();
  expect(path).toBeTruthy();
  await board.getByRole("button", { name: "Clear investigation" }).click();
  await board.getByRole("button", { name: "Remove notes", exact: true }).click();
  await board.locator('input[type="file"]').setInputFiles(path!);
  await expect(board.getByLabel("Observed outcome")).toHaveValue("Only the missing file fails.");
  await expect(board.getByLabel("Remember this investigation on this device")).not.toBeChecked();
  expect(await page.evaluate(() => Object.keys(localStorage).filter(k => k.startsWith("allfather:investigation:")))).toEqual([]);
  expect(errors).toEqual([]);
});

test("investigation remains usable on a narrow viewport", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`./#/search?repo=${encodeURIComponent(REPO)}`);
  await expect(page.locator(".repo-pill")).toContainText(REPO);
  await page.locator(".toolbar .switch", { hasText: "Language-model" }).click();
  await page.locator("#demo-query").fill("load_config fails");
  await expect(page.locator("ol.hits .qual").first()).toHaveText("load_config");
  const add = page.getByRole("button", { name: "Add to investigation" }).first();
  await add.evaluate(button => button.scrollIntoView({ block: "start" }));
  await expect.poll(() => add.evaluate(button => {
    const rect = button.getBoundingClientRect();
    return rect.top >= document.querySelector(".nav")!.getBoundingClientRect().bottom
      && rect.bottom <= window.innerHeight && rect.height >= 32;
  })).toBe(true);
  await add.click();
  await expect(page.getByLabel("Check to perform")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.screenshot({ path: test.info().outputPath("investigation.png"), fullPage: true });
});
