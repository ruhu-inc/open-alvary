// The page editor and the structure screen lead to each other, at the same page, and neither is left with
// unsaved work unasked. Run only against tests/structure_ui_server.py on its disposable loopback port.
import { chromium, firefox, webkit, expect } from "@playwright/test";
const origin = process.env.WORKBENCH_ORIGIN || "http://127.0.0.1:49791";
const browser = await ({ chromium, firefox, webkit })[process.env.WORKBENCH_BROWSER || "chromium"].launch();
const ACT = "ng-cybercrimes-amendment-act-2024", at = (path) => `${origin}/#/doc/${ACT}${path}`;
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  page.setDefaultTimeout(15000);
  const problems = [];
  let asked = 0;
  page.on("pageerror", (error) => problems.push(error.message));
  page.on("request", (request) => { if (request.url().endsWith(`${ACT}/structure`)) asked++; });
  await page.route("**/*", (route) => (route.request().url().startsWith(origin + "/") ? route.continue() : route.abort()));
  expect((await page.request.post(origin + "/auth/dev", { data: { email: "reviewer@example.org" } })).status()).toBe(200);
  const across = page.getByRole("link", { name: /^Structure(:|\s→)/ });
  const button = (name) => page.getByRole("button", { name, exact: true });

  // Without the work in hand the link says so, and the claim is taken on the structure screen itself.
  await page.goto(at("/page/2"));
  await expect(button("Save as checked")).toBeVisible();
  await expect(across).toHaveCount(0);
  await page.getByRole("link", { name: "Structure (claim first) →" }).click();
  await expect(page.getByRole("textbox", { name: "Agent label" })).toHaveCount(0);
  await button("Claim this work").click();
  await expect(page.getByRole("region", { name: "Reviewed words" })).toBeVisible();

  // The same person in a second browser carries on there, and then in the first again.
  const elsewhere = async (email) => {
    const other = await (await browser.newContext()).newPage();
    expect((await other.request.post(origin + "/auth/dev", { data: { email } })).status()).toBe(200);
    await other.goto(at("/structure"));
    return other;
  };
  const second = await elsewhere("reviewer@example.org");
  await second.getByRole("button", { name: "Continue here", exact: true }).click();
  await expect(second.getByRole("region", { name: "Reviewed words" })).toBeVisible();
  await second.context().close();
  const third = await elsewhere("approver@example.org");
  await expect(third.getByRole("button", { name: "Continue here", exact: true })).toHaveCount(0);
  await third.context().close();
  await page.reload();
  await button("Continue here").click();
  await expect(page.getByRole("region", { name: "Reviewed words" })).toBeVisible();
  asked = 0;

  await page.goto(at(""));
  await expect(page.getByRole("link", { name: "Open the structure review screen" })).toBeVisible();

  // The number of issues is said, and asked for once however many pages are turned.
  await page.goto(at("/page/2"));
  await expect(across).toHaveText("Structure: 2 issues →");
  await button("← Previous").click();
  await expect(page).toHaveURL(/\/page\/1$/);
  // The address changes before the page does: until then the link on screen is still page 2's.
  await expect(across).toHaveAttribute("href", /\/structure\?page=1$/);
  await expect(across).toHaveText("Structure: 2 issues →");
  expect(asked).toBe(1);

  // A page with no issue of its own opens there as that page, and leads back to it.
  await across.click();
  const count = page.locator(".sr-meta"), edit = page.locator(".sr-panel, .sr").getByRole("link", { name: /^Edit page/ }).first();
  await expect(count).toContainText("Page 1 of 2");
  await expect(edit).toHaveText("Edit page 1");
  await edit.click();
  await expect(page).toHaveURL(/\/page\/1$/);
  // A page with issues opens at its first.
  await button("Next →").click();
  await expect(page).toHaveURL(/\/page\/2$/);
  await expect(across).toHaveAttribute("href", /\?page=2$/); // the address changes before the page does (KT-UI-07)
  await across.click();
  await expect(count).toContainText("Page 2 of 2");
  await expect(count).toContainText("Issue 1 of 2");

  // An unsaved correction is asked about, and kept as a draft when the reviewer goes on.
  let answer = false, warned = 0;
  page.on("dialog", (dialog) => { if (dialog.type() !== "confirm") return dialog.accept(); warned++; return answer ? dialog.accept() : dialog.dismiss(); });
  await button("Start section here").click();
  await expect(page.locator(".sr-outcome")).toContainText("Section 3 added");
  await edit.click();
  await expect.poll(() => warned).toBe(1);
  await expect(page).toHaveURL(/\/structure/);
  await expect(page.locator(".sr-outcome")).toContainText("Section 3 added");
  answer = true;
  await edit.click();
  await expect(page).toHaveURL(/\/page\/2$/);
  await expect(across).toHaveAttribute("href", /\?page=2$/); // the address changes before the page does (KT-UI-07)
  await across.click();
  await button("Bring it back").click();
  await expect(page.locator(".sr-outcome")).toContainText("Section 3 added");
  await page.getByRole("textbox", { name: "Reason for the correction" }).fill("Printed as its own section.");
  await button("Save correction").click();
  await expect(count).toContainText("Structure revision 1");
  // What was corrected is counted when the reviewer comes back.
  await edit.click();
  await expect(across).toHaveText("Structure: 1 issue →");

  // Words changed and not saved are asked about too.
  warned = 0; answer = false;
  await page.locator('[contenteditable="true"]').first().click();
  await page.keyboard.type("New ");
  await expect(page.getByText("unsaved changes", { exact: true })).toBeVisible();
  await across.click();
  await expect.poll(() => warned).toBe(1);
  await expect(page).toHaveURL(/\/page\/2$/);
  answer = true;

  for (const path of ["/page/2", "/structure"]) {
    await page.setViewportSize({ width: 375, height: 800 });
    await page.goto(at(path));
    await expect(path === "/structure" ? edit : across).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  }
  expect(problems).toEqual([]);
} finally { await browser.close(); }
