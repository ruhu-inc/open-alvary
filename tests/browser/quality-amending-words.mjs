// Run only against tests/dated_workbench_ui_server.py on its disposable loopback port: a fresh start each run.
// A reviewer enters one change with the amending law's own words; they are kept line by line, shown under the
// change and in its form, and both screens fit a phone.
import { chromium, firefox, webkit, expect } from "@playwright/test";
const origin="http://127.0.0.1:"+(process.env.UI_PORT || "49793");
const browser=await ({chromium,firefox,webkit})[process.env.WORKBENCH_BROWSER || "chromium"].launch();
const ACT="ng-cybercrimes-amendment-act-2024", WORDS="3. Section 1 is substituted—\n\n“1. (1) The levy is payable yearly.”";
try{
  const page=await browser.newPage({viewport:{width:1280,height:900}});
  page.setDefaultTimeout(6500);
  const problems=[];
  page.on("pageerror",error=>problems.push(error.message));
  await page.route("**/*",route=>route.request().url().startsWith(origin+"/")?route.continue():route.abort());
  expect((await page.request.post(origin+"/auth/dev",{data:{email:"reviewer@example.org"}})).status()).toBe(200);
  await page.goto(`${origin}/#/doc/${ACT}/changes`);
  const form=page.locator(".later-act");
  await form.getByRole("radio",{name:/itself$/}).check();
  await form.getByLabel("Name",{exact:true}).fill("An invented Act 2099");
  await form.getByLabel("Address of its text").fill("https://example.org/invented-act-2099.pdf");
  const row=form.getByRole("group",{name:"Change 1"});
  await row.getByLabel("Change",{exact:true}).selectOption("substituted");
  await row.getByLabel("Section changed").fill("whole");
  await row.getByText("More about this change").click();
  await row.getByLabel("The words that say so").fill("Section 1 is substituted");
  await row.getByText("Read or edit the amending words").click();
  await row.getByLabel("Amending words").fill(WORDS);
  const wide=()=>page.evaluate(()=>document.documentElement.scrollWidth-innerWidth);
  if(process.env.SHOT)await form.screenshot({path:process.env.SHOT+"-form.png"});
  await page.getByRole("button",{name:"Propose 1 change"}).click();
  const kept=page.locator("details.amending-words");
  await kept.locator("summary").click();
  expect(await kept.locator("div").textContent()).toBe(WORDS);
  await page.setViewportSize({width:375,height:812});
  expect(await wide()).toBeLessThanOrEqual(0);
  if(process.env.SHOT)await kept.screenshot({path:process.env.SHOT+"-kept.png"});
  await page.goto(`${origin}/#/doc/${ACT}/events`);
  await expect(page.getByLabel(/^Amending words/).first()).toHaveValue(WORDS);
  expect(problems).toEqual([]);
  console.log("amending words: passed");
}finally{await browser.close();}
