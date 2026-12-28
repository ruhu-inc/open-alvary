// Run only against tests/dated_workbench_ui_server.py on its disposable loopback port: a fresh start each run.
// The Wording by date page: a reviewer proposes a mapping and a dated review from lists, checks what a
// reader would be told, and cannot approve; an approver states a role to approve and a reason to
// withdraw; the edition's day is stated once; nothing overflows at a phone's width.
import { chromium, firefox, webkit, expect } from "@playwright/test";
const origin="http://127.0.0.1:"+(process.env.UI_PORT || "49793");
const engine=process.env.WORKBENCH_BROWSER || "chromium";
const browser=await ({chromium,firefox,webkit})[engine].launch();
const ACT="ng-cybercrimes-amendment-act-2024", LATER=ACT+"-2025";
try{
  const page=await browser.newPage();
  page.setDefaultTimeout(6500);
  await page.route("**/*",route=>route.request().url().startsWith(origin+"/")?route.continue():route.abort());
  const problems=[];
  page.on("pageerror",error=>problems.push(error.message));
  page.on("console",message=>{ if(message.type()==="error"&&!/401/.test(message.text()))problems.push(message.text()); });
  const signIn=async email=>{
    // Leave the page only when it is quiet: a request cut off by leaving is an error of the test, not the page.
    await page.waitForLoadState("networkidle");
    await page.goto("about:blank");
    expect((await page.request.post(origin+"/auth/dev",{data:{email}})).status()).toBe(200);
    await page.goto(origin+"/#/doc/"+ACT+"/dated");
    await expect(page.getByRole("heading",{name:"Wording by date",level:2})).toBeVisible();
  };
  const pick=async(form,label,doc,day)=>{
    await form.getByLabel(label+": the edition",{exact:true}).selectOption(doc);
    const provision=form.getByLabel(label+": the provision",{exact:true});
    await expect(provision).toBeEnabled();
    await provision.selectOption({index:1});
    if(day)await form.getByLabel(label+": the edition was published on",{exact:true}).fill(day);
  };
  // Each form opens from its own line, as the propositions and findings pages' do.
  const proposing=async(page,name)=>{
    const box=page.locator("details").filter({has:page.locator("summary",{hasText:name})});
    await expect(box.locator("form")).toBeHidden();
    await box.locator("summary").first().click();
    return box.locator("form");
  };
  const soon=new Date(Date.now()+10*864e5).toISOString().slice(0,10);

  // The reviewer: reached from Status and changes, proposes a mapping and a review.
  await signIn("reviewer@example.org");
  await page.goto(origin+"/#/doc/"+ACT+"/changes");
  await page.getByRole("link",{name:"Wording by date"}).click();
  await expect(page.getByText("2 editions can be relied on")).toBeVisible();
  await expect(page.getByRole("link",{name:/Export every approved/})).toHaveCount(0);
  const mapping=await proposing(page,"Propose a mapping");
  await pick(mapping,"Earlier edition",ACT,"2024-02-01");
  await pick(mapping,"Later edition",LATER,"2025-03-01");
  await mapping.getByRole("button",{name:"Propose this mapping"}).click();
  await expect(page.getByText("is the same provision as")).toBeVisible();
  await expect(page.getByText("You proposed this mapping. Another account approves or rejects it.")).toBeVisible();

  const review=await proposing(page,"Propose a dated review");
  await pick(review,"Rests on",LATER,"");
  await expect(review.getByLabel("Name of the provision")).toHaveValue("1.");
  await expect(review.locator(".dated-words").first()).toContainText("section 200");
  await review.getByLabel("How it is cited").fill("Made-up Accounts Act, s. 1");
  await review.getByLabel("In effect from").fill("2025-03-01");
  await review.getByLabel("Reviewed through").fill("2026-06-30");
  await review.getByLabel("Next review due").fill(soon);
  await review.getByLabel("Programme").fill("made-up-acts-2026");
  await review.getByLabel("Your role",{exact:true}).fill("Reviewer, legislation");
  await review.getByRole("button",{name:"Propose this review"}).click();
  await expect(review.getByRole("alert").filter({hasText:"give the day the edition was published"})).toBeVisible();
  await expect(review.getByLabel("Rests on: the edition was published on",{exact:true})).toBeFocused();
  await review.getByLabel("Rests on: the edition was published on",{exact:true}).fill("2025-03-01");
  await review.getByRole("button",{name:"Check what a reader would be told"}).click();
  const preview=review.locator(".dated-preview");
  await expect(preview.getByText("No approved review answers for the same days.")).toBeVisible();
  await expect(preview.getByRole("row",{name:/28 Feb 2025.*before it starts/})).toBeVisible();
  await expect(preview.getByRole("row",{name:/1 Jul 2026.*only up to the day before/})).toBeVisible();
  await expect(page.locator(".editor-card.status-proposed")).toHaveCount(1); // a look records nothing
  await review.getByRole("button",{name:"Propose this review"}).click();
  await expect(page.getByText("You proposed this review. Another account approves or rejects it.")).toBeVisible();
  await expect(page.getByRole("button",{name:"Approve this review"})).toHaveCount(0);

  // A review can rest on several instruments, and each picker says which it is.
  await proposing(page,"Propose a dated review"); // folded again once proposed
  await review.getByText("More: replacing a review").click();
  await review.getByRole("button",{name:"Add another supporting provision"}).click();
  await expect(review.getByLabel("Also rests on (2): the edition",{exact:true})).toBeFocused();

  // A coverage statement with a known gap says what was left out, or is not proposed.
  const cover=await proposing(page,"Propose a coverage statement");
  await cover.getByLabel("What was checked").selectOption("incomplete");
  await cover.getByLabel("Changes checked from").fill("1990-01-01");
  await cover.getByLabel("Next review due").fill(soon);
  await cover.getByLabel("It rests on").selectOption({index:1});
  await cover.getByLabel("Programme").fill("made-up-acts-2026");
  await cover.getByRole("button",{name:"Propose this statement"}).click();
  await expect(cover.getByRole("alert").filter({hasText:"say what was left out"})).toBeVisible();
  await expect(cover.getByLabel("Not checked, one on each line")).toBeFocused();
  await cover.getByLabel("Not checked, one on each line").fill("Notices before 1990\nState laws");
  await cover.getByRole("button",{name:"Propose this statement"}).click();
  await expect(page.getByText("The changes to this work were checked in part from 1 Jan 1990")).toBeVisible();
  await expect(page.getByRole("listitem").filter({hasText:"Notices before 1990"})).toBeVisible();

  // The approver: a role to approve, a reason to withdraw, and the day now stated once.
  await signIn("approver@example.org");
  await page.getByRole("button",{name:"Approve this review"}).click();
  await expect(page.getByRole("alert").filter({hasText:"State your role and qualification"})).toBeVisible();
  const card=page.locator(".editor-card").filter({hasText:"Made-up Accounts Act, s. 1"});
  await card.getByLabel("Your role and qualification").fill("Editor, legislation; called to the made-up bar");
  await card.getByRole("button",{name:"Approve this review"}).click();
  await expect(card.getByText("Approved",{exact:true})).toBeVisible();
  await expect(card.getByText(/Approved by Ade Approver \(Editor, legislation/)).toBeVisible();
  const again=await proposing(page,"Propose a dated review");
  await again.getByLabel("Rests on: the edition",{exact:true}).selectOption(LATER);
  const day=again.getByLabel("Rests on: the edition was published on",{exact:true});
  await expect(day).toHaveValue("2025-03-01");
  await expect(day).toHaveJSProperty("readOnly",true);
  await expect(page.getByRole("link",{name:/Export every approved/})).toBeVisible();

  // The queue is told the review comes due.
  await page.goto(origin+"/#/queue");
  await expect(page.getByRole("heading",{name:"Wording by date: reviews due"})).toBeVisible();
  await page.getByRole("link",{name:/^1\. — /}).click();
  await expect(page.getByRole("heading",{name:"Wording by date",level:2})).toBeVisible();

  // A phone's width: nothing in the page's own content runs off the side.
  await page.setViewportSize({width:375,height:812});
  const wide=await page.evaluate(()=>[...document.querySelectorAll("main *")].filter(e=>e.getBoundingClientRect().right>window.innerWidth+1).length);
  expect(wide).toBe(0);
  await page.setViewportSize({width:1280,height:880});

  const withdrawn=page.locator(".editor-card").filter({hasText:"Made-up Accounts Act, s. 1"});
  await withdrawn.getByText("Withdraw this review",{exact:true}).click();
  await withdrawn.getByRole("button",{name:"Withdraw"}).click();
  await expect(withdrawn.getByRole("alert").filter({hasText:"Say why"})).toBeVisible();
  await withdrawn.getByLabel("Why").fill("Entered for the wrong edition.");
  await withdrawn.getByRole("button",{name:"Withdraw"}).click();
  await expect(withdrawn.getByText("Withdrawn",{exact:true})).toBeVisible();
  expect(problems).toEqual([]);
  console.log("ok: Wording by date ("+engine+")");
}finally{
  await browser.close();
}
