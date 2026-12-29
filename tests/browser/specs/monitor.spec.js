// Run the built console against a scripted account. A rename must preserve the
// exact kinds saved before treatment announcements were retired.
import { expect, test } from "@playwright/test";

const site = `http://127.0.0.1:${Number(process.env.RECORD_PAGE_PORT || 8774)}`;

test("renaming an older monitor keeps its original change types", async ({ page }) => {
  await openMonitor(page, previous);
  const body = await rename(page);
  expect(body.filters.type).toEqual(previous);
  await page.getByRole("button", { name: "New monitor" }).first().click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await expect(page.getByRole("checkbox", { name: "Treatment" })).toHaveCount(0);
});

test("clearing every visible kind restores the default selection", async ({ page }) => {
  await openMonitor(page, previous);
  const kinds = page.getByRole("group", { name: "Kinds of change" });
  const checked = kinds.getByRole("checkbox", { checked: true });
  await expect(checked).toHaveCount(10);
  for (let i = 0; i < 10; i++) await checked.first().click();
  await expect(checked).toHaveCount(0);
  await expectKinds(page, []);
});

test("keeping just one visible kind drops the reserved kinds", async ({ page }) => {
  await openMonitor(page, previous);
  const kinds = page.getByRole("group", { name: "Kinds of change" });
  const selected = kinds.getByRole("checkbox", { checked: true });
  await expect(selected).toHaveCount(10);
  for (let i = 0; i < 9; i++) await selected.last().click();
  await expect(kinds.getByRole("checkbox", { name: "Added" })).toBeChecked();
  await expectKinds(page, ["catalogue_added"]);
});

test("the default kinds alone are a valid saved filter", async ({ page }) => {
  await openMonitor(page, defaults, []);
  await expectKinds(page, defaults);
});

test("a references-only monitor stays references-only on rename", async ({ page }) => {
  await openMonitor(page, ["reference_recorded"]);
  await expectKinds(page, ["reference_recorded"]);
});

test("opting into references on an ordinary monitor keeps the defaults", async ({ page }) => {
  await openMonitor(page, defaults);
  await page.getByRole("checkbox", { name: /Reviewed references/ }).check();
  await expectKinds(page, [...defaults, "reference_recorded"]);
});

test("removing only the retired kind leaves the other saved kinds intact", async ({ page }) => {
  await openMonitor(page, previous);
  const retired = page.getByRole("checkbox", { name: "Treatment" });
  await expect(retired).toBeChecked();
  await retired.click();
  await expect(retired).toHaveCount(0);
  await expect(page.getByText(/Treatment is retired/)).toHaveCount(0);
  await expectKinds(page, defaults);
});

async function expectKinds(page, expected) {
  const preview = page.getByRole("button", { name: "Preview recent changes" });
  await expect(preview).toBeEnabled();
  const request = page.waitForRequest((r) => r.method() === "POST" && r.url().endsWith("/watches/preview"));
  await preview.click();
  expect((await request).postDataJSON().filters.type).toEqual(expected);
  expect((await rename(page)).filters.type).toEqual(expected);
}

async function rename(page) {
  await page.locator("#watch-name").fill("Renamed");
  const save = page.getByRole("button", { name: "Save monitor" });
  await expect(save).toBeEnabled();
  const patch = page.waitForRequest((r) => r.method() === "PATCH" && r.url().endsWith("/watches/original"));
  await save.click();
  const body = (await patch).postDataJSON();
  expect(body.name).toBe("Renamed");
  return body;
}

const defaults = [
  "catalogue_added", "coverage_changed", "legal_effect_recorded", "membership_recorded",
  "metadata_corrected", "proposal_recorded", "rights_changed", "source_publication_observed",
  "suspension_recorded", "text_version_published", "withdrawal",
];
const previous = [...defaults, "treatment_recorded"].sort();

