// The structure review screen on a long text: 6,000 lines, 2,000 sections, 6,001 nodes, all made up and
// served to the page in place of the fixture's two pages. Nothing is saved. Run only against
// tests/structure_ui_server.py on a disposable loopback port: WORKBENCH_ORIGIN names it.
import { chromium, firefox, webkit, expect as base } from "@playwright/test";
const expect = base.configure({ timeout: 30000 });
const origin = process.env.WORKBENCH_ORIGIN || "http://127.0.0.1:49791";
const engine = process.env.WORKBENCH_BROWSER || "chromium";
const ACT = "ng-cybercrimes-amendment-act-2024";
const SECTIONS = 2000;

function long() {
  const nodes = [{ kind: "document", locator: "doc", label: "", heading: "", parent: null, order: 0, start_byte: 0, end_byte: 0, page_start: 1, page_end: 2 }];
  const units = [], issues = [], lines = [];
  let at = 0;
  for (let n = 1; n <= SECTIONS; n++) {
    const page = 1 + (n > SECTIONS / 2 ? 1 : 0), start = at, own = [];
    const parts = [`${n}. A made-up section about nothing in particular, number ${n}.`, `(1) Its first made-up subsection.`, `(2) Its second made-up subsection, with a number 7. inside it.`];
    for (const [i, words] of parts.entries()) {
      own.push([at, at + words.length]);
      lines.push(words);
      at += words.length + 1;
      if (i === 2 && n % 40 === 0) {
        const byte = own[2][0] + words.indexOf("7.");
        issues.push({ id: "big" + n, kind: "number_inside_provision", state: "open", page, unit: n - 1, start_byte: byte, end_byte: byte + 2,
          sentence: `The printed number “7.” on page ${page} is inside subsection 2, not at the start of a provision.`,
          owner: `sec_${n}__subsec_2`, markers: [issues.length], label: "7.", node: null, warning: null, starts: ["section"], members: [], task: null, referred_by: null, blocks_approval: false,
          choices: ["start_here", "keep_inside", "refer"] });
      }
    }
    const end = at - 1;
    const node = (kind, locator, label, parent, span) => ({ kind, locator, label, heading: "", parent, order: nodes.length, start_byte: span[0], end_byte: span[1], page_start: page, page_end: page });
    nodes.push(node("section", `sec_${n}`, `${n}.`, "doc", [start, end]));
    // Section 3 is as many Acts print it: its first subsection opens on the section's own line.
    nodes.push(node("subsection", `sec_${n}__subsec_1`, "(1)", `sec_${n}`, n === 3 ? [own[0][0] + 3, own[1][1]] : own[1]));
    nodes.push(node("subsection", `sec_${n}__subsec_2`, "(2)", `sec_${n}`, own[2]));
    units.push({ page, unit: n - 1, role: "text", start, end, last_page: page, joined: false });
  }
  const text = lines.join("\n");
  nodes[0].end_byte = text.length;
  const current = { profile: "p", rules: "r", text_sha256: "t", structure_sha256: "big", text, nodes };
  return { base: "b", draft_scope: "s", followups: [], revision: 0, operations: [], current, markers: [], issues, set_aside: {}, source: current, units, stale: false };
}

