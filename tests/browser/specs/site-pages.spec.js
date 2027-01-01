// The catalogue, coverage and record pages where the site knows less than it seems to, on the local
// site (scripts/record_page_local.py): the built website, with the few answers a test needs changed on
// their way to it. No key, no secret and no outside call.
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const SITE = `http://127.0.0.1:${Number(process.env.RECORD_PAGE_PORT || 8774)}`;
const LAW = "ng-foi-act-2011";

test.use({ baseURL: SITE });
test.beforeEach(async ({ page }) => {
  page.outside = [];
  await page.route("**/*", (route) => {
    const url = route.request().url();
    if (url.startsWith(SITE) || url.startsWith("data:") || url.startsWith("blob:")) return route.continue();
    page.outside.push(url);
    return route.abort();
  });
});
test.afterEach(async ({ page }) => {
  expect(page.outside).toEqual([]);
});

const BUILDING =
  "Published texts were not searched: the section index is being built. Records were matched by their title, citation and summary only; try again in a few minutes.";

/** The site's own answer at `path`, with `change` made to it. */
const changed = (page, path, change) =>
  page.route(path, async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    await route.fulfill({ response, json: change(body) });
  });
/** Faults axe finds in the page's headings and in names that differ from the words shown. */
const named = async (page, rules = ["label-content-name-mismatch", "heading-order"]) =>
  (await new AxeBuilder({ page }).withRules(rules).analyze()).violations.map(
    (violation) => violation.id,
  );

test.describe("a catalogue search", () => {
  test("that found nothing says what it could not search", async ({ page }) => {
    await changed(page, "**/site/v1/search?*", (body) => ({ ...body, items: [], total: 0, notices: [BUILDING] }));
    await page.goto("/browse?q=schools");
    await expect(page.locator(".notice")).toHaveText(BUILDING);
    await expect(page.locator(".empty").getByRole("heading")).toHaveText("No results from this search");
    await expect(page.getByText("No sources found")).toHaveCount(0);
    expect(await named(page)).toEqual([]);
  });

  test("that found some records says so too, above them", async ({ page }) => {
    await changed(page, "**/site/v1/search?*", (body) => ({ ...body, notices: [BUILDING] }));
    await page.goto("/browse?q=information");
    await expect(page.locator(".notice")).toHaveText(BUILDING);
    await expect(page.locator(".source-list a").first()).toBeVisible();
  });

  test("for a country with nothing published names it, and does not blame the search", async ({ page }) => {
    await page.goto("/browse?jurisdiction=zm");
    await expect(page.locator(".empty")).toContainText("OpenAlvary has no published records for Zambia yet.");
    await expect(page.locator(".empty")).not.toContainText("Try other words");
    await page.goto("/browse?jurisdiction=zm&q=schools");
    await expect(page.locator(".empty")).toContainText("Try other words");
  });

  test("that searched everything and found nothing has no notice", async ({ page }) => {
    await changed(page, "**/site/v1/search?*", (body) => ({ ...body, items: [], total: 0, notices: [] }));
    await page.goto("/browse?q=schools");
    await expect(page.locator(".empty").getByRole("heading")).toHaveText("No sources found");
    await expect(page.locator(".notice")).toHaveCount(0);
  });
});

test("the coverage page gives no count of a country's sources but the live one", async ({ page }) => {
  await changed(page, "**/site/v1/coverage", (body) => ({ ...body, jurisdictions: { ng: 71 } }));
  await page.goto("/coverage");
  const nigeria = page.locator(".info-panel");
  await expect(nigeria).toContainText("71 sources");
  await expect(nigeria).toContainText("not all of this jurisdiction's law");
  await expect(nigeria).not.toContainText(/five|not yet covered/i);
  expect(await named(page)).toEqual([]);
});

test("the home link is named by the words it shows", async ({ page }) => {
  await page.goto("/coverage");
  await expect(page.getByRole("banner").getByRole("link", { name: "openalvary home", exact: true })).toBeVisible();
});

