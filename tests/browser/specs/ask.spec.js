// Real Ask UI with synthetic NDJSON responses. No provider or external site.
import { expect, test } from "@playwright/test";
const url = `http://127.0.0.1:${process.env.RECORD_PAGE_PORT || 8774}/ask`;
const usage = { state: "ok", used_percent: 6, resets_on: "2027-01-01", runs_out_on: null };
const org = { id: "org_one", name: "First", usage, paused: false };
const state = {
  conversation_scope: "session",
  csrf: "test",
  jurisdictions: [{ id: "ng", name: "Nigeria" }],
  organisations: [org],
};
const source = (n) => ({
  n,
  source_id: "law",
  citation: `Example Act, s. ${n}`,
  anchor_id: `part-${n}`,
  part: 0,
  url: `/sources/law#part-${n}`,
  heading: "Fees",
  text: "A fee of one unit is payable.",
  changes: [],
  status: "unknown",
  changes_note: "",
});
const complete = [
  { type: "sources", items: [source(1), source(2)] },
  { type: "text", text: 'A fee of "two units" applies [2]. See [93].' },
  {
    type: "done",
    status: "ok",
    proof: "signed",
    cited: [2],
    quotes: [{ quote: "two units", ok: false, n: null }],
    invalid_citations: ["93"],
  },
  { type: "usage", usage: { ...usage, state: "low", used_percent: 80 } },
];
async function serve(page, streams = [complete], init = state) {
  const posts = [];
  await page.route("**/console/api/v1/ask", (route) => {
    if (route.request().method() === "GET") return route.fulfill({ json: init });
    posts.push(route.request().postDataJSON());
    const events = streams[posts.length - 1] ?? complete;
    return route.fulfill({ contentType: "application/x-ndjson", body: events.map((e) => JSON.stringify(e) + "\n").join("") });
  });
  await page.goto(url);
  await expect(page.getByRole("button", { name: "Ask", exact: true })).toBeEnabled();
  return posts;
}
async function send(page, question) {
  const input = page.getByRole("textbox", { name: /Your .*question/ });
  await input.fill(question);
  await input.press("Enter");
  await expect(page.locator(".ask-answer").last()).toHaveAttribute("aria-busy", "false");
}

test("keyboard citations, failed checks, signed follow-up and new conversation", async ({ page }) => {
  const posts = await serve(page);
  await send(page, "How much?");
  await expect(page.locator(".ask-wrong")).toContainText("two units");
  const cite = page.getByRole("button", { name: "Source 2", exact: true });
  await cite.focus();
  await cite.press("Enter");
  await expect(page.locator(".ask-source")).toBeFocused();
  await expect(page.locator(".ask-source-name")).toHaveAttribute("href", "/sources/law#part-2");
  await expect(page.getByText(/80%/)).toContainText("1 January");
  await expect(page.getByText(/source number.*could not be verified/i)).toBeVisible();
  await send(page, "Explain.");
  expect(posts[1].history[0].proof).toBe("signed");
  expect(posts[1].history[0].sources).toEqual([{ n: 2, source_id: "law", anchor_id: "part-2", part: 0 }]);
  await page.getByRole("button", { name: "New conversation" }).click();
  await expect(page.getByLabel("Your question")).toBeFocused();
  await expect(page.locator(".ask-turn")).toHaveCount(0);
});

test("a dropped connection is announced and a retry excludes the failed turn", async ({ page }) => {
  const posts = await serve(page, [complete.slice(0, 2), complete]);
  await send(page, "First");
  await expect(page.getByRole("alert")).toContainText("connection was lost");
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.locator(".ask-wrong")).toHaveCount(1);
  expect(posts[1].history).toEqual([]);
});

