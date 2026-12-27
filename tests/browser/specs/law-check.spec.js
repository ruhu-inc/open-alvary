import fs from "node:fs";

import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const CITATION = "Freedom of Information Act 2011, s. 1(1)";
const TRUE_QUOTE =
  "Notwithstanding anything contained in any other Act, law or regulation, the right of any person to " +
  "access or request information, whether or not contained in any written form, which is in the custody " +
  "or possession of any public official, agency or institution howsoever described, is established.";
const ALTERED_QUOTE = TRUE_QUOTE.replace("any person", "any citizen");

// Nothing may leave this computer. Every request to another address is stopped and written down.
test.beforeEach(async ({ page, baseURL }) => {
  // These tests are about the page without an on-device model; Chromium's own Prompt API is hidden.
  // Gemini Nano on this computer is tested in law-check-on-device.spec.js.
  await page.addInitScript(() => {
    Object.defineProperty(globalThis, "LanguageModel", { value: undefined, configurable: true, writable: true });
  });
  const origin = new URL(baseURL).origin;
  page.outside = [];
  await page.route("**/*", (route) => {
    const url = route.request().url();
    if (url.startsWith(origin) || url.startsWith("data:") || url.startsWith("blob:")) return route.continue();
    page.outside.push(url);
    return route.abort();
  });
});

const bands = (page) => page.locator("oa-receipt .band-text");
const cards = (page) => page.locator("oa-receipt .card");
const messageBox = (page) => page.locator("#composer-input");
const send = (page) => page.locator("#composer-send");

async function checkQuote(page, quote, citation = CITATION) {
  // The page opens on Ask AI (owner, 2026-11-25), so a quote is checked after choosing Check a quote.
  const quoteMode = page.locator("#mode-quote");
  if ((await quoteMode.getAttribute("aria-pressed")) !== "true") await quoteMode.click();
  await messageBox(page).click();
  await page.locator("#citation-input").fill(citation);
  await messageBox(page).fill(quote);
  await send(page).click();
}

/** Save a key for the scripted stand-in through the runtime's own key store, then open Ask AI. */
async function useScriptedProvider(page) {
  // Offer both jurisdictions so a stand-in's cross-country result still
  // exercises the receipt warning after jurisdiction preflight.
  await page.route("**/site/v1/stats",route=>route.fulfill({json:{catalogue:{
    verified_texts:2, jurisdictions:[{id:"ng",name:"Nigeria",count:1},{id:"gh",name:"Ghana",count:1}],
  }}}));
  await page.goto("/agents/");
  await page.evaluate(async () => {
    const byok = await import("/agents/runtime/byok.js");
    const setup = { router: `${location.origin}/test-llm/v1`, model: "scripted", key: "local-test" };
    byok.upsertByokProfile({ name: "Scripted", ...setup }, { select: true });
    byok.saveTabByokSetup(setup);
  });
  // Changing only the "#ask" part does not load the page again, so it is loaded again here.
  await page.goto("/agents/#ask");
  await page.reload();
  await expect(page.locator("#provider-pill-label")).toHaveText("Scripted · scripted");
}

async function ask(page, question) {
  await messageBox(page).fill(question);
  await messageBox(page).press("Enter");
}

test.describe("checking a quote, with no AI and no key", () => {
  test("a true quote is found and one with a word changed is not @smoke", async ({ page }) => {
    await page.goto("/agents/");
    await expect(page.locator("#welcome")).toBeVisible();
    await page.getByRole("button", { name: "Try a true quote" }).click();

    await expect(bands(page).first()).toContainText("Quoted words found · status not confirmed");
    await expect(page.locator("oa-receipt .band").first()).toHaveAttribute("data-look", "amber");
    await expect(page.locator(".lc-msg-caption").first()).toHaveText("Checked by Open Alvary. No AI was used.");
    await expect(page.locator("oa-receipt .published-block mark").first()).toContainText("the right of any person");
    await expect(page.locator("#welcome")).toBeHidden();

    await checkQuote(page, ALTERED_QUOTE);
    await expect(bands(page)).toHaveCount(2);
    await expect(bands(page).nth(1)).toContainText("Quoted words not found");
    await expect(page.locator("oa-receipt .band").nth(1)).toHaveAttribute("data-look", "red");
    // The older card closes to its band, which still says its result in words.
    await expect(cards(page).first()).toHaveAttribute("data-collapsed", "true");
    await expect(bands(page).first()).toContainText("Quoted words found");
    expect(page.outside).toEqual([]);
  });

  test("an example clicked before the list of laws arrives still runs", async ({ page }) => {
    // A slow line: the list of laws comes two seconds after the page is ready.
    await page.route("**/agents/records.json", async (route) => {
      await new Promise((resolve) => setTimeout(resolve, 2000));
      await route.continue();
    });
    await page.goto("/agents/");
    await page.locator("#try-true-quote").click();
    await expect(bands(page).first()).toContainText("Quoted words found");
    await expect(page.getByText("The examples could not be loaded")).toHaveCount(0);
  });

  test("a message that is plainly a citation and a quote is checked without AI", async ({ page }) => {
    await page.goto("/agents/#ask");
    await ask(page, `${CITATION}: "${TRUE_QUOTE}"`);
    await expect(bands(page).first()).toContainText("Quoted words found");
    await expect(page.locator(".lc-msg-caption").first()).toHaveText("Checked by Open Alvary. No AI was used.");
  });

  test("a law that is not covered gets a grey card, never a guess", async ({ page }) => {
    await page.goto("/agents/");
    await checkQuote(page, TRUE_QUOTE, "An Act Nobody Passed 1999, s. 4");
    await expect(page.locator("oa-receipt .band").first()).toHaveAttribute("data-look", "grey");
    await expect(page.locator("oa-receipt .published-block")).toBeHidden();
  });

  test("an empty send says what is missing and moves the focus there", async ({ page }) => {
    await page.goto("/agents/#check");
    await send(page).click();
    await expect(page.locator("#citation-error")).toContainText("Enter the law and section");
    await expect(page.locator("#citation-input")).toBeFocused();
    await expect(page.locator("oa-receipt")).toHaveCount(0);
  });
});

