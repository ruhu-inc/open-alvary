// Only tests/divided_ui_server.py. A divided or joined provision offers every reviewed passage by name, and
// never opens the first of them by itself. No API responses are intercepted or replaced.
import { chromium, firefox, webkit, expect } from "@playwright/test";
import { AxeBuilder } from "@axe-core/playwright";
const origin="http://127.0.0.1:"+(process.env.UI_PORT || "49792"), work="/sources/ng-divided-act";

for(const engine of [chromium,firefox,webkit]){
  const browser=await engine.launch();
  try{
    const context=await browser.newContext();
    const page=await context.newPage();
    page.setDefaultTimeout(10000);
    const outside=[],errors=[];
    // WebKit calls a request cut off by leaving the page an access-control error; one that really went
    // elsewhere is caught by "outside".
    page.on("pageerror",e=>{ if(!/due to access control checks/.test(String(e)))errors.push(String(e)); });
    await page.route("**/*",route=>{
      if(route.request().url().startsWith(origin))return route.continue();
      outside.push(route.request().url());
      return route.abort();
    });
    const compare=page.locator(".comparison"), panel=page.locator(".provision-tools:not(.comparison)");
    const side=day=>compare.getByRole("region",{name:"Wording on "+new Date(day).toLocaleDateString("en-GB",{day:"numeric",month:"long",year:"numeric",timeZone:"UTC"})});
    const ask=async provision=>{
      if(!await compare.getByLabel("First date").isVisible())await compare.locator("summary").click();
      const option=compare.getByLabel("Provision").locator("option",{hasText:provision}).first();
      await compare.getByLabel("Provision").selectOption(await option.getAttribute("value"));
      await compare.getByLabel("First date").fill("2025-06-30");
      await compare.getByLabel("Second date").fill("2025-11-01");
      await compare.getByRole("button",{name:"Compare"}).click();
    };
    const edition=async on=>{
      await page.goto(origin+work+"?lang=en");
      const version=await page.evaluate(async([url,day])=>{
        const pair=await (await fetch(url)).json();
        return pair.texts.find(t=>t.effective_from===day)?.id;
      },["/site/v1"+work+"/text",on]);
      await page.goto(origin+work+"?lang=en&version="+version);
      await expect(page.locator(".pub-text")).toBeVisible();
    };

    await edition("2025-01-01");
    await ask("3");
    await expect(compare.getByRole("status")).toContainText("This is not a comparison.");
    await expect(side("2025-06-30")).toContainText("lasts one year and costs ten naira");
    const later=side("2025-11-01");
    await expect(later).toContainText("This provision was divided.");
    await expect(later.getByRole("link")).toHaveText(["Permits Act, s. 3, edition of 1 October 2025","Permits Act, s. 4, edition of 1 October 2025"]);
    await expect(later.locator("blockquote")).toHaveCount(0); // no part is shown as if it were the whole
    for(const width of [1280,390]){
      await page.setViewportSize({width,height:844});
      expect(await page.evaluate(()=>document.documentElement.scrollWidth-document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
      if(process.env.SHOTS&&engine===chromium)await compare.screenshot({path:`${process.env.SHOTS}/divided-${width}.png`});
    }
    await page.setViewportSize({width:1280,height:844});
    expect((await new AxeBuilder({page}).include(".comparison").analyze()).violations.map(v=>v.id)).toEqual([]);

    // The part a reader chooses opens as its own source, with the earlier provision and the other part.
    await later.getByRole("link").nth(1).click();
    await expect(page.locator(".pub-text")).toContainText("4. A permit costs ten naira.");
    await panel.getByRole("button",{name:"Check source"}).click();
    const shown=panel.locator(".checked-provision");
    await expect(shown.locator(".provision-wording")).toContainText("A permit costs ten naira.");
    await expect(shown).toContainText("The earlier provision was divided. Its other parts are:");
    await expect(shown.getByRole("link",{name:"Permits Act, s. 3, edition of 1 October 2025"})).toBeVisible();
    if(process.env.SHOTS&&engine===chromium)await panel.screenshot({path:`${process.env.SHOTS}/part.png`});
    await ask("4");
    await expect(compare.getByRole("status")).toContainText("the later one is one of its parts");

    // The old citation still opens as what it was, with both later parts.
    await shown.getByRole("link",{name:"Permits Act, s. 3, edition of 1 January 2025"}).click();
    await expect(page.locator(".pub-text")).toContainText("lasts one year and costs ten naira");
    await panel.getByRole("button",{name:"Check source"}).click();
    await expect(shown).toContainText("Later divided into Permits Act, s. 3; Permits Act, s. 4.");
    await expect(shown.getByRole("link",{name:"Permits Act, s. 4, edition of 1 October 2025"})).toBeVisible();

    await edition("2025-10-01");
    await ask("7");
    await expect(side("2025-06-30")).toContainText("This provision joins several earlier ones.");
    await expect(side("2025-06-30").getByRole("link")).toHaveText(["Permits Act, s. 5, edition of 1 January 2025","Permits Act, s. 6, edition of 1 January 2025"]);
    expect(outside).toEqual([]);
    expect(errors).toEqual([]);
    console.log(engine.name(),"passed: divided and joined provisions, phone width and accessibility");
  }finally{await browser.close();}
}