for (const [label, saved] of [
  ["previous defaults", previous],
  ["Treatment alone", ["treatment_recorded"]],
]) {
  test(`a monitor with ${label} can be renamed without offering a retired preview`, async ({ page }) => {
    const previews = [];
    page.on("request", (request) => {
      if (request.url().endsWith("/watches/preview")) previews.push(request.url());
    });
    await openMonitor(page, saved);
    const preview = page.getByRole("button", { name: "Preview recent changes" });
    await expect(preview).toBeDisabled();
    await expect(preview).toHaveAccessibleDescription(/Treatment is retired.*can rename.*Preview is unavailable/);
    await expect(page.getByText(/Treatment is retired/)).toBeVisible();
    expect((await rename(page)).filters.type).toEqual(saved);
    expect(previews).toEqual([]);
  });
}

test("the list distinguishes references alone, default changes and specific kinds", async ({ page }) => {
  await listMonitors(page, [
    { id: "references", name: "Citations", type: ["reference_recorded"] },
    { id: "both", name: "All news", type: [...defaults, "reference_recorded"].sort() },
    { id: "custom", name: "Selected", type: ["metadata_corrected", "reference_recorded"] },
    { id: "ordinary", name: "Ordinary", type: defaults },
  ]);
  const row = (name) => page.getByRole("row").filter({
    has: page.getByRole("button", { name: `Edit ${name}`, exact: true }),
  });
  await expect(row("Citations")).toContainText("Nigeria · Reviewed references only · started");
  await expect(row("All news")).toContainText("Nigeria · All default changes and reviewed references · started");
  await expect(row("Selected")).toContainText("Nigeria · Corrected · Reviewed references · started");
  await expect(row("Ordinary")).toContainText("Nigeria · started");
});

async function openMonitor(page, saved, jurisdiction = ["ng"]) {
  await listMonitors(page, [{ id: "original", name: "Nigeria", type: saved, jurisdiction }]);
  await page.getByRole("button", { name: "Edit Nigeria" }).click();
}

test("inbox shows the reference qualification once and keeps other notes", async ({ page }) => {
  const note = "No assessment of judicial treatment.";
  const items = ["A reference was recorded. " + note, "A reference was recorded."].map((summary, id) => ({
    id: String(id), watch: { name: "Citations" }, read: true,
    event: {
      event_type: "reference_recorded", committed_at: "2026-12-01T00:00:00Z", summary,
      card: { lines: [{ label: "Related title", value: "Register" }], dates: [], notes: [note, "Source available."] },
    },
  }));
  await listMonitors(page, [], items);
  await page.getByRole("tab", { name: /Inbox/ }).click();
  const rows = page.locator(".inbox > li");
  await expect(rows).toHaveCount(2);
  for (const row of await rows.all()) {
    expect((await row.innerText()).split(note)).toHaveLength(2);
    await expect(row).toContainText("Register");
    await expect(row).toContainText("Source available.");
  }
});

async function listMonitors(page, selections, items = [], extra = {}) {
  const watches = selections.map(({ id, name, type, jurisdiction = ["ng"], ...more }) => ({
    id, name, mine: true, visibility: "private", state: "active",
    email: "weekly", revision: 1, activated_at: "2026-12-01T00:00:00Z",
    filters: { jurisdiction, type, class: [], work: [], language: [], q: null }, ...more,
  }));
  const access = { state: "active", tier: { id: "developer", name: "Developer", includes: ["api"] }, scope: { all: true } };
  const replies = {
    me: {
      person: { id: "person", display_name: "Amina", email: "amina@example.org", second_factor: "off" },
      csrf: "fixture", organisations: [{ id: "demo", name: "Example", role: "owner", state: "active", access }],
      policies: { current: {}, pending: [], paths: {} }, invitations: [],
    },
    projects: { projects: [] },
    preview: { events: [], coverage: { wording: "No matches." }, issuers: [] },
    watches: { watches, limits: { watches: 10, used: watches.length, digest: "daily", shared: true }, default_kinds: defaults },
    "watch-packs": { packs: [] },
    inbox: { items, coverage: { status: [], not_covered: [], wording: "" } },
    "change-coverage": { jurisdictions: [{ id: "ng", name: "Nigeria", works: 1 }] },
    ...extra,
  };
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.origin !== site) return route.abort();
    if (url.pathname === "/console/monitor") {
      const response = await route.fetch({ url: site + "/console.html" });
      return route.fulfill({ response });
    }
    if (url.pathname.startsWith("/console/api/") || url.pathname.startsWith("/site/")) {
      const reply = replies[url.pathname.split("/").at(-1)] ?? {};
      if (typeof reply === "function") return route.fulfill(reply(url, route.request()));
      return route.fulfill({ json: reply });
    }
    return route.continue();
  });

  await page.goto(site + "/console/monitor");
  await page.getByRole("tab", { name: /Your monitors/ }).click();
}

