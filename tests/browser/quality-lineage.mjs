// Run with a fresh tests/lineage_ui_server.py and no external services.
import { chromium, expect, firefox, webkit } from "@playwright/test";
const origin = "http://127.0.0.1:" + (process.env.UI_PORT || "49791");
const engine = process.env.WORKBENCH_BROWSER || "chromium";
const browser = await ({ chromium, firefox, webkit })[engine].launch();
try {
  const page = await browser.newPage();
  page.setDefaultTimeout(7500);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", route => route.request().url().startsWith(origin+"/") ? route.continue() : route.abort());
  const login = await page.request.post(origin+"/auth/dev", { data: { email: "approver@example.org" } });
  expect(login.status()).toBe(200);
  const id = "ng-cybercrimes-amendment-act-2024";
  await page.goto(origin+"/#/doc/"+id);
  const form = page.locator("#approval");
  const group = form.getByRole("group", { name: "Replace several earlier versions together" });
  await expect(group).toContainText("No single predecessor or comparison");
  for(const box of await form.locator(".materials input").all())await box.press("Space");
  await form.getByLabel("Evidence for the reading choice").fill("Both originals checked against the consolidated source.");
  const submit = form.getByRole("button", { name:"Approve this document" });
  await group.getByLabel(/Replace version-1/).press("Space");
  const rejected = page.waitForResponse(r => r.url().endsWith("/approval/preview"));
  await submit.press("Enter");
  expect((await rejected).status()).toBe(422);
  await expect(form.getByRole("alert")).toContainText("at least two");
  await group.getByLabel(/Replace version-2/).press("Space");
  const accepted = page.waitForResponse(r => r.url().endsWith("/approval"));
  await submit.press("Enter");
  const response = await accepted;
  expect(await response.json()).toMatchObject({revision:3});
  expect(response.request().postDataJSON()).toMatchObject({merged_from:["version-1","version-2"],revision_of:null});
  await expect(form).toContainText("Replaces version-1 and version-2");
  await page.reload();
  await expect(form).toContainText("Replaces version-1 and version-2");
  await expect(form.getByRole("button",{name:"Revoke approval"})).toBeEnabled();
  expect(errors).toEqual([]);
  console.log(engine+" checked conflicting choices, signed two predecessors, reloaded and retained revocation");
} finally {
  await browser.close();
}
