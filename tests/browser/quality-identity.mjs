// Run only against tests/identity_ui_server.py on its disposable loopback port: a fresh start each run.
// Two records or two courts compared (GRF-10): the suggestion, the facts side by side, what a merge would
// touch before it is confirmed, the approver's decision, and what is refused with its reason.
import { chromium, firefox, webkit, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
const origin="http://127.0.0.1:"+(process.env.UI_PORT || "49798");
const browser=await ({chromium,firefox,webkit})[process.env.WORKBENCH_BROWSER || "chromium"].launch();
const shots=process.env.SHOTS;
try{
  const context=await browser.newContext({viewport:{width:1280,height:900}});
  const page=await context.newPage();
  page.setDefaultTimeout(6500);
  const problems=[];
  page.on("pageerror",error=>problems.push(error.message));
  await page.route("**/*",route=>route.request().url().startsWith(origin+"/")?route.continue():route.abort());
  const signIn=async email=>expect((await page.request.post(origin+"/auth/dev",{data:{email}})).status()).toBe(200);
  const shot=name=>shots?page.screenshot({path:`${shots}/identity-${name}.png`,fullPage:true}):null;
  const sound=async()=>expect((await new AxeBuilder({page}).withTags(["wcag2a","wcag2aa"]).analyze()).violations.map(v=>v.id+": "+v.nodes[0].html)).toEqual([]);
  const narrow=async()=>{
    await page.setViewportSize({width:375,height:812});
    expect(await page.evaluate(()=>[...document.querySelectorAll("body *")].filter(e=>e.getBoundingClientRect().right>376).map(e=>e.tagName+"."+e.className+":"+e.textContent.slice(0,40)))).toEqual([]);
  };
  const wide=()=>page.setViewportSize({width:1280,height:900});

  await signIn("reviewer@example.org");
  await page.goto(origin+"/#/identity");
  await expect(page.getByRole("status").filter({hasText:"shown"})).toHaveText("3 of 3 shown");
  await page.getByLabel("Of").first().selectOption("court");
  await expect(page.locator(".identity-list li")).toHaveCount(1);
  await page.getByLabel("Of").first().selectOption("");
  await shot("list"); await sound(); await narrow(); await wide();

  // Two titles alike once accents are out of the way: shown as printed, with what differs marked.
  await page.getByRole("link",{name:/Obi v/}).click();
  await expect(page.getByRole("heading",{name:/Are these one record/})).toBeVisible();
  const facts=page.locator(".identity-facts");
  await expect(facts.locator(".differs")).toHaveCount(1);
  await expect(facts.locator(".differs")).toContainText("Obi v. The State");
  // The same: which ID stays, what the merge touches, its evidence and period, and the differences answered.
  const form=page.locator("form.series-form");
  await expect(form.getByLabel("Evidence: the address that shows it")).not.toHaveAttribute("required","");
  await form.getByRole("radio",{name:/^The same/}).check();
  await form.getByLabel("Which ID stays?").selectOption("ng-made-up-obi-v-state");
  await expect(form).toContainText("ng-made-up-obi-v-state-r2 would answer with ng-made-up-obi-v-state");
  await expect(form).toContainText("cannot be taken back after that");
  await form.getByLabel(/^Shown to be the same from/).fill("30 April");
  await form.getByLabel("Evidence: the address that shows it").fill("https://example.org/register");
  await form.getByLabel(/^Reason/).fill("One suit number, one panel, one day.");
  await form.getByLabel(/My reason answers what differs: name as printed/).check();
  await form.getByRole("button",{name:"Propose this finding"}).click();
  await expect(form.getByRole("alert")).toContainText("a year, a month");
  await expect(form.getByLabel(/^Reason/)).toHaveValue("One suit number, one panel, one day."); // nothing typed is lost
  await shot("form"); await sound(); await narrow(); await shot("form-phone"); await wide();
  await form.getByLabel(/^Shown to be the same from/).fill("2019-04-30");
  await form.getByRole("button",{name:"Propose this finding"}).click();
  await expect(page.getByText("Another account decides it: an approver.")).toBeVisible();
  await expect(page.getByRole("button",{name:"Confirm this finding"})).toHaveCount(0);

  await signIn("approver@example.org");
  await page.reload();
  await expect(page.locator(".card.draft")).toContainText("If they are merged:");
  await shot("decide"); await sound();
  await page.getByRole("button",{name:"Confirm this finding"}).click();
  await expect(page.getByRole("heading",{name:"In force"})).toBeVisible();
  await page.getByRole("button",{name:"Withdraw…"}).click();
  await page.getByLabel("Reason",{exact:true}).fill("Two hearings after all.");
  await page.getByRole("button",{name:"Withdraw the finding"}).click();
  await expect(page.getByRole("heading",{name:/Are these one record/})).toContainText("Finding withdrawn");
  await expect(page.getByText("Two hearings after all.")).toBeVisible();

  // Two courts that never sat together, chosen by hand: "the same" is barred, with why.
  await page.goto(origin+"/#/identity");
  await page.getByText("Compare two others").click();
  const compare=page.locator("details[open]");
  await compare.getByLabel("Of").selectOption("court");
  await compare.getByLabel(/^First ID/).fill("ng:ng-old");
  await compare.getByLabel("Second ID").fill("ng:ng-new");
  await compare.getByRole("button",{name:"Compare"}).click();
  await expect(page.getByRole("radio",{name:/^The same/})).toBeDisabled();
  await expect(page.getByText(/They never sat at the same time/)).toBeVisible();
  await page.getByRole("radio",{name:/^One followed the other/}).check();
  await expect(page.getByLabel("Which came first?")).toBeVisible();
  await page.goto(origin+"/#/identity/record/ng-made-up-notice/ng-made-up-notice-en");
  await expect(page.locator(".identity-facts bdi",{hasText:"إشعار رسمي"})).toBeVisible();
  await expect(page.locator(".identity-facts")).toContainText("Arabic");
  await shot("languages");
  expect(problems).toEqual([]);
}finally{await browser.close();}