test("on a phone each monitor is a card that fits, under a bar no taller than itself", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 1200 });
  const name = "Electricity tariffs and grid connection orders";
  await listMonitors(page, [{ id: "one", name, type: defaults }]);
  const card = page.locator(".monitors-table tbody tr");
  await expect(card).toContainText(name);
  const fits = await page.evaluate(() => {
    const wide = [...document.querySelectorAll(".monitors-table, .monitors-table td")].filter((n) => n.scrollWidth > n.clientWidth + 1);
    const side = document.querySelector(".side");
    return {
      wide: wide.length, page: document.documentElement.scrollWidth <= innerWidth,
      band: side.getBoundingClientRect().height - side.querySelector(".side-top").getBoundingClientRect().height,
    };
  });
  expect(fits.wide).toBe(0);
  expect(fits.page).toBe(true);
  expect(fits.band).toBeLessThanOrEqual(2);
  for (const action of ["Edit", "Pause", "Delete"]) await expect(card.getByRole("button", { name: action })).toBeInViewport();
  await card.screenshot({ path: test.info().outputPath("monitor-card.png") });
  await page.screenshot({ path: test.info().outputPath("monitors-375.png") });
});

const nothing = { status: [], not_covered: [], wording: "No matching records were observed." };
const matched = (id, more = {}) => ({
  id, watch: { id: "one", name: "Banking" }, also: [], read: false, match_reasons: { matched: ["jurisdiction", "q"] },
  event: {
    event_type: "metadata_corrected", committed_at: "2026-12-01T23:30:00Z", summary: `Change ${id}.`,
    work: { id: "ng-act", title: `Act ${id}`, url: "https://example.org/sources/ng-act" },
    card: { lines: [{ label: "Changed by", value: "Amending Act", work_id: "ng-amending" }], dates: [], notes: [] },
  },
  ...more,
});
const inboxTab = (page) => page.getByRole("tab", { name: /Inbox/ }).click();

test("the inbox shows older matches, why each matched, and links the records a change names", async ({ page }) => {
  const asked = [];
  await listMonitors(page, [{ id: "one", name: "Banking", type: defaults }], [], {
    notifications: { timezone: "Africa/Lagos" },
    inbox: (url) => {
      asked.push(url.searchParams.get("before"));
      return { json: url.searchParams.get("before")
        ? { items: [matched("b")], next: null, coverage: nothing }
        : { items: [matched("a")], next: "2026-12-01T00:00:00+00:00~inb_a", coverage: nothing } };
    },
  });
  await inboxTab(page);
  const rows = page.locator(".inbox > li");
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText("Matched by country, keyword");
  await expect(rows.first()).toContainText("1 Dec 2026, 23:30 UTC (2 Dec, 00:30 in Lagos)");
  await expect(rows.first().getByRole("link", { name: /Amending Act/ })).toHaveAttribute("href", "/sources/ng-amending");
  await page.getByRole("button", { name: "Show older matches" }).click();
  await expect(rows).toHaveCount(2);
  expect(asked.at(-1)).toBe("2026-12-01T00:00:00+00:00~inb_a"); // the plus sign arrives as it was sent
  await expect(page.getByRole("button", { name: "Show older matches" })).toHaveCount(0);
});

