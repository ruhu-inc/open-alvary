// Run only against tests/series_ui_server.py on its disposable loopback port: a fresh start each run.
// The series screens (M11-30 to -33): what publishing made of a publication, a series proposed without
// leaving the form, what marking a duplicate moves, and the records still to link, by place.
import { chromium, firefox, webkit, expect } from "@playwright/test";
const origin="http://127.0.0.1:"+(process.env.UI_PORT || "49794");
const engine=process.env.WORKBENCH_BROWSER || "chromium";
const browser=await ({chromium,firefox,webkit})[engine].launch();
const ACT="ng-cybercrimes-amendment-act-2024", shots=process.env.SHOTS;
try{
  const page=await browser.newPage({viewport:{width:1280,height:900}});
  page.setDefaultTimeout(6500);
  const problems=[];
  page.on("pageerror",error=>problems.push(error.message));
  await page.route("**/*",route=>route.request().url().startsWith(origin+"/")?route.continue():route.abort());
  const signIn=async email=>expect((await page.request.post(origin+"/auth/dev",{data:{email}})).status()).toBe(200);
  const shot=name=>shots?page.screenshot({path:`${shots}/series-${name}.png`,fullPage:true}):null;
  const narrow=async()=>{
    await page.setViewportSize({width:375,height:812});
    const past=await page.evaluate(()=>[...document.querySelectorAll("body *")].filter(e=>e.getBoundingClientRect().right>376).map(e=>e.tagName+"."+e.className+":"+e.textContent.slice(0,40)));
    expect(past).toEqual([]);
  };
  const wide=()=>page.setViewportSize({width:1280,height:900});

  // What the last publishing run made of each publication, and what to do about one it left out.
  await signIn("reviewer@example.org");
  await page.goto(`${origin}/#/doc/${ACT}/publications`);
  const left=page.locator(".card",{hasText:"It is shown by a page readers cannot see"});
  await expect(left.locator("h3")).toContainText("Not published");
  await expect(left).toContainText("Last publishing run:");
  await expect(page.locator(".card h3",{hasText:/Published$/})).toHaveCount(2);
  await shot("outcomes");

  // A series that is not in the list is proposed over the form, which keeps what was entered.
  await page.getByText("Record another publication of this record").click();
  const form=page.locator("details.card[open] form.series-form");
  await form.getByLabel("Name as printed").fill("Made-up Provincial Bulletin");
  await form.getByLabel("Number",{exact:true}).fill("44");
  const find=form.getByLabel("Series",{exact:true});
  await find.fill("provincial");
  await expect(form.getByText("No series by that name.")).toBeVisible();
  const ask=form.getByRole("button",{name:"Propose a new series"});
  await ask.click();
  const dialog=page.getByRole("dialog",{name:"Propose a new series"});
  await expect(dialog.getByLabel("Name",{exact:true})).toHaveValue("provincial");
  await expect(dialog.getByLabel("Place")).toHaveValue("ng");
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(find).toBeFocused();
  await ask.click();
  await dialog.getByLabel("Name",{exact:true}).fill("Made-up Provincial Bulletin");
  await dialog.getByLabel(/^Languages it is printed in/).fill("english!");
  await dialog.getByRole("button",{name:"Propose the series"}).click();
  // What is missing is said at its own field, which takes the focus.
  const evidence=dialog.getByLabel(/^Evidence: where the series/);
  await expect(dialog.locator(".field-error")).toHaveText("Give the address where the series and its name were checked.");
  await expect(evidence).toBeFocused();
  await evidence.fill("https://example.org/gazettes");
  await dialog.getByRole("button",{name:"Propose the series"}).click();
  await expect(dialog.getByRole("alert")).toContainText(/language/i);
  await dialog.getByLabel(/^Languages it is printed in/).fill("en");
  await shot("propose");
  await narrow(); await shot("propose-phone"); await wide();
  await dialog.getByRole("button",{name:"Propose the series"}).click();
  await expect(dialog).toHaveCount(0);
  await expect(form.getByText("Chosen:")).toContainText("Made-up Provincial Bulletin");
  await expect(form.getByLabel("Number",{exact:true})).toHaveValue("44");
  await form.getByLabel(/^Where it is shown/).selectOption("1");
  await form.getByRole("button",{name:"Propose this publication"}).click();
  await expect(page.locator(".card",{hasText:"Made-up Provincial Bulletin"}).first()).toContainText("Waiting for its series");

  // Marking a duplicate: the approver is told what moves before confirming, and it moves.
  const { csrf }=await (await page.request.get(origin+"/api/me")).json();
  const { series }=await (await page.request.get(origin+"/api/series")).json();
  const id=name=>series.find(s=>s.name===name).series_id;
  const real=id("Made-up Official Gazette"), copy=id("Made-up Offical Gazette");
  const marked=await page.request.post(`${origin}/api/series/${copy}`,{headers:{"X-CSRF-Token":csrf,Origin:origin},data:{
    jurisdiction:"ng",kind:"gazette",languages:["en"],names:[{language:"en",name:"Made-up Offical Gazette",role:"current"}],
    evidence_url:"https://example.org/gazette",duplicate_of:real,expected_revision:1}});
  expect(marked.status(),await marked.text()).toBe(200);
  await signIn("approver@example.org");
  await page.goto(`${origin}/#/series/${copy}`);
  await page.reload();
  const move=page.locator(".series-move");
  await expect(move).toContainText("1 publication will be moved to Made-up Official Gazette.");
  await expect(move).toContainText("1 publication will be withdrawn");
  await shot("duplicate");
  await page.getByRole("button",{name:"Confirm as checked"}).click();
  await expect(page.getByText("Its publications were moved")).toBeVisible();
  await page.goto(`${origin}/#/doc/${ACT}/publications`);
  await expect(page.locator(".card h3",{hasText:"From the Details"})).toContainText("Made-up Official Gazette");

  // The records still to link, for each place, and only the chosen one's.
  await page.goto(origin+"/#/series");
  const records=page.locator(".card",{hasText:"Records not yet linked"});
  await expect(records).toContainText("25 of 26 public records have no checked publication");
  await expect(records.locator(".series-unlinked li")).toHaveCount(20);
  await records.getByRole("button",{name:/Ghana · 25 of 25/}).click();
  await expect(page.getByLabel("Place")).toHaveValue("gh");
  await expect(records).toContainText("25 of 25 public records of Ghana");
  await records.getByRole("button",{name:"Show 25"}).click();
  await expect(records.locator(".series-unlinked li")).toHaveCount(25);
  await page.getByLabel("Place").selectOption("ng");
  await expect(records).toContainText("0 of 1 public records of Nigeria");
  await page.getByLabel("Place").selectOption("");
  await expect(records.locator(".series-unlinked li")).toHaveCount(20);
  await shot("list"); await narrow(); await shot("list-phone");
  await page.goto(origin+"/#/queue"); await expect(page.locator("table.queue a").first()).toBeVisible(); await narrow();
  // On a phone each task reads downwards, and is still a row of a table to a screen reader.
  await expect(page.getByRole("row")).toHaveCount(2);
  await expect(page.getByRole("columnheader",{name:"Priority"})).toHaveCount(1);
  await shot("queue-phone");
  expect(problems).toEqual([]);
}finally{await browser.close();}
