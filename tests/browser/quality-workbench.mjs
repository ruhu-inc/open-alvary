// Run only against tests/structure_ui_server.py on a disposable loopback port.
import { chromium, firefox, webkit, expect } from "@playwright/test";
const origin="http://127.0.0.1:"+(process.env.UI_PORT || "49791");
const engine=process.env.WORKBENCH_BROWSER || "chromium";
const browser=await ({chromium,firefox,webkit})[engine].launch();
try{
  const page=await browser.newPage();
  page.setDefaultTimeout(6500);
  await page.route("**/*",route=>route.request().url().startsWith(origin+"/")?route.continue():route.abort());
  page.on("pageerror",e=>console.error(e.message,e.stack));
  page.on("requestfailed",r=>console.error(r.method(),r.url(),r.failure()?.errorText));
  const problems=[];
  page.on("pageerror",error=>problems.push(error.message));
  await page.route("**/pages/1/image",route=>route.fulfill({status:404}));
  await page.route("**/pages/2/image",route=>route.fulfill({contentType:"image/svg+xml",
    body:'<svg xmlns="http://www.w3.org/2000/svg" width="640" height="900"><text y="80">3. This Act commences on 1 July.</text></svg>'}));
  const auth=await page.request.post(origin+"/auth/dev",{data:{email:"reviewer@example.org"}});
  expect(auth.status()).toBe(200);
  const path="/#/doc/ng-cybercrimes-amendment-act-2024";
  await page.goto(origin+path);
  const keyboard=process.env.WORKBENCH_INPUT==="keyboard";
  const activate=target=>keyboard?target.press("Enter"):target.click();
  const checkBox=async target=>{
    if(!keyboard)await target.check();
    else if(!await target.isChecked())await target.press("Space");
    await expect(target).toBeChecked();
  };
  const click=name=>activate(page.getByRole("button",{name,exact:true}));
  await page.getByRole("textbox",{name:"Agent label"}).fill("structure-test");
  await click("Claim this work");
  // What became of the original's words, for whoever opens it.
  await expect(page.getByRole("link",{name:"Open the structure review screen"})).toBeVisible();
  const source=page.locator("details.source-card");
  await activate(source.locator("summary"));
  await expect(source).toContainText(/2 pages read\. \d+ parts are in the text/);
  if(process.env.SHOT_SOURCE)await source.screenshot({path:process.env.SHOT_SOURCE});
  await activate(source.locator("summary"));
  // The screen itself is checked in quality-structure-review.mjs; here it is one step of the whole way.
  const openScreen=()=>activate(page.getByRole("link",{name:"Open the structure review screen"}));
  await openScreen();
  const issue=page.locator(".sr-issue-title");
  await expect(issue).toContainText("The printed number “3.” on page 2");
  await click("Start section here");
  await expect(page.locator(".sr-outcome")).toContainText("Section 3 added");
  await page.locator("#sr-reason").fill("The final printed section follows the quotation");
  await click("Save correction");
  await expect(page.locator(".sr-meta")).toContainText("Structure revision 1");
  await page.goto(origin+path);
  await expect(page.getByText("Structure revision 1.",{exact:true})).toBeVisible();
  const approver=await browser.newPage();
  approver.setDefaultTimeout(6500);
  await approver.route("**/*",route=>route.request().url().startsWith(origin+"/")?route.continue():route.abort());
  const login=await approver.request.post(origin+"/auth/dev",{data:{email:"approver@example.org"}});
  expect(login.status()).toBe(200);
  await approver.goto(origin+path);
  const approval=approver.locator("#approval");
  await expect(approval).toContainText("Changes from the machine reading");
  await expect(approval).toContainText("The final printed section follows the quotation");
  await expect(approval).toContainText("No words changed. Page to check: 2.");
  await expect(approval).toContainText("Section 3: added, page 2");
  await expect(approval).toContainText("section boundaries changed since");
  await expect(approval).not.toContainText("sec_");
  await expect(approval.getByRole("button",{name:"Revoke approval"})).toBeEnabled();
  await expect(approval.getByRole("link",{name:/2024-second/})).toBeVisible();
  await expect(approval).toContainText("different words");
  await checkBox(approval.getByLabel(/Open this reading instead/));
  await checkBox(approval.getByLabel(/independent alternative/));
  await approval.getByLabel("Evidence for the reading choice").fill("Two independently checked originals");
  for (const check of await approval.locator(".materials input").all()) await checkBox(check);
  const signed=approver.waitForResponse(r=>r.request().method()==="POST"&&r.url().endsWith("/approval"));
  await activate(approval.getByRole("button",{name:"Approve this document"}));
  const receipt=await signed;
  expect(await receipt.json()).toMatchObject({revision:2});
  expect(receipt.request().postDataJSON()).toMatchObject({open_reading:true,independent_reading:true});
  await page.reload();
  await page.goto(origin+path+"/page/2");
  await expect(page.getByRole("button",{name:/margin note/i}).first()).toBeVisible();
  const surface=page.locator(".surface .ProseMirror").first();
  if(keyboard)await surface.focus();else await surface.click();
  await click("+ Margin note");
  await page.keyboard.type("Commencement");
  await expect(surface.locator("aside.note").filter({hasText:"Commencement"})).toBeVisible();
  const done=page.waitForResponse(r=>r.request().method()==="POST"&&r.url().endsWith("/pages/2"));
  await click("Save as checked");
  expect((await done).ok()).toBe(true);
  await page.reload();
  await expect(surface.locator("aside.note").filter({hasText:"Commencement"})).toBeVisible();
  await approver.reload();
  await expect(approval).toContainText("Review the saved structure again before approval.");
  await expect(approval.getByRole("button",{name:"Approve this document"})).toBeDisabled();
  await expect(approval.getByRole("button",{name:"Revoke approval"})).toBeEnabled();
  await page.goto(origin+path);
  await openScreen();
  await expect(page.locator(".sr-outcome")).not.toContainText("Checking"); // the saved structure is tried on the new words first
  // Pages that hold two languages go to preparation: why is asked for, and approval waits for the check.
  await page.getByText("Preparation and tasks (0 open)").press("Enter");
  await expect(page.getByText("No task is recorded for this document.")).toBeVisible();
  // The form names the page in view as the reviewer turns the pages, until they choose.
  const inView=page.getByRole("region",{name:"Original page",exact:true}).locator("select");
  for(const n of ["1","2"]){
    await inView.selectOption(n);
    await expect(page.getByLabel("First page")).toHaveValue(n);
    await expect(page.getByLabel("Last page")).toHaveValue(n);
  }
  await page.getByLabel("First page").selectOption("1");
  await page.getByLabel("Last page").selectOption("2");
  await inView.selectOption("1");
  await expect(page.getByLabel("Last page")).toHaveValue("2");
  await click("Send to preparation");
  await expect(page.getByText("Write what the original pages show first.")).toBeVisible();
  await expect(page.getByLabel("What the original pages show")).toBeFocused();
  await page.getByLabel("What the original pages show").fill("Parallel languages on the source pages.");
  await click("Send to preparation");
  await expect(page.getByText("Preparation and tasks (1 open)")).toBeFocused();
  const tasks=page.getByRole("list",{name:"Tasks"});
  await expect(tasks).toContainText("More than one language, pages 1 to 2");
  await expect(tasks).toContainText("A different reviewer closes it.");
  await expect(tasks.getByRole("button")).toHaveCount(0);
  if(process.env.SHOT)await page.screenshot({path:process.env.SHOT,fullPage:true});
  await page.setViewportSize({width:390,height:820});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.setViewportSize({width:1280,height:880});
  await approver.reload();
  await expect(approval).toContainText("Open structure tasks");
  await expect(approval.getByRole("button",{name:"Revoke approval"})).toBeEnabled();
  // Signing out leaves no correction behind in the tab.
  // The margin note moved the text. The saved correction follows its own words, and waits to be saved again;
  // the way back to the machine's structure stays open.
  await expect(page.locator(".sr-outcome")).toContainText("Section 3 added");
  await expect(page.getByRole("button",{name:"Check and save it again",exact:true})).toBeVisible();
  await click("Start again from the machine's structure");
  await expect(page.locator(".sr-outcome")).not.toContainText("Section 3 added");
  await expect(issue).toBeFocused();
  await expect(issue).toContainText("The printed number “3.” on page 2");
  const drafts=()=>page.evaluate(()=>Object.keys(sessionStorage).filter(key=>key.startsWith("oa-structure:")));
  // The same correction made again is the saved one: nothing is left unsaved by it.
  await click("Start section here");
  await expect(page.locator(".sr-outcome")).toContainText("Section 3 added");
  await expect.poll(drafts).toHaveLength(0);
  await click("Start again from the machine's structure");
  await expect.poll(drafts).toHaveLength(1);
  page.on("dialog",dialog=>dialog.accept());
  const signedOut=page.waitForResponse(r=>r.url().endsWith("/auth/logout"));
  await click("Sign out");
  expect((await signedOut).ok()).toBe(true);
  await page.waitForURL(/signed_out=1/);
  expect(await drafts()).toEqual([]);
  expect(problems).toEqual([]);
  console.log("ok: claim, correction, signed preference, margin note, preparation and sign-out ("+engine+(keyboard?", keyboard":"")+")");
}finally{await browser.close();}