test("a law's changes never say that a repealed part is in force", async ({ page }) => {
  const changes = {
    source_id: LAW,
    total: 1,
    items: [
      { event_id: "e1", effect: "repealed", affected: "s. 2", precision: "unknown", texts: [], amending_citation: "An invented Act 2099" },
    ],
  };
  await changed(page, `**/site/v1/sources/${LAW}`, (body) => ({ ...body, changes_summary: { total: 1, not_in_text: 1 } }));
  await page.route(`**/site/v1/sources/${LAW}/legal-changes*`, (route) => route.fulfill({ json: changes }));
  await page.goto(`/sources/${LAW}`);
  const section = page.locator("#law-changes");
  await expect(section.getByRole("row", { name: /s\. 2/ })).toContainText("Repealed");
  await expect(section).toContainText("A repealed part may no longer be in force");
  await expect(section).not.toContainText("stays in force");
});

test("a change to part of an article is marked on the article as a change to that part", async ({ page }) => {
  // Codex, 18 December 2026: a repeal of art. 2(1) was marked on Article 2 as "Repealed by …", as if all of it was.
  const STRUCTURED = "rw-law-000-2099";
  const part = { event_id: "e1", effect: "repealed", affected: "art. 2(1)", affected_locators: ["art_2__para_1"], precision: "unknown", texts: [], amending_citation: "An invented Law 2099" };
  const whole = { event_id: "e2", effect: "substituted", affected: "art. 3", affected_locators: ["art_3"], precision: "unknown", texts: [], amending_citation: "An invented Law 2100" };
  const changes = { source_id: STRUCTURED, total: 2, items: [part, whole] };
  await changed(page, `**/site/v1/sources/${STRUCTURED}`, (body) => ({ ...body, changes_summary: { total: 2, not_in_text: 2 } }));
  await page.route(`**/site/v1/sources/${STRUCTURED}/legal-changes*`, (route) => route.fulfill({ json: changes }));
  await page.goto(`/sources/${STRUCTURED}`);
  await expect(page.locator("#article-2 .change-mark")).toHaveAttribute("title", "art. 2(1): repealed by An invented Law 2099");
  await expect(page.locator("#article-3 .change-mark")).toHaveAttribute("title", "Substituted by An invented Law 2100");
});

test("the amending law's words open under the change they make, line by line, and only where recorded", async ({ page }) => {
  const words = "3. Article 2 is replaced—\n\n“Article 2: The levy is payable yearly.”";
  const said = { event_id: "e1", effect: "substituted", affected: "art. 2", affected_locators: ["art_2"], precision: "unknown", texts: [], amending_citation: "An invented Law 2099", amending_words: words };
  const silent = { ...said, event_id: "e2", affected: "art. 3", affected_locators: ["art_3"], amending_words: undefined };
  await changed(page, "**/site/v1/sources/rw-law-000-2099", (body) => ({ ...body, changes_summary: { total: 2, not_in_text: 2 } }));
  await page.route("**/site/v1/sources/rw-law-000-2099/legal-changes*", (route) => route.fulfill({ json: { total: 2, items: [said, silent] } }));
  await page.goto("/sources/rw-law-000-2099");
  const section = page.locator("#law-changes");
  await expect(section.locator("details blockquote")).toBeHidden();
  await section.locator("summary").click(); // one only: nothing is offered where no words were recorded
  await expect(section.locator("details blockquote")).toBeVisible();
  expect(await section.locator("details blockquote").textContent()).toBe(words);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
});

