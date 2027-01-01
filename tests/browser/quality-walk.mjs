// Run only against tests/dated_workbench_ui_server.py on its disposable loopback port: a fresh start each run.
// What a walk through every screen by hand found (28 December 2026): an unknown address, a page image that
// does not load, a change that is undone, an empty status, and rows and boxes too wide or too narrow.
import { chromium, firefox, webkit, expect } from "@playwright/test";
const origin="http://127.0.0.1:"+(process.env.UI_PORT || "49793");
const engine=process.env.WORKBENCH_BROWSER || "chromium";
const browser=await ({chromium,firefox,webkit})[engine].launch();
const ACT="ng-cybercrimes-amendment-act-2024";
try{
  const page=await browser.newPage({viewport:{width:1440,height:900}});
  page.setDefaultTimeout(6500);
  let images=false;
  const PIXEL=Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==","base64");
  await page.route("**/*",route=>{
    const url=route.request().url();
    if(!url.startsWith(origin+"/"))return route.abort();
    if(/\/pages\/\d+\/image$/.test(url))return images?route.fulfill({contentType:"image/png",body:PIXEL}):route.fulfill({status:404});
    return route.continue();
  });
  expect((await page.request.post(origin+"/auth/dev",{data:{email:"reviewer@example.org"}})).status()).toBe(200);
  const open=async hash=>{
    await page.goto(origin+"/#/");
    await expect(page.locator("#main .loading")).toHaveCount(0);
    await page.goto(origin+"/"+hash);
    await expect(page.locator("#main .loading")).toHaveCount(0);
  };

  // An address that opens nothing says so, and leads back.
  await open("#/no-such-screen");
  await expect(page.getByRole("heading",{name:"There is no page at this address"})).toBeVisible();
  await page.getByRole("link",{name:"Go to the documents"}).click();
  await expect(page.getByRole("searchbox",{name:"Search titles and ids"})).toBeVisible();

  // A page image that does not load: words and another try, never a broken picture.
  await open(`#/doc/${ACT}/page/1`);
  const missing=page.locator(".page-missing");
  await expect(missing).toContainText("The original page did not load");
  await expect(page.locator(".viewer .frame > img")).toBeHidden();
  images=true;
  await missing.getByRole("button",{name:"Try again"}).click();
  await expect(page.locator(".viewer .frame > img")).toBeVisible();
  await expect(missing).toBeHidden();

  // Words typed and then undone leave nothing unsaved, and no draft to restore.
  const unsaved=page.getByText("unsaved changes",{exact:true});
  const surface=page.locator(".ProseMirror").first();
  await surface.click();
  await page.keyboard.type("zz");
  await expect(unsaved).toBeVisible();
  await page.waitForTimeout(900); // long enough for the draft to be kept
  await expect(unsaved).toBeVisible();
  await page.getByRole("button",{name:/^Undo/}).first().click();
  await expect(surface).not.toContainText("zz");
  await expect(unsaved).toBeHidden();
  expect(await page.evaluate(()=>Object.keys(localStorage).filter(key=>/draft/i.test(key)))).toEqual([]);

  // A status that says nothing is not proposed.
  await open(`#/doc/${ACT}/changes`);
  await page.locator(".status-panel select").selectOption("unknown");
  await page.locator(".status-panel textarea").fill("");
  await page.getByRole("button",{name:"Propose this status"}).click();
  await expect(page.locator("#toast")).toContainText("Choose the status, or say in the note");

  // A recorded change is read on a phone without moving the page sideways.
  const form=page.locator(".later-act");
  await form.getByRole("radio",{name:/itself$/}).check();
  await form.getByLabel("Name",{exact:true}).fill("Made-up Amendment Act, 2025");
  await form.getByLabel("Address of its text").fill("https://made-up.test/act.pdf");
  await form.getByRole("group",{name:"Change 1"}).getByLabel("Section changed").fill("whole");
  await page.getByRole("button",{name:"Propose 1 change"}).click();
  await expect(page.locator("table.changes tbody tr")).toHaveCount(1);
  await page.setViewportSize({width:375,height:900});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);

  // The change rows stay inside their card, and Details gives a title room to be read.
  for(const width of [1440,1100,375]){
    await page.setViewportSize({width,height:900});
    const past=await page.locator(".later-act fieldset").first().evaluate(row=>{
      const card=row.closest(".card").getBoundingClientRect();
      return [...row.querySelectorAll("*")].filter(e=>e.getBoundingClientRect().right>card.right).length;
    });
    expect(past,`change row at ${width}`).toBe(0);
  }
  await page.setViewportSize({width:1280,height:900});
  await open(`#/doc/${ACT}/details`);
  const title=page.locator('.detail-row:not(.stacked) .detail-input input[type=text]').first();
  expect((await title.boundingBox()).width).toBeGreaterThan(400);
  console.log("ok: what the walk found ("+engine+")");
}finally{
  await browser.close();
}