test.describe("every published text", () => {
  /** Answer the page's catalogue search with one record, and note what each check sends. */
  async function withSearchAnswer(page, item) {
    const sent = [];
    await page.route("**/agents/mcp", async (route) => {
      const body = JSON.parse(route.request().postData() || "{}");
      const name = body?.params?.name;
      if (name === "search_catalogue") {
        const text = JSON.stringify({ total: 1, items: [item] });
        return route.fulfill({ json: { jsonrpc: "2.0", id: body.id, result: { content: [{ type: "text", text }], isError: false } } });
      }
      if (name === "check_claim") sent.push(body.params.arguments);
      return route.continue();
    });
    return sent;
  }

  test("a Rwandan law the search suggests is checked as Rwandan, not as Nigerian", async ({ page }) => {
    const sent = await withSearchAnswer(page, {
      id: "rw-law-000-2099", title: "Law No 000/2099 on Example Matters", jurisdiction_id: "rw", language: "en", has_full_text: true,
    });
    await page.goto("/agents/#check");
    await page.locator("#citation-input").fill("Law No 000/2099");
    await expect(page.locator("#law-suggestions option[value='Law No 000/2099 on Example Matters, ']")).toHaveCount(1);
    await checkQuote(page, "Every person has the right to an example of this kind of wording.", "Law No 000/2099 on Example Matters, Article 1");
    await expect.poll(() => sent.length).toBe(1);
    expect(sent[0].jurisdiction).toBe("rw");
    expect(sent[0].language).toBeUndefined();
    // Not published here, so the page says so and points to the published texts.
    await expect(page.locator(".lc-msg-note, oa-receipt").last()).toBeVisible();
  });

  test("a law typed with no suggestion is checked with no country assumed", async ({ page }) => {
    const sent = await withSearchAnswer(page, {
      id: "ng-x", title: "A Record With No Text", jurisdiction_id: "ng", language: "en", has_full_text: false,
    });
    await page.goto("/agents/#check");
    await page.locator("#citation-input").fill("A Record With No Text");
    // A record whose text is not published is not suggested: it cannot be checked.
    await page.waitForTimeout(1800);
    await expect(page.locator("#law-suggestions option[value^='A Record With No Text']")).toHaveCount(0);
    await checkQuote(page, "Some words that are long enough to be checked as a quote here.", "Some Other Act 1999, s. 2");
    await expect.poll(() => sent.length).toBe(1);
    expect(sent[0].jurisdiction).toBeUndefined();
  });

  test("the heading speaks of every published text, never one country's laws", async ({ page }) => {
    await page.goto("/agents/");
    await expect(page.locator("#coverage-summary")).not.toContainText("Nigerian");
    await expect(page.locator("#coverage-summary")).toContainText("Laws and judgments");
  });
});

test.describe("the result card", () => {
  test("Hide result works from the keyboard and keeps the focus @smoke", async ({ page }) => {
    await page.goto("/agents/");
    await page.getByRole("button", { name: "Try a true quote" }).click();
    const toggle = page.locator("oa-receipt .collapse-toggle").first();
    await expect(toggle).toHaveText("Hide result");

    await toggle.focus();
    await page.keyboard.press("Enter");
    await expect(cards(page).first()).toHaveAttribute("data-collapsed", "true");
    await expect(toggle).toHaveText("Show result");
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await expect(toggle).toBeFocused();

    await page.keyboard.press("Enter");
    await expect(cards(page).first()).toHaveAttribute("data-collapsed", "false");
    await expect(toggle).toBeFocused();
  });

  test("Hide result works with the mouse", async ({ page }) => {
    await page.goto("/agents/");
    await page.getByRole("button", { name: "Try a true quote" }).click();
    await page.locator("oa-receipt .collapse-toggle").first().click();
    await expect(cards(page).first()).toHaveAttribute("data-collapsed", "true");
  });
});

test.describe("the composer", () => {
  test("with no address the page opens on Ask AI, the first of the two modes @smoke", async ({ page }) => {
    await page.goto("/agents/");
    const modes = page.locator(".lc-mode .lc-mode-btn");
    await expect(modes.nth(0)).toHaveAttribute("id", "mode-ask");
    await expect(modes.nth(1)).toHaveAttribute("id", "mode-quote");
    await expect(page.locator("#mode-ask")).toHaveAttribute("aria-pressed", "true");
    await expect(page.locator("#mode-quote")).toHaveAttribute("aria-pressed", "false");
    await expect(page.locator("#citation-field")).toBeHidden();
    await expect(send(page)).toHaveText("Send");
    await expect(page.locator("#composer-note")).toHaveText("Asking a question needs your own AI key.");

    await page.locator("#mode-quote").click();
    await expect(page.locator("#citation-field")).toBeVisible();
    await expect(send(page)).toHaveText("Check quote");
    await expect(page).toHaveURL(/#check$/);
  });

  test("the slash menu is run from the keyboard and moves nothing", async ({ page }) => {
    await page.goto("/agents/");
    const form = page.locator("#composer-form");
    await messageBox(page).click();
    const before = await form.boundingBox();

    await page.keyboard.type("/");
    await expect(page.locator("#slash-menu")).toBeVisible();
    const during = await form.boundingBox();
    expect(Math.round(during.y)).toBe(Math.round(before.y));

    await expect(page.locator("#slash-opt-quote")).toHaveAttribute("aria-selected", "true");
    await page.keyboard.press("ArrowDown");
    await expect(page.locator("#slash-opt-ask")).toHaveAttribute("aria-selected", "true");
    await expect(messageBox(page)).toHaveAttribute("aria-activedescendant", "slash-opt-ask");

    await page.keyboard.press("Escape");
    await expect(page.locator("#slash-menu")).toBeHidden();
    await expect(messageBox(page)).toHaveValue("");
    await expect(messageBox(page)).toHaveAttribute("aria-invalid", "false");

    await page.keyboard.type("/a");
    await page.keyboard.press("Enter");
    await expect(page.locator("#mode-ask")).toHaveAttribute("aria-pressed", "true");
    await expect(page.locator("#citation-field")).toBeHidden();
  });

  test("with a thread on screen only the thread scrolls, and the composer keeps its size @smoke", async ({ page }) => {
    await page.goto("/agents/");
    await page.getByRole("button", { name: "Try a true quote" }).click();
    await expect(bands(page).first()).toBeVisible();
    await checkQuote(page, ALTERED_QUOTE);
    await expect(bands(page)).toHaveCount(2);

    const measure = () =>
      page.evaluate(() => {
        const rect = (id) => document.getElementById(id).getBoundingClientRect();
        const scroller = document.getElementById("thread-scroll");
        return {
          documentHeight: document.documentElement.scrollHeight,
          windowHeight: window.innerHeight,
          windowScroll: Math.round(window.scrollY),
          headerTop: Math.round(document.querySelector(".site-header").getBoundingClientRect().top),
          dockBottom: Math.round(rect("composer-dock").bottom),
          dockHeight: Math.round(rect("composer-dock").height),
          threadScrolls: scroller.scrollHeight > scroller.clientHeight,
          threadHeight: scroller.clientHeight,
        };
      });

    const after = await measure();
    expect(after.documentHeight).toBe(after.windowHeight);
    expect(after.windowScroll).toBe(0);
    expect(after.headerTop).toBe(0);
    expect(after.dockBottom).toBe(after.windowHeight);
    expect(after.threadScrolls).toBe(true);
    // On a desktop window the composer never folds, so the thread does not jump as the focus moves
    // between them (owner, 2026-11-23); the thread still has most of the window.
    expect(after.threadHeight).toBeGreaterThan(after.windowHeight * 0.55);
    await expect(page.locator("#citation-input")).toBeVisible();
    await expect(page.locator("#citation-input")).toHaveValue(CITATION);

    await page.locator("#thread-scroll").evaluate((el) => el.scrollTo(0, 0));
    await page.locator("#thread-scroll").click({ position: { x: 5, y: 5 } });
    const scrolled = await measure();
    expect(scrolled.windowScroll).toBe(0);
    expect(scrolled.headerTop).toBe(0);
    expect(scrolled.dockHeight).toBe(after.dockHeight);
    expect(scrolled.threadHeight).toBe(after.threadHeight);

    await messageBox(page).click();
    const typing = await measure();
    expect(typing.dockHeight).toBe(after.dockHeight);
    expect(typing.threadHeight).toBe(after.threadHeight);
  });

  test("at 320px nothing scrolls sideways and the folded composer leaves the thread the screen", async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 640 });
    await page.goto("/agents/");
    await page.getByRole("button", { name: "Try a true quote" }).click();
    await expect(bands(page).first()).toBeVisible();
    await page.locator("#thread-scroll").click({ position: { x: 5, y: 5 } });
    const sizes = await page.evaluate(() => ({
      sideways: document.documentElement.scrollWidth - window.innerWidth,
      dock: Math.round(document.getElementById("composer-dock").getBoundingClientRect().height),
    }));
    expect(sizes.sideways).toBeLessThanOrEqual(0);
    expect(sizes.dock).toBeLessThan(120);
  });
});

