// Run only against tests/dated_workbench_ui_server.py on its disposable loopback port: a fresh start each run.
// The approver's card on an approved document: it never says the document waits for approval, what was
// decided stays on the page, every control has a name of its own, times say their clock, a link that
// looks like a button is one control, and an agent's label does not pass to the next account.
import { chromium, firefox, webkit, expect } from "@playwright/test";
const origin="http://127.0.0.1:"+(process.env.UI_PORT || "49793");
const engine=process.env.WORKBENCH_BROWSER || "chromium";
const browser=await ({chromium,firefox,webkit})[engine].launch();
const ACT="ng-cybercrimes-amendment-act-2024";
try{
  const page=await browser.newPage({viewport:{width:1280,height:900}});
  page.setDefaultTimeout(6500);
  const problems=[];
  // A read cut off by leaving the page is the test's doing: its server is up all along.
  page.on("pageerror",error=>{ if(!/could not be reached/.test(error.message))problems.push(error.message); });
  page.on("console",message=>{ if(message.type()==="error"&&!/401|404|422|could not be reached/.test(message.text()))problems.push(message.text()); });
  await page.route("**/*",route=>route.request().url().startsWith(origin+"/")?route.continue():route.abort());
  const signIn=async(email,at="")=>{
    await page.waitForLoadState("networkidle");
    await page.goto("about:blank");
    expect((await page.request.post(origin+"/auth/dev",{data:{email}})).status()).toBe(200);
    await page.goto(origin+"/#/doc/"+ACT+at);
    await page.reload();
    await expect(page.locator("#approval")).toBeVisible();
  };
  const label=()=>page.evaluate(()=>sessionStorage.getItem("oa-tab-label"));
  await signIn("agent@example.org","?label=agent-one");
  expect(await label()).toBe("agent-one");
  await signIn("approver@example.org");
  expect(await label()).toBe(null);

  const card=page.locator("#approval");
  await expect(card).toContainText(/Approved as it stands, \d{4}-\d\d-\d\d \d\d:\d\d UTC\./);
  await expect(card).not.toContainText("Ready for approval");
  // The approval stands: a second one is offered behind its own words, and says what it is for.
  await expect(card.getByRole("textbox",{name:"Rights basis",exact:true})).toBeHidden();
  await card.getByText("Approve it again",{exact:true}).first().click();
  await expect(card).toContainText("the approval above stands as it is");
  await expect(card.getByRole("button",{name:"Approve it again"})).toBeEnabled();
  await expect(card.getByRole("textbox",{name:"Rights basis",exact:true})).toBeVisible();
  await expect(card.getByRole("textbox",{name:"Note for the record (optional)",exact:true})).toBeVisible();
  expect(await page.locator("a button, button a").count()).toBe(0);
  if(process.env.SHOT)await page.screenshot({path:process.env.SHOT,fullPage:true});

  page.on("dialog",dialog=>dialog.accept());
  // Revoking asks why, in place: the focus goes to the reason, Escape goes back, and none is refused.
  const revoke=card.getByRole("button",{name:"Revoke approval",exact:true});
  const reason=card.getByRole("textbox",{name:"Reason for revoking"});
  await revoke.click();
  await expect(reason).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(reason).toBeHidden();
  await expect(revoke).toBeFocused();
  await page.keyboard.press("Enter");
  await card.getByRole("button",{name:"Revoke it"}).click();
  await expect(card.getByText("Say why the approval is revoked.")).toBeVisible();
  await expect(reason).toBeFocused();
  if(process.env.SHOT_REVOKE)await page.screenshot({path:process.env.SHOT_REVOKE});
  await reason.fill("The wrong scan was approved");
  await card.getByRole("button",{name:"Revoke it"}).click();
  await expect(card.getByRole("status")).toContainText("Approval revoked and recorded. Receipt ");
  await expect(card).toContainText("The wrong scan was approved");
  await expect(card).toContainText("Ready for approval");
  await page.waitForTimeout(4000);
  await expect(card.getByRole("status")).toBeVisible();
  // A refusal stays beside the button that was pressed.
  await card.getByRole("textbox",{name:"Rights basis",exact:true}).fill("");
  await card.getByRole("button",{name:"Approve this document"}).click();
  await expect(card.getByRole("alert")).not.toBeEmpty();
  expect(problems).toEqual([]);
  console.log("PASS",engine);
}finally{ await browser.close(); }
