// Run only against tests/chains_ui_server.py on its disposable loopback port: a fresh start each run.
// A later Act's changes to words this Act put into a main law that is not here: entered with the main law
// named as cited, shown on this Act, listed as waiting, matched to the law by one account and confirmed by
// another, then undone with every change kept. By keyboard, at 1400 and 375 px, and with fifty changes.
import { chromium, firefox, webkit, expect } from "@playwright/test";
const origin="http://127.0.0.1:"+(process.env.UI_PORT || "49795");
const browser=await ({chromium,firefox,webkit})[process.env.WORKBENCH_BROWSER || "chromium"].launch();
const ACT="ng-cybercrimes-amendment-act-2024", MAIN="ng-students-loans-act-2023", NAME="The Example Levies Act, Cap. 12";
const shot=async(on,name)=>{if(process.env.SHOT)await on.screenshot({path:`${process.env.SHOT}-${name}.png`});};
try{
  const problems=[];
  const person=async email=>{
    const context=await browser.newContext({viewport:{width:1400,height:950}}), page=await context.newPage();
    page.setDefaultTimeout(6500);
    page.on("pageerror",error=>problems.push(error.message));
    await page.route("**/*",route=>route.request().url().startsWith(origin+"/")?route.continue():route.abort());
    expect((await page.request.post(origin+"/auth/dev",{data:{email}})).status()).toBe(200);
    return page;
  };
  const fits=async page=>{
    await page.setViewportSize({width:375,height:812});
    const wider=await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth?[]:[...document.querySelectorAll("main *, #main *")]
      .filter(x=>x.getBoundingClientRect().right>innerWidth+1).slice(0,4).map(x=>x.outerHTML.slice(0,120)));
    expect(wider).toEqual([]);
  };
  const wide=page=>page.setViewportSize({width:1400,height:950});
  const reviewer=await person("reviewer@example.org"), approver=await person("approver@example.org");
  const form=reviewer.locator(".later-act"), changes=`${origin}/#/doc/${ACT}/changes`;
  await reviewer.goto(changes);

  // The main law is offered by the name this Act's record gives it, and is chosen first.
  await expect(form.getByRole("radio",{name:/The main law this Act amends/})).toBeChecked();
  await expect(form.getByText("Not in the workbench",{exact:true})).toBeVisible();
  await form.getByLabel("Name",{exact:true}).fill("Example Levies (Amendment) Act, 2024");
  await form.getByLabel("In force from").fill("2024-02-06");
  await form.getByLabel("Address of its text").fill("https://example.org/levies-2024.pdf");
  const one=form.getByRole("group",{name:"Change 1"});
  await one.getByLabel("Section changed").fill("s. 2");
  await one.getByLabel("Change",{exact:true}).selectOption("words_amended");
  await one.getByLabel("Section of the 2024 Act").fill("s. 7");
  // Nothing is sent until the section of this Act is said, and the page goes to it.
  await form.getByRole("button",{name:"Propose 1 change"}).click();
  await expect(one.getByLabel("Section of this 2019 Act that put those words in")).toBeFocused();
  await one.getByLabel("Section of this 2019 Act that put those words in").selectOption("sec_1");
  await expect(form.locator(".where-line").first()).toContainText("After approval");
  await expect(form.locator(".where-line").last()).toContainText("When the law is added");
  await one.getByText("Read or edit the amending words").click();
  await one.getByLabel("Amending words").fill("7. Section 2 of the principal Act is amended by inserting “serious”.");
  // The second change by keyboard alone.
  await form.getByRole("button",{name:"+ Another change"}).focus();
  await reviewer.keyboard.press("Enter");
  const two=form.getByRole("group",{name:"Change 2"});
  await expect(two.getByLabel("Section changed")).toBeFocused();
  await reviewer.keyboard.type("s. 3A");
  await two.getByLabel("Change",{exact:true}).selectOption("inserted");
  await two.getByLabel("New section").fill("s. 3A(2a)");
  await two.getByLabel("Section of the 2024 Act").fill("s. 11");
  await two.getByLabel("Section of this 2019 Act that put those words in").selectOption("sec_2");
  await shot(form,"form");
  await fits(reviewer);
  await shot(form,"form-phone");
  await wide(reviewer);
  await form.getByRole("button",{name:"Propose 2 changes"}).focus();
  await reviewer.keyboard.press("Enter");

  const later=reviewer.locator(".card",{has:reviewer.getByRole("heading",{name:"Later changes to words this Act put into another law"})});
  await expect(later.getByRole("row",{name:/s\. 2 .*s\. 1 .*Words amended/})).toBeVisible();
  await expect(later.getByRole("row",{name:/s\. 3A\(2a\)/})).toContainText("s. 2");
  const waits=reviewer.locator(".waiting-law");
  await expect(waits).toContainText(NAME);
  await expect(waits).toContainText("Nigeria. 2 changes waiting");
  await fits(reviewer);
  await wide(reviewer);

  // Another account reviews the changes, and may not say that no later law changes this Act.
  await approver.goto(changes);
  const status=approver.locator(".status-panel");
  await expect(status.getByText("No further changes found, as of (optional)")).toBeVisible();
  for(let left=2;left;left--){
    await expect(approver.getByRole("button",{name:"Review",exact:true})).toHaveCount(left);
    await approver.getByRole("button",{name:"Review",exact:true}).first().click();
  }
  await expect(approver.getByRole("button",{name:"Review",exact:true})).toHaveCount(0);
  // The change's own form on Legal events keeps the law's name, its section and the Act that put it in.
  await approver.goto(`${origin}/#/doc/${ACT}/events`);
  await expect(approver.getByLabel("Affected law, as cited").first()).toHaveValue(NAME);
  await expect(approver.getByText(/The words changed were put in by s\. [12] of this Act/)).toHaveCount(2);

  // The list, reached from the work queue; the document of the same name is only suggested.
  await reviewer.goto(`${origin}/#/queue`);
  await expect(reviewer.getByText("2 changes wait for 1 law not in the workbench.")).toBeVisible();
  await reviewer.getByRole("link",{name:"Open the list"}).click();
  await reviewer.getByRole("button",{name:"Match to a document"}).focus();
  await reviewer.keyboard.press("Enter");
  await reviewer.getByRole("button",{name:"Example Levies Act",exact:true}).click();
  await expect(reviewer.getByLabel("Where s. 2 is in the law's text")).toHaveValue("sec_2");
  await expect(reviewer.getByLabel("Where s. 3A is in the law's text")).toHaveValue("");
  await reviewer.getByRole("button",{name:"Propose this match"}).click();
  await expect(reviewer.getByLabel("Where s. 3A is in the law's text")).toBeFocused();
  await reviewer.getByLabel("Where s. 3A is in the law's text").selectOption("none");
  await shot(reviewer.locator("#main"),"match");
  await fits(reviewer);
  await wide(reviewer);
  await reviewer.getByRole("button",{name:"Propose this match"}).click();
  await expect(reviewer.getByText("Another account confirms it.")).toBeVisible();
  await expect(reviewer.getByRole("button",{name:"Confirm this match"})).toHaveCount(0);

  await approver.goto(`${origin}/#/waiting`);
  await shot(approver.locator("#main"),"confirm");
  await approver.getByRole("button",{name:"Confirm this match"}).click();
  await expect(approver.getByText("No change waiting")).toBeVisible();
  await approver.goto(`${origin}/#/doc/${MAIN}/changes`);
  await expect(approver.locator("table.changes tbody tr")).toHaveCount(2);
  // Undone: the law's page has neither change, and both wait again.
  await approver.goto(`${origin}/#/waiting`);
  await approver.getByRole("button",{name:"Undo this match"}).click();
  await approver.getByLabel("What was wrong").fill("Another law of the same name.");
  await approver.getByRole("button",{name:"Undo the match"}).click();
  await expect(approver.getByText("2 changes waiting")).toBeVisible();
  await approver.goto(`${origin}/#/doc/${MAIN}/changes`);
  await expect(approver.getByText("No changes are recorded for this law yet.")).toBeVisible();

  // Fifty changes, pasted; an agent account is offered no decision about a name.
  await reviewer.goto(changes);
  await form.getByLabel("Name",{exact:true}).fill("Example Levies (Further Amendment) Act, 2025");
  await form.getByLabel("Address of its text").fill("https://example.org/levies-2025.pdf");
  await form.getByText("Paste rows").click();
  await form.getByLabel("Rows to add").fill(Array.from({length:50},(_,i)=>`words amended\ts. ${i+4}\ts. ${i+1}\t\t\t\t\ts. 1`).join("\n"));
  await form.getByRole("button",{name:"Add these rows"}).click();
  await expect(form.locator("fieldset.change-row")).toHaveCount(50);
  await fits(reviewer);
  await wide(reviewer);
  await form.getByRole("button",{name:"Propose 50 changes"}).click();
  await expect(waits).toContainText("52 changes waiting");
  await fits(reviewer);
  const agent=await person("agent@example.org");
  await agent.goto(`${origin}/#/waiting`);
  await expect(agent.getByText("52 changes waiting")).toBeVisible();
  await expect(agent.getByRole("button",{name:/Match to|Same law/})).toHaveCount(0);
  expect(problems).toEqual([]);
  console.log("amendment chains: passed");
}finally{await browser.close();}