test("the inbox can be narrowed, and marking read touches only what is shown", async ({ page }) => {
  let sent = null;
  const asked = [];
  await listMonitors(page, [{ id: "one", name: "Banking", type: defaults }, { id: "two", name: "Tax", type: defaults }], [], {
    inbox: (url) => (asked.push(url.search), { json: { items: [matched("a")], next: null, coverage: nothing } }),
    read: (_, request) => ((sent = request.postDataJSON()), { status: 204, body: "" }),
  });
  await inboxTab(page);
  await page.getByLabel("Monitor", { exact: true }).selectOption({ label: "Banking" });
  await page.getByLabel("Unread only").check();
  await expect.poll(() => asked.at(-1)).toBe("?watch=one&unread=true");
  await page.getByRole("button", { name: "Mark these read" }).click();
  await expect.poll(() => sent).toEqual({ ids: ["a"] });
  await expect(page.getByRole("heading", { name: "Latest matches" })).toBeFocused();
});

for (const [label, state, delivery, heading, words] of [
  ["never compared", "active", { late: true, matched_through: null, catching_up: 0, email: null }, "Not compared yet", /have not been compared/],
  ["late", "active", { late: true, matched_through: "2026-12-01T00:00:00Z", catching_up: 0, email: null }, "No matches yet", /recorded after 1 Dec 2026, 00:00 UTC/],
  ["paused", "paused", { late: false, matched_through: "2026-12-01T00:00:00Z", catching_up: 0, email: null }, "Your monitors are paused", /Resume it/],
  ["an email that failed", "active", { late: false, matched_through: "2026-12-01T00:00:00Z", catching_up: 0, email: { cadence: "weekly", outcome: "failed" } }, "No matches yet", /weekly email was not sent/],
  ["an email in doubt", "active", { late: false, matched_through: "2026-12-01T00:00:00Z", catching_up: 1, email: { cadence: "daily", outcome: "uncertain" } }, "No matches yet", /daily email may not have arrived/],
]) {
  test(`an empty inbox says why: ${label}`, async ({ page }) => {
    await listMonitors(page, [{ id: "one", name: "Banking", type: defaults, state }], [], {
      inbox: { items: [], next: null, delivery, coverage: { ...nothing, status: [{ id: "ng", name: "Nigeria", state: "incomplete", wording: "Known gaps in what is held." }] } },
    });
    await inboxTab(page);
    await expect(page.getByRole("heading", { name: heading })).toBeVisible();
    await expect(page.getByText(words).first()).toBeVisible();
    await expect(page.getByText("Known gaps in what is held.")).toBeVisible(); // a gap is never behind a click
  });
}

test("the two tabs are one stop, moved between with the arrow keys", async ({ page }) => {
  await listMonitors(page, [{ id: "one", name: "Banking", type: defaults }]);
  const tab = (name) => page.getByRole("tab", { name });
  await tab(/Your monitors/).press("ArrowLeft");
  await expect(tab(/Inbox/)).toBeFocused();
  await expect(tab(/Inbox/)).toHaveAttribute("aria-selected", "true");
  await expect(tab(/Your monitors/)).toHaveAttribute("tabindex", "-1");
  await expect(page.getByRole("tabpanel", { name: /Inbox/ })).toBeVisible();
});

test("resuming offers what was missed, and goes on from now unless it is asked for", async ({ page }) => {
  const sent = [];
  page.on("request", (r) => r.method() === "PATCH" && sent.push(r.postDataJSON()));
  await listMonitors(page, [{ id: "one", name: "Banking", type: defaults, state: "paused", paused_at: "2026-01-01T00:00:00Z" }]);
  const resume = page.getByRole("button", { name: "Resume Banking" });
  await resume.click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("radio", { name: /Continue from now/ })).toBeChecked();
  await expect(dialog).toContainText("The last 7 days only");
  await dialog.getByRole("button", { name: "Resume monitor" }).click();
  await expect.poll(() => sent.at(-1)).toEqual({ state: "active" });
  await resume.click();
  await dialog.getByRole("radio", { name: /Also match what it missed/ }).check();
  await dialog.getByRole("button", { name: "Resume monitor" }).click();
  await expect.poll(() => sent.at(-1)).toEqual({ state: "active", catch_up: true });
});