test.describe("the receipt panel", () => {
  test("a wide window shows the chosen check in full beside the thread @smoke", async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto("/agents/");
    await page.getByRole("button", { name: "Try a true quote" }).click();
    await expect(bands(page).first()).toBeVisible();
    const panel = page.locator("#receipt-panel");
    await expect(panel).toBeVisible();
    await expect(panel.locator(".rp-kicker")).toContainText("Quoted words found");
    await expect(panel.locator(".rp-passage mark")).toContainText("the right of any person");
    // Beside the panel the card is the verdict: its passage is in the panel.
    await expect(page.locator("oa-receipt .published-block").first()).toBeHidden();

    await checkQuote(page, ALTERED_QUOTE);
    await expect(bands(page)).toHaveCount(2);
    await expect(panel.locator(".rp-kicker")).toContainText("not found");
    // The card says which word differs.
    await expect(page.locator("oa-receipt .diff-text del").last()).toContainText("citizen");
    await expect(page.locator("oa-receipt .diff-text ins").last()).toContainText("person");

    // An earlier check can be chosen again; the panel follows, and the tabs work from the keyboard.
    await page.getByRole("button", { name: "Show the receipt" }).first().click();
    await expect(panel.locator(".rp-kicker")).toContainText("Quoted words found");
    await expect(page.getByRole("tab", { name: "Receipt" })).toBeFocused();
    await page.keyboard.press("ArrowRight");
    await expect(page.getByRole("tab", { name: "Proof JSON" })).toHaveAttribute("aria-selected", "true");
    await expect(panel.locator(".rp-json")).toContainText('"receipt_id"');
  });

  test("a narrow window keeps each card whole and shows no panel", async ({ page }) => {
    await page.setViewportSize({ width: 900, height: 800 });
    await page.goto("/agents/");
    await page.getByRole("button", { name: "Try a true quote" }).click();
    await expect(bands(page).first()).toBeVisible();
    await expect(page.locator("#receipt-panel")).toBeHidden();
    await expect(page.locator("oa-receipt .published-block mark").first()).toContainText("the right of any person");
  });
});

test.describe("saved proofs", () => {
  test("a saved proof verifies and is checked again; a changed one is refused", async ({ page }, testInfo) => {
    await page.goto("/agents/");
    await page.getByRole("button", { name: "Try a true quote" }).click();
    await expect(bands(page).first()).toBeVisible();

    const downloading = page.waitForEvent("download");
    await page.locator("oa-receipt").first().getByRole("button", { name: "Save proof" }).click();
    const download = await downloading;
    const saved = testInfo.outputPath("proof.json");
    await download.saveAs(saved);
    const proof = JSON.parse(fs.readFileSync(saved, "utf8"));
    expect(proof.receipt.schema_version).toBe("oa-receipt-1");

    await page.locator("#proof-file").setInputFiles(saved);
    await expect(page.locator(".lc-msg-caption").last()).toHaveText("Saved proof, checked by Open Alvary");
    await expect(page.locator(".lc-msg-note").last()).toContainText("The saved proof is genuine");
    await expect(page.locator(".lc-msg-note").last()).toContainText("Same words, same record");
    await expect(bands(page)).toHaveCount(2);

    proof.receipt.status = "matches";
    await page.locator("#proof-file").setInputFiles({
      name: "changed.json",
      mimeType: "application/json",
      buffer: Buffer.from(JSON.stringify(proof)),
    });
    await expect(page.locator(".lc-msg-note").last()).toContainText("The signature does not match");
    await expect(bands(page)).toHaveCount(2);
  });
});

