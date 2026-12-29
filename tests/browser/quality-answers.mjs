// Run only against tests/dated_workbench_ui_server.py on its disposable loopback port.
// What a person must answer before a decision goes through: words that may tell who is withheld, which text has
// the correction a reader asked for, and a long passage left out. The answers of the server are made up here:
// this is about what the screens show and send.
import { chromium, firefox, webkit, expect } from "@playwright/test";
const origin="http://127.0.0.1:"+(process.env.UI_PORT || "49793");
const engine=process.env.WORKBENCH_BROWSER || "chromium", shots=process.env.SHOTS;
const browser=await ({chromium,firefox,webkit})[engine].launch();
const ACT="ng-cybercrimes-amendment-act-2024", WORK="example-law";
const LONG="Every licence issued under this Part is valid in each district named in the Schedule. ".repeat(9);
try{
  const page=await browser.newPage({viewport:{width:1280,height:900}});
  page.setDefaultTimeout(6500);
  const problems=[];
  page.on("pageerror",error=>{ if(!/could not be reached/.test(error.message))problems.push(error.message); });
  await page.route("**/*",route=>route.request().url().startsWith(origin+"/")?route.continue():route.abort());
  const shot=name=>shots?page.screenshot({path:`${shots}/answers-${name}-${engine}.png`,fullPage:true}):null;
  const fits=async()=>expect(await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth)).toBeLessThanOrEqual(1);
  const changed=change=>async route=>{
    const answer=await route.fetch(), body=await answer.json();
    change(body);
    await route.fulfill({response:answer,json:body});
  };
  await page.route("**/api/me",changed(me=>{ me.reader_reports=true; }));
  const left=(n,words)=>({level:"warning",code:"left_out",page:n,unit:null,words:`Not in the text: “${words}”`,key:`k${n}`,like:`k${n}`,looked:null});
  await page.route(`**/api/documents/${ACT}`,changed(doc=>{
    doc.approvals=[]; doc.approved=false; if(doc.readiness)Object.assign(doc.readiness,{ready:true,blockers:[]});
    doc.withheld_wording={title:"[Withheld] v Commissioner of Police Lagos State",citation:"",summary:"A made-up summary.",aliases:[],names_left:false,
      asked:[{id:"text:1",kind:"title",text:"[Withheld] v Commissioner of Police Lagos State"},{id:"text:2",kind:"name",text:"The case"},{id:"text:3",kind:"name",text:"It"},
        {id:"summary:1",kind:"summary",text:""},{id:"link:1",kind:"link",text:"https://court.example/case/1"}]};
    if(doc.text_check)doc.text_check.warnings=[left(1,LONG+"The fee is 100 naira."),left(2,LONG+"The fee is 900 naira.")];
  }));
  expect((await page.request.post(origin+"/auth/dev",{data:{email:"approver@example.org"}})).status()).toBe(200);
  await page.goto(`${origin}/#/doc/${ACT}`);
  const card=page.locator("#approval"), group=card.getByRole("group",{name:"What only you can say"});
  await expect(group.getByRole("checkbox")).toHaveCount(4);
  await expect(group).toContainText("I have read the title: nobody and nothing withheld is in it");
  await expect(group).toContainText("https://court.example/case/1");

  // Two long passages that part at their last words are told apart, and either is read whole.
  const words=page.locator("#text-check .long-words");
  await expect(words).toHaveCount(2);
  await expect(words.nth(0).locator("summary")).toContainText("The fee is 100 naira.");
  await expect(words.nth(1).locator("summary")).toContainText("The fee is 900 naira.");
  // And so are the lists of reasons for a person who hears them named: by page, and by both ends of the words.
  for(const [n,fee] of [[1,"100"],[2,"900"]])
    await expect(page.getByRole("combobox",{name:new RegExp(`^Why “Every licence .*The fee is ${fee} naira\\.” on page ${n} is not in the text`)})).toHaveCount(1);
  await words.nth(0).locator("summary").focus(); await page.keyboard.press("Enter");
  await expect(words.nth(0).locator("div")).toBeVisible();
  await expect(page.locator("#text-check a",{hasText:"Put it back on the page"})).toHaveCount(2);
  await shot("approval");
  await page.setViewportSize({width:375,height:812}); await fits(); await shot("approval-phone");

  // What is ticked, and nothing else, goes with the decision.
  let sent=null;
  await page.route("**/approval/preview",async route=>{ sent=route.request().postDataJSON(); await route.fulfill({status:409,json:{message:"Not cleared: Lagos"}}); });
  await group.getByRole("checkbox",{name:/I have read the other names/}).press("Space");
  const approve=card.getByRole("button",{name:/^Approve/}).first();
  await approve.click();
  await expect(card.getByRole("alert").filter({hasText:"Not cleared: Lagos"})).toBeVisible();
  expect(sent.cleared).toEqual(["text:2","text:3"]);

  // A report two public texts may answer: a person picks one, with the keyboard, and that one is sent.
  await page.setViewportSize({width:1280,height:900});
  const choice=(code,n)=>({document:`${WORK}-${n}`,approval:2,text:`ver_${code}`,language:code,words:"",href:`https://public.example/sources/${WORK}?lang=${code}&version=ver_${code}`});
  const spot={scope:"record",text_id:null,language:null,anchor:null,quote:null,reason:"text_missing",reason_label:"The text is missing",ids:[7],reports:1,networks:1,changed_by:[],last:"2026-12-01T00:00:00Z",
    where:{document:`${WORK}-1`,page:null,found:null},
    destination:{verified:false,words:"Readers are sent 2 texts it may be about. Choose the one that has the correction.",choices:[choice("en",1),choice("fr",2)]}};
  await page.route(`**/api/reader-reports/${WORK}`,route=>route.fulfill({json:{source_id:WORK,title:"Example Law",reports:1,networks:1,burst:false,last:spot.last,documents:[`${WORK}-1`],spots:[spot]}}));
  let closed=null, answer={json:{closed:1}};
  await page.route("**/api/reader-reports/close",async route=>{ closed=route.request().postDataJSON(); await route.fulfill(answer); });
  await page.goto(`${origin}/#/reports/${WORK}`);
  const fixed=page.getByRole("button",{name:"Fixed",exact:true}), options=page.getByRole("group",{name:"Which text has the correction?"});
  await expect(fixed).toBeDisabled();
  await expect(options.getByRole("link").nth(1)).toHaveAttribute("href",/lang=fr&version=ver_fr/);
  await options.getByRole("radio",{name:"FR text, approval 2"}).press("Space");
  await expect(fixed).toBeEnabled();
  await shot("report");
  await page.setViewportSize({width:375,height:812}); await fits(); await shot("report-phone");
  await fixed.press("Enter");
  await expect.poll(()=>closed).toEqual({ids:[7],state:"fixed",text:"ver_fr",approval:2,offered:[["ver_en",2],["ver_fr",2]]});

  // One text that is known to be the correction is named too. Refused, the page shows what readers have now.
  Object.assign(spot,{destination:{verified:true,...choice("en",1),words:"Approval 2 is public, confirmed by the public site."}});
  await page.reload();
  await expect(fixed).toBeEnabled();
  answer={status:409,json:{message:"Not closed as fixed. What readers have changed while this page was open. Look again, then close it."}};
  Object.assign(spot,{destination:{verified:false,words:"Readers are sent 2 texts it may be about.",choices:[choice("en",1),choice("fr",2)]}});
  await fixed.press("Enter");
  await expect(page.getByText("What readers have changed while this page was open")).toBeVisible();
  expect(closed).toEqual({ids:[7],state:"fixed",text:"ver_en",approval:2,offered:[]});
  await expect(options.getByRole("radio")).toHaveCount(2);
  await expect(fixed).toBeDisabled();
  await fits();
  expect(problems).toEqual([]);
  console.log("ok: what a person must answer ("+engine+")");
}finally{
  await browser.close();
}