test("change markers and table match the edition, language and bytes together", async ({ page }) => {
  const path = "/site/v1/sources/rw-law-000-2099";
  const { text } = await (await page.request.get(path + "/text")).json();
  const key = { version_id: text.id, language: text.language, content_hash: text.content_hash };
  const texts = [
    { ...key, version_id: "earlier", in_this_text: "yes" },
    { ...key, language: "other", in_this_text: "yes" },
    { ...key, content_hash: "other", in_this_text: "yes" },
    { ...key, in_this_text: "no" },
  ];
  const event = { event_id: "e1", effect: "repealed", affected: "art. 2", affected_locators: ["art_2"], precision: "unknown", texts };
  await changed(page, "**" + path, body => ({ ...body, changes_summary: { total: 1, not_in_text: 0 } }));
  await page.route("**" + path + "/legal-changes*", route => route.fulfill({ json: { total: 1, items: [event] } }));
  await page.goto("/sources/rw-law-000-2099");
  await expect(page.locator("#law-changes")).toContainText("Not included");
  await expect(page.locator("#article-2 .change-mark")).toBeVisible();
  await expect(page.locator(".changes-banner")).toContainText("1 later change");
});

test("the first hundred included events cannot hide a missing change on the next page", async ({ page }) => {
  const path = "/site/v1/sources/rw-law-000-2099";
  const { text } = await (await page.request.get(path + "/text")).json();
  const key = { version_id: text.id, language: text.language, content_hash: text.content_hash };
  const texts = [{ ...key, in_this_text: "yes" }];
  const items = Array.from({ length: 100 }, (_, i) => ({
    event_id: "e" + i, effect: "inserted", affected: "art. 2", precision: "unknown", texts
  }));
  const json = { total: 101, items, version_summaries: [{ ...key, included: 100, omitted: 1, partial: 0, unchecked: 0 }] };
  await changed(page, "**" + path, body => ({ ...body, changes_summary: { total: 101, not_in_text: 0 } }));
  await page.route("**" + path + "/legal-changes*", route => route.fulfill({ json }));
  await page.goto("/sources/rw-law-000-2099");
  await expect(page.locator(".law-changes-more")).toContainText("1 more");
  await expect(page.locator(".law-changes-more")).toContainText("one of them is a change this text does not include");
  await expect(page.locator(".changes-banner")).toContainText("1 later change");
  await expect(page.locator(".changes-banner")).toContainText("(1 not included)");
});

test("a missing change past the hundredth is explained beside the warning, with its law's official source", async ({ page }) => {
  const path = "/site/v1/sources/rw-law-000-2099";
  const { text } = await (await page.request.get(path + "/text")).json();
  const key = { version_id: text.id, language: text.language, content_hash: text.content_hash };
  const item = (i) => ({ event_id: "e" + i, effect: "inserted", affected: "art. 2", precision: "unknown", texts: [{ ...key, in_this_text: "yes" }] });
  const summary = {
    ...key, included: 100, omitted: 3, partial: 0, unchecked: 0, assessed_on: "2026-11-05",
    timing: { in_effect: 2, prospective: 1, uncertain: 0 },
    unlisted: { total: 3, laws: [
      { amending_citation: "Example (Amendment) Act 2024", count: 2, evidence_url: "https://example.org/a.pdf" },
      { amending_citation: "Finance Act 2025", count: 1, evidence_url: null },
    ] },
  };
  await changed(page, "**" + path, body => ({ ...body, changes_summary: { total: 103, not_in_text: 3 } }));
  let release;
  const held = new Promise((resolve) => { release = resolve; });
  await page.route("**" + path + "/legal-changes*", async (route) => {
    await held;
    await route.fulfill({ json: { total: 103, items: Array.from({ length: 100 }, (_, i) => item(i)), version_summaries: [summary] } });
  });
  await page.goto("/sources/rw-law-000-2099");
  const banner = page.locator(".changes-banner");
  // The place is already there when the counts arrive, so the change is announced.
  await expect(page.locator("[role=status]").filter({ has: banner })).toContainText("cannot confirm");
  release();
  await expect(page.locator("[role=status]").filter({ has: banner })).toContainText("3 later changes to this law");
  await expect(banner).toContainText("Of these: 2 in effect, 1 not yet in effect.");
  await expect(banner).toContainText("3 of them are not in the list on this page, made by Example (Amendment) Act 2024 (2), Finance Act 2025 (1).");
  await expect(banner.getByRole("link", { name: "Example (Amendment) Act 2024" })).toHaveAttribute("href", "https://example.org/a.pdf");
  await expect(page.locator(".law-changes-intro")).toContainText("Last reviewed on 5 November 2026.");
  if (process.env.SHOT) await banner.screenshot({ path: process.env.SHOT });
});

