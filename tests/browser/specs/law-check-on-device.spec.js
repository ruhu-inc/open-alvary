// Ask AI with Gemini Nano on the visitor's computer (runtime/device-model.js, device-pipeline.js).
//
// The test browser has no on-device model, so each test puts a stand-in for Chrome's Prompt API
// (globalThis.LanguageModel) in the page before it loads. Firebase AI Logic's real library then runs
// against it, as it would against Gemini Nano. The stand-in answers from the sections it is given:
// it quotes the first section's opening words, changes one word for "[altered]", and says the
// sections do not cover the question for "[none]". Asked whether its quotation fits the question, it
// says yes, except for "[unfit]".
import { test, expect } from "@playwright/test";

function installFakeNano(page, { availability = "available", defer = false } = {}) {
  return page.addInitScript(({status, defer}) => {
    const textOf = (value) => {
      if (typeof value === "string") return value;
      if (Array.isArray(value)) return value.map(textOf).join("\n");
      if (value && typeof value === "object") return textOf(value.value ?? value.content ?? "");
      return "";
    };
    const reply = (prompt) => {
      if (prompt.startsWith("Rewrite this question")) return { words: "public institution application for information applicant" };
      if (prompt.startsWith("Decide whether")) return { answers: !prompt.includes("[unfit]") };
      const question = (prompt.match(/Question: ([\s\S]*)$/) || [])[1] || "";
      if (question.includes("[none]")) {
        return { covered: false, answer: "Open Alvary has no published section on this.", quotes: [] };
      }
      const first = (prompt.match(/=== [^\n]* ===\n([\s\S]*?)(?:\n\n===|\n\nQuestion:)/) || [])[1] || "";
      const words = first.replace(/\s+/g, " ").trim().split(" ");
      // Skip a leading section number such as "1." or "(1)".
      while (words.length && /^\(?\d+[a-z]?[).]?$/i.test(words[0])) words.shift();
      let quote = words.slice(0, 12).join(" ");
      if (question.includes("[wrapped]")) quote = `'${quote}'`;
      if (question.includes("[altered]")) quote = quote.replace(/\b(shall|any|is|a|the)\b/, (w) => ({ shall: "may", any: "every", is: "was", a: "one", the: "a" })[w]);
      return { covered: true, answer: "Plain answer from the stand-in model.", quotes: [{ quote }] };
    };
    globalThis.__nanoPrompts = [];
    let current = status;
    const ready = defer ? new Promise(done => { globalThis.__finishDiscovery = done; }) : null;
    globalThis.LanguageModel = {
      availability: async () => { if (ready) await ready; return current; },
      create: async (options) => {
        // A download finishes at once here, and the model is then on this computer.
        if (current !== "available") options?.monitor?.({ addEventListener: (_type, fn) => fn({ loaded: 1 }) });
        current = "available";
        return {
          prompt: async (contents) => {
            const text = textOf(contents);
            globalThis.__nanoPrompts.push(text);
            return JSON.stringify(reply(text));
          },
          promptStreaming: () => { throw new Error("not used"); },
          destroy: () => {},
        };
      },
      params: async () => ({ defaultTopK: 3, maxTopK: 8, defaultTemperature: 1 }),
    };
  }, {status: availability, defer});
}

// Nothing may leave this computer: on the device route Firebase calls no Google service.
test.beforeEach(async ({ page, baseURL }) => {
  const origin = new URL(baseURL).origin;
  page.outside = [];
  await page.route("**/*", (route) => {
    const url = route.request().url();
    if (url.startsWith(origin) || url.startsWith("data:") || url.startsWith("blob:")) return route.continue();
    page.outside.push(url);
    return route.abort();
  });
});

