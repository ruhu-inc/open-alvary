// The home and pricing pages on the local site (scripts/record_page_local.py), with the assistant's answer to
// "may I ask?" given by each test: signed out, ready, or not offered here.
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const SITE = `http://127.0.0.1:${Number(process.env.RECORD_PAGE_PORT || 8774)}`;
const FIRST = "How long does a public body have to answer an information request?";
test.use({ baseURL: SITE });

const asks = (page, status) =>
  page.route("**/console/api/v1/ask", (route) =>
    route.fulfill({ status, json: { error: { code: "x", message: "x" } } }),
  );
// Playwright's Firefox crashes when the scanner runs on a page whose requests a test answers (as in
// law-check.spec.js); these pages scan cleanly there without that, and in the other browsers with it.
const faults = async (page) =>
  page.context().browser().browserType().name() === "firefox"
    ? []
    : (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id);
const kept = (page) => page.evaluate(() => JSON.parse(sessionStorage.getItem("oa_ask")));

test.describe("the home page", () => {
  test("keeps a signed-out person's question while they sign in", async ({ page }) => {
    await asks(page, 401);
    await page.route("**/console/sign-in*", (route) => route.fulfill({ contentType: "text/html", body: "sign in" }));
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Ask African law.");
    expect(await faults(page)).toEqual([]);
    await page.getByLabel("Your question").fill("  Who may ask for records? ");
    await page.getByRole("button", { name: "Sign in to ask" }).click();
    await expect(page).toHaveURL(/\/console\/sign-in\?return_to=%2Fask$/);
    expect(await kept(page)).toEqual({ turns: [], draft: "Who may ask for records?" });
  });

  test("offers questions to start from", async ({ page }) => {
    await asks(page, 401);
    await page.route("**/console/sign-in*", (route) => route.fulfill({ contentType: "text/html", body: "sign in" }));
    await page.goto("/");
    await page.getByRole("button", { name: FIRST }).click();
    await expect(page).toHaveURL(/sign-in/);
    expect((await kept(page)).draft).toBe(FIRST);
  });

  test("searches where the assistant is not offered", async ({ page }) => {
    await asks(page, 404);
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Search African law.");
    await expect(page.getByText("Sign in to ask")).toHaveCount(0);
    expect(await faults(page)).toEqual([]);
    await page.getByLabel("Search legal sources").fill("information");
    await page.getByRole("button", { name: "Search", exact: true }).click();
    await expect(page).toHaveURL(/\/browse\?q=information$/);
  });

  for (const [name, width] of [["phone", 375], ["tablet", 800]])
    test(`does not scroll sideways on a ${name}`, async ({ page }) => {
      await asks(page, 401);
      await page.setViewportSize({ width, height: 800 });
      for (const path of ["/", "/pricing"]) {
        await page.goto(path);
        await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
      }
    });
});

test.describe("the pricing page", () => {
  test("shows each plan by the month and by the year", async ({ page }) => {
    await asks(page, 401);
    expect((await page.goto("/pricing")).status()).toBe(200);
    const plan = (name) => page.getByRole("region", { name, exact: true });
    await expect(plan("Small team")).toContainText("$149/ month");
    await page.getByRole("button", { name: /Yearly/ }).first().click();
    await expect(plan("Pro")).toContainText("$490/ year");
    await expect(plan("Small team")).toContainText("saves $298 on monthly");
    await expect(plan("Enterprise")).toContainText("Custom");
    // Starter is offered above the cards and compared below them, without a card of its own.
    await expect(plan("Starter")).toHaveCount(0);
    await expect(page.getByRole("link", { name: "Start free" })).toHaveCount(2);
    const table = page.getByRole("region", { name: "Compare plans" });
    await expect(table.getByRole("columnheader", { name: "Starter" })).toBeVisible();
    await expect(table).toContainText("$490 / year");
    await table.getByRole("button", { name: "Monthly" }).click();
    await expect(plan("Pro")).toContainText("$49/ month");
    await expect(page.getByRole("heading", { name: "AI usage" })).toBeVisible();
    expect(await faults(page)).toEqual([]);
  });

  test("sells no assistant where there is none", async ({ page }) => {
    await asks(page, 404);
    await page.goto("/pricing");
    await expect(page.getByRole("heading", { name: "AI usage" })).toHaveCount(0);
    await expect(page.locator("main")).not.toContainText(/assistant|AI usage/i);
  });
});
