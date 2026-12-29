// Run only against tests/dated_workbench_ui_server.py on its disposable loopback port: a fresh start each run.
// A document edited after its approval: the approver sees the text, structure, Details and reader links
// that changed, apart, with the approved words beside the present ones, at a desk's and a phone's width.
import { chromium, firefox, webkit, expect } from "@playwright/test";
const origin="http://127.0.0.1:"+(process.env.UI_PORT || "49793");
const engine=process.env.WORKBENCH_BROWSER || "chromium";
const browser=await ({chromium,firefox,webkit})[engine].launch();
const ACT="ng-cybercrimes-amendment-act-2024";
try{
  const page=await browser.newPage({viewport:{width:1280,height:900}});
  page.setDefaultTimeout(6500);
  const problems=[];
  page.on("pageerror",error=>problems.push(error.message));
  await page.route("**/*",route=>route.request().url().startsWith(origin+"/")?route.continue():route.abort());
  const signIn=async email=>expect((await page.request.post(origin+"/auth/dev",{data:{email}})).status()).toBe(200);
  await signIn("reviewer@example.org");
  const { csrf }=await (await page.request.get(origin+"/api/me")).json();
  let at, latest;
  for(const n of [1,2]){
    at=`${origin}/api/documents/${ACT}/pages/${n}`;
    ({ latest }=await (await page.request.get(at)).json());
    if(latest.units.some(u=>/199/.test(u.text||"")))break;
  }
  const units=latest.units.map(u=>u.text?{...u,text:u.text.replace("199","299")}:u);
  const saved=await page.request.post(at,{headers:{"X-CSRF-Token":csrf,Origin:origin},
    data:{units,status:"checked",expected_revision:latest.revision,resolutions:latest.resolutions,comment:"Edited"}});
  expect(saved.status(),await saved.text()).toBe(200);

  await signIn("approver@example.org");
  await page.goto(origin+"/#/doc/"+ACT);
  const card=page.locator(".since-approval");
  await expect(card).toContainText(/Compared with approval 1, .* UTC, by approver\./);
  const group=name=>card.locator("details",{has:page.locator("summary strong",{hasText:new RegExp("^"+name+"$")})});
  await expect(group("Text").locator("dd").first()).toContainText("199");
  await expect(group("Text").locator("dd").last()).toContainText("299");
  await expect(group("Source and Details").locator("summary")).toContainText("no change");
  await expect(group("Reader links").locator("summary")).toContainText("no change");
  await card.screenshot({path:process.env.SHOT || "test-results/since-approval.png"});
  // P6.2: approval, public version, last run, next action and who does it are five facts, the same on
  // the document, the list, the work queue and the Publishing page.
  const facts=page.locator(".outcome").first();
  const fact=name=>facts.locator("dt",{hasText:new RegExp("^"+name+"$")}).locator("+ dd");
  await expect(fact("Approval")).toContainText("Correction awaiting approval");
  await expect(fact("Who")).toHaveText(/Approver|Reviewer/);
  await facts.getByRole("button",{name:"Check now what the public version is"}).click();
  await expect(facts.getByRole("status")).toContainText("Public state unconfirmed. This workbench is not set up");
  const next=await fact("Next").innerText();
  if(process.env.SHOT_FACTS)await facts.screenshot({path:process.env.SHOT_FACTS});
  await page.goto(origin+"/#/publishing");
  const row=page.locator("table.publishing tr",{has:page.locator(`a[href$="${ACT}"]`)}).first();
  await row.getByText("Approval, public version, last run, next").click();
  await expect(row.locator(".outcome")).toContainText(next);
  if(process.env.SHOT_FACTS)await page.screenshot({path:process.env.SHOT_FACTS.replace(".png","-publishing.png")});
  // On a phone the parts of a row stand one under another: the title has the width, and no word is cut (KT-UI-06).
  const size=page.viewportSize();
  await page.setViewportSize({width:375,height:812});
  const cell=row.locator("td").first(), whole=await cell.boundingBox();
  expect(whole.width).toBeGreaterThan(280);
  await expect(cell).toContainText(ACT);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  if(process.env.SHOT_FACTS)await page.screenshot({path:process.env.SHOT_FACTS.replace(".png","-publishing-phone.png"),fullPage:true});
  await page.setViewportSize(size);
  await page.goto(origin+"/#/");
  await expect(page.locator(`a.doc-card[href$="${ACT}"]`)).toContainText(next);
  await page.goto(origin+"/#/doc/"+ACT);
  await expect(card).toContainText("Compared with approval");
  await page.setViewportSize({width:375,height:800});
  expect(await card.evaluate(node=>node.scrollWidth<=node.clientWidth+1)).toBe(true);
  expect(await page.locator(".outcome").first().evaluate(node=>node.scrollWidth<=node.clientWidth+1)).toBe(true);
  expect(problems).toEqual([]);
  console.log("PASS",engine);
}finally{ await browser.close(); }