// The local server's small catalogue has no search index, so its search finds nothing. The search
// step is answered here with the local catalogue's real section 1(1); the check that follows is real.
const FOI_SECTION = {
  version_id: "ver-ng-foi-2011-local-1",
  source_id: "ng-foi-act-2011",
  language: "en", complete: true, unit: "provision",
  anchor_id: "anc-ng-foi-s1-1",
  jurisdiction_id: "ng",
  citation: "Freedom of Information Act 2011, s. 1(1)",
  text: "(1) Notwithstanding anything contained in any other Act, law or regulation, the right of any person to access or request information, whether or not contained in any written form, which is in the custody or possession of any public official, agency or institution howsoever described, is established.\n",
};
async function fixturePack() {
  const { createHash } = await import("node:crypto");
  const span_hash = createHash("sha256").update(FOI_SECTION.text).digest("hex");
  return {
    schema_version: "oa-evidence-1", status: "results", evidence: [{ ...FOI_SECTION, span_hash }],
    coverage: { degraded:[], unsupported:[], incomplete_evidence:false, omitted_units:0 },
  };
}
async function stubSearch(page) {
  await page.route("**/agents/mcp", async (route) => {
    const body = route.request().postDataJSON?.() || {};
    if (body?.params?.name !== "retrieve_evidence") return route.fallback();
    await page.evaluate((scope) => { (globalThis.__searchScopes ||= []).push(scope); }, body.params.arguments.jurisdictions || null).catch(() => {});
    const result = await fixturePack();
    return route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({ jsonrpc: "2.0", id: body.id, result: { content: [{ type: "text", text: JSON.stringify(result) }], isError: false } }),
    });
  });
}

const messageBox = (page) => page.locator("#composer-input");
const bands = (page) => page.locator("oa-receipt .band-text");

async function ask(page, question) {
  await messageBox(page).fill(question);
  await messageBox(page).press("Enter");
}