test("what was checked for changes is told in its scope, and only while the site states it", async ({ page }) => {
  const path = "/site/v1/sources/rw-law-000-2099";
  const { text } = await (await page.request.get(path + "/text")).json();
  let coverage = { state: "complete", since: null, cutoff: "2026-05-01", exclusions: [], statement: "No recorded changes in the checked scope" };
  let on = true, asked = 0;
  await changed(page, "**" + path, body => ({ ...body, changes_summary: null }));
  await changed(page, "**" + path + "/text*", body => ({ ...body, ...(on ? { coverage_statements: true } : {}) }));
  await page.route("**" + path + "/legal-changes*", route => {
    asked += 1;
    return route.fulfill({ json: { total: 0, items: [], version_summaries: [], coverage: { [text.language]: coverage } } });
  });
  await page.goto("/sources/rw-law-000-2099");
  const line = page.locator(".law-changes-coverage");
  await expect(line).toHaveText("No recorded changes in the checked scope. Checked up to 1 May 2026.");
  coverage = { state: "incomplete", since: "1990-01-01", cutoff: "2026-05-01", exclusions: ["Notices before 1990"], statement: null };
  await page.reload();
  await expect(line).toContainText("Change coverage is incomplete: later changes were checked only in part, from 1 January 1990 up to 1 May 2026.");
  await expect(line.getByRole("listitem")).toHaveText("Notices before 1990");
  coverage = { state: "unknown" };
  await page.reload();
  await expect(line).toHaveText("Whether every later change has been recorded has not been checked.");
  on = false;
  asked = 0;
  await page.reload();
  await expect(page.locator(".pub-text")).toBeVisible();
  await expect(line).toHaveCount(0);
  expect(asked).toBe(0);
});

test("an incomplete change list cannot confirm the edition or show a misleading total", async ({ page }) => {
  const path = "/site/v1/sources/rw-law-000-2099";
  const event = { event_id: "e1", effect: "repealed", affected: "art. 2", precision: "unknown", texts: [] };
  const json = { total: 101, items: [event] };
  await changed(page, "**" + path, body => ({ ...body, changes_summary: { total: 101, not_in_text: 2 } }));
  await page.route("**" + path + "/legal-changes*", route => route.fulfill({ json }));
  await page.goto("/sources/rw-law-000-2099");
  await expect(page.locator(".law-changes-more")).toContainText("100 more");
  await expect(page.locator(".changes-banner")).toContainText("cannot confirm whether this edition includes");
  await expect(page.locator(".changes-banner")).not.toContainText("2 later changes");
});

test("a keyword stays out of the address, and the copied feed link says what it holds", async ({ page }) => {
  await page.route("**/site/v1/changes/recent*", (route) => route.fulfill({ json: { events: [] } }));
  await page.route("**/site/v1/change-coverage", (route) =>
    route.fulfill({ json: { feed_started_at: "2026-10-01T00:00:00Z", jurisdictions: [{ id: "ng", name: "Nigeria", works: 2 }] } }),
  );
  await page.goto("/changes");
  await expect(page.locator("#feed-link-holds")).toHaveText("The feed link covers every change.");
  await page.getByLabel("Country").selectOption("ng");
  await page.getByLabel("Keyword").fill("Example Client Ltd");
  await page.getByRole("button", { name: "Filter" }).click();
  await expect(page.locator("#feed-link-holds")).toContainText("Nigeria, the keyword “Example Client Ltd”");
  expect(new URL(page.url()).search).toBe("?jurisdiction=ng");
  expect(await named(page)).toEqual([]);
});