test.describe("the thread", () => {
  test("New chat restores the quote examples below earlier results, even after reload", async ({ page }) => {
    await page.goto("/agents/");
    const original = page.getByRole("button", { name: "Try a true quote" });
    const altered = page.getByRole("button", { name: "Try with one word changed" });
    await original.press("Enter");
    await expect(bands(page).first()).toContainText("Quoted words found");
    await expect(altered).toBeHidden();
    await page.getByRole("button", { name: "New chat" }).press("Enter");
    await expect(original).toBeInViewport();
    await expect(altered).toBeInViewport();
    await expect(bands(page)).toHaveCount(1);
    await page.reload();
    await expect(page.locator(".lc-divider").last()).toHaveText("New chat");
    await expect(altered).toBeInViewport();
    await altered.press("Enter");
    await expect(bands(page)).toHaveCount(2);
    await expect(bands(page).last()).toContainText("Quoted words not found");
    await expect(original).toBeHidden();
  });

  test("a reload brings the thread back, verified again, at its latest message", async ({ page }) => {
    await page.goto("/agents/");
    await page.getByRole("button", { name: "Try a true quote" }).click();
    await expect(bands(page).first()).toBeVisible();
    await checkQuote(page, ALTERED_QUOTE);
    await expect(bands(page)).toHaveCount(2);

    await page.reload();
    await expect(bands(page)).toHaveCount(2);
    await expect(page.locator(".lc-msg-user")).toHaveCount(2);
    await expect(cards(page).first()).toHaveAttribute("data-collapsed", "true");
    await expect(cards(page).nth(1)).toHaveAttribute("data-collapsed", "false");
    const atEnd = await page
      .locator("#thread-scroll")
      .evaluate((el) => Math.abs(el.scrollTop + el.clientHeight - el.scrollHeight) < 4);
    expect(atEnd).toBe(true);
    expect(await page.evaluate(() => Math.round(window.scrollY))).toBe(0);

    await page.getByRole("button", { name: "New chat" }).click();
    await expect(page.locator(".lc-divider").last()).toHaveText("New chat");
    await expect(bands(page)).toHaveCount(2);
  });
});

test.describe("the AI key", () => {
  test("a question with no key keeps the question and offers the key dialog", async ({ page }) => {
    await page.goto("/agents/#ask");
    await ask(page, "What does section 1 say?");
    await expect(page.locator(".lc-msg-note").last()).toContainText("needs an AI provider and your own key");
    await expect(messageBox(page)).toHaveValue("What does section 1 say?");
    await expect(page.locator(".lc-msg-user")).toHaveCount(0);
    // Nothing of the runtime's agent code is loaded without a key.
    const loaded = await page.evaluate(() =>
      performance.getEntriesByType("resource").some((entry) => entry.name.endsWith("/runtime/index.js")),
    );
    expect(loaded).toBe(false);
  });

  test("the dialog saves, never shows the saved key again, and removes it", async ({ page }) => {
    await page.goto("/agents/");
    const pill = page.locator("#open-provider-modal");
    const dialog = page.locator("#provider-dialog");
    const key = page.locator("#provider-key-input");

    await pill.click();
    await expect(dialog).toBeVisible();
    await expect(key).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
    await expect(pill).toBeFocused();

    await pill.click();
    await page.locator("#provider-save-btn").click();
    await expect(page.locator("#provider-key-error")).toContainText("Paste an API key");
    await expect(key).toBeFocused();

    await dialog.locator('[data-preset="anthropic"]').click();
    await dialog.locator('[data-preset="custom"]').click();
    await expect(page.locator("#provider-url-input")).toBeVisible();
    await expect(page.locator("#provider-url-input")).toHaveValue("");

    await dialog.locator('[data-preset="openai"]').click();
    await key.fill("test-key-not-real-1234");
    await page.locator("#toggle-key-visibility").click();
    await expect(key).toHaveAttribute("type", "text");
    await page.locator("#provider-save-btn").click();
    await expect(dialog).toBeHidden();
    await expect(page.locator("#provider-pill-label")).toContainText("OpenAI");
    await expect(page.locator("#mode-ask")).toHaveAttribute("aria-pressed", "true");

    await pill.click();
    await expect(key).toHaveValue("");
    await expect(key).toHaveAttribute("type", "password");
    await expect(page.locator("#provider-key-saved")).toContainText("A key ending 1234 is saved");
    await page.locator("#provider-remove-btn").click();
    await expect(page.locator("#provider-pill-label")).toHaveText("Add AI key (optional)");
    const left = await page.evaluate(() => JSON.stringify(localStorage) + JSON.stringify(sessionStorage) + document.cookie);
    expect(left).not.toContain("test-key-not-real-1234");
    // The only address outside this computer the page tried is the provider's own, and it was stopped.
    for (const url of page.outside) expect(new URL(url).hostname).toBe("api.openai.com");
  });
});

test.describe("choosing an AI provider and model", () => {
  test("Otari comes first with its sign-in, and each provider offers current models to pick", async ({ page }) => {
    await page.goto("/agents/");
    await page.locator("#open-provider-modal").click();
    const dialog = page.locator("#provider-dialog");
    await expect(dialog.locator(".lc-preset-btn").first()).toHaveAttribute("data-preset", "otari");
    await expect(dialog.locator('[data-preset="otari"]')).toHaveAttribute("aria-pressed", "true");
    await expect(page.locator("#provider-connect-btn")).toHaveText("Connect with Otari");
    await expect(page.locator("#provider-model-input")).toHaveValue("alibaba/qwen3.8-flash");

    await dialog.locator('[data-preset="openrouter"]').click();
    await expect(page.locator("#provider-connect-btn")).toHaveText("Connect with OpenRouter");
    const chips = page.locator("#provider-model-choices .lc-model-chip");
    expect(await chips.count()).toBeGreaterThan(4);
    await chips.filter({ hasText: "DeepSeek" }).click();
    await expect(page.locator("#provider-model-input")).toHaveValue("deepseek/deepseek-v4.1-flash");
    await expect(chips.filter({ hasText: "DeepSeek" })).toHaveAttribute("aria-pressed", "true");

    // A model the visitor typed stays when the provider changes; a suggested one is replaced.
    await dialog.locator('[data-preset="gemini"]').click();
    await expect(page.locator("#provider-model-input")).toHaveValue("models/gemini-3.8-flash");
    await page.locator("#provider-model-input").fill("my-own-model");
    await dialog.locator('[data-preset="openai"]').click();
    await expect(page.locator("#provider-model-input")).toHaveValue("my-own-model");
    await expect(page.locator("#provider-connect")).toBeHidden();
  });

  test("Show all models asks the chosen provider and offers its whole list", async ({ page }) => {
    let asked = null;
    await page.route("https://openrouter.ai/api/v1/models", (route) => {
      asked = route.request().headers();
      route.fulfill({ json: { data: [{ id: "lab/model-one" }, { id: "lab/model-two" }, { id: "lab/model-one" }] } });
    });
    await page.goto("/agents/");
    await page.locator("#open-provider-modal").click();
    await page.locator('#provider-dialog [data-preset="openrouter"]').click();
    await page.locator("#provider-models-btn").click();
    await expect(page.locator("#provider-models-status")).toHaveText("2 models listed. Type in the Model field to search them.");
    await expect(page.locator("#provider-model-options option")).toHaveCount(2);
    // OpenRouter lists its models to anyone, so no key went with the request.
    expect(asked?.authorization).toBeUndefined();

    // Another provider lists its models only with a key, and the page says so before asking.
    await page.locator('#provider-dialog [data-preset="openai"]').click();
    await expect(page.locator("#provider-model-options option")).toHaveCount(0);
    await page.locator("#provider-models-btn").click();
    await expect(page.locator("#provider-models-status")).toContainText("Paste your key first");
    expect(page.outside).toEqual([]);
  });
});

