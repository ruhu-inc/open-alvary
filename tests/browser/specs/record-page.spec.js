// The record page's text, on the local site (scripts/record_page_local.py): the built website and the
// website's real data path over three published texts: an invented Rwandan law in three languages with
// its structure, a longer one with a table, and a text with no structure. The page is sent one text at a
// time as reader-1 (/site/v1/sources/{id}/text). No key, no secret and no outside call.
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const SITE = `http://127.0.0.1:${Number(process.env.RECORD_PAGE_PORT || 8774)}`;
const LAW = "/sources/rw-law-000-2099";
const LONG = "/sources/rw-law-001-2099";
const PLAIN = "/sources/ng-foi-act-2011";

test.use({ baseURL: SITE });

// Nothing may leave this computer. Every request to another address is stopped and written down.
const guard = (page) =>
  page.route("**/*", (route) => {
    const url = route.request().url();
    if (url.startsWith(SITE) || url.startsWith("data:") || url.startsWith("blob:")) return route.continue();
    page.outside.push(url);
    return route.abort();
  });
test.beforeEach(async ({ page }) => {
  page.outside = [];
  await guard(page);
});
test.afterEach(async ({ page }) => {
  expect(page.outside).toEqual([]);
});

const text = (page) => page.locator(".pub-text");
const languages = (page) => page.getByRole("navigation", { name: "Language versions" });
const contents = (page) => page.getByRole("navigation", { name: "Contents" });
// What the record states about its languages (PRD-10), under the switch.
const stated = (page) => page.locator(".pub-reader .pub-language-statement");
const sideways = (page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

for (const input of ["pointer", "keyboard"]) {
  test.describe(`Catalogue with ${input}`, () => {
    const activate = (control) => input === "keyboard" ? control.press("Enter") : control.click();

    test("a zero-result country stays selected across reload and can be removed without losing the search", async ({ page }) => {
      await page.goto("/browse");
      const rwanda = page.getByRole("button", { name: /^Rwanda\s*2$/ });
      await activate(rwanda);
      await expect(rwanda).toHaveAttribute("aria-pressed", "true");
      const query = page.getByRole("textbox", { name: "Search the catalogue" });
      await query.fill("Investments and Securities Act");
      await query.press("Enter");
      const empty = page.getByRole("button", { name: /^Rwanda\s*0$/ });
      await expect(empty).toHaveAttribute("aria-pressed", "true");
      await page.reload();
      await expect(empty).toHaveAttribute("aria-pressed", "true");
      await expect(page.locator(".source-row")).toHaveCount(0);
      await activate(empty);
      await expect(page.locator(".source-row")).toHaveCount(2);
      await expect(query).toHaveValue("Investments and Securities Act");
      expect(new URL(page.url()).searchParams.has("jurisdiction")).toBe(false);
    });

    test("the language filter opens the matching edition and distinguishes it from the record language", async ({ page }) => {
      await page.goto("/browse");
      await activate(page.getByRole("button", { name: /^French\s*1$/ }));
      await expect(page.locator(".source-row")).toHaveCount(1);
      await activate(page.getByRole("heading", { name: /governing an invented register/ }).getByRole("link"));
      await expect(page).toHaveURL(SITE + LAW + "?lang=fr");
      const info = page.locator(".info-panel").filter({ hasText: "About this record" });
      await expect(info.locator("dt", { hasText: "Record language" }).locator("+ dd")).toHaveText("Kinyarwanda");
      const current = info.locator("dt", { hasText: "Text language" }).locator("+ dd");
      await expect(current).toHaveText("Français");
      await activate(languages(page).getByRole("link", { name: "English" }));
      await expect(current).toHaveText("English");
    });
  });
}

/** The record's texts as the data path serves them one at a time, by language: what the page is compared with. */
async function served(page, source) {
  const first = await (await page.request.get(`/site/v1${source}/text`)).json();
  const texts = {};
  for (const listed of first.texts) {
    const answer = await page.request.get(`/site/v1${source}/text?version=${listed.id}`);
    expect(answer.ok()).toBe(true);
    const body = await answer.json();
    texts[listed.language] = { ...body.text, canonical_text: body.canonical_text };
  }
  return texts;
}

/** Answers the page's next requests for a text as the data path would refuse them. */
const refuse = (page, status, code, headers = {}) =>
  page.route(/\/site\/v1\/sources\/[^/]+\/text/, (route) =>
    route.fulfill({
      status,
      contentType: "application/problem+json",
      headers,
      body: JSON.stringify({ status, code, title: "Request refused", detail: "x", retryable: status !== 413 }),
    }),
  );
const problem = (page) => page.locator(".pub-problem");

/** How far below the top of the window an element starts. */
const top = (locator) => locator.evaluate((element) => Math.round(element.getBoundingClientRect().top));

test.describe("a published law in three languages", () => {
  test("opens in the record's own language, and the switch changes the text, its hash and the contents @smoke", async ({ page }) => {
    const versions = await served(page, LAW);
    await page.goto(LAW);

    // By language name, not by version identifier; the record's own language, not the first served.
    await expect(languages(page).getByRole("link")).toHaveText(["English", "Français", "Ikinyarwanda"]);
    await expect(languages(page).locator("[aria-current]")).toHaveText("Ikinyarwanda");
    await expect(text(page)).toHaveAttribute("lang", "rw");
    await expect(page.locator(".pub-reader")).not.toContainText("ver-rw-law");
    await expect(page.locator(".pub-reader .hash")).toHaveText("SHA-256 " + versions.rw.content_hash);
    await expect(page.locator(".pub-reader .badge")).toHaveText("Open full text");
    await expect(page.locator(".pub-reader .copy-note")).toContainText("official copy");

    // Every character of the published text is on the page once, in order.
    expect(await text(page).evaluate((element) => element.textContent)).toBe(versions.rw.canonical_text);

    await languages(page).getByRole("link", { name: "Français" }).click();
    await expect(languages(page).locator("[aria-current]")).toHaveText("Français");
    await expect(text(page)).toHaveAttribute("lang", "fr");
    await expect(page).toHaveURL(/\?lang=fr$/);
    await expect(page.locator(".pub-reader .hash")).toHaveText("SHA-256 " + versions.fr.content_hash);
    expect(await text(page).evaluate((element) => element.textContent)).toBe(versions.fr.canonical_text);
    await expect(contents(page).getByRole("link").first()).toHaveText("CHAPITRE PREMIER: DISPOSITIONS GÉNÉRALES");
  });

  test("says under the switch what the record states about its languages, the same whichever text is open @smoke", async ({ page }) => {
    const words =
      "Where the language versions differ, the Ikinyarwanda version prevails (Article 4). " +
      "The Ikinyarwanda version is the authoritative text. " +
      "The English and Français versions are official translations.";
    // Opened in English by a link: the page does not call the text it opens the one that prevails.
    await page.goto(LAW + "?lang=en");
    await expect(languages(page).locator("[aria-current]")).toHaveText("English");
    await expect(stated(page)).toHaveText(words);
    // Between the switch and the text.
    expect(await top(stated(page))).toBeGreaterThan(await top(languages(page)));
    expect(await top(stated(page))).toBeLessThan(await top(text(page)));
    // The record's statement, not the open text's: it stays as it is through every switch.
    for (const language of ["Français", "Ikinyarwanda", "English"]) {
      await languages(page).getByRole("link", { name: language }).click();
      await expect(languages(page).locator("[aria-current]")).toHaveText(language);
      await expect(stated(page)).toHaveText(words);
    }
    // Opened with nothing asked for, in the record's own language: the same words again.
    await page.goto(LAW);
    await expect(languages(page).locator("[aria-current]")).toHaveText("Ikinyarwanda");
    await expect(stated(page)).toHaveText(words);
    // On a phone it wraps under the switch and nothing scrolls sideways.
    await page.setViewportSize({ width: 375, height: 740 });
    await expect(stated(page)).toBeVisible();
    expect(await sideways(page)).toBeLessThanOrEqual(0);
  });

  test("is fetched one text at a time: the switch fetches the next, once @smoke", async ({ page }) => {
    const versions = await served(page, LAW);
    const fetched = [];
    page.on("request", (request) => {
      const url = new URL(request.url());
      if (!/\/site\/v1\/sources\/[^/]+\/(text|versions)$/.test(url.pathname)) return;
      fetched.push(url.pathname + url.search);
      // The page sends nothing extra with it.
      expect(request.headers()["x-text-switch"]).toBeUndefined();
    });
    const data = "/site/v1" + LAW + "/text";
    await page.goto(LAW);
    await expect(text(page)).toHaveAttribute("lang", "rw");
    // The server chose the text; the page never asks for all of them.
    expect(fetched).toEqual([data]);
    const [first] = await Promise.all([
      page.waitForResponse((answer) => answer.url().includes("/text?version=")),
      languages(page).getByRole("link", { name: "Français" }).click(),
    ]);
    const answer = await first.json();
    expect([answer.schema, answer.text.language, answer.matched, answer.missed]).toEqual(["reader-1", "fr", "version", []]);
    expect(answer.texts.map((listed) => listed.language)).toEqual(["en", "fr", "rw"]);
    // Nodes in document order, with no parents and no hashes: only what the page lays the text out from.
    expect(answer.nodes.length).toBeGreaterThan(5);
    expect(answer.nodes.every((node) => !("parent_id" in node) && !("span_hash" in node) && !("version_id" in node))).toBe(true);
    await expect(text(page)).toHaveAttribute("lang", "fr");
    expect(fetched).toEqual([data, `${data}?version=${versions.fr.id}`]);

    // A text already read is not fetched again.
    await languages(page).getByRole("link", { name: "Ikinyarwanda" }).click();
    await expect(text(page)).toHaveAttribute("lang", "rw");
    await expect(page).toHaveURL(/\?lang=rw$/);
    expect(await text(page).evaluate((element) => element.textContent)).toBe(versions.rw.canonical_text);
    expect(fetched).toHaveLength(2);

    // A link that names a language asks for that one alone.
    await page.goto(LAW + "?lang=fr");
    await expect(text(page)).toHaveAttribute("lang", "fr");
    expect(fetched.slice(2)).toEqual([data + "?language=fr"]);
  });

  test("a link to a text the record does not have opens another, says so, and corrects its address @smoke", async ({ page }) => {
    const versions = await served(page, LAW);
    const line = page.locator(".pub-missed");
    // A language the site has a name for; one it has not; and something that is no language at all.
    for (const [asked, said] of [
      ["?lang=pt#article-2", "This record has no Português text. Showing the Ikinyarwanda text."],
      ["?lang=zz", "This record has no text in that language. Showing the Ikinyarwanda text."],
      ["?lang=a%20b", "This record has no text in that language. Showing the Ikinyarwanda text."],
      ["?version=ver-gone&lang=fr#article-2", "The text this link names is not here. Showing the Français text."],
      ["?version=ver-gone&lang=pt", "The text this link names is not here. Showing the Ikinyarwanda text."],
    ]) {
      await page.goto(LAW + asked);
      await expect(line).toHaveText(said);
      const shown = said.includes("Français") ? "fr" : "rw";
      await expect(text(page)).toHaveAttribute("lang", shown);
      // The address names the text shown, and the anchor, which belonged to another text, is gone.
      await expect(page).toHaveURL(new RegExp(`${LAW}\\?lang=${shown}$`));
      expect(await text(page).evaluate((element) => element.textContent)).toBe(versions[shown].canonical_text);
    }
    // The line belongs to the link: it goes with the first choice, and does not come back.
    await languages(page).getByRole("link", { name: "English" }).click();
    await expect(text(page)).toHaveAttribute("lang", "en");
    await expect(line).toHaveCount(0);
    await languages(page).getByRole("link", { name: "Ikinyarwanda" }).click();
    await expect(text(page)).toHaveAttribute("lang", "rw");
    await expect(line).toHaveCount(0);

    // A version that is found settles it. The address named another language: corrected without a
    // word, and the anchor, which belongs to the text found, is kept.
    await page.setViewportSize({ width: 1280, height: 420 });
    await page.goto(`${LAW}?lang=fr&version=${versions.en.id}#article-3`);
    await expect(text(page)).toHaveAttribute("lang", "en");
    await expect(line).toHaveCount(0);
    await expect(page).toHaveURL(new RegExp(`${LAW}\\?lang=en#article-3$`));
    await expect(page.locator("#article-3")).toBeInViewport();
  });

  test("says why there is no text, by the refusal's code, and lets the reader try again", async ({ page }) => {
    // Too large for one answer: the official copy, and nothing promised.
    await refuse(page, 413, "result_too_large");
    await page.goto(LAW);
    await expect(problem(page)).toHaveText("This text is too large to show on this page. Read the official copy.");
    await expect(problem(page).getByRole("link", { name: "official copy" })).toHaveAttribute("href", /^https?:/);
    await expect(page.locator(".pub-text")).toHaveCount(0);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible(); // the record itself is shown

    // Busy, by any of its codes: a line and a control, and the control fetches the text.
    for (const [status, code] of [[429, "rate_limited"], [503, "capacity_exhausted"], [503, "temporarily_unavailable"]]) {
      await page.unrouteAll({ behavior: "wait" });
      await guard(page);
      await refuse(page, status, code, { "Retry-After": "7" });
      await page.goto(LAW);
      await expect(problem(page)).toContainText("The text cannot be sent right now. Please try again shortly.");
      await expect(problem(page)).not.toContainText(String(status));
      await page.unrouteAll({ behavior: "wait" });
      await guard(page);
      await problem(page).getByRole("button", { name: "Try again" }).click();
      await expect(text(page)).toHaveAttribute("lang", "rw");
      await expect(problem(page)).toHaveCount(0);
    }

    // Anything else on first load, or no answer at all.
    await page.route(/\/site\/v1\/sources\/[^/]+\/text/, (route) => route.abort());
    await page.goto(LAW);
    await expect(problem(page)).toContainText("This text could not be loaded. Please try again.");
    await page.unrouteAll({ behavior: "wait" });
    await guard(page);
    await problem(page).getByRole("button", { name: "Try again" }).click();
    await expect(text(page)).toHaveAttribute("lang", "rw");
  });

  test("a page older than the data path says so, and a record that goes takes its text with it", async ({ page }) => {
    // The data path speaks a contract this page does not know: no guess at the text.
    await page.route(/\/site\/v1\/sources\/[^/]+\/text/, async (route) => {
      const answer = await route.fetch();
      await route.fulfill({ response: answer, json: { ...(await answer.json()), schema: "reader-2" } });
    });
    await page.goto(LAW);
    await expect(problem(page)).toContainText("This page is out of date.");
    await expect(problem(page).getByRole("button", { name: "Reload" })).toBeVisible();
    await expect(page.locator(".pub-text")).toHaveCount(0);
    await page.unrouteAll({ behavior: "wait" });
    await guard(page);

    // The record is withdrawn between opening one language and asking for another.
    await page.goto(LAW);
    await expect(text(page)).toHaveAttribute("lang", "rw");
    await page.route(/\/text\?version=/, (route) =>
      route.fulfill({
        status: 404,
        contentType: "application/problem+json",
        body: JSON.stringify({ status: 404, code: "unavailable", title: "Not available", detail: "x" }),
      }),
    );
    await languages(page).getByRole("link", { name: "Français" }).click();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("There is no record at this address.");
    await expect(page.locator(".pub-text")).toHaveCount(0);
  });

  test("a text that cannot be fetched leaves the one being read, and says so", async ({ page }) => {
    const versions = await served(page, LAW);
    await page.goto(LAW);
    await expect(text(page)).toHaveAttribute("lang", "rw");
    let refuse = true;
    await page.route(/\/text\?version=/, (route) => (refuse ? route.abort() : route.continue()));
    const french = languages(page).getByRole("link", { name: "Français" });
    await french.click();
    await expect(languages(page).getByRole("alert")).toHaveText("That text could not be loaded. Please try again.");
    await expect(languages(page).locator("[aria-current]")).toHaveText("Ikinyarwanda");
    expect(await text(page).evaluate((element) => element.textContent)).toBe(versions.rw.canonical_text);
    await expect(page).toHaveURL(new RegExp(LAW + "$"));

    refuse = false;
    await french.click();
    await expect(text(page)).toHaveAttribute("lang", "fr");
    await expect(languages(page).getByRole("alert")).toHaveCount(0);
    await expect(page).toHaveURL(/\?lang=fr$/);
  });

  test("sets chapters, divisions and articles as headings and the rest as paragraphs", async ({ page }) => {
    await page.goto(LAW + "?lang=en");
    await expect(text(page).getByRole("heading")).toHaveText([
      "TABLE OF CONTENTS",
      "CHAPTER ONE: GENERAL PROVISIONS",
      "Article One: Purpose of this Law",
      "Article 2: Definition of terms",
      "CHAPTER II: THE REGISTER",
      "Section One: Keeping the register",
      "Article 3: Entries in the register",
      "Article 4: Commencement",
    ]);
    await expect(page.locator("#article-2")).toHaveText("Article 2: Definition of terms");
    await expect(page.locator("#article-2 + p")).toHaveText(
      "In this Law, the following terms have the following meanings:",
    );
    // The text is read in its own size and colour, not the site's small grey paragraphs.
    const paragraph = page.locator("#article-2 + p");
    expect(await paragraph.evaluate((element) => getComputedStyle(element).fontSize)).toBe("17px");
    expect(await paragraph.evaluate((element) => getComputedStyle(element).color)).toBe("rgb(26, 26, 26)");
  });

  test("lists the parts and articles once, and each link goes to its article and moves the focus there @smoke", async ({ page }) => {
    await page.goto(LAW + "?lang=en");
    await expect(contents(page).getByRole("link")).toHaveText([
      "CHAPTER ONE: GENERAL PROVISIONS",
      "Article One: Purpose of this Law",
      "Article 2: Definition of terms",
      "CHAPTER II: THE REGISTER",
      "Section One: Keeping the register",
      "Article 3: Entries in the register",
      "Article 4: Commencement",
    ]);
    // The law's own printed table of contents stays in the text, set apart, with no anchors of its own.
    const printed = page.getByRole("group", { name: "Table of contents as printed" });
    await expect(printed).toContainText("Article 3: Entries in the register");
    await expect(printed.locator("[id]")).toHaveCount(0);

    // A short window, so that going to an article has to move the page.
    await page.setViewportSize({ width: 1280, height: 420 });
    await contents(page).getByRole("link", { name: "Article 2: Definition of terms" }).click();
    const article = page.locator("#article-2");
    await expect(article).toBeFocused();
    await expect(article).toHaveText("Article 2: Definition of terms");
    await expect(article).toBeInViewport();
    await expect(page).toHaveURL(/\?lang=en#article-2$/);

    // From the keyboard too, and the place it lands on shows where it is.
    const last = contents(page).getByRole("link", { name: "Article 4: Commencement" });
    await last.focus();
    await page.keyboard.press("Enter");
    await expect(page.locator("#article-4")).toBeFocused();
    await expect(page.locator("#article-4")).toHaveText("Article 4: Commencement");
    await expect(page.locator("#article-4")).toBeInViewport();
    expect(await page.locator("#article-4").evaluate((element) => getComputedStyle(element).outlineStyle)).not.toBe("none");
  });

  test("a link to an article opens at it, in the language it names", async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 420 });
    await page.goto(LAW + "?lang=fr#article-3");
    await expect(text(page)).toHaveAttribute("lang", "fr");
    await expect(page.locator("#article-3")).toHaveText("Article 3: Inscriptions au registre");
    await expect(page.locator("#article-3")).toBeInViewport();
  });

  test("a link to a paragraph opens at it, and one to a part the text lacks says so and opens the part around it", async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 420 });
    // The invented law numbers no paragraphs: article 3's words are sent as one, as a Nigerian Act's are.
    await page.route(/\/site\/v1\/sources\/[^/]+\/text/, async (route) => {
      const response = await route.fetch(), body = await response.json();
      const at = body.nodes.findIndex((n) => n.locator === "art_3"), article = body.nodes[at];
      const words = Buffer.from(body.canonical_text).subarray(article.start_byte, article.end_byte).toString();
      const start = article.start_byte + Buffer.byteLength(words.slice(0, words.indexOf("\n\n") + 2));
      body.nodes.splice(at + 1, 0, { kind: "paragraph", locator: "art_3__para_a", start_byte: start, end_byte: article.end_byte, depth: 1 });
      await route.fulfill({ response, json: body });
    });
    const missing = page.getByText("This text has no part called");
    await page.goto(LAW + "?lang=fr#article-3-para-a");
    await expect(text(page).locator("p", { has: page.locator("#article-3-para-a") })).toBeInViewport();
    await expect(missing).toHaveCount(0);
    await page.goto(LAW + "?lang=fr#article-3-para-z");
    await page.reload();
    await expect(missing).toHaveText("This text has no part called “article-3-para-z”. The part around it is open: article-3.");
    await expect(page.locator("#article-3")).toBeInViewport();
    await page.evaluate(() => { location.hash = "#article-99"; });
    await expect(missing).toHaveText("This text has no part called “article-99”. It opens at its top.");
    await contents(page).getByRole("link", { name: /Article 2:/ }).press("Enter");
    await expect(missing).toHaveCount(0);
  });

  test("language switches keep the shared Contents heading in view, including a cached text", async ({ page }) => {
    await page.goto(LAW + "?lang=en");
    await contents(page).getByRole("link", { name: /Article 3:/ }).press("Enter");
    for (const [language, code] of [["Français", "fr"], ["Ikinyarwanda", "rw"], ["English", "en"]]) {
      await languages(page).getByRole("link", { name: language }).press("Enter");
      await expect(text(page)).toHaveAttribute("lang", code);
      await expect(page).toHaveURL(LAW + "?lang=" + code + "#article-3");
      await expect(page.locator("#article-3")).toBeFocused();
      await expect(page.locator("#article-3")).toBeInViewport();
    }
  });

  test("a language without the selected heading drops the old anchor", async ({ page }) => {
    await page.goto(LAW + "?lang=en#article-3");
    await expect(page.locator("#article-3")).toBeInViewport();
    await page.route(/\/text\?version=/, async (route) => {
      const response = await route.fetch();
      await route.fulfill({ response, json: { ...await response.json(), nodes: [] } });
    });
    await languages(page).getByRole("link", { name: "Français" }).press("Enter");
    await expect(page.locator("pre.legal-text")).toHaveAttribute("lang", "fr");
    await expect(page.locator("#article-3")).toHaveCount(0);
    await expect(page).toHaveURL(LAW + "?lang=fr");
  });

  test("the provision choices use each printed article label once", async ({ page }) => {
    await page.goto(LAW + "?lang=en");
    const panel = page.locator(".provision-tools");
    await panel.locator("summary").press("Enter");
    await expect(panel.locator("option")).toHaveText([
      "Choose a provision",
      "Article One Purpose of this Law",
      "Article 2 Definition of terms",
      "Article 3 Entries in the register",
      "Article 4 Commencement",
    ]);
    await panel.locator("select").selectOption({ label: "Article 3 Entries in the register" });
    await panel.getByText("Check source", { exact: true }).press("Enter");
    await expect(panel.locator(".checked-provision")).toContainText("Article 3");
    await page.goto(await panel.locator("a").getAttribute("href"));
    await expect(page.locator("#article-3")).toBeInViewport();
    await languages(page).getByRole("link", { name: "Ikinyarwanda" }).press("Enter");
    await expect(panel.locator("option").nth(3)).toHaveText("Ingingo ya 3 Ibyandikwa mu gitabo");
    await expect(page).toHaveURL(LAW + "?lang=rw#article-3");
    await expect(panel.locator(".checked-provision")).toHaveCount(0);
  });

  test("a phone reader can return to the long Contents without adding a history entry", async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 760 });
    await page.goto("/browse");
    await page.goto(LONG);
    const toggle = contents(page).getByRole("button", { name: "Contents", exact: true });
    await toggle.press("Enter");
    await contents(page).getByRole("link", { name: /^Article 2:/ }).press("Enter");
    const article = page.locator("#article-2");
    await expect(article).toBeInViewport();
    await expect(article).toBeFocused();
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await expect(toggle).toBeInViewport();
    const panel = await contents(page).boundingBox();
    expect(await top(article)).toBeGreaterThan(panel.y + panel.height);
    await toggle.press("Enter");
    await expect(toggle).toHaveAttribute("aria-expanded", "true");
    await expect(contents(page).getByRole("link")).toHaveCount(14);
    await expect(contents(page).getByRole("link", { name: /^Article 2:/ })).toBeInViewport();
    await expect(page).toHaveURL(/#article-2$/);
    await page.goBack();
    await expect(page).toHaveURL("/browse");
  });

  test("on a phone the Contents comes before the text, closed, and nothing scrolls sideways @smoke", async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 740 });
    await page.goto(LAW + "?lang=en");
    const toggle = contents(page).getByRole("button", { name: "Contents" });
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await expect(contents(page).getByRole("link")).toHaveCount(0);
    expect(await top(contents(page))).toBeLessThan(await top(page.locator(".pub-reader")));

    await toggle.click();
    await expect(toggle).toHaveAttribute("aria-expanded", "true");
    await expect(contents(page).getByRole("link")).toHaveCount(7);
    await contents(page).getByRole("link", { name: "Article 3: Entries in the register" }).click();
    await expect(page.locator("#article-3")).toBeFocused();
    await expect(page.locator("#article-3")).toBeInViewport();

    for (const language of ["English", "Français", "Ikinyarwanda"]) {
      await languages(page).getByRole("link", { name: language }).click();
      await expect(languages(page).locator("[aria-current]")).toHaveText(language);
      await expect(stated(page)).toBeVisible();
      expect(await sideways(page), language).toBeLessThanOrEqual(0);
    }
  });

  test("the text and its Contents have no serious accessibility problem", async ({ page }) => {
    // The law in three languages, and the longer one with its folded table of contents and its table.
    for (const [address, entries] of [[LAW + "?lang=en", 7], [LONG, 14]]) {
      await page.goto(address);
      await expect(contents(page).getByRole("link")).toHaveCount(entries);
      const results = await new AxeBuilder({ page }).include(".pub-reader").include(".pub-contents").analyze();
      const serious = results.violations
        .filter((violation) => ["serious", "critical"].includes(violation.impact))
        .map((violation) => `${violation.id}: ${violation.nodes.map((node) => node.target.join(" ")).join(" | ")}`);
      expect(serious, address).toEqual([]);
    }
  });
});

