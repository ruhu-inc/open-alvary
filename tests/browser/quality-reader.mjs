// An isolated, fictional loopback fixture. No external sites or accounts.
import { chromium, expect } from "@playwright/test";
import assert from "node:assert/strict";
const browser=await chromium.launch();
const origin="http://127.0.0.1:"+(process.env.UI_PORT || "49671")+"/";
try{
  const context=await browser.newContext({permissions:["clipboard-read","clipboard-write"]});
  const page=await context.newPage();
  await page.goto(origin);
  const select=(id,value)=>page.locator("#"+id).selectOption(value);
  const words=page.locator("#words");
  for(const lang of ["en","fr"]){
    await select("language",lang);
    for(const day of ["06-30","08-01","11-01"]){
      await select("day","2025-"+day);
      await expect(page.locator("#dates")).toContainText("2025-"+day);
      const literal=lang==="fr"?"3. Un permis est valable un an.":day==="11-01"?"8. A permit lasts two years.":"3. A permit lasts one year.";
      assert.equal(await words.textContent(),literal);
      await page.focus("#copy"); await page.keyboard.press("Enter");
      await expect(page.getByRole("status")).toContainText("qualifications copied");
      const text=await page.evaluate(()=>navigator.clipboard.readText());
      assert.equal(text,await page.locator("#preview").textContent());
      assert.equal(text.split("\n")[0],literal);
      if(day==="08-01")assert.match(text,/No consolidated wording has been verified/);
      if(day==="11-01"&&lang==="fr")assert.match(text,/No consolidation in this language/);
      const target=new URL(await page.locator("#link").getAttribute("href"),origin);
      const device=await browser.newContext({viewport:{width:360,height:740}});
      const reopened=await device.newPage();
      await reopened.goto(target.href);
      await expect(reopened.locator("#heading")).toBeFocused();
      assert.equal(await reopened.locator("#words").textContent(),literal);
      await device.close();
    }
  }
  await select("language","en");
  await select("document","pilot");
  await expect(words).toHaveText("3. This Act commences on 1 July.");
  await page.route("**/copy?*",route=>route.fulfill({status:409,body:"{}"}));
  await page.click("#copy");
  await expect(page.locator("article")).toBeHidden();
  assert.equal(await words.textContent(),"");
  console.log("6 dated clipboard and reopening checks, outer section and stale refusal passed");
  await page.goto(origin+"exercise");
  await page.setViewportSize({width:480,height:540});
  await expect(page.locator("#line")).toBeEnabled();
  const original=await page.locator("#body").textContent();
  assert.equal(Buffer.byteLength(original),134);
  await page.focus("#line");
  for(const key of ["ArrowDown","Tab","Enter"])await page.keyboard.press(key);
  await expect(page.getByRole("status")).toContainText("rejected");
  await expect(page.locator("#line")).toBeFocused();
  await page.keyboard.press("3");
  await expect(page.locator("#line")).toHaveValue("101");
  for(const key of ["Tab","Enter"])await page.keyboard.press(key);
  await expect(page.locator("#undo")).toBeFocused();
  await expect(page.locator("#result pre")).toHaveCount(2);
  await page.keyboard.press("Enter");
  await expect(page.locator("#result pre")).toHaveCount(1);
  await page.keyboard.press("Enter");
  await expect(page.locator("#result pre")).toHaveCount(2);
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("status")).toContainText("Practice saved");
  await page.reload();
  await expect(page.getByRole("status")).toContainText("Reopened");
  const spans=await page.locator("#result pre").allTextContents();
  assert.equal(spans.join("")+"\n",original);
  assert.equal(spans[1],"3. This Act commences on 1 July.");
  console.log("Keyboard-only boundary refusal, split, undo, redo, save and reload passed");
}finally{await browser.close()}