test.describe("asking the AI, on the challenge runtime with a scripted model", () => {
  test("the agents check the quote, the card comes first, then the answer and the count @smoke", async ({ page }) => {
    await useScriptedProvider(page);
    await ask(page, "In Nigeria, what does section 1(1) of the Freedom of Information Act 2011 say?");

    const answer = page.locator(".lc-msg-ai");
    await expect(answer).toHaveCount(1);
    await expect(bands(page)).toHaveCount(1);
    await expect(bands(page).first()).toContainText("Quoted words found");
    await expect(page.locator(".lc-msg-caption").first()).toHaveText("Checked by Open Alvary, on a section the AI named");
    await expect(page.locator("oa-receipt .ai-suggested").first()).toBeVisible();
    await expect(page.locator("oa-receipt [data-ref='quote-label']").first()).toHaveText("Quote sent (the AI's)");

    // The thread's order: the question, the card the agents earned, then the AI's words.
    const order = await page
      .locator("#thread-list > li")
      .evaluateAll((items) => items.map((li) => li.className.replace("lc-msg ", "")));
    expect(order).toEqual(["lc-msg-user", "lc-msg-result", "lc-msg-ai"]);

    await expect(answer.locator(".lc-ai-label")).toHaveText("AI's answer. Only quotes with a result card were checked.");
    await expect(answer.locator(".lc-ai-text")).toContainText("Verified wording only");
    await expect(answer.locator(".lc-ai-text")).toContainText("legal conclusion was withheld");
    await expect(page.locator("body")).not.toContainText("This tag must show as text.");
    await expect(answer.locator(".lc-ai-text b")).toHaveCount(0);
    await expect(page.locator("#thread-list").getByText("Checked: found")).toHaveCount(0);
    await expect(page.locator(".ns-presentation")).toHaveCount(0);
    await expect(answer.locator(".lc-ai-summary")).toHaveText(
      "This answer: 1 quote checked, 1 found, 0 not found. Sentences without a result card were not checked. The quote found is from the law of Nigeria.",
    );
    await expect(page.locator("#agents-disclosure")).toBeVisible();
    // Under the answer, the agents' steps in order, named from Open Alvary's own network file.
    const steps = answer.locator(".lc-steps");
    await expect(steps.locator("summary")).toContainText(/How the agents worked: \d+ steps?/);
    await steps.locator("summary").click();
    await expect(steps.locator("li").filter({ hasText: "check_claim" }).first()).toBeVisible();
    expect(page.outside).toEqual([]);

    await page.reload();
    await expect(page.locator(".lc-msg-ai")).toHaveCount(1);
    await expect(bands(page)).toHaveCount(1);
    await expect(page.locator(".lc-divider").last()).toHaveText("Earlier in this tab. The AI does not remember it.");
    await expect(page.locator(".lc-msg-ai .lc-steps")).toHaveCount(1);
  });

  test("a quote the AI got wrong is shown as not found, and counted so", async ({ page }) => {
    await useScriptedProvider(page);
    await ask(page, "In Nigeria, what does section 1(1) say? [altered]");
    await expect(page.locator(".lc-msg-ai")).toHaveCount(1);
    await expect(bands(page).first()).toContainText("Quoted words not found");
    await expect(page.locator(".lc-ai-summary")).toHaveText(
      "This answer: 1 quote checked, 0 found, 1 not found. Sentences without a result card were not checked.",
    );
  });

  test("an answer about Ghana from Nigeria's law says so under the answer", async ({ page }) => {
    // The scripted model checks Nigeria's Freedom of Information Act whatever it is asked.
    await useScriptedProvider(page);
    await ask(page, "In Ghana, who can ask a public body for information?");
    const summary = page.locator(".lc-ai-summary");
    await expect(summary).toContainText("1 quote checked, 1 found");
    await expect(summary).toContainText("The quote found is from the law of Nigeria. No quote was found in the law of Ghana.");
    await expect(summary).toHaveAttribute("data-tone", "amber");
    // It stays after a reload, with the answer.
    await page.reload();
    await expect(page.locator(".lc-ai-summary")).toContainText("No quote was found in the law of Ghana.");
    await expect(page.locator(".lc-ai-summary")).toHaveAttribute("data-tone", "amber");
    expect(page.outside).toEqual([]);
  });

  test("an edited cached answer cannot borrow a genuine check", async ({page}) => {
    await useScriptedProvider(page);
    await ask(page, "In Ghana, who can ask a public body for information?");
    await expect(page.locator(".lc-ai-summary")).toContainText("law of Nigeria");
    await page.waitForFunction(()=>JSON.parse(sessionStorage.oa_law_check_thread_v2).some(i=>i.t==="ai" && i.digest));
    await page.evaluate(()=>{
      const items=JSON.parse(sessionStorage.oa_law_check_thread_v2);
      items.find(i=>i.t==="ai").text="Unverified substitute";
      sessionStorage.oa_law_check_thread_v2=JSON.stringify(items);
    });
    await page.reload();
    await expect(page.locator(".lc-divider").last()).toContainText("sources could not be checked again");
    await expect(page.locator(".lc-msg-ai")).toHaveCount(0);
  });

  test("a restored answer is withheld if the pinned source cannot be rechecked", async ({page}) => {
    await useScriptedProvider(page);
    await ask(page, "In Ghana, who can ask a public body for information?");
    await expect(page.locator(".lc-ai-summary")).toContainText("law of Nigeria");
    await page.route("**/agents/mcp",route=>{
      const msg=route.request().postDataJSON();
      if(msg?.params?.name!=="get_anchor")return route.fallback();
      expect(Object.keys(msg.params.arguments)).toEqual(["anchor_id"]);
      return route.fulfill({status:503,body:"{}"});
    });
    await page.reload();
    await expect(page.locator(".lc-divider").last()).toContainText("sources could not be checked again");
    await expect(page.locator(".lc-msg-ai")).toHaveCount(0);
    await expect(bands(page)).toHaveCount(0);
  });

  test("an exact foreign quote remains found even when the receipt says it does not bind", async ({ page }) => {
    await useScriptedProvider(page);
    await ask(page, "In Ghana, who can ask for information? [comparative]");
    const summary = page.locator(".lc-ai-summary");
    await expect(bands(page).first()).toContainText("not binding in Ghana");
    await expect(summary).toContainText("recorded as not binding");
    await expect(page.locator(".lc-msg-ai .lc-quote-found")).toHaveCount(0);
    await expect(summary).toContainText("1 quote checked, 1 found, 0 not found");
    await expect(summary).toContainText("The quote found is from the law of Nigeria. No quote was found in the law of Ghana.");
    await expect(summary).toHaveAttribute("data-tone", "amber");
    await page.reload();
    await expect(summary).toContainText("law of Nigeria");
    await expect(summary).toContainText("recorded as not binding");
    await expect(page.locator(".lc-msg-ai .lc-quote-found")).toHaveCount(0);
    await expect(summary).toHaveAttribute("data-tone", "amber");
    expect(page.outside).toEqual([]);
  });

  test("an answer about two countries warns of the one with no quote found", async ({ page }) => {
    await useScriptedProvider(page);
    await ask(page, "In Nigeria and Ghana, who can ask a public body for information?");
    const summary = page.locator(".lc-ai-summary");
    await expect(summary).toContainText("The quote found is from the law of Nigeria. No quote was found in the law of Ghana.");
    await expect(summary).toHaveAttribute("data-tone", "amber");
  });

  test("an answer says whose law its quote is from, with no warning for the country asked about", async ({ page }) => {
    await useScriptedProvider(page);
    await ask(page, "In Nigeria, who can ask a public body for information?");
    const summary = page.locator(".lc-ai-summary");
    await expect(summary).toContainText("1 quote checked, 1 found");
    await expect(summary).toContainText("The quote found is from the law of Nigeria.");
    await expect(summary).not.toContainText("No quote was found in the law of");
    await expect(summary).not.toHaveAttribute("data-tone", "amber");
    // The plain line stays after a reload too.
    await page.reload();
    await expect(page.locator(".lc-ai-summary")).toContainText("The quote found is from the law of Nigeria.");
    await expect(page.locator(".lc-ai-summary")).not.toHaveAttribute("data-tone", "amber");
  });

  test("unknown, ambiguous and unavailable scopes do not reach the own-key provider", async ({ page }) => {
    await useScriptedProvider(page);
    const calls=[];
    page.on("request",req=>{
      if (req.url().includes("/test-llm/") || (req.url().endsWith("/agents/mcp") &&
          req.postDataJSON()?.method==="tools/call")) calls.push(req.url());
    });
    for(const place of ["Tamale","Accra","Nigera","Uganda","Ghana and Uganda"]){
      const question="In "+place+", who can ask for information?";
      await ask(page,question);
      await expect(page.locator(".lc-msg-note").last()).toContainText(place.includes("Uganda")?"did not look":"Which jurisdiction");
      await expect(messageBox(page)).toHaveValue(question);
    }
    for (const dated of [
      "In Nigeria, what was the law as of 1 August 2025?",
      "What applied in Nigeria on 12/19/2026?",
      "What applied in Nigeria on 19/12/2026?",
      "Au Rwanda le 03/04/2025 ?",
      "In Nigeria, interpret section 3.2.10, 03.04.26",
      "In Nigeria, interpret section 3.2.10, 19.12.26",
      "In Nigeria, explain section 3.2.10 to 03.04.26",
      "In Nigeria, see 3.2.10",
    ]) {
      await ask(page, dated);
      await expect(page.locator(".lc-msg-note").last()).toContainText("cannot verify the law on a requested date");
      await expect(messageBox(page)).toHaveValue(dated);
    }
    expect(calls).toEqual([]);
    await expect(page.locator(".lc-msg-ai,oa-receipt")).toHaveCount(0);
  });

  test("a quote that was not found is no proof of whose law was checked", async ({ page }) => {
    await useScriptedProvider(page);
    await ask(page, "In Ghana, what does section 1(1) say? [altered]");
    await expect(bands(page).first()).toContainText("Quoted words not found");
    await expect(page.locator(".lc-ai-summary")).toHaveText(
      "This answer: 1 quote checked, 0 found, 1 not found. Sentences without a result card were not checked.",
    );
  });

  test("an answer with no check says so in red", async ({ page }) => {
    await useScriptedProvider(page);
    await ask(page, "In Nigeria, what does section 1(1) say? [plain]");
    const summary = page.locator(".lc-ai-summary");
    await expect(summary).toHaveText("Nothing in this answer was checked.");
    await expect(summary).toHaveAttribute("data-tone", "red");
    await expect(page.locator("oa-receipt")).toHaveCount(0);
  });
});