test.describe("a longer law in one language", () => {
  test("folds its long printed table of contents under its own heading, and opens it when asked @smoke", async ({ page }) => {
    const versions = await served(page, LONG);
    await page.goto(LONG);
    // One text: nothing to switch between.
    await expect(languages(page)).toHaveCount(0);
    await expect(contents(page).getByRole("link")).toHaveCount(14);
    // What its record states is said all the same, where the switch would be: the version that
    // prevails is one this record has no text of, and the English text it opens is not called it.
    await expect(text(page)).toHaveAttribute("lang", "en");
    await expect(stated(page)).toHaveText(
      "Where the language versions differ, the Ikinyarwanda version prevails (Article 14). " +
        "This record has no Ikinyarwanda text.",
    );
    expect(await top(stated(page))).toBeGreaterThan(await top(page.locator(".pub-reader .copy-note")));
    expect(await top(stated(page))).toBeLessThan(await top(text(page)));

    const printed = page.locator("details.pub-printed-contents");
    const summary = printed.locator("summary");
    await expect(summary).toHaveText("TABLE OF CONTENTS");
    await expect(summary).toHaveAttribute("data-note", "as printed, 14 lines");
    const line = printed.getByText("Article 9: Matter 9", { exact: true });
    await expect(line).toBeHidden();
    // The first article is close under it: the folded list does not push the text away.
    expect((await top(page.locator("#article-1"))) - (await top(summary))).toBeLessThan(140);
    // Folded or not, the text on the page is the published text.
    const whole = versions.en.canonical_text.replace(/[\t\n]/g, "");
    expect((await text(page).evaluate((element) => element.textContent)).replace(/\n/g, "")).toBe(whole);

    await summary.focus();
    await page.keyboard.press("Enter");
    await expect(line).toBeVisible();
    await expect(printed.locator("[id]")).toHaveCount(0);
  });

  test("shows a table inside an article as a table", async ({ page }) => {
    await page.goto(LONG);
    const table = text(page).getByRole("table");
    await expect(table).toHaveCount(1);
    await expect(table.getByRole("row")).toHaveCount(3);
    await expect(table.getByRole("row").nth(1).getByRole("cell")).toHaveText(["310", "Filing number"]);
    // It sits in article 2, between that article's words and article 3.
    await expect(page.locator("#article-2 + p")).toHaveText("Matter 2 is governed by this invented article.");
    expect(await top(table)).toBeLessThan(await top(page.locator("#article-3")));
    expect(await top(table)).toBeGreaterThan(await top(page.locator("#article-2")));
  });
});

