// Run only against tests/dated_workbench_ui_server.py on its disposable loopback port.
// Every screen of the workbench, at a desk's and a phone's width: each control has a name, no serious
// accessibility rule is broken, and nothing is wider than the screen. Changes nothing.
import { chromium, firefox, webkit, expect } from "@playwright/test";
import { AxeBuilder } from "@axe-core/playwright";
const origin="http://127.0.0.1:"+(process.env.UI_PORT || "49793");
const engine=process.env.WORKBENCH_BROWSER || "chromium";
const browser=await ({chromium,firefox,webkit})[engine].launch();
const ACT="ng-cybercrimes-amendment-act-2024";
const SCREENS=["#/","#/queue","#/claim","#/lapsed","#/series","#/identity","#/publishing","#/doc/"+ACT,
  ...["dated","changes","details","languages","events","instructions","citations","publications","findings",
    "structure","propositions","read","page/1"].map(view=>`#/doc/${ACT}/${view}`)];
const found=[];
try{
  for(const [width,height] of [[1280,900],[390,844]]){
    const context=await browser.newContext({viewport:{width,height}});
    const page=await context.newPage();
    page.setDefaultTimeout(6500);
    await page.route("**/*",route=>route.request().url().startsWith(origin+"/")?route.continue():route.abort());
    expect((await page.request.post(origin+"/auth/dev",{data:{email:"approver@example.org"}})).status()).toBe(200);
    for(const screen of SCREENS){
      await page.goto("about:blank");
      await page.goto(origin+"/"+screen);
      await expect(page.locator("#main .loading")).toHaveCount(0);
      await page.waitForLoadState("networkidle");
      // A closed part is a part of the screen too: its fields need names as much as the open ones.
      await page.locator("#main").evaluate(main=>main.querySelectorAll("details:not(.tool-menu)").forEach(d=>{d.open=true;}));
      const where=`${screen} at ${width}`;
      // x² and x₂ are pictures of what they do, so their names are the words.
      const {violations}=await new AxeBuilder({page}).exclude(".mark-sup").exclude(".mark-sub").analyze();
      for(const rule of violations.filter(v=>["serious","critical"].includes(v.impact)))
        for(const node of rule.nodes)found.push(`${where}: ${rule.id} ${node.html.slice(0,140)}`);
      const over=await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth);
      if(over>1)found.push(`${where}: ${over}px wider than the screen`);
    }
    await context.close();
  }
  expect([...new Set(found)]).toEqual([]);
  console.log(`${SCREENS.length} screens at two widths: every control is named and nothing overflows (${engine}).`);
}finally{
  await browser.close();
}