const browser = await ({ chromium, firefox, webkit })[engine].launch();
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  page.setDefaultTimeout(30000);
  await page.route("**/*", (route) => (route.request().url().startsWith(origin + "/") ? route.continue() : route.abort()));
  const problems = [];
  page.on("pageerror", (error) => problems.push(error.message));
  await page.route("**/pages/*/image", (route) => route.fulfill({ status: 404 }));
  expect((await page.request.post(origin + "/auth/dev", { data: { email: "reviewer@example.org" } })).status()).toBe(200);
  await page.goto(origin + "/#/doc/" + ACT);
  await page.getByRole("button", { name: "Claim this work", exact: true }).click();
  await expect(page.getByRole("link", { name: "Open the structure review screen" })).toBeVisible();
  const payload = long();
  await page.route("**/api/documents/" + ACT, async (route) => {
    const answer = await route.fetch(), body = await answer.json();
    body.text_check.structure_sha256 = "big";
    await route.fulfill({ response: answer, json: body });
  });
  await page.route("**/api/documents/" + ACT + "/structure", (route) => route.fulfill({ json: payload }));

  const timed = async (name, limit, work) => {
    const from = Date.now();
    await work();
    const took = Date.now() - from;
    console.log(name + ": " + took + " ms");
    expect(took, name + " took " + took + " ms").toBeLessThan(limit);
  };
  const tree = page.getByRole("tree", { name: "Structure" });
  const words = page.getByRole("group", { name: /Reviewed words/ });
  const inView = (locator) => locator.evaluate((node) => {
    const box = node.closest(".sr-scroll").getBoundingClientRect(), own = node.getBoundingClientRect();
    return own.top >= box.top - 1 && own.bottom <= box.bottom + 1;
  });

  await timed("open the screen", 15000, async () => {
    await page.getByRole("link", { name: "Open the structure review screen" }).click();
    await expect(page.locator(".sr-meta")).toContainText("Issue 1 of " + SECTIONS / 40);
  });
  expect(await words.locator(".sr-line").count()).toBe(SECTIONS * 3);
  await expect(words.locator(".sr-line").nth(2 * 3).locator(".sr-start")).toHaveText(["Section 3", "Subsection (1)"]);
  expect(await tree.locator('[role="treeitem"]').count()).toBe(SECTIONS * 3);
  // Sections are closed until asked for: 2,000 rows to read, not 6,000.
  expect(await tree.locator('[role="treeitem"][aria-expanded="true"]').count()).toBe(1);   // the first issue's
  await expect(words.locator("mark")).toHaveText("7.");
  expect(await inView(words.locator("mark"))).toBe(true);
  expect(await inView(tree.getByRole("treeitem", { selected: true }).locator(".sr-row").first())).toBe(true);

  await timed("next issue", 3000, async () => {
    await page.locator(".sr-nav button").nth(1).click();   // "Next issue", found by its place (see below)
    await expect(page.locator(".sr-meta")).toContainText("Issue 2 of");
  });
  expect(await inView(words.locator("mark"))).toBe(true);

  await timed("jump to the last section by keyboard", 3000, async () => {
    await tree.getByRole("treeitem", { selected: true }).focus();
    await page.keyboard.press("End");
    await expect(tree.locator('[role="treeitem"][aria-selected="true"]')).toHaveAttribute("data-loc", "sec_" + SECTIONS);
  });
  expect(await inView(words.locator(".sr-line.is-selected").first())).toBe(true);
  await expect(words.locator(".sr-line.is-selected").first()).toContainText(SECTIONS + ". A made-up section");

  await timed("pick a section in the words", 3000, async () => {
    // Found by its place, not by role: a search of 2,000 names would be the test's time, not the page's.
    await words.locator(".sr-line").nth(999 * 3).locator(".sr-start").click();
    await expect(tree.locator('[role="treeitem"][aria-selected="true"]')).toHaveAttribute("data-loc", "sec_1000");
  });
  expect(await inView(tree.getByRole("treeitem", { selected: true }).locator(".sr-row").first())).toBe(true);

  await timed("move twelve lines by keyboard, ten times", 3000, async () => {
    await words.focus();
    for (let i = 0; i < 10; i++) await page.keyboard.press("PageDown");
    await expect(words.locator(".sr-line.is-active")).toHaveCount(1);
  });
  expect(await inView(words.locator(".sr-line.is-active"))).toBe(true);

  // Timed in the page: Playwright's own polling of so large a page takes far longer than the page does.
  const opened = await page.evaluate(async () => {
    const more = document.querySelector(".sr-more"), from = performance.now();
    more.querySelector("summary").click();
    while (!more.querySelector('[data-form="start"]')?.checkVisibility() && performance.now() - from < 5000) await new Promise(requestAnimationFrame);
    return Math.round(performance.now() - from);
  });
  console.log("open More corrections: " + opened + " ms");
  expect(opened).toBeLessThan(300);
  // No list of every provision is built: the page stays a few controls, however long the Act.
  expect(await page.locator(".sr-more option").count()).toBeLessThan(20);
  // A number in a table has no place of its own in the words: its table is shown, not the last place.
  payload.issues.push({ ...payload.issues[0], id: "table", kind: "marker_without_place", page: 2, unit: 1500, start_byte: null, end_byte: null, starts: [],
    sentence: "“7.” on page 2 is in a table or across a page break.", choices: ["edit_page", "keep_inside"] });
  await page.goto(origin + "/#/doc/" + ACT + "/structure?issue=table");
  await page.reload();
  await expect(page.locator(".sr-issue-title")).toContainText("is in a table");
  await expect(words.locator(".sr-line.is-selected").first()).toContainText("1501. A made-up section");
  expect(problems).toEqual([]);
  console.log("ok: structure review screen at size (" + engine + ")");
} finally {
  await browser.close();
}
