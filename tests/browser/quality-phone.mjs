// Run only against tests/dated_workbench_ui_server.py on its disposable loopback port: a fresh start each run.
// The workbench on a phone, as the re-check of 85f0fd17 found it: a question wider than the screen, a
// paragraph shown behind the bars, and an empty field told of in a bubble that goes away.
import { chromium, firefox, webkit, expect } from "@playwright/test";
const origin="http://127.0.0.1:"+(process.env.UI_PORT || "49793");
const engine=process.env.WORKBENCH_BROWSER || "chromium";
const browser=await ({chromium,firefox,webkit})[engine].launch();
const ACT="ng-cybercrimes-amendment-act-2024", shots=process.env.SHOTS;
try{
  const page=await browser.newPage({viewport:{width:375,height:812}});
  page.setDefaultTimeout(8000);
  const problems=[];
  page.on("pageerror",error=>problems.push(error.message));
  await page.route("**/*",route=>route.request().url().startsWith(origin+"/")?route.continue():route.abort());
  await page.route("**/pages/*/image",route=>route.fulfill({contentType:"image/svg+xml",
    body:'<svg xmlns="http://www.w3.org/2000/svg" width="600" height="900"><text y="80">1. Accounts</text></svg>'}));
  // The sign-in page writes the name as one word, in the bar and on the page.
  await page.goto(origin+"/");
  await expect(page.locator(".brand-name")).toHaveText(["OpenAlvary","OpenAlvary"]);
  if(shots)await page.screenshot({path:`${shots}/phone-signin-${engine}.png`});
  await page.goto("about:blank");
  expect((await page.request.post(origin+"/auth/dev",{data:{email:"reviewer@example.org"}})).status()).toBe(200);
  const shot=name=>shots?page.screenshot({path:`${shots}/phone-${name}-${engine}.png`}):null;
  const fits=async()=>expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);

  // Words left out: the pages' own numbers are one question, and nothing pushes past the screen.
  const head=n=>({code:"left_out",severity:"warning",page:n,key:"head-"+n,like:"#page",looked:null,
    message:"m",words:`Not in the text: “Page ${n} of 9”`});
  const alone={code:"left_out",severity:"warning",page:2,key:"alone",like:null,looked:null,message:"m",
    words:"Not in the text: “The image shows a coat of arms with an eagle.”"};
  let approved=false;
  await page.route(url=>url.pathname===`/api/documents/${ACT}`,async route=>{
    if(route.request().method()!=="GET")return route.continue();
    const answer=await route.fetch(), json=await answer.json();
    json.text_check.warnings=[head(1),alone,head(2),head(3)];
    json.text_check.left_out_reasons={
      not_printed:"Nothing like it is printed there: the machine misread the page",
      not_law:"It is printed, but is no part of the law: a stamp, a header, a handwritten mark",
      other_language:"It is another language's version of the law, printed on the same page"};
    json.approved=approved;
    if(approved)json.publication_problem=null;
    json.readiness={...json.readiness,ready:false,left_out:[1,2,2,3]};
    await route.fulfill({response:answer,json});
  });
  let sent=[];
  await page.route("**/warnings",route=>{ sent.push(route.request().postDataJSON()); return route.fulfill({json:{ok:true,looked:true}}); });
  await page.goto(`${origin}/#/doc/${ACT}`);
  const rows=page.locator("#text-check .left-out-reason");
  await expect(rows).toHaveCount(2);
  await rows.first().scrollIntoViewIfNeeded();
  await fits(); await shot("left-out");
  for(const part of await rows.locator("select, button, a").all()){
    const box=await part.boundingBox();
    expect(box.x>=0&&box.x+box.width<=375,await part.textContent()).toBe(true);
  }
  const heads=page.locator("#text-check li li",{hasText:"Page 1 of 9"});
  await expect(heads).toHaveCount(1);
  await expect(heads).toContainText("page 1, page 2, page 3");
  // Each page's own wording is shown, and each page is a way to put the line back.
  await expect(heads).toContainText("; also “Page 2 of 9”, “Page 3 of 9”");
  await expect(heads.getByRole("link",{name:"page 3",exact:true}).last()).toHaveAttribute("href",/\/page\/3$/);
  await expect(page.locator("#text-check summary",{hasText:"2 questions, 4 parts"})).toBeVisible();
  const save=heads.getByRole("button",{name:/^Save the reason for all 3 pages/});
  await expect(save).toBeDisabled();
  // By keyboard: a reason, then the button.
  await heads.locator("select").selectOption("not_law");
  await save.focus(); await page.keyboard.press("Enter");
  await expect.poll(()=>sent).toEqual([{key:"head-1",looked:true,reason:"not_law",also:["head-2","head-3"]}]);
  // The page is drawn again, and the keyboard is at the next question.
  await expect(heads.locator("select")).toBeFocused();
  await expect(heads.locator("select")).toHaveValue("");
  const one=page.locator("#text-check li li",{hasText:"coat of arms"});
  await one.locator("select").selectOption("not_printed");
  await one.getByRole("button",{name:/^Save the reason: /}).click();
  await expect.poll(()=>sent.length).toBe(2);
  expect(sent[1]).toEqual({key:"alone",looked:true,reason:"not_printed"});

  // Approved before the question was asked: a note, and nothing to press that would be refused.
  await expect(one.locator("select")).toHaveValue(""); await page.waitForLoadState("networkidle");
  approved=true;
  await page.reload();
  const card=page.locator("#text-check");
  await expect(card.getByText("To answer at the next approval.")).toHaveCount(2);
  await expect(card.locator(".left-out-reason, select")).toHaveCount(0);
  await expect(card.getByRole("button",{name:/Save the reason/})).toHaveCount(0);
  const steps=page.getByRole("list",{name:"Steps to approval"});
  await expect(steps).toContainText("Approved before 4 parts left out of the text were asked about: to answer at the next approval");
  await expect(steps.locator("li").last()).toHaveText(/Approved$/);
  await expect(page.getByText(/ as it stands, /)).toBeVisible();
  await expect(page.getByText("Before approval:")).toHaveCount(0);
  await fits(); await shot("approved");

  // Show brings the paragraph to where it can be read: between the bars that stay on the screen.
  await page.route(`**/api/documents/${ACT}/pages/1`,async route=>{
    if(route.request().method()!=="GET")return route.continue();
    const answer=await route.fetch(), json=await answer.json();
    const holder=json.latest||json, plain=holder.units[0];
    const more=n=>({...plain,id:undefined,number:undefined,marker:"",text:`Made-up paragraph ${n} of this page, long enough to take two lines on a phone.`});
    holder.units=[...holder.units,...Array.from({length:9},(_,n)=>more(n)),
      {...more(0),text:"The image shows a coat of arms with an eagle."},...Array.from({length:9},(_,n)=>more(n+20))];
    await route.fulfill({response:answer,json});
  });
  await page.goto(`${origin}/#/doc/${ACT}/page/1`);
  const show=page.getByRole("button",{name:"Show",exact:true});
  for(const press of [()=>show.click(),async()=>{ await show.focus(); await page.keyboard.press("Enter"); }]){
    await page.evaluate(()=>window.scrollTo(0,0));
    await press();
    const words=page.locator(".ProseMirror").getByText("coat of arms");
    await expect.poll(async()=>{
      const at=await words.boundingBox(), top=await page.locator(".toolbar").boundingBox(), foot=await page.locator(".savebar").boundingBox();
      return at.y>=top.y+top.height-1&&at.y+at.height<=foot.y+1;
    }).toBe(true);
  }
  await shot("show"); await fits();

  // A series proposed empty: each field that is missing says so beside it, and the first is in sight.
  await page.goto(`${origin}/#/series/new`);
  await page.getByRole("button",{name:"Propose the series"}).click();
  const place=page.getByLabel(/^Place/);
  await expect(place).toBeFocused();
  await expect(place).toHaveAttribute("aria-invalid","true");
  await expect(page.locator(".field-error")).toHaveText(["Choose the place the series is from.","Give at least one language, for example en.",
    "Give the series at least one name.","Give the address where the series and its name were checked."]);
  const bar=await page.locator(".bar").boundingBox(), field=await place.boundingBox();
  expect(field.y).toBeGreaterThanOrEqual(bar.y+bar.height);
  await fits(); await shot("series");
  await page.getByLabel(/^Evidence: where the series/).fill("example.org/no-scheme");
  await page.getByRole("button",{name:"Propose the series"}).click();
  await expect(page.locator(".field-error").last()).toHaveText("Give the whole web address, starting with https://.");
  expect(problems).toEqual([]);

  // An answer cut off on its way is told of as one that did not come, and breaks nothing on the screen.
  await page.addInitScript(()=>{
    const real=window.fetch;
    window.fetch=async(...asked)=>{
      const answer=await real(...asked);
      if(String(asked[0]).endsWith("/instructions"))answer.text=answer.json=()=>Promise.reject(new TypeError("cut off"));
      return answer;
    };
  });
  await page.goto(`${origin}/#/doc/${ACT}`); await page.reload();
  await expect(page.getByText("The event and amendment counts could not be loaded.")).toBeVisible();

  // Sign out is never at the very edge, and on a wide screen it ends where the page under it ends.
  await page.goto(`${origin}/#/doc/${ACT}`);
  await page.locator("main .card").first().waitFor();
  await expect(page.locator(".brand-name")).toHaveText(["Open Alvary"]);
  for(const width of [375,900,1280,1720,2200]){
    await page.setViewportSize({width,height:812});
    const out=await page.getByRole("button",{name:"Sign out"}).boundingBox(), under=await page.locator("main .card").first().boundingBox();
    expect(width-out.x-out.width,`${width}`).toBeGreaterThanOrEqual(width>640?24:16);
    if(width>=900)expect(Math.abs(out.x+out.width-under.x-under.width),`${width}`).toBeLessThanOrEqual(1);
    if(width===1720)await shot("bar-1720");
  }
  // The way back is never squeezed to a letter or two (V21).
  for(const width of [768,810,820,849,900]){
    await page.setViewportSize({width,height:812});
    expect((await page.locator("#crumbs").boundingBox()).width,`${width}`).toBeGreaterThan(200);
    if(width===820)await shot("bar-820");
  }
  console.log("ok: the workbench on a phone ("+engine+")");
}finally{
  await browser.close();
}