test("the changes page says what is known of its sources, and an empty list claims no more", async ({ page }) => {
  const place = (id, name, more = {}) => ({ id, name, works: 2, last_checked_at: null, known_gaps: null, ...more });
  const reference = {
    event_id: "e", event_type: "reference_recorded", committed_at: "2026-12-01T00:00:00Z", jurisdiction: null,
    work: null, version: null, summary: "A reference was recorded.", sources: [],
  };
  let events = [reference];
  await page.route("**/site/v1/changes/recent*", (route) => route.fulfill({ json: { events } }));
  await page.route("**/site/v1/change-coverage", (route) => route.fulfill({ json: {
    feed_started_at: "2026-10-01T00:00:00Z",
    jurisdictions: [
      place("ng", "Nigeria"),
      place("gh", "Ghana", { last_checked_at: "2026-12-20T00:00:00Z", known_gaps: ["Gazette no. 12 is missing"] }),
    ],
  } }));
  // The choice says what a link asked for, also a kind that is not offered (R14).
  for (const [type, name] of [["proposal_recorded", "Proposal"], ["source_publication_observed", "Source published"], ["reference_recorded", "Reference"]]) {
    await page.goto("/changes?type=" + type);
    await expect(page.locator(".change-filters label", { hasText: "Change" }).locator("select").locator("option:checked")).toHaveText(name);
    await expect(page.locator("#feed-link-holds")).toContainText(`“${name}”`);
  }
  // A field with the focus has an edge that can be seen (KR-UI-01): 3:1 at least on white, also a choice.
  for (const field of [page.locator(".change-filters label", { hasText: "Change" }).locator("select"), page.getByLabel("Keyword")]) {
    await field.focus();
    await page.keyboard.press("Shift+Tab");
    await page.keyboard.press("Tab");
    await expect(field).toBeFocused();
    await expect(field).toHaveCSS("border-top-color", "rgb(125, 129, 122)");
  }
  const checks = page.locator(".source-checks");
  await expect(checks).toContainText("not recorded for Nigeria");
  await expect(checks).toContainText("Last checked: Ghana (20 Dec 2026)");
  await expect(checks).toContainText("Known gaps for Ghana: Gazette no. 12 is missing.");
  await expect(page.locator(".change-row .badge")).toHaveText("Reference"); // never its raw name
  events = [];
  await page.getByLabel("Country").selectOption("ng");
  await expect(page.locator(".empty")).toContainText("This does not mean that no law changed.");
  await page.getByLabel("Country").selectOption("gh");
  await expect(page.locator(".empty")).toContainText("observed in the sources listed for this period");
});

