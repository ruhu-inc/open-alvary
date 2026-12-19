// Only tests/dated_ui_server.py. No API responses are intercepted or replaced.
import { chromium, firefox, webkit, expect } from "@playwright/test";
const origin="http://127.0.0.1:49792";
const work="/sources/ng-example-act-2023";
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
    const guard=target=>target.route("**/*",route=>{
      const url=route.request().url();
      if(url.startsWith(origin+"/")||url.startsWith("data:")||url.startsWith("blob:"))return route.continue();
      outside.push(url);
      return route.abort();
    });
    await guard(page);
    let original;
    const errors=[];
    page.on("pageerror",e=>errors.push(e.message));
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
      const notice=page.locator(".pub-missed");
      await expect(notice).toContainText(day);
      if(warning)await expect(notice).toContainText(warning);
      const panel=page.locator(".provision-tools");
      await panel.locator("summary").click();
      await panel.locator("select").selectOption({value:review.anchor});
      await expect(panel.locator("input")).toHaveValue(day);
      await panel.getByText("Check source",{exact:true}).click();
      const preview=panel.locator(".checked-provision");
      await expect(preview).toContainText(words);
      for(const line of review.warnings)await expect(preview).toContainText(line);
      const href=await preview.locator("a").first().getAttribute("href");
      const link=new URL(href,origin);
      expect(link.origin).toBe(origin);
      for(const [key,value] of Object.entries({lang,on:day,version:review.version,pin:review.anchor}))
        expect(link.searchParams.get(key)).toBe(value);
      if(engine===chromium){
        await panel.getByText("Copy provision",{exact:true}).click();
        await expect(panel.getByRole("status")).toContainText("copied");
        const copy=await page.evaluate(()=>navigator.clipboard.readText());
        for(const line of [words,day,...review.warnings])expect(copy).toContain(line);
      }
      if(day==="2025-06-30"&&lang==="en")original=link.href;
      if(day==="2025-08-01"&&lang==="en"){
        await panel.getByText("Print with source",{exact:true}).click();
        await expect.poll(()=>page.evaluate(()=>window.printed)).toContain(warning);
        await page.emulateMedia({media:"print"});
        const printed=page.locator(".print-provision");
        await expect(printed).toBeVisible();
        for(const line of [day,words,...review.warnings])await expect(printed).toContainText(line);
        if(engine===chromium)expect((await page.pdf({format:"A4"})).length).toBeGreaterThan(1500);
        await page.evaluate(()=>window.dispatchEvent(new Event("afterprint")));
        await page.emulateMedia({media:"screen"});
      }
      if(day==="2025-11-01"&&lang==="fr"){
        const translation=await preview.getByRole("link",{name:"Read the separate amendment translation"}).getAttribute("href");
        await page.goto(new URL(translation,origin).href);
        await expect(page.locator(".pub-text")).toContainText("Remplacer");
        await expect(page.locator(".pub-text")).not.toContainText("A permit lasts two years.");
        await expect(notice).toContainText("Printed translation dated 2025-09-01");
      }
      await page.goto(link.href);
      await page.reload();
      await expect(notice).toContainText(day);
      if(warning)await expect(notice).toContainText(warning);
      await expect(panel.locator("select")).toHaveValue(review.anchor);
      await expect(page.locator(".pub-text")).toContainText(words);
    }
    // Reopen an original from an independent storage context after renumbering.
    const second=await browser.newPage({viewport:{width:390,height:844}});
    await guard(second);
    const november=new URL(original);
    november.searchParams.set("on","2025-11-01");
    await second.goto(november.href);
    await expect(second.locator(".pub-text")).toContainText("A permit lasts one year.");
    await expect(second.locator(".pub-text")).not.toContainText("A permit lasts two years.");
    await expect(second.locator(".pub-missed")).toContainText("Later reviewed provision sec_8");
    await expect(second.locator(".pub-missed")).toContainText("Explicit source only.");
    await second.close();
    await page.goto(origin+work+"?lang=en&on=2025-12-01");
    await expect(page.getByRole("heading",{level:1})).toHaveText("The requested reading is unavailable for this date.");
    await expect(page.locator(".pub-text")).toHaveCount(0);
    await page.getByRole("link",{name:"Open the record"}).click();
    await expect(page.locator(".pub-text")).toBeVisible();
    expect(outside).toEqual([]);
    expect(errors).toEqual([]);
    console.log(engine.name(),"passed, including print, separate translation and a second browser context");
  }finally{await browser.close();}
}