test.describe("a published text with no structure", () => {
  test("is shown as plain text, with its hash, no Contents and no switch", async ({ page }) => {
    const versions = await served(page, PLAIN);
    await page.goto(PLAIN);
    const plain = page.locator(".pub-reader pre.legal-text");
    await expect(plain).toBeVisible();
    expect(await plain.evaluate((element) => element.textContent)).toBe(versions.en.canonical_text);
    await expect(page.locator(".pub-reader .hash")).toHaveText("SHA-256 " + versions.en.content_hash);
    await expect(page.locator(".pub-reader .badge")).toHaveText("Open full text");
    await expect(contents(page)).toHaveCount(0);
    await expect(languages(page)).toHaveCount(0);
    await expect(page.locator(".pub-text")).toHaveCount(0);
    // Its record states nothing about its languages, and the page says nothing: no line, no space.
    await expect(stated(page)).toHaveCount(0);
    await expect(page.locator(".pub-reader")).not.toContainText("language versions");
  });
});

test.describe("a record with nothing to read", () => {
  test("says the status of a record with no public text, and that there is no record at an address that has none", async ({ page }) => {
    const listed = await (await page.request.get("/site/v1/sources?access=metadata")).json();
    const answer = await (await page.request.get(`/site/v1/sources/${listed.items[0].id}/text`)).json();
    expect([answer.schema, answer.text, answer.missed]).toEqual(["reader-1", null, null]);
    // Asked for a language too: there is no text to show another of, so no line.
    await page.goto(`/sources/${listed.items[0].id}?lang=fr`);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(page.locator(".pub-reader, .pub-problem, .pub-missed")).toHaveCount(0);
    await expect(page.locator(".record-main")).toContainText(/text/i);

    await page.goto("/sources/no-such-record");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("There is no record at this address.");
    await expect(page.locator(".pub-reader, .pub-problem")).toHaveCount(0);
  });
});