test.describe("Ask AI with Gemini Nano on this computer", () => {
  for (const edited of [false, true]) {
    test(edited ? "an edit cancels the question waiting for model discovery" :
      "an immediate question waits for model discovery and is sent once", async ({ page }) => {
      await installFakeNano(page, { defer: true });
      await stubSearch(page);
      await page.goto("/agents/#ask");
      const question = "In Nigeria, who can ask for information?";
      await ask(page, question);
      await ask(page, question);
      if (edited) await messageBox(page).fill("I changed my question.");
      await expect(page.locator('[data-kind="key-needed"]')).toHaveCount(0);
      await page.evaluate(() => globalThis.__finishDiscovery());
      await expect(page.locator("#open-provider-modal")).toContainText("Gemini Nano");
      if (edited) {
        await expect(messageBox(page)).toHaveValue("I changed my question.");
        expect(await page.evaluate(() => globalThis.__nanoPrompts)).toEqual([]);
        await expect(page.locator(".lc-msg-ai")).toHaveCount(0);
      } else {
        await expect(page.locator(".lc-msg-ai")).toHaveCount(1);
        await expect(bands(page).first()).toContainText("Quoted words found");
      }
      await expect(page.locator('[data-kind="key-needed"]')).toHaveCount(0);
    });
  }

  test("a question about a country Ask AI does not search gets no other country's law", async ({ page }) => {
    await installFakeNano(page);
    await stubSearch(page);
    await page.goto("/agents/#ask");
    await expect(page.locator("#provider-pill-label")).toHaveText("Gemini Nano · on this computer");
    await ask(page, "How long can the police hold someone in Ghana?");
    await expect(page.locator(".lc-msg-ai .lc-ai-text")).toContainText("did not look for an answer about Ghana");
    await expect(bands(page)).toHaveCount(0);
    expect(await page.evaluate(() => globalThis.__searchScopes || [])).toEqual([]);
    expect(page.outside).toEqual([]);
  });

  test("a city alone cannot select a law or spend a model call", async ({ page }) => {
    await installFakeNano(page);
    await stubSearch(page);
    await page.goto("/agents/#ask");
    await ask(page, "I live in Lagos. Who can ask for information?");
    await expect(page.locator(".lc-ai-text")).toContainText("Which jurisdiction should I use?");
    expect(await page.evaluate(() => globalThis.__searchScopes || [])).toEqual([]);
    expect(await page.evaluate(() => globalThis.__nanoPrompts)).toEqual([]);
  });

  test("with no key, Ask AI uses the on-device model and every quotation gets a receipt @smoke", async ({ page }) => {
    await installFakeNano(page);
    await stubSearch(page);
    await page.goto("/agents/#ask");
    await expect(page.locator("#provider-pill-label")).toHaveText("Gemini Nano · on this computer");
    await ask(page, "In Nigeria, who can ask for information under the Freedom of Information Act?");

    const answer = page.locator(".lc-msg-ai");
    await expect(answer).toHaveCount(1);
    await expect(answer.locator(".lc-ai-text")).toContainText("Plain answer from the stand-in model.");
    await expect(answer.locator(".lc-ai-text")).toContainText("Answered on this computer by Gemini Nano");
    await expect(bands(page)).toHaveCount(1);
    await expect(bands(page).first()).toContainText("Quoted words found");
    // The model was given the sections the site found, not asked from memory.
    const prompts = await page.evaluate(() => globalThis.__nanoPrompts);
    // The question as asked found sections that answer it: the model answered, then judged that the
    // words it quoted fit the question.
    expect(prompts).toHaveLength(2);
    expect(prompts[0]).toContain("Use ONLY the sections below");
    expect(prompts[1]).toContain("Decide whether words from a published law directly answer");
    expect(prompts[0]).toMatch(/=== \(Nigeria\) Freedom of Information Act 2011, s\. 1\(1\) ===/);
    // Sections are not numbered, so the model cannot take a list number for the law's.
    expect(prompts[0]).not.toMatch(/\[1\]/);
    // The question named only Nigeria.
    expect(await page.evaluate(() => globalThis.__searchScopes)).toEqual([["ng"]]);
    expect(page.outside).toEqual([]);

    // With no saved key there is nothing to switch back to, so the dialog offers no such button.
    await page.locator("#open-provider-modal").click();
    await expect(page.locator("#on-device")).toBeVisible();
    await expect(page.locator("#on-device-text")).toContainText("Ask AI answers with Gemini Nano on this computer");
    await expect(page.locator("#on-device-btn")).toBeHidden();
  });

  test("a quotation the model got wrong is shown as not found", async ({ page }) => {
    await installFakeNano(page);
    await stubSearch(page);
    await page.goto("/agents/#ask");
    await ask(page, "In Nigeria, who can ask for information? [altered]");
    await expect(page.locator(".lc-msg-ai")).toHaveCount(1);
    await expect(bands(page).first()).toContainText("Quoted words not found");
  });

  test("quote marks the model wraps around a quotation are not taken for the law's words", async ({ page }) => {
    await installFakeNano(page);
    await stubSearch(page);
    await page.goto("/agents/#ask");
    await ask(page, "In Nigeria, who can ask for information? [wrapped]");
    await expect(page.locator(".lc-msg-ai")).toHaveCount(1);
    await expect(bands(page).first()).toContainText("Quoted words found");
  });

  test("a long wait for Open Alvary's limit is reported to the visitor", async ({ page }) => {
    await installFakeNano(page);
    await page.route("**/agents/mcp", async (route) => {
      const body = route.request().postDataJSON?.() || {};
      if (body?.params?.name !== "retrieve_evidence") return route.fallback();
      return route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({ jsonrpc: "2.0", id: body.id, result: { isError: true, content: [{ type: "text", text: "rate_limited: try again in 40 seconds." }], structuredContent: { code: "rate_limited", retry_after_seconds: 40 } } }),
      });
    });
    await page.goto("/agents/#ask");
    await ask(page, "In Nigeria, who can ask for information?");
    await expect(page.locator("#thread-list")).toContainText("Too many questions from your connection just now. Try again in 40 seconds.");
  });

  test("a short wait for Open Alvary's limit is waited out, shown, and the answer still comes", async ({ page }) => {
    await installFakeNano(page);
    let limited = true;
    await page.route("**/agents/mcp", async (route) => {
      const body = route.request().postDataJSON?.() || {};
      if (body?.params?.name !== "retrieve_evidence") return route.fallback();
      if (limited) {
        limited = false;
        return route.fulfill({
          contentType: "application/json",
          body: JSON.stringify({ jsonrpc: "2.0", id: body.id, result: { isError: true, content: [{ type: "text", text: "rate_limited: try again in 2 seconds." }], structuredContent: { code: "rate_limited", retry_after_seconds: 2 } } }),
        });
      }
      const result = await fixturePack();
      return route.fulfill({ contentType: "application/json", body: JSON.stringify({ jsonrpc: "2.0", id: body.id, result: { content: [{ type: "text", text: JSON.stringify(result) }], isError: false } }) });
    });
    await page.goto("/agents/#ask");
    await ask(page, "In Nigeria, who can ask for information?");
    await expect(page.getByText("Waiting 2 seconds for Open Alvary's limit, then continuing…")).toBeVisible();
    await expect(page.locator(".lc-msg-ai")).toHaveCount(1);
    await expect(bands(page).first()).toContainText("Quoted words found");
    await expect(page.locator("#thread-list")).not.toContainText("Too many questions");
  });

  test("when the sections do not cover the question, nothing is quoted or checked", async ({ page }) => {
    await installFakeNano(page);
    await stubSearch(page);
    await page.goto("/agents/#ask");
    await ask(page, "In Nigeria, can my landlord lock my shop? [none]");
    // Whatever the model wrote, nothing it says about the law is shown without a checked quotation.
    await expect(page.locator(".lc-msg-ai .lc-ai-text")).toContainText("The published sections found do not answer this question.");
    await expect(page.locator(".lc-msg-ai .lc-ai-text")).not.toContainText("Open Alvary has no published section on this.");
    await expect(page.locator(".lc-msg-ai .lc-ai-text")).toContainText("Try naming the law or the country");
    await expect(page.locator("oa-receipt")).toHaveCount(0);
    // A miss is tried once more with the words a law would use.
    const prompts = await page.evaluate(() => globalThis.__nanoPrompts);
    expect(prompts[1]).toContain("Rewrite this question as 8 to 20 search words");
  });

  test("an answer whose quotation the model judges does not fit the question is not given", async ({ page }) => {
    await installFakeNano(page);
    await stubSearch(page);
    await page.goto("/agents/#ask");
    await ask(page, "In Nigeria, can my landlord lock me out of my shop? [unfit]");
    await expect(page.locator(".lc-msg-ai .lc-ai-text")).toContainText("The published sections found do not answer this question.");
    await expect(page.locator(".lc-msg-ai .lc-ai-text")).not.toContainText("Plain answer from the stand-in model.");
    await expect(page.locator(".lc-msg-ai .lc-ai-text")).toContainText("Try naming the law or the country");
    await expect(page.locator("oa-receipt")).toHaveCount(0);
  });

  test("the AI key dialog offers the download when the model is not on this computer yet", async ({ page }) => {
    await installFakeNano(page, { availability: "downloadable" });
    await page.goto("/agents/");
    await expect(page.locator("#provider-pill-label")).toHaveText("Add AI key (optional)");
    await page.locator("#open-provider-modal").click();
    const box = page.locator("#on-device");
    await expect(box).toBeVisible();
    await expect(page.locator("#on-device-btn")).toHaveText("Download and answer on this computer");
    await page.locator("#on-device-btn").click();
    await expect(page.locator("#provider-pill-label")).toHaveText("Gemini Nano · on this computer");
  });

  test("without an on-device model, nothing changes", async ({ page }) => {
    await page.addInitScript(() => {
      Object.defineProperty(globalThis, "LanguageModel", { value: undefined, configurable: true, writable: true });
    });
    await page.goto("/agents/");
    await expect(page.locator("#provider-pill-label")).toHaveText("Add AI key (optional)");
    await page.locator("#open-provider-modal").click();
    await expect(page.locator("#on-device")).toBeHidden();
  });
});