test.describe("accessibility rules", () => {
  const serious = (results) =>
    results.violations
      .filter((violation) => ["serious", "critical"].includes(violation.impact))
      .map((violation) => `${violation.id}: ${violation.nodes.map((node) => node.target.join(" ")).join(" | ")}`);

  test("the first screen has no serious problem @smoke", async ({ page }) => {
    await page.goto("/agents/");
    await expect(page.locator("#welcome")).toBeVisible();
    expect(serious(await new AxeBuilder({ page }).analyze())).toEqual([]);
  });

  test("a thread with a found card, a not-found card and the open composer has none", async ({ page, browserName }) => {
    await page.goto("/agents/");
    await page.getByRole("button", { name: "Try a true quote" }).click();
    await expect(bands(page).first()).toBeVisible();
    await checkQuote(page, ALTERED_QUOTE);
    await expect(bands(page)).toHaveCount(2);
    await messageBox(page).click();
    if (browserName === "firefox") {
      // Firefox crashes inside axe's ARIA inspection on the running thread.
      // Scan the rendered DOM without scripts. Check the live state on both sides.
      const before = await bands(page).allTextContents();
      const controls = () => page.locator("button:visible,input:visible,textarea:visible,select:visible")
        .evaluateAll(items => items.map(el => [el.tagName, el.id, el.getAttribute("aria-label"), el.textContent]));
      const visible = await controls();
      // A light DOM clone alone would leave both result cards empty.
      const shadows = await page.locator("oa-receipt").evaluateAll(cards =>
        cards.map(card => card.shadowRoot.innerHTML));
      const html = await page.evaluate(() => {
        const copy = document.documentElement.cloneNode(true);
        copy.querySelectorAll("script").forEach(el => el.remove());
        return "<!doctype html>" + copy.outerHTML;
      });
      await page.setContent(html);
      await page.locator("oa-receipt").evaluateAll((cards, views) => {
        cards.forEach((card, i) => { card.shadowRoot.innerHTML = views[i]; });
      }, shadows);
      await messageBox(page).focus();
      await expect(messageBox(page)).toBeFocused();
      expect(await bands(page).allTextContents()).toEqual(before);
      expect(await controls()).toEqual(visible);
    }
    expect(serious(await new AxeBuilder({page}).analyze())).toEqual([]);
    expect(page.outside).toEqual([]);
  });

  test("the key dialog has none", async ({ page }) => {
    await page.goto("/agents/");
    await page.locator("#open-provider-modal").click();
    await expect(page.locator("#provider-dialog")).toBeVisible();
    expect(serious(await new AxeBuilder({ page }).include("#provider-dialog").analyze())).toEqual([]);
  });
});