test("a copied provision names the edition and refuses stale or substituted links", async ({page,context,browserName})=>{
  if(browserName==="chromium") await context.grantPermissions(["clipboard-read","clipboard-write"],{origin:SITE});
  await page.goto(LAW);
  const panel=page.locator(".provision-tools");
  await panel.locator("summary").click();
  await panel.locator("select").selectOption({index:1});
  await expect(panel.locator("input")).toHaveCount(0); // no public date field before the dated-wording decision
  await panel.getByText("Check source",{exact:true}).click();
  await expect(panel.locator(".checked-provision")).toContainText("Source wording. Check for later changes.");
  const url=await panel.locator("a").getAttribute("href");
  const pinned=new URL(url);
  expect(pinned.searchParams.get("version")).toBeTruthy();
  expect(pinned.searchParams.get("pin")).toBeTruthy();
  if(browserName==="chromium"){
    await panel.getByText("Copy provision",{exact:true}).click();
    await expect(panel.getByRole("status")).toContainText("copied");
    expect(await page.evaluate(()=>navigator.clipboard.readText())).toContain(url);
    const excerpt=await panel.locator(".provision-wording").evaluate(el=>{
      const range=document.createRange();
      range.setStart(el.firstChild,0);
      range.setEnd(el.firstChild,8);
      window.getSelection().removeAllRanges();
      window.getSelection().addRange(range);
      return range.toString();
    });
    await panel.getByText("Copy selected excerpt with source").click();
    await expect(panel.getByRole("status")).toContainText("Excerpt and source copied");
    const copy=await page.evaluate(()=>navigator.clipboard.readText());
    expect(copy).toContain("Excerpt. The link opens the whole provision.\n"+excerpt+"\n");
    expect(copy).toContain(url);
  }
  const dated=new URL(url);
  dated.searchParams.set("on","9999-12-31"); // a date in a link is ignored
  await page.goto(dated.href);
  await expect(page.getByText(/date in this link could not be checked/)).toBeVisible();
  await page.reload();
  await expect(panel.locator("select")).toHaveValue(pinned.searchParams.get("pin"));
  await page.route("**/passage?*",r=>r.fulfill({status:404,body:"{}"}));
  await panel.getByText("Copy provision",{exact:true}).click();
  await expect(panel.getByRole("status")).toContainText("Unable to verify");
  await expect(panel.locator(".checked-provision")).toHaveCount(0);
  pinned.searchParams.set("version","ver-missing");
  await page.goto(pinned.href);
  await expect(page.getByRole("heading",{level:1})).toHaveText("This edition or provision is unavailable.");
  await expect(page.locator(".pub-text")).toHaveCount(0);
  await expect(page.locator(".provision-tools")).toHaveCount(0);
});