// The page's preset examples, on a computer without Gemini Nano: Firebase AI Logic's hybrid mode
// answers them with Gemini in the cloud, behind App Check. The Firebase library is replaced by a
// stand-in that records how it was asked (mode, model, App Check key) and answers like the stand-in
// model above; no request leaves this computer.
const FAKE_FIREBASE = `
  const reply = (prompt) => {
    if (prompt.startsWith("Decide whether")) return { answers: true };
    if (prompt.startsWith("Rewrite this question")) return { words: "marriage age" };
    const first = (prompt.match(/=== [^\\n]* ===\\n([\\s\\S]*?)(?:\\n\\n===|\\n\\nQuestion:)/) || [])[1] || "";
    const words = first.replace(/\\s+/g, " ").trim().split(" ");
    while (words.length && /^\\(?\\d+[a-z]?[).]?$/i.test(words[0])) words.shift();
    return { covered: true, quotes: [{ quote: words.slice(0, 12).join(" ") }], answer: "Plain answer from the stand-in cloud model." };
  };
  const log = (globalThis.__firebase ||= { models: [], appCheck: [], prompts: [] });
  export const InferenceMode = { PREFER_ON_DEVICE: "prefer_on_device", ONLY_ON_DEVICE: "only_on_device", ONLY_IN_CLOUD: "only_in_cloud" };
  export function initializeApp(config, name) { return { name }; }
  export class ReCaptchaV3Provider { constructor(key) { this.key = key; this.kind = "v3"; } }
  export class ReCaptchaEnterpriseProvider { constructor(key) { this.key = key; this.kind = "enterprise"; } }
  export function initializeAppCheck(app, options) { log.appCheck.push({ app: app.name, key: options.provider.key, kind: options.provider.kind }); }
  export class GoogleAIBackend {}
  export function getAI(app, options) { return { app: app.name, limited: options.useLimitedUseAppCheckTokens === true }; }
  export function getGenerativeModel(ai, params) {
    log.models.push({ app: ai.app, mode: params.mode, model: params.inCloudParams?.model || null, limited: ai.limited });
    return {
      initializeDeviceModel: async () => {},
      generateContent: async (prompt) => {
        log.prompts.push(prompt);
        if (globalThis.__cloudFails) throw new Error("AI: Error fetching from https://firebasevertexai.googleapis.com/...: AppCheck: 400 error.");
        return { response: { text: () => JSON.stringify(reply(prompt)) } }; },
    };
  }
`;