test.describe("what a person testing the page found (2026-11-28)", () => {
  test("a key is offered only to the provider it was saved for, and each provider keeps its own", async ({ page }) => {
    // What reaches each provider is written down and stopped, so no key leaves this computer.
    const sentTo = [];
    await page.route(/^https:\/\/(api\.anthropic\.com|generativelanguage\.googleapis\.com)\//, (route) => {
      const request = route.request();
      sentTo.push({ host: new URL(request.url()).hostname, headers: JSON.stringify(request.headers()) });
      route.abort();
    });
    await page.goto("/agents/");
    const dialog = page.locator("#provider-dialog");
    const key = page.locator("#provider-key-input");
    const saved = page.locator("#provider-key-saved");

    await page.locator("#open-provider-modal").click();
    await dialog.locator('[data-preset="gemini"]').click();
    await key.fill("gemini-test-key-AAAA");
    await page.locator("#provider-save-btn").click();
    await expect(page.locator("#provider-pill-label")).toHaveText("Google Gemini · gemini-3.8-flash");

    // Another provider shows no saved key: saving or listing models would need one of its own.
    await page.locator("#open-provider-modal").click();
    await expect(saved).toContainText("A key ending AAAA is saved for Google Gemini");
    await dialog.locator('[data-preset="anthropic"]').click();
    await expect(saved).toBeHidden();
    await expect(key).toHaveAttribute("placeholder", "Paste your API key");
    await expect(page.locator("#provider-remove-btn")).toBeHidden();
    await page.locator("#provider-models-btn").click();
    await expect(page.locator("#provider-models-status")).toContainText("Paste your key first");
    await page.locator("#provider-save-btn").click();
    await expect(page.locator("#provider-key-error")).toContainText("Paste an API key");

    // Saving Claude's key keeps Gemini's beside it.
    await key.fill("claude-test-key-BBBB");
    await page.locator("#provider-save-btn").click();
    await expect(page.locator("#provider-pill-label")).toContainText("Claude");
    await page.locator("#open-provider-modal").click();
    await expect(saved).toContainText("A key ending BBBB is saved for Claude");
    await dialog.locator('[data-preset="gemini"]').click();
    await expect(saved).toContainText("A key ending AAAA is saved for Google Gemini");
    await expect(page.locator("#provider-model-input")).toHaveValue("models/gemini-3.8-flash");
    const store = await page.evaluate(() => JSON.parse(localStorage.getItem("nsweb-byok-profiles-v1")));
    const keys = Object.fromEntries(store.profiles.map((p) => [new URL(p.router).hostname, p.key]));
    expect(keys["generativelanguage.googleapis.com"]).toBe("gemini-test-key-AAAA");
    expect(keys["api.anthropic.com"]).toBe("claude-test-key-BBBB");
    // Gemini's key never went to Claude, nor Claude's to Google.
    for (const { host, headers } of sentTo) {
      if (host === "api.anthropic.com") expect(headers).not.toContain("gemini-test-key-AAAA");
      else expect(headers).not.toContain("claude-test-key-BBBB");
    }
  });

  test("quotation marks around a pasted quote are not counted as the law's words", async ({ page }) => {
    await page.goto("/agents/");
    await checkQuote(page, `“${TRUE_QUOTE}”`);
    await expect(bands(page).first()).toContainText("Quoted words found");
    await expect(page.locator(".lc-user-quote").first()).not.toContainText("““");
  });

  test("a quote that differs only in capitals or punctuation says so, with the section's words", async ({ page }) => {
    await page.goto("/agents/");
    await checkQuote(page, "The right of any person to access or request information, whether or not contained.");
    await expect(bands(page).first()).toContainText("Quoted words not found");
    const diff = page.locator("oa-receipt [data-ref='diff']").first();
    await expect(diff).toBeVisible();
    await expect(diff).toContainText("Your words are in the section, written differently");
    await expect(page.locator("oa-receipt .lines").first()).toContainText("the capital letters or punctuation differ");
    await expect(page.locator("oa-receipt .lines").first()).not.toContainText("These words are not in");
    await expect(diff).toContainText("the right of any person to access or request information, whether or not contained");
  });

  test("the counter and the error count a long quote the same way", async ({ page }) => {
    await page.goto("/agents/#check");
    await messageBox(page).fill(`${"word ".repeat(420)}`);
    await expect(page.locator("#quote-counter")).toHaveText("2,099 of 2,000 characters");
    await expect(page.locator("#composer-error")).toHaveText("That is 2,099 characters. Shorten it to 2,000 or fewer.");
  });

  test("a section's links open the law's page at that section", async ({ page }) => {
    await page.goto("/agents/");
    await page.getByRole("button", { name: "Try a true quote" }).click();
    await expect(bands(page).first()).toContainText("Quoted words found");
    const link = page.locator("#receipt-panel a", { hasText: "Open the section" });
    await expect(link).toHaveAttribute("href", /\/sources\/ng-foi-act-2011#section-1$/);
  });

  test("a section that is not found offers the section that holds it", async ({ page }) => {
    await page.goto("/agents/");
    await checkQuote(page, TRUE_QUOTE, "Freedom of Information Act 2011, s. 1(9)");
    const nearest = page.locator("oa-receipt .nearest-box").first();
    await expect(nearest).toContainText("Nearest enclosing section");
    await nearest.getByRole("button").click();
    await expect(bands(page)).toHaveCount(2);
    await expect(bands(page).nth(1)).toContainText("Quoted words found");
  });

  test("Check a quote instead keeps the question out of the quote box and shows the examples again", async ({ page }) => {
    await page.goto("/agents/#ask");
    await ask(page, "Who can ask for information?");
    await page.getByRole("button", { name: "Check a quote instead" }).click();
    await expect(page.locator("#welcome")).toBeVisible();
    await expect(page.locator("#mode-quote")).toHaveAttribute("aria-pressed", "true");
    await expect(messageBox(page)).toHaveValue("");
    await page.locator("#mode-ask").click();
    await expect(messageBox(page)).toHaveValue("Who can ask for information?");
  });

  test("a proof file that is not one says so", async ({ page }) => {
    await page.goto("/agents/");
    await page.locator("#proof-file").setInputFiles({ name: "notes.json", mimeType: "application/json", buffer: Buffer.from("{not json") });
    await expect(page.locator(".lc-msg-note").last()).toHaveText(/This file is not a Law check proof/);
  });

  test("each quoted passage of an answer says whether Open Alvary found it", async ({ page }) => {
    await useScriptedProvider(page);
    await ask(page, "In Nigeria, what does section 1(1) of the Freedom of Information Act 2011 say?");
    await expect(page.locator(".lc-msg-ai")).toHaveCount(1);
    await expect(page.locator(".lc-msg-ai .lc-quote-found")).toContainText("Open Alvary found these words");

    await ask(page, "In Nigeria, what does section 1(1) say? [altered]");
    await expect(page.locator(".lc-msg-ai")).toHaveCount(2);
    await expect(page.locator(".lc-msg-ai").nth(1).locator(".lc-quote-missing")).toContainText("did not find these words");

    await ask(page, "In Nigeria, what does section 1(1) say? [plain]");
    await expect(page.locator(".lc-msg-ai")).toHaveCount(3);
    await expect(page.locator(".lc-msg-ai").nth(2).locator(".lc-quote-unchecked")).toContainText("did not check these words");

    // The marks come back with the thread after a reload.
    await page.reload();
    await expect(page.locator(".lc-msg-ai .lc-quote-missing")).toHaveCount(1);
  });

  test("an answer's quote blocks are drawn as quotes, not as > signs", async ({ page }) => {
    await page.goto("/agents/");
    const html = await page.evaluate(async () => {
      const { renderAnswerText } = await import("/agents/site.js");
      const box = document.createElement("div");
      renderAnswerText(box, "Section 1 states:\n> First line of the law.\n> Second line.\nAfter the quote.");
      return box.innerHTML;
    });
    expect(html).toBe("<p>Section 1 states:</p><blockquote>First line of the law.<br>Second line.</blockquote><p>After the quote.</p>");
  });
});