test("a series lists the records published in it, a page at a time, and counts nothing", async ({ page, browserName }) => {
  const series = {
    id: "ng-made-up-gazette", name: "Made-up Official Gazette", kind: "gazette", jurisdiction_id: "ng",
    jurisdiction_name: "Nigeria", lifecycle: "active", languages: ["en"], relations: [],
    names: [{ language: "en", name: "Made-up Official Gazette", role: "current" }],
  };
  await page.route("**/site/v1/series/ng-made-up-gazette", (route) => route.fulfill({ json: series }));
  const { items } = await (await page.request.get(SITE + "/site/v1/sources")).json();
  const answers = { 1: { page: 1, more: true, items: items.slice(0, 2).map((item) => ({ ...item, appearance: { number: "12", date: "2019-04-30" } })) }, 2: { page: 2, more: false, items: items.slice(2, 3) } };
  await page.route("**/site/v1/series/ng-made-up-gazette/records*", (route) =>
    route.fulfill({ json: answers[new URL(route.request().url()).searchParams.get("page") || 1] }));
  await page.goto("/series/ng-made-up-gazette");
  const list = page.getByRole("region", { name: "Records published in Made-up Official Gazette" });
  await expect(list.getByRole("link", { name: items[0].title }).first()).toHaveAttribute("href", "/sources/" + items[0].id);
  await expect(list.locator(".source-row")).toHaveCount(2);
  await expect(list.locator(".source-issue").first()).toHaveText("No. 12, 30 April 2019"); // the issue, not the law's own year
  await expect(page.getByRole("button", { name: "Previous" })).toBeDisabled();
  await page.getByRole("button", { name: "Next" }).click();
  await expect(list.locator(".source-row")).toHaveCount(1);
  await expect(list).toBeFocused();
  await expect(page.getByRole("button", { name: "Next" })).toBeDisabled();
  await expect(page.locator(".series-records")).toContainText("Page 2");
  await expect(page.locator(".series-records")).not.toContainText(/ of \d|\d+ (records|results)/);
  // axe's name rule crashes Playwright's Firefox on this page (the page itself does not): the other two run it.
  expect(await named(page, browserName === "firefox" ? ["heading-order"] : undefined)).toEqual([]);
  await page.setViewportSize({ width: 375, height: 800 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  if (process.env.SHOT) await page.screenshot({ path: process.env.SHOT, fullPage: true });
});

test("a judgment's page links each finding to its words, dates it, and says what is not assessed @smoke", async ({ page, browserName }) => {
  const OTHER = "rw-law-000-2099";
  const finding = { opinion: "majority", issue: "the first issue", citing_locator: "para_3", cited_locator: "para_4",
    forum: "ng-ca", matter: null, assessed_on: "2026-06-01" };
  const citation = (n, more = {}) => ({ citation_id: "c" + n, kind: "cited_by", source_id: OTHER, title: "Made-up v. State " + n,
    citation: "Made-up v. State", treatments: [], procedure: [], unresolved: [], ...more });
  const forums = [{ jurisdiction: "ng", jurisdiction_name: "Nigeria", matters: [{ id: "tax", name: "Tax" }],
    courts: [{ id: "ng-ca", name: "Court of Appeal" }, { id: "ng-hc", name: "High Court" }] }];
  const first = {
    source_id: LAW, next_cursor: "more", courts: { "ng-ca": "Court of Appeal" }, matters: {}, forums,
    propositions: [{ proposition_id: "prp_1", state: "reviewed", locator: "para_4", pinpoint: "[4]", quote: "The first issue is resolved.",
      opinion: "majority", role: "holding", issue: "the first issue" }],
    findings: [citation(1, { treatments: [{ ...finding, id: "t1", treatment: "follows" }] }), citation(2)],
  };
  await changed(page, "**/site/v1/sources/" + LAW, (body) => ({ ...body, document_type: "judgment" }));
  let answer = "first";
  await page.route("**/case-law*", (route) => {
    const cursor = new URL(route.request().url()).searchParams.get("cursor");
    if (!cursor) return route.fulfill({ json: first });
    if (answer === "stale") return route.fulfill({ status: 409, json: { code: "stale_cursor" } });
    if (answer === "broken") return route.fulfill({ status: 503, json: {} });
    return route.fulfill({ json: { source_id: LAW, next_cursor: null, courts: {}, matters: {},
      findings: [citation(3, { unresolved: [{ ...finding, id: "u1", state: "contested", forum: null }] })] } });
  });
  const asked = [];
  await page.route("**/site/v1/propositions/**", (route) => {
    asked.push(new URL(route.request().url()).search);
    return route.fulfill({ json: { proposition_id: "prp_1", state: "reviewed", deciding_court: "Supreme Court", forum: "High Court",
      relation: "binding", applies: "unassessed", on: "2026-12-28" } });
  });
  await page.goto("/sources/" + LAW);

  const treated = page.locator('section[aria-labelledby="caselaw-treated"]');
  await expect(treated.getByRole("link", { name: "paragraph [3]" })).toHaveAttribute("href", `/sources/${OTHER}#para-3`);
  await expect(treated.getByRole("link", { name: "paragraph [4]" })).toHaveAttribute("href", "#para-4");
  await expect(treated).toContainText("Limited to Court of Appeal. Assessed 1 Jun 2026.");
  await expect(treated).not.toContainText("ng-ca");
  await expect(treated.locator("summary")).toHaveText("Not assessed: 1 citation so far");

  // The weight a passage has in a court: asked for one court, as two answers.
  await page.getByText("What weight does it have in a court?").click();
  await page.getByLabel("Court", { exact: true }).selectOption({ label: "High Court" });
  await expect(page.getByText("Decisions of Supreme Court bind High Court.")).toBeVisible();
  await expect(page.getByText("Not assessed: what weight this passage itself has there")).toBeVisible();
  expect(asked).toEqual(["?forum=ng-hc&forum_jurisdiction=ng"]);
  expect(new URL(page.url()).search).toBe("");

  // The rest of the list: a failure can be tried again, a changed list starts again, the end takes the focus.
  answer = "broken";
  await page.getByRole("button", { name: "Show more citations" }).click();
  await expect(treated.getByRole("status")).toHaveText("The rest of the list could not be loaded.");
  answer = "stale";
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(treated.getByRole("status")).toContainText("shown again from the start");
  answer = "next";
  await page.getByRole("button", { name: "Show more citations" }).click();
  await expect(treated).toContainText("reviewers disagree, so no conclusion is given");
  await expect(treated.getByRole("heading")).toBeFocused();
  await expect(page.getByRole("button", { name: "Show more citations" })).toHaveCount(0);
  expect(await named(page, browserName === "firefox" ? ["heading-order"] : ["heading-order", "label", "select-name", "link-in-text-block"])).toEqual([]);
  await page.setViewportSize({ width: 375, height: 800 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  if (process.env.SHOT) await treated.scrollIntoViewIfNeeded().then(() => page.screenshot({ path: process.env.SHOT, fullPage: true }));
});

test("the API reference shows how far each route and tool is supported", async ({ page }) => {
  await page.goto("/docs/api/get-propositions");
  const note = page.locator(".docs-callout", { hasText: "Preview." });
  await expect(note).toContainText("may change without the 180 days' notice");
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}/support-preview.png` });
  await note.getByRole("link", { name: "Support levels" }).click();
  await expect(page).toHaveURL(/compatibility#support-levels/);
  await expect(page.getByRole("heading", { name: "Support levels" })).toBeInViewport();

  await page.goto("/docs/api/search-text");
  await expect(page.getByText("Support level: Supported.")).toBeVisible();
  await page.goto("/docs/api");
  const row = page.getByRole("row", { name: /Get a proposition's authority in a court/ });
  await expect(row.getByRole("cell", { name: "Preview", exact: true })).toBeVisible();
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}/support-overview.png`, fullPage: true });
});

test.describe("later changes to words this Act put into another law", () => {
  const ACT = "rw-law-000-2099";
  const change = (id, more) => ({
    event_id: id, relation: "on_words_put_in", effect: "words_amended", affected: "s. 38", precision: "day",
    effective_from: "2099-02-06", texts: [], amending_citation: "Example Levies (Amendment) Act, 2099",
    amending_provision: "s. 7", amended_law: "The Example Levies Act, Cap. 12", put_in_by_provision: "art. 2",
    put_in_by_locator: "art_2", amending_words: "7. Section 38 is amended by inserting “serious”.", ...more,
  });
  const ITEMS = [
    change("e1"),
    change("e2", { effect: "substituted", affected: "s. 39A(2)", amending_provision: "s. 11", put_in_by_provision: "art. 3", put_in_by_locator: "art_3" }),
    change("e3", { effect: "inserted", affected: "s. 39A", inserted: ["s. 39A(2a)"], amending_provision: "s. 11", put_in_by_provision: "art. 3", put_in_by_locator: "art_3", amending_words: undefined }),
  ];
  const open = async (page, items) => {
    await changed(page, `**/site/v1/sources/${ACT}`, (body) => ({ ...body, year: 2098, changes_to_words_put_in: items.length }));
    await page.route(`**/site/v1/sources/${ACT}/legal-changes*`, (route) => route.fulfill({ json: { source_id: ACT, total: items.length, total_direct: items.filter((i) => i.relation === "direct").length, items, version_summaries: [] } }));
    await page.goto(`/sources/${ACT}`);
    return page.locator("#later-changes");
  };
  const wider = (page) => page.evaluate(() => document.documentElement.scrollWidth - innerWidth);

  test("are told of the other law, never of this Act's own sections @smoke", async ({ page }) => {
    const section = await open(page, ITEMS);
    await expect(section.getByRole("heading")).toHaveText("Later changes to words this Act put into the main law");
    await expect(section).toContainText("not to this Act. This Act's own text stays as published.");
    await expect(section.getByRole("row", { name: /s\. 38 art\. 2/ })).toContainText("Words amended by s. 7");
    await expect(section.getByRole("row", { name: /s\. 39A\(2\) art\. 3/ })).toContainText("Replaced by s. 11");
    await expect(section).toContainText("New subsection (2a) inserted by s. 11");
    await expect(section).toContainText("The main law, the Example Levies Act, Cap. 12, is not yet in OpenAlvary.");
    await expect(page.locator("#law-changes")).toHaveCount(0); // this Act's own words did not change
    await expect(page.locator(".changes-banner")).toContainText("As published in 2098. A later law changed some of the words this Act put into the main law.");
    await expect(page.locator("#article-2 .change-mark")).toHaveAccessibleName(/^Later changed in the main law: s\. 38: words amended by/);
    if (process.env.SHOT) { await section.screenshot({ path: process.env.SHOT + "-later.png" }); await page.screenshot({ path: process.env.SHOT + "-page.png" }); }
  });

  test("are reached and read by keyboard, and link the main law once it is public", async ({ page }) => {
    const section = await open(page, ITEMS.map((i) => ({ ...i, amended_work_id: "ng-foi-act-2011" })));
    await page.locator("#article-2 .change-mark").focus();
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/#later-changes$/);
    await section.locator("summary").first().focus();
    await page.keyboard.press("Enter");
    await expect(section.locator("blockquote").first()).toBeVisible();
    await expect(section.getByRole("link", { name: "Example Levies Act, Cap. 12" })).toHaveAttribute("href", "/sources/ng-foi-act-2011");
    const found = await new AxeBuilder({ page }).include("#later-changes").analyze();
    expect(found.violations).toEqual([]);
  });

  test("fit a phone, fifty of them, beside changes to the Act's own words", async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 812 });
    const own = { ...change("own"), relation: "direct", affected: "art. 2", affected_locators: ["art_2"] };
    const section = await open(page, [own, ...Array.from({ length: 50 }, (_, i) => change("n" + i, { affected: `s. ${i + 1}` }))]);
    await expect(section.locator("tbody tr:not(.law-changes-group):not(.law-changes-words)")).toHaveCount(10);
    if (process.env.SHOT) await section.screenshot({ path: process.env.SHOT + "-later-phone.png" });
    await section.getByRole("button", { name: "Show all 50" }).click();
    await expect(section.locator("tbody tr:not(.law-changes-group):not(.law-changes-words)")).toHaveCount(50);
    await expect(page.locator("#law-changes tbody tr:not(.law-changes-group):not(.law-changes-words)")).toHaveCount(1);
    await expect(page.locator("#article-2 .change-mark")).toHaveCount(2);
    expect(await wider(page)).toBeLessThanOrEqual(0);
  });
});