test("an email choice that is not saved says so and shows what is saved", async ({ page }) => {
  await listMonitors(page, [{ id: "one", name: "Shared", type: defaults, mine: false, email: "off" }], [], {
    email: () => ({ status: 503, json: { error: { code: "unavailable", message: "Try again in a moment." } } }),
  });
  const choice = page.getByLabel("Email for Shared");
  await choice.selectOption("weekly");
  await expect(page.getByRole("alert")).toBeVisible();
  await expect(choice).toHaveValue("off");
});

test("the inbox fits a phone", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 1200 });
  const long = matched("a", { watch: { id: "one", name: "Electricity tariffs and grid connection orders" } });
  await listMonitors(page, [{ id: "one", name: long.watch.name, type: defaults }], [long, matched("b", { read: true })]);
  await inboxTab(page);
  await expect(page.locator(".inbox > li")).toHaveCount(2);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({ path: test.info().outputPath("inbox-375.png") });
  await page.setViewportSize({ width: 1200, height: 900 });
  await page.screenshot({ path: test.info().outputPath("inbox-1200.png") });
});

test("a delivery from another member's private monitor says how it went, and nothing of what it was", async ({ page }) => {
  const endpoint = {
    id: "hook", url: `https://hooks.example.test/open-alvary/${"b3f9".repeat(30)}`, state: "active", watch_ids: ["one"], private_watches: 1,
    signing_keys: [], failure: { consecutive_failures: 0, first_failure_at: null, last_error: null },
    last_delivery: null, created_at: "2026-12-01T00:00:00Z", verified_at: "2026-12-01T00:00:00Z",
  };
  const delivery = {
    state: "delivered", attempts: 1, last_status: 200, last_error: null, replay_of: null,
    created_at: "2026-12-01T00:00:00Z", next_attempt_at: "2026-12-01T00:00:00Z",
  };
  await listMonitors(page, [{ id: "one", name: "Banking", type: defaults }], [], {
    webhooks: { endpoints: [endpoint], limit: 5, used: 1 },
    deliveries: { deliveries: [
      { ...delivery, id: "dlv_mine", event_id: "evt_1", event_type: "metadata_corrected" },
      { ...delivery, id: "dlv_theirs", event_id: null, event_type: null, private: true },
    ] },
  });
  await page.getByRole("link", { name: "Webhooks" }).first().click();
  await page.getByRole("button", { name: /Deliveries/ }).click();
  const dialog = page.getByRole("dialog"), row = (id) => dialog.getByRole("row").filter({ hasText: id });
  await expect(row("dlv_theirs")).toContainText("From another member’s private monitor");
  await expect(row("dlv_theirs")).toContainText("HTTP 200");
  await expect(row("dlv_theirs").getByRole("button")).toHaveCount(0);
  await expect(row("dlv_theirs")).toContainText("Only the monitor’s owner can replay it");
  await expect(row("dlv_mine").getByRole("button", { name: "Replay" })).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("deliveries-1280.png") });
  await page.setViewportSize({ width: 375, height: 812 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  // Every cell is inside the dialog: a keyboard cannot scroll a table that holds no control (V20).
  const edge = await dialog.evaluate((el) => el.getBoundingClientRect().right);
  expect(edge).toBeLessThanOrEqual(375); // a long endpoint wraps in it
  for (const cell of await dialog.getByRole("cell").all())
    expect((await cell.boundingBox()).x + (await cell.boundingBox()).width).toBeLessThanOrEqual(edge);
  await expect(row("dlv_theirs")).toContainText("HTTP 200");
  await expect(row("dlv_mine").getByRole("button", { name: "Replay" })).toBeInViewport();
  await page.screenshot({ path: test.info().outputPath("deliveries-375.png") });
});