test.describe("when the AI provider has a bad moment (2026-11-28)", () => {
  const notice = (page) => page.locator(".lc-msg-note").last();

  test("a busy provider is named as busy, in plain words, with its own message and no JSON", async ({ page }) => {
    await useScriptedProvider(page);
    await ask(page, "In Nigeria, what does section 1(1) say? [busy]");
    await expect(notice(page)).toContainText("Your AI provider is busy and could not answer just now.");
    await expect(notice(page)).toContainText("The model is overloaded. Please try again later.");
    await expect(notice(page)).not.toContainText("{");
    await expect(notice(page)).not.toContainText("Check the key");
    await expect(messageBox(page)).toHaveValue("In Nigeria, what does section 1(1) say? [busy]");
  });

  test("a key over its limit is told how long to wait", async ({ page }) => {
    await useScriptedProvider(page);
    await ask(page, "In Nigeria, what does section 1(1) say? [quota]");
    await expect(notice(page)).toContainText("Your AI key has reached its provider's limit for now. Wait about 31 seconds");
  });

  test("Stop ends an answer at once and puts the question back", async ({ page }) => {
    await useScriptedProvider(page);
    await ask(page, "In Nigeria, what does section 1(1) say? [slow]");
    await expect(send(page)).toHaveText("Stop");
    await expect(send(page)).not.toHaveAttribute("aria-disabled", "true");
    await send(page).click();
    await expect(notice(page)).toHaveText(/Stopped\. Your question is back in the box\./);
    await expect(send(page)).toHaveText("Send");
    await expect(messageBox(page)).toHaveValue("In Nigeria, what does section 1(1) say? [slow]");
    await expect(page.locator(".lc-msg-status")).toHaveCount(0);
  });

  test("an answer that takes too long is stopped and says so", async ({ page }) => {
    await useScriptedProvider(page);
    await page.evaluate(() => {
      globalThis.lawCheckTurnLimitMs = 1500;
    });
    await ask(page, "In Nigeria, what does section 1(1) say? [slow]");
    await expect(notice(page)).toContainText("took longer than 2 seconds, so the question was stopped");
    await expect(send(page)).toHaveText("Send");
  });

  test("a quote in the question is checked too, on the section the AI found", async ({ page }) => {
    await useScriptedProvider(page);
    await ask(page, `In Nigeria, is this what section 1(1) says? "${ALTERED_QUOTE}"`);
    await expect(page.locator(".lc-msg-ai")).toHaveCount(1);
    await expect(bands(page)).toHaveCount(2);
    await expect(page.locator(".lc-msg-caption").nth(1)).toHaveText("Your quote, checked by Open Alvary on the section the AI found");
    await expect(bands(page).nth(1)).toContainText("Quoted words not found");
    await expect(page.locator("oa-receipt [data-ref='quote-label']").nth(1)).toHaveText("Quote sent (yours)");
    // The AI's own count stays about the AI's quotes.
    await expect(page.locator(".lc-ai-summary")).toHaveText(
      "This answer: 1 quote checked, 1 found, 0 not found. Sentences without a result card were not checked. The quote found is from the law of Nigeria.",
    );
  });
});