test("sharing and printing use the checked source and say to check for later changes", async ({page,browserName})=>{
  await page.addInitScript(()=>{
    Object.defineProperty(navigator,"share",{value:async data=>{window.shared=data;}});
    window.print=()=>{window.printed=document.querySelector(".print-provision")?.textContent;};
  });
  await page.goto(LAW);
  const panel=page.locator(".provision-tools");
  await panel.locator("summary").click();
  await panel.locator("select").selectOption({index:1});
  await panel.getByText("Check source",{exact:true}).click();
  const incoming=new URL(await panel.locator("a").getAttribute("href"));
  incoming.searchParams.set("on","2020-01-01");
  incoming.searchParams.set("as_of","2020-01-01");
  await page.goto(incoming.href);
  await page.reload();
  await expect(panel.locator("input")).toHaveCount(0);
  await panel.getByText("Share provision",{exact:true}).click();
  await expect(panel.getByRole("status")).toContainText("Review the checked source");
  expect(await page.evaluate(()=>window.shared)).toBeUndefined();
  await expect(panel.locator(".checked-provision")).toContainText("Jurisdiction: Rwanda");
  await panel.getByText("Share provision",{exact:true}).click();
  await expect.poll(()=>page.evaluate(()=>window.shared?.text)).toContain("Source wording. Check for later changes.");
  const shared=await page.evaluate(()=>window.shared);
  expect(new URL(shared.url).searchParams.has("on")).toBe(false);
  expect(new URL(shared.url).searchParams.has("as_of")).toBe(false);
  expect(shared.text).not.toContain("Changes checked for");
  await panel.getByText("Print with source",{exact:true}).click();
  await expect.poll(()=>page.evaluate(()=>window.printed)).toBe(shared.text+"\n"+shared.url);
  await page.emulateMedia({media:"print"});
  await expect(page.locator(".print-provision")).toBeVisible();
  await expect(panel).toBeHidden();
  if(browserName==="chromium"){
    const pdf=await page.pdf({format:"A4",path:process.env.OA_TEST_PDF});
    expect(pdf.length).toBeGreaterThan(1500);
  }
  await page.evaluate(()=>window.dispatchEvent(new Event("afterprint")));
  await page.emulateMedia({media:"screen"});
  await expect(page.locator(".print-provision")).toHaveCount(0);
  await page.route("**/passage?*",r=>r.fulfill({status:404,body:"{}"}));
  await page.evaluate(()=>{window.shared=null;window.printed=null;});
  for(const name of ["Share provision","Print with source"]){
    await panel.getByText(name,{exact:true}).click();
    await expect(panel.getByRole("status")).toContainText("Unable to verify");
    await expect(panel.locator(".checked-provision")).toHaveCount(0);
    expect(await page.evaluate(()=>[window.shared,window.printed])).toEqual([null,null]);
  }
});

