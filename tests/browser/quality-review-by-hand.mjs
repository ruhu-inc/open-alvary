// Run only against tests/dated_workbench_ui_server.py on its disposable loopback port: a fresh start each run.
// What reviewing and approving a real law by hand found (28 December 2026): one person's filters met by the
// next, a proposed status the approver was never told of, and scan tools that left the screen when zoomed.
import { chromium, firefox, webkit, expect } from "@playwright/test";
const origin="http://127.0.0.1:"+(process.env.UI_PORT || "49793");
const engine=process.env.WORKBENCH_BROWSER || "chromium";
const browser=await ({chromium,firefox,webkit})[engine].launch();
const ACT="ng-cybercrimes-amendment-act-2024";
try{
  const page=await browser.newPage({viewport:{width:1440,height:900}});
  page.setDefaultTimeout(8000);
  await page.route("**/*",route=>route.request().url().startsWith(origin+"/")?route.continue():route.abort());
  await page.route("**/pages/*/image",route=>route.fulfill({contentType:"image/svg+xml",
    body:'<svg xmlns="http://www.w3.org/2000/svg" width="600" height="900"><text y="80">1. Accounts</text></svg>'}));
  const open=async hash=>{
    await page.goto("about:blank");
    await page.goto(origin+"/"+hash);
    await expect(page.locator("#main .loading")).toHaveCount(0);
  };
  const signIn=async email=>{
    await page.waitForLoadState("networkidle");
    await page.goto("about:blank");
    expect((await page.request.post(origin+"/auth/dev",{data:{email}})).status()).toBe(200);
  };
  const search=page.getByRole("searchbox",{name:"Search titles and ids"});

  // The scan: its tools stay in view however far it is zoomed and moved, and it turns a quarter at a time.
  await signIn("reviewer@example.org");
  await open(`#/doc/${ACT}/page/1`);
  const viewer=page.locator(".viewer"), frame=viewer.locator(".frame"), tool=name=>viewer.getByRole("button",{name,exact:true});
  const box=async target=>{ const b=await target.boundingBox(); return [Math.round(b.width),Math.round(b.height)]; };
  const upright=await box(frame);
  await tool("Turn").click();
  await expect(frame).toHaveAttribute("data-turn","1");
  const turned=await box(frame);
  expect(turned[0]/turned[1]).toBeCloseTo(upright[1]/upright[0],1);
  for(let i=0;i<3;i++)await tool("Turn").click();
  await expect(frame).toHaveAttribute("data-turn","0");
  expect(await box(frame)).toEqual(upright);
  for(let i=0;i<5;i++)await tool("+").click();
  await viewer.evaluate(node=>{ node.scrollLeft=node.scrollWidth; node.scrollTop=node.scrollHeight; });
  const pane=await viewer.boundingBox();
  for(const name of ["Fit","Turn"]){
    const at=await tool(name).boundingBox();
    expect(at.x>=pane.x&&at.x+at.width<=pane.x+pane.width&&at.y>=pane.y&&at.y+at.height<=pane.y+pane.height,name).toBe(true);
  }
  await tool("Fit").click();

  // Words typed at once after a click go where the click was.
  const body=page.locator(".ProseMirror .body").first();
  const at=await body.evaluate(node=>{
    // Eight letters into the longest run of plain words: the number before it is a run of its own.
    const walk=document.createTreeWalker(node,NodeFilter.SHOW_TEXT), range=document.createRange();
    let text=walk.nextNode();
    for(let next=text;next;next=walk.nextNode())if(next.length>text.length)text=next;
    range.setStart(text,7); range.setEnd(text,8);
    const b=range.getBoundingClientRect(); return {x:b.right,y:b.top+b.height/2,before:text.textContent.slice(0,8)};
  });
  await page.mouse.click(at.x,at.y);
  await page.keyboard.type("zq");
  await expect(body).toContainText(at.before+"zq");
  await page.getByRole("button",{name:/^Undo/}).first().click();
  await expect(body).not.toContainText("zq");

  // One person's search is not the next one's.
  await open("#/");
  await search.fill("nothing has this title");
  await expect(page.locator("a.doc-card")).toHaveCount(0);
  await page.reload();
  await expect(search).toHaveValue("nothing has this title");

  // A status waits for the approver: the approval box says so, by name, until it is confirmed or rejected.
  await open(`#/doc/${ACT}/changes`);
  await page.locator(".status-panel select").selectOption("unknown");
  await page.locator(".status-panel textarea").fill("Not established from this copy.");
  await page.locator(".status-panel input[type=date]").first().fill("2026-12-28");
  await page.getByRole("button",{name:"Propose this status"}).click();
  await expect(page.locator(".status-panel")).toContainText("Proposed by Rita Reviewer");
  const { csrf }=await (await page.request.get(origin+"/api/me")).json();
  const address=`${origin}/api/documents/${ACT}/pages/1`, { latest }=await (await page.request.get(address)).json();
  const units=latest.units.map(u=>u.text?{...u,text:u.text+" Added."}:u);
  expect((await page.request.post(address,{headers:{"X-CSRF-Token":csrf,Origin:origin},
    data:{units,status:"checked",expected_revision:latest.revision,resolutions:latest.resolutions,comment:""}})).status()).toBe(200);

  // Words of the original that the review took out: each has its reason before anyone may approve.
  await open(`#/doc/${ACT}`);
  const asked=page.locator("#text-check .left-out-reason");
  await expect(asked.first()).toBeVisible();
  for(let left=await asked.count();left;left--){
    await asked.first().locator("select").selectOption("not_law");
    await asked.first().getByRole("button",{name:/^Save the reason/}).click();
    await expect(asked).toHaveCount(left-1);
  }

  await signIn("approver@example.org");
  await open("#/");
  await expect(search).toHaveValue("");
  const ready=page.getByRole("button",{name:"1 ready for approval"});
  await search.fill("nothing has this title");
  await expect(page.locator("a.doc-card")).toHaveCount(0);
  await ready.click();
  await expect(search).toHaveValue("");
  await expect(page.locator("a.doc-card")).toHaveCount(1);
  await page.locator("a.doc-card").click();
  const card=page.locator("#approval"), waiting=card.getByText("Waiting for your check:");
  await expect(waiting).toContainText("the legal status (Not yet checked, proposed by Rita Reviewer)");
  await waiting.getByRole("link",{name:"Status and changes"}).click();
  await page.getByRole("button",{name:"Confirm as checked"}).click();
  await expect(page.locator("#toast")).toContainText("Status checked");
  await open(`#/doc/${ACT}`);
  await expect(card).toContainText("What changed since the last approval");
  await page.waitForLoadState("networkidle");
  await expect(waiting).toHaveCount(0);
  console.log("ok: a review and an approval by hand ("+engine+")");
}finally{
  await browser.close();
}