async function offerCloudExample(page, { available = true, fails = false } = {}) {
  await page.addInitScript((failing) => {
    Object.defineProperty(globalThis, "LanguageModel", { value: undefined, configurable: true, writable: true });
    globalThis.__cloudFails = failing;
  }, fails);
  await page.route("**/agents/vendor/firebase-ai.js", (route) => route.fulfill({ contentType: "text/javascript", body: FAKE_FIREBASE }));
  await page.route("**/agents/cloud-example", (route) => route.fulfill({ contentType: "application/json", body: JSON.stringify({ available }) }));
  await page.route("**/agents/agent-manifest.json", async (route) => {
    const manifest = await (await route.fetch()).json();
    manifest.llm_router.on_device.cloud_example = { model: "gemini-3.5-flash-lite", app_check_provider: "recaptcha-enterprise", app_check_site_key: "test-site-key" };
    return route.fulfill({ contentType: "application/json", body: JSON.stringify(manifest) });
  });
  await stubSearch(page);
}

test.describe("the page's examples, answered by Gemini in the cloud where Gemini Nano cannot run", () => {
  test("an example is sent only after the visitor agrees, through Firebase's hybrid mode with App Check @smoke", async ({ page }) => {
    await offerCloudExample(page);
    await page.goto("/agents/#ask");
    await page.locator("#try-question-2").click();
    const notice = page.locator(".lc-msg-note[data-kind='cloud-example']");
    await expect(notice).toContainText("answered by Gemini in Google's cloud, free");
    await expect(notice).toContainText("Your own questions are never sent this way");
    // Nothing goes anywhere before the visitor agrees: no model, no App Check.
    expect(await page.evaluate(() => globalThis.__firebase || null)).toBeNull();

    await notice.getByRole("button", { name: "Answer the example in the cloud" }).click();
    const answer = page.locator(".lc-msg-ai");
    await expect(answer).toHaveCount(1);
    await expect(answer.locator(".lc-ai-text")).toContainText("Plain answer from the stand-in cloud model.");
    await expect(answer.locator(".lc-ai-text")).toContainText("Answered by Gemini in Google's cloud, as a free example");
    await expect(bands(page).first()).toContainText("Quoted words found");

    const firebase = await page.evaluate(() => globalThis.__firebase);
    expect(firebase.appCheck).toEqual([{ app: "open-alvary-hybrid", key: "test-site-key", kind: "enterprise" }]);
    expect(firebase.models.length).toBeGreaterThan(0);
    for (const model of firebase.models) {
      expect(model).toEqual({ app: "open-alvary-hybrid", mode: "prefer_on_device", model: "gemini-3.5-flash-lite", limited: true });
    }
    // Only the example question went to the model, with the published section.
    expect(firebase.prompts[0]).toContain("Question: In Nigeria, what is the minimum age of marriage under the Child's Rights Act?");
    expect(page.outside).toEqual([]);
  });

  test("a question the visitor typed or edited is never sent to the cloud", async ({ page }) => {
    await offerCloudExample(page);
    await page.goto("/agents/#ask");
    await ask(page, "My landlord wants to lock my shop. Is that allowed?");
    await expect(page.locator(".lc-msg-note[data-kind='key-needed']")).toBeVisible();
    await expect(page.locator(".lc-msg-note[data-kind='cloud-example']")).toHaveCount(0);
    expect(await page.evaluate(() => globalThis.__firebase || null)).toBeNull();
  });

  test("where Google's free tier may not serve the visitor, the example asks for a key as before", async ({ page }) => {
    await offerCloudExample(page, { available: false });
    await page.goto("/agents/#ask");
    await page.locator("#try-question-2").click();
    await expect(page.locator(".lc-msg-note[data-kind='key-needed']")).toBeVisible();
    await expect(page.locator(".lc-msg-note[data-kind='cloud-example']")).toHaveCount(0);
    expect(await page.evaluate(() => globalThis.__firebase || null)).toBeNull();
  });

  test("when App Check or the cloud fails, the reader is told plainly, with no advice about a key they never gave", async ({ page }) => {
    await offerCloudExample(page, { fails: true });
    await page.goto("/agents/#ask");
    await page.locator("#try-question-2").click();
    await page.locator(".lc-msg-note[data-kind='cloud-example']").getByRole("button", { name: "Answer the example in the cloud" }).click();
    const thread = page.locator("#thread-list");
    await expect(thread).toContainText("Gemini in the cloud could not be reached from this browser");
    await expect(thread).not.toContainText("check the key and model");
    await expect(page.locator(".lc-msg-ai")).toHaveCount(0);
  });
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 412, height: 839 }, hasTouch: true });

  test("a tap on a button in the thread lands, though the composer folds (found on a phone, 29 November)", async ({ page }) => {
    await offerCloudExample(page);
    await page.goto("/agents/#ask");
    await page.locator("#try-question-2").tap();
    const notice = page.locator(".lc-msg-note[data-kind='cloud-example']");
    await expect(notice).toBeVisible();
    // The reader has tapped into the box (the keyboard is up), so the composer is open when they tap.
    await page.locator("#composer-input").tap();
    await expect(page.locator("#composer-dock")).toHaveClass(/is-open/);
    await page.waitForTimeout(500);
    await notice.getByRole("button", { name: "Answer the example in the cloud" }).tap();
    await expect(page.locator(".lc-msg-ai .lc-ai-text")).toContainText("Answered by Gemini in Google's cloud");
    await expect(page.locator("#composer-dock")).not.toHaveClass(/is-open/);
  });
});