test("a changed qualification requires another look before sharing", async ({page})=>{
  await page.addInitScript(()=>Object.defineProperty(navigator,"share",{value:async data=>{window.shared=data;}}));
  await page.goto(LAW);
  const panel=page.locator(".provision-tools");
  await panel.locator("summary").click();
  await panel.locator("select").selectOption({index:1});
  await panel.getByText("Check source",{exact:true}).click();
  await expect(panel.locator(".checked-provision")).toBeVisible();
  await page.route("**/passage?*",async route=>{
    const response=await route.fetch();
    const source=await response.json();
    await route.fulfill({response,json:{...source,warnings:["New evidence requires review."],context_hash:"f".repeat(64)}});
  });
  await panel.getByText("Share provision",{exact:true}).click();
  await expect(panel.getByRole("status")).toContainText("information changed");
  await expect(panel.locator(".checked-provision")).toContainText("New evidence");
  expect(await page.evaluate(()=>window.shared)).toBeUndefined();
  await panel.getByText("Share provision",{exact:true}).click();
  await expect.poll(()=>page.evaluate(()=>window.shared?.text)).toContain("New evidence");
});

test("contents navigation clears a previous quote pin and its preview, including the copied href", async ({page})=>{
  await page.goto(LAW + "?lang=en");
  const panel=page.locator(".provision-tools");
  await panel.locator("summary").click();
  await panel.locator("select").selectOption({index:1});
  await panel.getByText("Check source",{exact:true}).click();
  const url=await panel.locator("a").getAttribute("href");
  await page.goto(url);
  await panel.getByText("Check source",{exact:true}).click();
  await expect(panel.locator(".checked-provision")).toBeVisible();
  const link=contents(page).getByRole("link",{name:"Article 3: Entries in the register"});
  expect(await link.getAttribute("href")).not.toContain("pin=");
  await link.click();
  await expect(page).toHaveURL(/#article-3$/);
  expect(new URL(page.url()).searchParams.has("pin")).toBe(false);
  await expect(panel.locator(".checked-provision")).toHaveCount(0);
  await page.reload();
  await expect(page.locator("#article-3")).toBeVisible();
  const bad=new URL(url);
  bad.searchParams.append("lang","en");
  bad.searchParams.append("lang","fr");
  await page.goto(bad.href);
  await expect(page.getByRole("heading",{level:1})).toHaveText("This edition or provision is unavailable.");
});

test("an unavailable date leaves a working link to the same record", async ({page})=>{
  await page.goto(LAW+"?lang=en&on=2025-06-30");
  await expect(page.getByRole("heading",{level:1})).toHaveText("The requested reading is unavailable for this date.");
  await expect(text(page)).toHaveCount(0);
  await page.getByRole("link",{name:"Open the record"}).click();
  await expect(text(page)).toBeVisible();
  await page.goBack();
  await expect(page.getByRole("heading",{level:1})).toHaveText("The requested reading is unavailable for this date.");
  await expect(text(page)).toHaveCount(0);
});

test("a dated preview copies its warning and rejects a changed review", async ({page,context,browserName}) => {
  const day="2025-08-01";
  const warning="No consolidated wording has been verified for 1 August 2025. This quotation is from the original enactment.";
  let broken=false;
  let datedContext;
  if(browserName==="chromium") await context.grantPermissions(["clipboard-read","clipboard-write"],{origin:SITE});
  // Exercise an opt-in response only. Normal reader tests require the capability to be absent.
  await page.route(/\/site\/v1\/sources\/[^/]+\/text(\?|$)/, async route=>{
    const url=new URL(route.request().url());
    const date=url.searchParams.get("as_of");
    url.searchParams.delete("as_of");
    url.searchParams.delete("anchor"); // named only with a day
    const response=await route.fetch({url:url.href});
    await route.fulfill({response,json:{...await response.json(),dated_passages:true,dated_readings:true,
      ...(date?{dated_context:datedContext}:{})}});
  });
  await page.route("**/passage?*",async route=>{
    const url=new URL(route.request().url());
    expect(url.searchParams.get("as_of")).toBe(day);
    url.searchParams.delete("as_of");
    const response=await route.fetch({url:url.href});
    const pin=await response.json();
    datedContext={
      version:pin.version_id,language:pin.language,anchor:pin.anchor_id,locator:pin.locator,
      edition:"original",edition_day:"2025-01-01",requested_day:day,reviewed_through:broken?"2025-07-01":"2025-11-02",
      source_only:true,warnings:[warning],
    };
    await route.fulfill({response,json:{...pin,as_of:day,warnings:[...pin.warnings,warning],dated_context:datedContext}});
  });
  await page.goto(LAW);
  const panel=page.locator(".provision-tools:not(.comparison)");
  await panel.locator("summary").click();
  await panel.locator("select").selectOption({index:1});
  await panel.locator("input").fill(day);
  await panel.getByText("Check source",{exact:true}).click();
  const preview=panel.locator(".checked-provision");
  await expect(preview).toContainText(warning);
  const words=await panel.locator(".provision-wording").textContent();
  expect(words).not.toContain(warning);
  if(browserName==="chromium"){
    await panel.getByText("Copy provision",{exact:true}).click();
    await expect(panel.getByRole("status")).toContainText("copied");
    const copy=await page.evaluate(()=>navigator.clipboard.readText());
    for (const line of [words,warning,"on="+day,"Reviewed through 2 November 2025","Printed original dated 1 January 2025"])
      expect(copy).toContain(line);
  }
  const copiedLink=await preview.locator("a").first().getAttribute("href");
  await page.goto(copiedLink);
  await page.reload();
  await expect(page.locator(".pub-missed")).toContainText(warning);
  await expect(panel.locator("input")).toHaveValue(day);
  await panel.getByText("Check source",{exact:true}).click();
  await expect(panel.locator(".provision-wording")).toHaveText(words);
  broken=true;
  await panel.getByText("Copy provision",{exact:true}).click();
  await expect(panel.getByRole("status")).toContainText("Nothing was copied or shared");
  await expect(preview).toHaveCount(0);
});

test("a controlling worker replaying stale reader bytes cannot restore the old address", async ({ page }) => {
  const url = "/site/v1" + LAW + "/text";
  const cached = await page.request.get(url, { headers: { "X-Reader-Request": "a".repeat(32) } });
  expect(cached.headers()["x-reader-request"]).toBe("a".repeat(32));
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "serviceWorker", { value: { controller: {} }, configurable: true });
  });
  await page.route("**" + url + "*", route => route.fulfill({ response: cached }));
  await page.goto(LAW);
  await expect(page.getByText(/text cannot be sent right now/)).toBeVisible();
  await expect(text(page)).toHaveCount(0);
  await expect(contents(page)).toHaveCount(0);
  await page.unroute("**" + url + "*");
  await page.reload();
  await expect(text(page)).toBeVisible();
});

