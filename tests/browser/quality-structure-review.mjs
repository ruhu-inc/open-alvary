// The structure review screen (M4 Area 03, E1). Run only against tests/structure_ui_server.py on a
// disposable loopback port, freshly started: WORKBENCH_ORIGIN names it (default 127.0.0.1:49791).
import { chromium, firefox, webkit, expect as base } from "@playwright/test";
const expect = base.configure({ timeout: Number(process.env.UI_WAIT || 30000) });   // the machine may be busy
const origin = process.env.WORKBENCH_ORIGIN || "http://127.0.0.1:49791";
const engine = process.env.WORKBENCH_BROWSER || "chromium";
const ACT = "ng-cybercrimes-amendment-act-2024";
const structurePath = "/api/documents/" + ACT + "/structure";
const browser = await ({ chromium, firefox, webkit })[engine].launch();
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  page.setDefaultTimeout(30000);
  await page.route("**/*", (route) => (route.request().url().startsWith(origin + "/") ? route.continue() : route.abort()));
  const problems = [];
  page.on("pageerror", (error) => problems.push(error.message));
  page.on("console", (line) => { if (/Content Security Policy|Refused to apply/i.test(line.text())) problems.push(line.text()); });
  await page.route("**/pages/1/image", (route) => route.fulfill({ status: 404 }));
  await page.route("**/pages/2/image", (route) => route.fulfill({ contentType: "image/svg+xml",
    body: '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="900"><text y="80">3. This Act commences on 1 July.</text></svg>' }));
  expect((await page.request.post(origin + "/auth/dev", { data: { email: "reviewer@example.org" } })).status()).toBe(200);
  await page.goto(origin + "/#/doc/" + ACT);
  await page.getByRole("button", { name: "Claim this work", exact: true }).click();
  await page.getByRole("link", { name: "Open the structure review screen" }).click();

  const button = (name) => page.getByRole("button", { name, exact: true });
  // WORKBENCH_INPUT=keyboard presses every button with Enter instead of clicking it.
  const keyboard = process.env.WORKBENCH_INPUT === "keyboard";
  const act = async (target) => {
    if (!keyboard) return target.click();
    await target.focus();
    await page.keyboard.press("Enter");
  };
  const title = page.locator(".sr-issue-title");
  const outcome = page.locator(".sr-outcome");
  const meta = page.locator(".sr-meta");
  const tree = page.getByRole("tree", { name: "Structure" });
  const words = page.getByRole("group", { name: /Reviewed words/ });

  // Three panels, one issue at a time, in reading order.
  for (const name of ["Original page", "Reviewed words", "Structure"]) await expect(page.getByRole("region", { name, exact: true })).toBeVisible();
  await expect(meta).toContainText("Issue 1 of 2");
  await expect(title).toContainText("The printed number “3.” on page 2 is inside section 2");
  // The numbers inside the quoted words are not asked about, and the screen says so.
  await expect(page.locator(".sr-aside")).toHaveText("Not asked about: quoted words (2).");
  // The issue's words are marked in the reviewed words, and its provision in the structure.
  await expect(words.locator(".sr-line.is-selected")).toContainText(/3\. This Act commences on 1 July\./);
  await expect(tree.getByRole("treeitem", { selected: true })).toContainText("Section 2");
  await expect(page.getByText("Find line 4 of unit 1 on page 2. No position on the page image is recorded for this page.")).toBeVisible();

  // E5.1: the words are the same bytes before and after a boundary correction.
  // Read as the page reads it: the request carries the claim.
  const read = () => page.evaluate((path) => api(path).then((answer) => answer.data), structurePath);
  const before = await read();
  const text = before.current.text, hash = before.current.text_sha256;
  const issue = before.issues.find((i) => i.kind === "number_inside_provision");
  const unit = before.units.find((u) => u.start <= issue.start_byte && issue.start_byte < u.end);
  expect(issue.start_byte - unit.start).toBe(101);

  await act(button("Next issue"));
  await expect(title).toContainText("4 printed numbers, “A.” to “D.”, are inside section 2 on page 2.");
  await expect(title).toBeFocused();
  await act(button("Previous issue"));
  await expect(title).toBeFocused();
  // Only what the rules would accept is offered, with one level here and so nothing to choose.
  await expect(page.locator(".sr-choices .primary")).toHaveText("Start section here");
  await expect(page.locator("#sr-level")).toHaveCount(0);
  await act(button("Start section here"));
  await expect(outcome).toContainText("Section 3 added");
  await expect(outcome).toContainText("Section 2 ends earlier");
  await expect(outcome).toContainText("0 words changed");
  await expect(title).toContainText("Answered by the correction in hand");
  await expect(meta).toContainText("1 issue left");
  await expect(tree.getByRole("treeitem", { name: /Section 3/ })).toContainText("new");
  await expect(tree.getByRole("treeitem", { selected: true })).toContainText("Section 3");
  await expect(words.locator(".sr-start.is-new")).toHaveText("Section 3");
  await page.getByText("Everything this changes").click();
  await expect(page.getByText("⟦section starts⟧")).toBeVisible();

  // E4: the reader preview, in its own tab, draws the correction in hand with the public page's reader.
  const opened = page.context().waitForEvent("page");
  await act(page.getByRole("link", { name: "Open reader preview" }));
  const preview = await opened;
  preview.on("pageerror", (error) => problems.push(error.message));
  const bar = preview.locator(".preview-bar");
  await expect(bar).toContainText("Shows the correction you have not saved yet.");
  await expect(preview.locator(".pub-text #section-3")).toContainText("3. This Act commences on 1 July.");
  await expect(preview.getByRole("navigation", { name: "Contents" })).toContainText("3");
  await preview.setViewportSize({ width: 375, height: 800 });
  expect(await preview.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  if (process.env.SHOT_READER) await preview.screenshot({ path: process.env.SHOT_READER });
  // Taken back here, it goes there too; and made again, for the steps below.
  await act(button("Undo"));
  await expect(bar).toContainText("Shows the text as last saved.");
  await expect(preview.locator(".pub-text #section-3")).toHaveCount(0);
  await preview.goto(preview.url() + "#section-99");
  await preview.reload();
  await expect(preview.getByText("This text has no part called “section-99”.")).toBeVisible();
  await preview.close();
  await act(button("Redo"));
  await expect(outcome).toContainText("Section 3 added");

  // A slow answer: the screen says it is checking, and shows nothing stale meanwhile.
  await act(button("Undo"));
  await expect(outcome).toContainText("Nothing is changed yet");
  let release;
  const held = new Promise((resolve) => { release = resolve; });
  await page.route("**/structure/preview", async (route) => { await held; await route.fallback(); }, { times: 1 });
  await act(button("Redo"));
  await expect(outcome).toHaveText("Checking what this changes…");
  await expect(tree.getByRole("treeitem", { name: /Section 3/ })).toHaveCount(0);
  release();
  await expect(outcome).toContainText("Section 3 added");
  // A preview of a text that has moved on: said plainly, the correction kept.
  await act(button("Undo"));
  await page.route("**/structure/preview", (route) => route.fulfill({ status: 409, contentType: "application/json",
    body: JSON.stringify({ message: "This document changed after you opened it: the pages." }) }), { times: 1 });
  await act(button("Redo"));
  await expect(outcome).toContainText("Your correction is kept. Reload this screen");
  await expect(button("Undo")).toBeEnabled();
  await act(button("Undo"));
  await act(button("Redo"));
  await expect(outcome).toContainText("Section 3 added");

  // Undo brings the issue back; redo answers it again. Focus stays on the pair.
  await act(button("Undo"));
  await expect(title).toContainText("The printed number “3.”");
  await expect(outcome).toContainText("Nothing is changed yet");
  await expect(button("Redo")).toBeFocused();
  await act(button("Redo"));
  await expect(outcome).toContainText("Section 3 added");

  // An unsaved correction survives a reload of the tab, and is offered back.
  await page.reload();
  await page.getByRole("button", { name: "Bring it back" }).click();
  await expect(outcome).toContainText("Section 3 added");

  // A reason is required, said beside the field, with focus put there.
  await act(button("Save correction"));
  await expect(page.locator("#sr-reason-error")).toContainText("Write why this correction is right");
  await expect(page.locator("#sr-reason")).toBeFocused();
  await page.locator("#sr-reason").fill("The page prints 3 as a section of the Act.");

  // A save whose reply is lost is not sent blind a second time: the same save is sent again and recognised.
  let lost = 0;
  await page.route("**/structure", async (route) => {
    if (route.request().method() !== "POST" || lost++) return route.fallback();
    await route.fetch();          // it arrives …
    await route.abort();          // … and the reply is lost
  });
  await act(button("Save correction"));
  await expect(page.getByText("The save is not confirmed.")).toBeVisible();
  await act(button("Save correction"));
  await expect(page.getByText(/Already saved as revision 1\./)).toBeVisible();
  await expect(meta).toContainText("Structure revision 1");
  await expect(title).toBeFocused();
  await expect(meta).toContainText("Issue 1 of 1");
  const after = await read();
  expect(after.current.text).toBe(text);
  expect(after.current.text_sha256).toBe(hash);
  expect(after.current.nodes.some((n) => n.kind === "section" && n.start_byte === issue.start_byte)).toBe(true);

  // Four numbers with one cause are one issue until each is asked for; one of them can be referred by itself.
  await expect(title).toContainText("4 printed numbers, “A.” to “D.”, are inside section 3 on page 2.");
  await act(button("Show each of the 4"));
  await expect(meta).toContainText("Issue 1 of 4");
  await expect(title).toContainText("“A.” on page 2 is inside section 3");
  await expect(title).toBeFocused();
  await act(button("Show the 4 together"));
  await expect(meta).toContainText("Issue 1 of 1");
  await expect(title).toBeFocused();
  await act(button("Show each of the 4"));
  await expect(page.getByRole("link", { name: "Edit page 2", exact: true }).first()).toHaveAttribute("href", `#/doc/${ACT}/page/2`);
  await act(button("Needs another review"));
  await act(button("Refer it"));
  await expect(page.locator("#sr-task-error")).toHaveText("Write the reason first.");
  await page.locator("#sr-task-reason").fill("Check A against the principal Act.");
  await act(button("Refer it"));
  await expect(page.getByText(/Waiting for a second reviewer/)).toBeVisible();
  // The one who referred it cannot close it.
  await expect(page.locator('[data-choice="close_referral"]')).toHaveCount(0);

  // A step the rules refuse is taken back at once, with the reason.
  await words.getByText("“3. A permit lasts one year.").click();
  await page.getByText("More corrections", { exact: true }).click();
  await act(button("Start it here"));
  await expect(outcome).toContainText(/That correction cannot be made\. \S+/);
  await expect(button("Undo")).toBeDisabled();
  await expect(page.getByText("This text has no contents entry.")).toBeVisible();

  // The other corrections take their provisions from the selection, one at a time.
  await expect(button("Move it")).toBeDisabled();
  await tree.getByRole("treeitem", { name: /Section 3/ }).click();
  await act(page.getByRole("button", { name: "Provision to move: use the selected provision" }));
  await expect(page.locator('[data-form="move"]')).toContainText("Provision to move: Section 3");
  await expect(page.getByRole("button", { name: "Provision to move: use the selected provision" })).toBeFocused();
  await tree.getByRole("treeitem", { name: /Section 2/ }).click();
  await act(page.getByRole("button", { name: "New parent: use the selected provision" }));
  await page.locator('[data-form="move"] select').selectOption("subsection");
  await act(button("Move it"));
  // The server knows a subsection by its printed number; the refusal is shown and nothing is left in hand.
  await expect(outcome).toContainText("That correction cannot be made. A subsection needs its printed number in parentheses.");
  await expect(button("Undo")).toBeDisabled();
  await tree.getByRole("treeitem", { name: /Section 3/ }).click();
  await act(button("Merge Section 3 into the one before"));
  await expect(outcome).toContainText("Section 3 removed");
  await expect(outcome).toContainText("0 words changed");
  await expect(tree.getByRole("treeitem", { name: /Section 3/ })).toHaveCount(0);
  await act(button("Undo"));
  await expect(outcome).toContainText("Nothing is changed yet");
  await expect(tree.getByRole("treeitem", { name: /Section 3/ })).toHaveCount(1);

  // A line picked in the words is what the open form names and acts on, not the provision picked before it.
  await tree.getByRole("treeitem", { name: /Section 3/ }).click();
  await words.getByText("2. Substitute the following sections.").click();
  await expect(button("Merge Section 2 into the one before")).toBeVisible();
  await expect(page.locator('[data-form="start"]')).toContainText("Line: 2. Substitute the following sections.");

  // Keyboard: the tree moves the selection, and the words and the page follow.
  await tree.getByRole("treeitem", { name: /Section 1/ }).click();
  await expect(page.getByText("Page 1 of 2")).toBeVisible();
  await expect(page.getByText(/The original page is not available here/)).toBeVisible();
  await page.keyboard.press("ArrowDown");
  await expect(tree.getByRole("treeitem", { selected: true })).toContainText("Section 2");
  await expect(words.locator(".sr-line.is-selected").first()).toContainText("2. Substitute the following sections.");
  await expect(page.getByText("Page 2 of 2")).toBeVisible();
  await page.keyboard.press("End");
  await expect(tree.getByRole("treeitem", { selected: true })).toContainText("Section 3");
  await words.focus();
  await page.keyboard.press("Control+Home");
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("ArrowDown");
  await expect(words.locator(".sr-line.is-active")).toContainText("1. Accounts prepared");
  await page.keyboard.press("Enter");
  await expect(tree.getByRole("treeitem", { selected: true })).toContainText("Section 1");
  await page.keyboard.press("]");
  await expect(title).toBeFocused();

  // The place is in the address: a reload comes back to it.
  await tree.getByRole("treeitem", { name: /Section 3/ }).click();
  expect(page.url()).toContain("at=sec_3");

  // Where another reader recorded the printed lines, the one with the selected words is marked on the image,
  // and a press on a printed line selects its words. Two lines with the same words: neither is marked.
  const printed = [{ text: "2. Substitute the following", box: [0, 0.02, 0.5, 0.05] }, { text: "sections.", box: [0, 0.05, 0.2, 0.07] },
    { text: "5 . Fees are payable in June.", box: [0, 0.2, 0.5, 0.23] }, { text: "3. This Act commences on 1 July.", box: [0, 0.075, 0.24, 0.092] }];
  let recorded = printed;
  await page.route("**/pages/2/lines", (route) => route.fulfill({ json: { lines: recorded } }));
  await page.reload();
  const mark = page.locator(".sr-frame .region.line");
  await expect(page.getByText("Marked on the page: the printed line with these words, as another reader recorded it.")).toBeVisible();
  await expect(mark).toBeVisible();
  const share = () => page.evaluate(() => { const a = document.querySelector(".sr-frame img").getBoundingClientRect(), b = document.querySelector(".sr-frame .region.line").getBoundingClientRect(); return (b.top - a.top) / a.height; });
  await expect.poll(share).toBeCloseTo(0.075, 2);
  if (process.env.SHOT) await page.screenshot({ path: process.env.SHOT });
  const at = await page.locator(".sr-frame img").boundingBox();
  // Pressed as a person would: the image is still first, wherever the page has settled.
  await page.locator(".sr-frame img").click({ position: { x: at.width * 0.2, y: at.height * 0.215 } });
  await expect(words.locator("mark, .sr-line.is-selected").first()).toContainText("5. Fees are payable in June.");
  await expect(tree.getByRole("treeitem", { selected: true })).toContainText("Section 2");
  await expect.poll(share).toBeCloseTo(0.2, 2);
  recorded = [...printed, { ...printed[3], box: [0, 0.5, 0.24, 0.52] }];
  await page.reload();
  await tree.getByRole("treeitem", { name: /Section 3/ }).click();
  await expect(page.getByText(/2 printed lines begin with these words, so none is marked\./)).toBeVisible();
  await expect(mark).toBeHidden();
  await page.unroute("**/pages/2/lines");

  // Narrow: one panel at a time, the selection kept; nothing runs off the side.
  await page.setViewportSize({ width: 390, height: 820 });
  await expect(page.getByRole("region", { name: "Original page", exact: true })).toBeHidden();
  await expect(page.getByRole("region", { name: "Reviewed words", exact: true })).toBeVisible();
  await page.getByRole("group", { name: "Panel shown" }).getByRole("button", { name: "Structure" }).click();
  await expect(tree.getByRole("treeitem", { selected: true })).toContainText("Section 3");
  await expect(page.getByRole("region", { name: "Reviewed words", exact: true })).toBeHidden();
  expect(await page.evaluate(() => document.querySelector(".sr").scrollWidth - document.querySelector(".sr").clientWidth)).toBe(0);
  // 200% zoom of a 1440px window is 720px of room: still nothing off the side.
  await page.setViewportSize({ width: 720, height: 450 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0);
  await page.setViewportSize({ width: 390, height: 820 });
  await page.reload();
  await expect(tree.getByRole("treeitem", { selected: true })).toContainText("Section 3");
  await expect(page.getByRole("group", { name: "Panel shown" }).getByRole("button", { name: "Structure" })).toHaveAttribute("aria-pressed", "true");

  // A second reviewer closes the referral.
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(origin + "/#/doc/" + ACT);
  await act(button("Release"));
  await page.getByLabel("Release outcome").selectOption("abandoned");
  await act(button("Confirm release"));
  await expect(page.getByText("Released (abandoned)")).toBeVisible();
  // Leave only once the page has drawn itself again: a request cut off by leaving is the test's error.
  await expect(button("Claim this work")).toBeVisible();
  await page.waitForLoadState("networkidle");
  await page.goto("about:blank");
  expect((await page.request.post(origin + "/auth/dev", { data: { email: "approver@example.org" } })).status()).toBe(200);
  await page.goto(origin + "/#/doc/" + ACT);
  await expect(button("Claim this work")).toBeVisible();
  await expect(page.getByRole("textbox", { name: "Agent label" })).toHaveCount(0);   // a person is not asked for one
  await act(button("Claim this work"));
  await page.getByRole("link", { name: "Open the structure review screen" }).click();
  await expect(title).toContainText("“A.” on page 2");
  await act(button("Close the referral after checking"));
  await page.locator("#sr-task-reason").fill("Checked against the principal Act: items of a list.");
  await act(button("Close the referral"));

  // One reason answers the four together, and they leave the list.
  await expect(title).toContainText("4 printed numbers, “A.” to “D.”");
  await act(button("Keep inside Section 3"));
  await act(button("Record the reason"));
  await expect(page.locator("#sr-task-error")).toHaveText("Write the reason first.");
  await page.locator("#sr-task-reason").fill("Items of a list, not provisions.");
  await act(button("Record the reason"));
  await expect(title).toContainText("Settled:");
  await expect(title).toBeFocused();
  await expect(meta).toContainText("0 issues left");

  // The page's words change after the correction was saved. Every screen says that the correction is to be
  // checked again, none that all is well; one button leads there, and its reason comes back with it.
  await page.goto(origin + "/#/doc/" + ACT + "/page/1");
  // Its original did not load, so nothing can have been compared with it: only "needs attention" is offered.
  await expect(page.locator("#original-unseen")).toContainText("did not load");
  await expect(button("Save as checked")).toBeDisabled();
  await page.route("**/pages/1/image", (route) => route.fulfill({ contentType: "image/svg+xml",
    body: '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="900"><text y="80">1. An original page.</text></svg>' }));
  await page.reload();
  const surface = page.locator(".ProseMirror").first();
  await surface.locator(".body").last().click();
  await page.keyboard.press("End");
  await page.keyboard.type(" Added.");
  await act(button("Save as checked"));
  await expect(page.locator("#toast")).toContainText("Saved revision");
  await expect(page.getByRole("link", { name: "Structure: check again →" })).toBeVisible();
  await page.goto(origin + "/#/doc/" + ACT);
  await expect(page.locator("#text-check")).toContainText("A saved structure correction to check again (1)");
  await expect(page.locator("#text-check")).not.toContainText("stale_structure");
  await page.getByRole("link", { name: "Check the correction again" }).click();
  const again = page.getByRole("alert").filter({ hasText: "changed after this correction was saved" });
  await expect(again).toBeVisible();
  await expect(meta).not.toContainText("No open issues");
  await expect(outcome).toContainText("0 words changed");
  await act(button("Check and save it again"));
  await expect(outcome).toBeFocused();
  await expect(page.getByLabel("Reason for the correction")).not.toHaveValue("");
  await act(button("Save correction"));
  await expect(button("Check and save it again")).toHaveCount(0);
  await expect(again).toHaveCount(0);

  expect(problems).toEqual([]);
  console.log("ok: structure review screen (" + engine + (keyboard ? ", keyboard" : "") + ")");
} finally {
  await browser.close();
}
