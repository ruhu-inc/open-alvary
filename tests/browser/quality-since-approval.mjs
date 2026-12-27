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
  await page.setViewportSize({width:375,height:800});
  expect(await card.evaluate(node=>node.scrollWidth<=node.clientWidth+1)).toBe(true);
  expect(problems).toEqual([]);
  console.log("PASS",engine);
}finally{ await browser.close(); }
