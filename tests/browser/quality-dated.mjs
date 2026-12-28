// Only tests/dated_ui_server.py. No API responses are intercepted or replaced.
import { chromium, firefox, webkit, expect } from "@playwright/test";
const long=day=>new Date(day).toLocaleDateString("en-GB",{day:"numeric",month:"long",year:"numeric",timeZone:"UTC"});
const origin="http://127.0.0.1:"+(process.env.UI_PORT || "49792");
const work="/sources/ng-example-act-2023";
// Keep native pointer coverage by default. Run --keyboard separately to
// exercise activation without relying on a desktop pointer.
const activate = target => process.argv.includes("--keyboard") ? target.press("Enter") : target.click();
const examples=[
  ["2025-06-30","en","A permit lasts one year.",""],
  ["2025-06-30","fr","Un permis dure un an.",""],
  ["2025-08-01","en","A permit lasts one year.","No consolidated wording"],
  ["2025-08-01","fr","Un permis dure un an.","No consolidated wording"],
  ["2025-11-01","en","A permit lasts two years.",""],
  ["2025-11-01","fr","Un permis dure un an.","No consolidation in this language"],
];

for(const engine of [chromium,firefox,webkit]){
  const browser=await engine.launch();
  try{
    const page=await browser.newPage();
    page.setDefaultTimeout(10000);
    if(engine===chromium)await page.context().grantPermissions(["clipboard-read","clipboard-write"],{origin});
    const outside=[];
    const historyStatus=new WeakMap();
    const guard=target=>{
      target.on("response",response=>{
        if(response.url().startsWith(origin+"/site/v1/changes/recent?work="))historyStatus.set(target,response.status());
      });
      return target.route("**/*",route=>{
        const url=route.request().url();
        if(url.startsWith(origin+"/")||url.startsWith("data:")||url.startsWith("blob:"))return route.continue();
        outside.push(url);
        return route.abort();
      });
    };
    await guard(page);
    let original;
    const errors=[];
    page.on("pageerror",e=>errors.push(e.message));
    // Do not tear down the document during the history fetch. SQLite has
    // no change feed, and must display an explicit failure instead of spinning.
    const historySettled = async target => {
      const line=target.locator(".record-timeline .open .timeline-when");
      await expect(line).toHaveText(/^(Since then|Recent changes unavailable)$/);
      const status=historyStatus.get(target);
      if(process.argv.includes("--postgres"))expect(status).toBe(200);
      if(process.argv.includes("--sqlite"))expect(status).toBe(404);
      expect([200,404]).toContain(status);
      await expect(line).toHaveText(status===200 ? "Since then" : "Recent changes unavailable");
    };
    await page.addInitScript(()=>{window.print=()=>{window.printed=document.querySelector(".print-provision")?.textContent;};});
    for(const [day,lang,words,warning] of examples){
      console.log(engine.name(),day,lang);
      const url=origin+work+"?lang="+lang+"&on="+day;
      const result=page.waitForResponse(r=>r.url().includes("/text?")&&r.url().includes("as_of="+day));
      await page.goto(url);
      const response=await result;
      expect(response.status()).toBe(200);
      const answer=await response.json();
      const review=answer.dated_context;
      expect(review.version).toBe(answer.text.id);
      expect(review.language).toBe(lang);
      await expect(page.locator(".pub-text")).toContainText(words);
      const about=page.locator(".info-panel").filter({hasText:"About this record"});
      await expect(about.locator("dt",{hasText:"Record language"}).locator("+ dd")).toHaveText("English");
      await expect(about.locator("dt",{hasText:"Text language"}).locator("+ dd")).toHaveText(lang==="fr"?"Français":"English");
      const notice=page.locator(".pub-missed");
      await expect(notice).toContainText(long(day));
      if(warning)await expect(notice).toContainText(warning);
      await historySettled(page);
      // A Contents jump used to keep the old notice in memory while dropping
      // the date from the URL. A reload could silently open a later edition.
      const section=page.getByRole("navigation",{name:"Contents"}).getByRole("link").first();
      const target=new URL(await section.getAttribute("href"),origin);
      expect(target.searchParams.get("on")).toBe(day);
      expect(target.searchParams.get("lang")).toBe(lang);
      await activate(section);
      await expect(page).toHaveURL(target.href);
      await page.reload();
      await expect(notice).toContainText(long(day));
      if(warning)await expect(notice).toContainText(warning);
      await expect(page.locator(".pub-text")).toContainText(words);
      await historySettled(page);
      const panel=page.locator(".provision-tools:not(.comparison)");
      await activate(panel.locator("summary"));
      await panel.locator("select").selectOption({value:review.anchor});
      await expect(panel.locator("input")).toHaveValue(day);
      await activate(panel.getByText("Check source",{exact:true}));
      const preview=panel.locator(".checked-provision");
      await expect(preview).toContainText(words);
      for(const line of review.warnings)await expect(preview).toContainText(line);
      const href=await preview.locator("a").first().getAttribute("href");
      const link=new URL(href,origin);
      expect(link.origin).toBe(origin);
      for(const [key,value] of Object.entries({lang,on:day,version:review.version,pin:review.anchor}))
        expect(link.searchParams.get(key)).toBe(value);
      if(engine===chromium){
        await activate(panel.getByText("Copy provision",{exact:true}));
        await expect(panel.getByRole("status")).toContainText("copied");
        const copy=await page.evaluate(()=>navigator.clipboard.readText());
        for(const line of [words,long(day),...review.warnings])expect(copy).toContain(line);
      }
      if(day==="2025-06-30"&&lang==="en")original=link.href;
      if(day==="2025-08-01"&&lang==="en"){
        await activate(panel.getByText("Print with source",{exact:true}));
        await expect.poll(()=>page.evaluate(()=>window.printed)).toContain(warning);
        await page.emulateMedia({media:"print"});
        const printed=page.locator(".print-provision");
        await expect(printed).toBeVisible();
        for(const line of [day,words,...review.warnings])await expect(printed).toContainText(line);
        if(engine===chromium)expect((await page.pdf({format:"A4"})).length).toBeGreaterThan(1500);
        await page.evaluate(()=>window.dispatchEvent(new Event("afterprint")));
        await page.emulateMedia({media:"screen"});
      }
      const earlier=preview.getByRole("link",{name:"edition of 1 January 2025"});
      if(day==="2025-11-01"&&lang==="en"){
        // The old number, only through the reviewed mapping, and opened as a source (AT11.1).
        const old=new URL(await earlier.getAttribute("href"),origin);
        await historySettled(page);
        await page.goto(old.href);
        await expect(page.locator(".pub-text")).toContainText("A permit lasts one year.");
        await expect(notice).toContainText("Explicit source only.");
      }else await expect(earlier).toHaveCount(0);
      if(day==="2025-11-01"&&lang==="fr"){
        const translation=await preview.getByRole("link",{name:"Read the separate amendment translation"}).getAttribute("href");
        await historySettled(page);
        await page.goto(new URL(translation,origin).href);
        await expect(page.locator(".pub-text")).toContainText("Remplacer");
        await expect(page.locator(".pub-text")).not.toContainText("A permit lasts two years.");
        await expect(notice).toContainText("Printed translation dated 1 September 2025");
      }
      await historySettled(page);
      await page.goto(link.href);
      // The pinned text and the dated answer arrive separately. Verify
      // both the opened link and the reload after the second request.
      const verifyLink=async()=>{
        await expect(notice).toContainText(long(day));
        if(warning)await expect(notice).toContainText(warning);
        await expect(panel.locator("select")).toHaveValue(review.anchor);
        await expect(page.locator(".pub-text")).toContainText(words);
        await historySettled(page);
      };
      await verifyLink();
      await page.reload();
      await verifyLink();
      const fromPin=new URL(await section.getAttribute("href"),origin);
      expect(fromPin.searchParams.has("pin")).toBe(false);
      expect(fromPin.searchParams.get("version")).toBe(review.version);
      expect(fromPin.searchParams.get("on")).toBe(day);
      expect(fromPin.searchParams.get("lang")).toBe(lang);
    }
    // Reopen an original from an independent storage context after renumbering.
    const second=await browser.newPage({viewport:{width:390,height:844}});
    await guard(second);
    second.on("pageerror",e=>errors.push(e.message));
    const november=new URL(original);
    november.searchParams.set("on","2025-11-01");
    await second.goto(november.href);
    await expect(second.locator(".pub-text")).toContainText("A permit lasts one year.");
    await expect(second.locator(".pub-text")).not.toContainText("A permit lasts two years.");
    await expect(second.locator(".pub-missed")).toContainText("s. 8.");
    await expect(second.locator(".pub-missed")).toContainText("Explicit source only.");
    await historySettled(second);
    await second.close();
    await page.goto(origin+work+"?lang=en&on=2025-12-01");
    await expect(page.getByRole("heading",{level:1})).toHaveText("The requested reading is unavailable for this date.");
    await expect(page.locator(".pub-text")).toHaveCount(0);
    // The open question is named: the site's own words for a day that has not come (Q04.4).
    await expect(page.getByText("The day asked for has not come yet.")).toBeVisible();
    await activate(page.getByRole("link",{name:"Open the record"}));
    await expect(page.locator(".pub-text")).toBeVisible();
    await historySettled(page);
    // Two days of one provision across a renumbering (Q04-T8).
    await page.goto(origin+work+"?lang=en&on=2025-06-30");
    await expect(page.locator(".pub-text")).toContainText("A permit lasts one year.");
    const compare=page.locator(".comparison");
    await activate(compare.locator("summary"));
    await compare.getByLabel("Provision").selectOption({index:1});
    await activate(compare.getByRole("button",{name:"Compare"}));
    await expect(compare.getByRole("status")).toHaveText("Choose two different dates.");
    const on=async(first,second)=>{
      await compare.getByLabel("First date").fill(first);
      await compare.getByLabel("Second date").fill(second);
      await activate(compare.getByRole("button",{name:"Compare"}));
    };
    const side=day=>compare.getByRole("region",{name:"Wording on "+long(day)});
    await on("2025-06-30","2025-11-01");
    await expect(compare.getByRole("status")).toContainText("A reviewer confirmed that these are the same provision. The words differ, and its number or place changed.");
    await expect(side("2025-06-30")).toContainText("A permit lasts one year.");
    await expect(side("2025-11-01")).toContainText("A permit lasts two years.");
    await expect(side("2025-11-01")).toContainText("Printed consolidation dated 1 October 2025");
    const opened=new URL(await side("2025-11-01").getByRole("link",{name:"Open this wording"}).getAttribute("href"));
    expect(opened.searchParams.get("on")).toBe("2025-11-01");
    if(engine===chromium){
      await activate(compare.getByRole("button",{name:"Copy both with sources"}));
      await expect(compare.getByRole("status")).toContainText("Both days copied");
      const copied=await page.evaluate(()=>navigator.clipboard.readText());
      for(const words of ["A permit lasts one year.","A permit lasts two years.","Requested day: 30 June 2025","Requested day: 1 November 2025"])expect(copied).toContain(words);
    }
    await page.setViewportSize({width:390,height:844});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth-document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
    if(process.env.SHOT&&engine===chromium)await compare.screenshot({path:process.env.SHOT});
    await page.setViewportSize({width:1280,height:720});
    // A day with no wording of its own is a source beside the other, never a comparison.
    await on("2025-06-30","2025-08-01");
    await expect(compare.getByRole("status")).toHaveText("The two passages are shown as two sources. Their correspondence has not been verified.");
    await expect(side("2025-08-01")).toContainText("No consolidated wording has been verified for 1 August 2025.");
    await on("2025-06-30","2025-12-01");
    await expect(compare.getByRole("status")).toContainText("This is not a comparison.");
    await expect(side("2025-12-01")).toContainText("The day asked for has not come yet.");
    await historySettled(page);
    expect(outside).toEqual([]);
    expect(errors).toEqual([]);
    console.log(engine.name(),"passed, including print, separate translation and a second browser context");
  }finally{await browser.close();}
}