test("no old conversation or controls when the service is off", async ({ page }) => {
  await serve(page);
  await send(page, "Old question");
  await page.unroute("**/console/api/v1/ask");
  await page.route("**/console/api/v1/ask", (r) => r.fulfill({ status: 404 }));
  await page.reload();
  await expect(page.getByText(/isn't available/)).toBeVisible();
  await expect(page.getByText("Old question")).toHaveCount(0);
  await expect(page.locator(".ask-box")).toHaveCount(0);
});

test("long answers and organisation names fit on a narrow phone", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  await serve(
    page,
    [
      [
        { type: "sources", items: [{ ...source(1), heading: "H".repeat(180) }] },
        { type: "text", text: "Long answer ".repeat(360) + "[1]" },
        { type: "done", status: "ok", proof: "ok", cited: [1], quotes: [] },
      ],
    ],
    {
      ...state,
      organisations: [
        { ...org, name: "A".repeat(90) },
        { ...org, id: "org_two" },
      ],
    },
  );
  await send(page, "Phone");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
  await expect(page.getByRole("button", { name: "Source 1" })).toBeVisible();
});

test("an interrupted answer is recoverable after a reload", async ({ page }) => {
  await serve(page);
  await page.route(
    "**/console/api/v1/ask",
    (route) => (route.request().method() === "GET" ? route.fallback() : new Promise(() => {})),
    { times: 1 },
  );
  await page.getByLabel("Your question").fill("Slow question");
  await page.getByLabel("Your question").press("Enter");
  await expect(page.getByRole("button", { name: "Stop" })).toBeVisible();
  await page.reload();
  await expect(page.getByText(/stopped before/)).toBeVisible();
  await page.getByRole("button", { name: "Ask again" }).click();
  await expect(page.locator(".ask-wrong")).toHaveCount(1);
});

for (const path of ["/", "/pricing"]) {
  test(`no assistant offer on ${path} before availability is known`, async ({ page }) => {
    let release;
    const waiting = new Promise((resolve) => {
      release = resolve;
    });
    await page.route("**/console/api/v1/ask", async (route) => {
      await waiting;
      await route.fulfill({ status: 404 });
    });
    try {
      await page.setViewportSize({ width: 320, height: 680 });
      await page.goto(new URL(path, url).href);
      await expect(page.locator("[data-waiting]")).toHaveCount(1);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
      expect(await page.locator("main").textContent()).not.toMatch(
        /Sign in to ask|AI assistant|AI usage|Every quotation checked/,
      );
    } finally {
      release();
    }
    await expect(page.locator("[data-waiting]")).toHaveCount(0);
  });
}

test("session expiry keeps the pending question and hides earlier answers", async ({ page }) => {
  await serve(page);
  await send(page, "Earlier question");
  await page.route("**/console/api/v1/ask", (r) => r.fulfill({ status: 401, json: {} }), { times: 1 });
  await page.getByLabel("Your next question").fill("A new question");
  await page.getByLabel("Your next question").press("Enter");
  await expect(page.getByRole("button", { name: "Sign in to ask" })).toBeVisible();
  await expect(page.getByLabel("Your question")).toHaveValue("A new question", { timeout: 2500 });
  await expect(page.getByText("Earlier question")).toHaveCount(0);
});

test("a new sign-in cannot open an old tab's conversation", async ({ page }) => {
  await serve(page, [complete], { ...state, conversation_scope: "session-one" });
  await send(page, "Earlier question");
  await page.route("**/console/api/v1/ask", (r) => r.fulfill({ json: { ...state, conversation_scope: "session-two" } }));
  await page.reload();
  await expect(page.getByLabel("Your question")).toBeVisible();
  await expect(page.getByText("Earlier question")).toHaveCount(0);
});

test("a final answer that uses the allowance pauses further questions", async ({ page }) => {
  await serve(page, [[...complete, { type: "usage", usage: { ...usage, state: "used_up", used_percent: 100 } }]]);
  await send(page, "How much?");
  await expect(page.getByText(/100%/)).toContainText("1 January");
  await expect(page.getByRole("button", { name: "Ask", exact: true })).toBeDisabled();
});

test("Stop retains the question and lets the reader try again", async ({ page }) => {
  await serve(page);
  let release;
  const waiting = new Promise((resolve) => {
    release = resolve;
  });
  await page.route(
    "**/console/api/v1/ask",
    async (r) => {
      await waiting;
      await r.abort();
    },
    { times: 1 },
  );
  try {
    await page.getByLabel("Your question").fill("Stop this question");
    await page.getByLabel("Your question").press("Enter");
    await page.getByRole("button", { name: "Stop", exact: true }).click();
    await expect(page.getByText(/stopped before/)).toBeVisible();
  } finally {
    release();
  }
  await page.getByRole("button", { name: "Ask again" }).click();
  await expect(page.locator(".ask-wrong")).toHaveCount(1);
});

test("a reader already answering a question is offered the console", async ({ page }) => {
  await serve(page);
  await send(page, "New question");
  await expect(page.locator(".header-signin")).toHaveText("Console", { timeout: 2500 });
  await expect(page.locator(".header-signin")).toHaveAttribute("href", "/console");
});

for (const width of [1280, 860, 390])
  test(`a short follow-up answer stands right under its question at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const short = [
      { type: "sources", items: [] },
      { type: "text", text: "OpenAlvary does not hold a matching text." },
      { type: "done", status: "ok", proof: "signed", cited: [], quotes: [] },
    ];
    await serve(page, [short, short]);
    await send(page, "First?");
    await send(page, "Second?");
    const question = await page.locator(".ask-question").last().boundingBox();
    const answer = await page.locator(".ask-answer").last().boundingBox();
    expect(answer.y - (question.y + question.height)).toBeLessThan(40);
    expect(question.height).toBeLessThan(80);
  });
