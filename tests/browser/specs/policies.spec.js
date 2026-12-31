// The terms, the acceptable use policy and the privacy notice: the version in force, the published one that takes
// its place, and the day it does (web/src/policy-dates.ts), read from the built website.
import fs from "node:fs";

import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const SITE = `http://127.0.0.1:${Number(process.env.RECORD_PAGE_PORT || 8774)}`;
const dates = Object.fromEntries(
  [...fs.readFileSync(new URL("../../../web/src/policy-dates.ts", import.meta.url), "utf8")
    .matchAll(/export const (\w+) = "(\d{4}-\d{2}-\d{2})"/g)].map((m) => [m[1], m[2]]),
);
const DAY = new Date(`${dates.TAKES_EFFECT}T00:00:00Z`);
const said = DAY.toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
const PAGES = ["/terms", "/acceptable-use", "/privacy"];

test.use({ baseURL: SITE });

test("until its day the new version is beside the one in force, and each links to the other @smoke", async ({ page }) => {
  await page.clock.setFixedTime(new Date(DAY.getTime() - 1000));
  for (const path of PAGES) {
    await page.goto(path);
    const status = page.locator(".legal-status");
    await expect(status).toContainText(`Version ${dates.IN_FORCE}`);
    await expect(status).toContainText(`A new version takes its place on ${said}.`);
    await status.getByRole("link", { name: "Read the new version" }).click();
    await expect(page).toHaveURL(`${SITE}${path}/next`);
    await expect(status).toContainText(`Version ${dates.NEW_VERSION}. Takes effect on ${said}.`);
    expect((await new AxeBuilder({ page }).include("main").analyze()).violations).toEqual([]);
    await status.getByRole("link", { name: `version ${dates.IN_FORCE}` }).click();
    await expect(page).toHaveURL(SITE + path);
  }
  await page.goto("/terms");
  await expect(page.locator("#limits")).toHaveCount(0);
  await expect(page.getByText("There are no charges while")).toBeVisible();
  // The new terms name the new policy beside them, not the one in force.
  await page.goto("/terms/next");
  await expect(page.locator("#limits")).toBeVisible();
  await expect(page.locator(".legal").getByRole("link", { name: "acceptable use policy" }).first())
    .toHaveAttribute("href", "/acceptable-use/next");
});

test("on its day the new version is the one at the usual address, and nothing speaks of another", async ({ page }) => {
  await page.clock.setFixedTime(DAY);
  for (const path of PAGES)
    for (const address of [path, `${path}/next`]) {
      await page.goto(address);
      await expect(page.locator(".legal-status")).toHaveText(`Version ${dates.NEW_VERSION}. In effect for developer accounts.`);
    }
  await page.goto("/terms");
  await expect(page.locator("#limits")).toBeVisible();
});

test("on a phone neither version scrolls sideways", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 700 });
  await page.clock.setFixedTime(new Date(DAY.getTime() - 1000));
  for (const path of PAGES)
    for (const address of [path, `${path}/next`]) {
      await page.goto(address);
      await expect(page.locator(".legal-status")).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
    }
});
