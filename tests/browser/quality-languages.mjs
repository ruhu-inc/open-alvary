// A law's language versions, provision by provision. Run only against tests/languages_ui_server.py on its
// disposable loopback port: a version that lacks an article says so on its own page and on the comparison.
import { chromium, firefox, webkit, expect } from "@playwright/test";
const origin = "http://127.0.0.1:" + (process.env.UI_PORT || "49798");
const engine = process.env.WORKBENCH_BROWSER || "chromium";
const browser = await ({ chromium, firefox, webkit })[engine].launch();
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  const problems = [];
  page.on("pageerror", (error) => problems.push(error.message));
  await page.request.post(origin + "/auth/dev", { data: { email: "reviewer@example.org" } });
  await page.goto(origin + "/#/doc/rw-law-009-2026-en");
  await expect(page.getByRole("link", { name: "Compare the language versions" })).toHaveCount(1);
  await expect(page.getByText("Another language version has")).toHaveCount(0);

  await page.goto(origin + "/#/doc/rw-law-009-2026-fr");
  const notice = page.getByText("Another language version has 1 provision not found in this one: Article 2.");
  await expect(notice).toBeVisible();
  await notice.getByRole("link", { name: "Compare the language versions" }).click();
  await expect(page.getByText("Français has no Article 2")).toBeVisible();
  const table = page.getByRole("table").nth(1);
  await expect(table.getByRole("row")).toHaveCount(4);
  await expect(table.getByRole("row").nth(2)).toContainText("Not found in this version");
  await page.getByRole("checkbox", { name: "Show only the provisions that differ" }).check();
  await expect(table.getByRole("row")).toHaveCount(2);   // what is hidden is not read out either
  if (process.env.SHOT) await page.screenshot({ path: process.env.SHOT, fullPage: true });
  await page.setViewportSize({ width: 390, height: 800 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await table.getByRole("link").first().click();
  await expect(page).toHaveURL(/rw-law-009-2026-en\/page\/3$/);
  expect(problems).toEqual([]);
  console.log("ok: language versions (" + engine + ")");
} finally {
  await browser.close();
}