test("a restored reader cannot reuse the previous contents without a fresh lookup", async ({ page }) => {
  await page.goto(LAW);
  await expect(text(page)).toBeVisible();
  await page.route("**/site/v1" + LAW + "/text*", route => route.fulfill({
    status: 404, json: { code: "unavailable" },
  }));
  const lookup = page.waitForResponse(r => r.url().includes(LAW + "/text") && r.status() === 404);
  await page.evaluate(() => {
    window.dispatchEvent(new PageTransitionEvent("pagehide", { persisted: true }));
    window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
  });
  await lookup;
  await expect(text(page)).toHaveCount(0);
  await expect(contents(page)).toHaveCount(0);
});

test("a day no reviewed wording covers is refused in the site's own words, and other failures are not explained", async ({page}) => {
  const reason="No reviewed wording covers this day. It may be before the first day reviewed, after the last, or between two.";
  await page.route(/\/site\/v1\/sources\/[^/]+\/text(\?|$)/, async route=>{
    const response=await route.fetch();
    await route.fulfill({response,json:{...await response.json(),dated_passages:true}});
  });
  let told={reason_code:"no_review",detail:reason};
  await page.route("**/passage?*",route=>route.fulfill({status:404,contentType:"application/problem+json",
    json:{status:404,title:"Not available",...told}}));
  await page.goto(LAW);
  const panel=page.locator(".provision-tools:not(.comparison)");
  await panel.locator("summary").click();
  await panel.getByRole("combobox").selectOption({index:1});
  await panel.getByLabel("Check recorded changes on").fill("1990-01-01");
  await panel.getByRole("button",{name:"Check source"}).click();
  await expect(panel.getByRole("status")).toHaveText(reason);
  told={detail:"Source not available"};
  await panel.getByRole("button",{name:"Check source"}).click();
  await expect(panel.getByRole("status")).toHaveText("Unable to verify this provision. Nothing was copied or shared.");
});

