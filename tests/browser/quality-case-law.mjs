// Run only against tests/findings_ui_server.py on its disposable loopback port: a fresh start each run.
// Legal reviews in the work queue (EDT-07): what is proposed waits there and leads to its page; what a
// change overtook says why, in the queue and on the item; the counts open on request and state no share.
import { chromium, firefox, webkit, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { readFileSync } from "node:fs";
const origin="http://127.0.0.1:"+(process.env.UI_PORT || "49793");
const engine=process.env.WORKBENCH_BROWSER || "chromium";
const browser=await ({chromium,firefox,webkit})[engine].launch();
const source=readFileSync(new URL("../test_citations.py",import.meta.url),"utf8");
const JUDGMENT=source.match(/^CITING = "([^"]+)"/m)[1];
try{
  const page=await (await browser.newContext()).newPage();
  page.setDefaultTimeout(6500);
  await page.route("**/*",route=>route.request().url().startsWith(origin+"/")?route.continue():route.abort());
  const problems=[];
  // Firefox tells of a font whose download this check's own reload cancelled (NS_BINDING_ABORTED): no fault of the page.
  page.on("pageerror",error=>{ if(!/downloadable font: .*status=2152398850/.test(error.message))problems.push(error.message); });
  page.on("console",message=>{ if(message.type()==="error"&&!/40[14]/.test(message.text()))problems.push(message.text()); });
  const signIn=async email=>{
    await page.waitForLoadState("networkidle");
    await page.goto("about:blank");
    expect((await page.request.post(origin+"/auth/dev",{data:{email}})).status()).toBe(200);
    await page.goto(origin+"/#/queue");
    await expect(page.getByRole("heading",{name:"Work queue"})).toBeVisible();
  };
  const send=async(path,body)=>{
    const answer=await page.evaluate(([path,body])=>api(path,{method:"POST",body}),["/api/documents/"+JUDGMENT+path,body]);
    expect(answer.ok,JSON.stringify(answer.data)).toBe(true);
    return answer.data;
  };
  await signIn("reviewer@example.org");
  const {proposition_id}=await send("/propositions/proposals",{proposition:{court:"ng-sc",decided_on:"2024-03-01",opinion:"majority",locator:"para_3",
    quote:"That decision is overruled.",language:"en",role:"holding",issue:"whether the earlier decision stands",statement:"The earlier decision is overruled."}});
  await page.reload();
  const row=page.locator("table.queue tbody tr").filter({hasText:"what was decided"});
  await expect(row).toContainText("1 entry on what was decided to approve or reject");
  await page.locator("select").filter({hasText:"Findings"}).or(page.locator("select").filter({hasText:"What judgments decided"})).first().selectOption("propositions");
  await expect(page.locator("table.queue tbody tr")).toHaveCount(1);
  await row.getByRole("link",{name:/to approve or reject/}).click();
  await expect(page.getByRole("heading",{name:"What it decided",level:2})).toBeVisible();

  await signIn("approver@example.org");
  await send("/propositions",{proposition_id,status:"approved",expected_revision:1,approver_qualification:"Advocate of the High Court of Xland"});
  const {assessment_id}=await send("/assessments/proposals",{assessment:{proposition:proposition_id,forum:"high",forum_jurisdiction:"xx",valid_from:"2024-03-01",
    outcome:"binding",reasons:"The apex court binds the High Court.",rests_on:["apex-on-high","precedent"]}});
  await signIn("advocate@example.org");
  await send("/assessments",{assessment_id,status:"approved",expected_revision:1,approver_qualification:"Advocate of the High Court of Xland"});
  await page.reload();
  await expect(page.locator("table.queue tbody")).not.toContainText("Loading");
  await expect(row).toHaveCount(0);
  await send("/propositions",{proposition_id,status:"withdrawn",expected_revision:2,comment:"Misread."});
  await page.reload();
  await expect(row).toContainText("1 entry on what was decided to look at again");
  await expect(row).toContainText("The proposition it rests on is no longer approved.");

  const counts=page.locator("details.case-law-progress");
  await counts.locator("summary").focus();
  await page.keyboard.press("Enter");
  await expect(counts).toContainText("never a share of a court");
  await expect(counts.getByRole("columnheader",{name:"To look at again"})).toBeVisible();
  await expect(counts.locator("tbody tr")).toHaveCount(1);
  for(const width of [1280,390]){
    await page.setViewportSize({width,height:900});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth-document.documentElement.clientWidth),"overflow at "+width).toBeLessThanOrEqual(1);
    if(process.env.SHOT)await page.screenshot({path:process.env.SHOT.replace(".png","-"+width+".png"),fullPage:true});
  }
  // The list of what no longer stands: given to a person with a day, and an attempt kept.
  const sound=async()=>expect((await new AxeBuilder({page}).withTags(["wcag2a","wcag2aa"]).analyze()).violations.map(v=>v.id+": "+v.nodes[0].html)).toEqual([]);
  await expect(page.getByText("1 no longer stands as approved.")).toBeVisible();
  await page.getByRole("link",{name:"Open the list"}).click();
  await expect(page.getByRole("heading",{name:"To look at again"})).toBeVisible();
  await expect(page.getByText("Not given to anyone")).toBeVisible();
  await page.getByRole("button",{name:"Give to a reviewer…"}).click();
  await page.getByLabel("Due").fill("2099-01-31");
  await sound();
  await page.getByRole("button",{name:"Save",exact:true}).click();
  await expect(page.getByText(/due 2099-01-31/)).toBeVisible();
  await page.getByRole("button",{name:"Note an attempt…"}).click();
  await page.getByLabel(/What was tried/).fill("The register's source is not online.");
  await page.getByRole("button",{name:"Save the note"}).click();
  await expect(page.getByText("The register's source is not online.")).toBeVisible();
  if(process.env.SHOTS)await page.screenshot({path:process.env.SHOTS+"/lapsed.png",fullPage:true});
  await page.setViewportSize({width:375,height:812});
  expect(await page.evaluate(()=>[...document.querySelectorAll("main *")].filter(e=>e.getBoundingClientRect().right>376).map(e=>e.tagName+"."+e.className))).toEqual([]);
  await sound();
  if(process.env.SHOTS)await page.screenshot({path:process.env.SHOTS+"/lapsed-phone.png",fullPage:true});
  await page.setViewportSize({width:1280,height:720});
  await page.goto(origin+"/#/queue");
  await row.getByRole("link",{name:/to look at again/}).click();
  await expect(page.getByText("To look at again: The proposition it rests on is no longer approved.")).toBeVisible();
  expect(problems).toEqual([]);
}finally{ await browser.close(); }