test("a report that is refused is not shown as a success", async ({page}) => {
  const answer={status:403,json:{detail:"This report was not taken."}};
  await page.route("**/reports",route=>route.fulfill(answer));
  await page.route(/\/site\/v1\/sources\/[^/?]+$/,async route=>{ // the ticket a site that takes reports gives
    const response=await route.fetch();
    await route.fulfill({response,headers:{...response.headers(),"x-report-ticket":"made-up-ticket"}});
  });
  await page.goto(LAW);
  await page.getByRole("button",{name:/Report a problem/}).first().click();
  await page.locator(".report-reason").first().click();
  const said=page.locator(".report-status");
  await expect(said).toHaveText("This report was not taken.",{timeout:9000});
  await expect(said).toHaveClass(/refused/);
});

// The feed names each step of a write. A reader of the record is told once what happened.
test("the history says a text was corrected, not withdrawn, and rights that opened are no correction", async ({ page }) => {
  const event = (event_type, publication_revision, more = {}) => ({
    event_id: `${event_type}-${publication_revision}`, event_type, publication_revision, committed_at: "2099-01-02T03:04:05Z",
    jurisdiction: null, work: null, version: null, changed_fields: [], change_reason: null, sources: [], summary: `Feed words for ${event_type}.`, ...more,
  });
  const en = { version: { id: "ver_1", language: "en" } }, correction = { withdrawal: { reason_code: "correction" } };
  let events = [];
  await page.route("**/site/v1/changes/recent?work=*", (route) => route.fulfill({ json: { events } }));
  const history = page.locator(".record-timeline");
  const read = async (next) => { events = next; await page.goto("/coverage"); await page.goto(LAW); await expect(history).toContainText("Since then"); };

  await read([
    event("withdrawal", 2, { ...en, ...correction }), event("text_version_published", 2, en), event("rights_changed", 1),
    event("text_version_published", 1, en), event("metadata_corrected", 1, { changed_fields: ["catalogue_note", "rights_status"] }),
  ]);
  await expect(history.locator(".timeline-change")).toHaveText(["Text corrected", "Rights", "Text published"]);
  await expect(history).toContainText("The corrected text replaces the earlier one.");
  await expect(history).not.toContainText("Feed words for withdrawal");

  // A text taken down with nothing in its place, one in another language, and a real correction are all told.
  await read([event("withdrawal", 3, { ...en, ...correction }), event("metadata_corrected", 2, { changed_fields: ["title", "rights_status"] }), event("rights_changed", 2)]);
  await expect(history.locator(".timeline-change")).toHaveText(["Withdrawn", "Corrected", "Rights"]);
  await read([event("withdrawal", 4, { ...en, ...correction }), event("text_version_published", 4, { version: { id: "ver_2", language: "fr" } })]);
  await expect(history.locator(".timeline-change")).toHaveText(["Withdrawn", "Text published"]);
});

const LAW_CASE = {
  form: "court_copy",
  version: "As delivered",
  full_title: "Invented Appellant and six others v Invented Respondent",
  court: { name: "High Court", division: "Commercial Division", seat: "Kigali" },
  case_numbers: ["RCOM 1/2099"],
  judges: [{ name: "An Invented Judge", role: "presiding" }],
  case_parties: Array.from({ length: 8 }, (_, i) => ({
    name: `Invented Party ${i + 1}`,
    role: i ? "interested_party" : "appellant",
  })),
  outcome: ["partly_allowed"],
  steps: [{ kind: "decided", name: "Decided", date: { value: "2099-03-01", precision: "month" } }],
};

test.describe("The reviewed details", () => {
  test("a law's record says how it was made, who signed it and what its copy does not state", async ({ page }) => {
    await page.goto(LAW);
    const made = page.getByRole("region", { name: "How it was made" });
    // Folded above the Contents list, its main fact in view; it opens from the keyboard.
    await expect(made.getByText("Promulgated by the President, 1 January 2099")).toBeVisible();
    await expect(made.getByRole("listitem").first()).toBeHidden();
    await made.locator("summary").focus();
    await page.keyboard.press("Enter");
    await expect(made.getByRole("listitem")).toHaveText([
      "Passed by the Chamber of Deputies1 December 2098",
      "Passed by the SenateNot stated in this copy",
      "Promulgated by the President1 January 2099An Invented Signatory, President of the Republic",
      "CommencedNot yet known",
    ]);
    await expect(made.locator("dt", { hasText: "Enacted from" }).locator("+ dd")).toHaveText("Not stated in this copy");
    const about = page.locator(".info-panel").filter({ hasText: "About this record" });
    await expect(about.locator("dt", { hasText: "Number" }).locator("+ dd")).toHaveText("Law n° 000/2099");
    await expect(made.locator("dt", { hasText: "This copy" }).locator("+ dd")).toHaveText("As published in the gazette");
    const checked = await new AxeBuilder({ page }).include("aside").analyze();
    expect(checked.violations.map((v) => v.id)).toEqual([]);
    for (const width of [360, 390, 820, 1280]) {
      await page.setViewportSize({ width, height: 800 });
      expect(await sideways(page), `at ${width}`).toBeLessThanOrEqual(0);
    }
  });

  test("a record without reviewed details shows no empty panel", async ({ page }) => {
    await page.goto(LONG);
    await expect(page.getByText("About this record")).toBeVisible();
    await expect(page.getByRole("region", { name: "How it was made" })).toHaveCount(0);
    await expect(page.locator("aside dt", { hasText: "This copy" })).toHaveCount(0);
  });

  test("a judgment shows its court, judges and parties, a long list folded", async ({ page }) => {
    await page.route("**/site/v1" + LAW, async (route) => {
      const answer = await route.fetch();
      const source = await answer.json();
      await route.fulfill({
        response: answer,
        json: { ...source, citation: source.title, authority_name: "An Invented Registry", document_type: "judgment", details: LAW_CASE },
      });
    });
    await page.goto(LAW);
    const panel = page.getByRole("region", { name: "The case" });
    await expect(panel.getByText("High Court, Commercial Division, Kigali")).toBeVisible();
    // The card at the top names the court that was reviewed, not the office that sent the judgment (C17).
    const card = page.locator(".record-card", { has: page.getByText("Court", { exact: true }) });
    await expect(card.locator(".record-card-v")).toHaveText("High Court, Commercial Division, Kigali");
    await panel.locator("summary").first().click();
    await expect(panel.locator("dt", { hasText: "Outcome" }).locator("+ dd")).toHaveText("Partly allowed");
    await expect(panel.getByText("Invented Party 8")).toBeHidden();
    await panel.getByText("Show all 8 parties").click();
    await expect(panel.getByText("Invented Party 8")).toBeVisible();
    await expect(panel).toContainText("DecidedMarch 2099");
  });
});
