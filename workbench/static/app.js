"use strict";

// Review workbench client. Everything is rendered with DOM APIs and textContent; the only HTML
// inserted is the server-escaped machine reading. No inline handlers (strict CSP).

const app = { me: null, csrf: "", dirty: false, view: null, turn: 0 };
const KIND_LABEL = {
  differs: "reads differently",
  only_in_primary: "not seen by the check readings",
  missing_from_primary: "only in the check readings",
  marker_conflict: "check readings give different numbers",
  moved: "placed differently",
  not_aligned: "articles differ between the language versions",
  heading_form: "article heading printed in an unusual form",
  heading_long: "check where this heading ends",
  borrowed_ocr: "the page is a picture; its text came from someone else's OCR: check it word by word",
  one_reading: "read once: no second reading has checked this page's words (a picture read by our OCR, or a web page's own text): review it whole",
  title_from_listing: "no title in the text was recognised: the title is the source's file name; check it against the page",
  version_by_page: "this language's heading was not recognised: its text was found by the pages the other languages share; check where it begins and ends",
  version_cut_by_page: "this version ran on past its end: it was cut where the next text begins in the other languages; check its last page",
  page_lost: "a page of this file has printed words that are in no document: read it in the official copy and add its text",
  unsure_words_dropped: "words the OCR was unsure of and the second reading did not see (often the other side of the sheet showing through) were left out",
  number_differs: "the number is printed differently in two places",
  reading_differs: "scanned page: Document AI read words differently from the OCR layer; Document AI's are shown",
  accents_restored: "scanned page: accents restored by Document AI where the OCR layer dropped them",
  text_layer_differs: "the PDF's own text reads differently from the page image (Google's OCR); the PDF's words are kept: check them against the image",
  accents_missing: "the page prints accents the PDF's own text lacks: check them against the image",
  check_unclear: "the image is too unclear here for Google's OCR to check the PDF's words: check them against the image",
  // A judgment published as a web page (the National Industrial Court's portal, ingestion/nicn.py).
  naira_sign_restored: "the page printed the naira sign as \"?\": restored as ₦; check the amount against the official source",
  naira_sign_struck: "the page typed the naira sign as a struck-through \"N\" before the amount: given as ₦",
  encoding_fault: "the page's text was encoded twice here (\"â€™\" for \"’\"): left as published; correct it",
  invalid_bytes: "the page has bytes here that are not text: left as published; check the words against the official source",
  masked_words: "the page itself masks these words with asterisks: get them from the court's certified copy",
  text_incomplete: "the portal may hold only part of this judgment: check against the court's certified copy",
  image_not_published: "the page refers to an image the portal never published: its content is missing",
  paragraphs_not_marked: "the page gives the judgment as one run of text: its paragraphs were cut at sentence ends; set them",
  lines_joined: "the page gives the judgment line by line: paragraphs were joined from its lines; check where each begins and ends",
  no_printed_header: "the page prints no header of its own: the details come from the portal's catalogue",
  other_court: "the portal posted another court's decision: check its details and whether it belongs here",
  editorial_matter: "a law report's editorial summaries are printed with the judgment: not the court's words",
  long_paragraph_split: "a paragraph too long for one unit was cut at a sentence end: the parts are one paragraph",
  markup_as_text: "the portal printed this judgment's web-page code as text: it was read as the page it describes",
  editorial_left_out: "a law report's summaries printed before the judgment were left out: not the court's words (kept beside the reading)",
};
const DECISION_LABEL = { keep: "kept as read", use_check: "used check reading", edited: "edited by hand", dismissed: "dismissed" };
// What a page still needs (/api/documents/{id} pages[].todo); audit pages are "review" pages too.
const TODO_LABEL = { review: "to review against the image", flags: "flags to resolve" };

// --- small helpers -----------------------------------------------------------------------------

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "on") for (const [event, fn] of Object.entries(value)) node.addEventListener(event, fn);
    else if (key === "value") node.value = value;
    else if (key === "checked") node.checked = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function toast(message) {
  const box = document.getElementById("toast");
  box.textContent = message;
  box.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => box.classList.remove("show"), 3500);
}

// Google's Identity-Aware Proxy checks every request before it reaches the workbench. When the proxy's
// own session ends it redirects a request to Google's sign-in, which this page's CSP blocks, leaving a bare
// network failure. Marked as a background request, it answers 401 instead (Google's "Expired session
// responses"). That 401 is the proxy's, not ours: every answer the workbench gives is JSON.
const BACKGROUND = { "X-Requested-With": "XMLHttpRequest" };
const RENEW_URL = "/?gcp-iap-mode=DO_SESSION_REFRESH";
const proxy = { renewed: null, resolve: null, poll: null, window: null };

// --- multi-agent tab label, claim tokens, and lease heartbeat (§3.2, §4.5, §4.8) ----------------

const TAB_LABEL_KEY = "oa-tab-label";
const TAB_OWNER_KEY = "oa-tab-owner";
const CLAIM_PREFIX = "oa-claim:";
const CLAIM_GRACE_MS = 24 * 60 * 60 * 1000;
const HEARTBEAT_MS = 5 * 60 * 1000;

function parseHash(hash = location.hash) {
  const raw = String(hash || "").replace(/^#\/?/, "");
  const qIndex = raw.indexOf("?");
  const path = qIndex >= 0 ? raw.slice(0, qIndex) : raw;
  const query = new URLSearchParams(qIndex >= 0 ? raw.slice(qIndex + 1) : "");
  const parts = path ? path.split("/").map(decodeURIComponent) : [""];
  return { path, parts, query };
}

function getTabLabel() {
  try { return (sessionStorage.getItem(TAB_LABEL_KEY) || "").trim(); } catch { return ""; }
}

function setTabLabel(label) {
  const cleaned = String(label || "").trim();
  try {
    if (cleaned) sessionStorage.setItem(TAB_LABEL_KEY, cleaned);
    else sessionStorage.removeItem(TAB_LABEL_KEY);
  } catch { /* ignore unavailable sessionStorage */ }
  return cleaned;
}

// The tab's label belongs to the account that gave it: another account signing in here starts without one,
// unless this address names one.
function ownTabLabel(email) {
  let owner = "";
  try {
    owner = sessionStorage.getItem(TAB_OWNER_KEY) || "";
    sessionStorage.setItem(TAB_OWNER_KEY, email);
  } catch { /* ignore unavailable sessionStorage */ }
  if (owner && owner !== email) {
    setTabLabel("");
    captureTabLabel();
  }
}

function captureTabLabel(hash = location.hash, search = location.search) {
  const fromHash = parseHash(hash).query.get("label");
  const fromSearch = new URLSearchParams(search || "").get("label");
  const found = (fromHash || fromSearch || "").trim();
  if (found) return setTabLabel(found);
  return getTabLabel();
}

function formatClock(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return String(iso).slice(11, 16);
  return `${String(date.getUTCHours()).padStart(2, "0")}:${String(date.getUTCMinutes()).padStart(2, "0")}`;
}

// Claim times are read in Lagos, Kigali and elsewhere: say which clock they are on.
function formatClockUtc(iso) {
  const clock = formatClock(iso);
  return clock ? `${clock} UTC` : "";
}

// The server's claims setting from /api/me: "off" (the default), "warn" or "enforce". With claims off
// nothing about claims is shown or sent.
function claimsMode() {
  return (app.me && app.me.claims) || app.claims || "off";
}

function claimsOn() {
  const mode = claimsMode();
  return mode === "warn" || mode === "enforce";
}

// A refusal from the claim code carries {code, message}; a save refused because someone else saved the
// page first is a 409 with no code.
function claimRefusal(result) {
  return Boolean(result && !result.ok && result.data && typeof result.data === "object" && result.data.code);
}

function pruneClaimTokens(nowMs = Date.now()) {
  try {
    const keys = [];
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (k && k.startsWith(CLAIM_PREFIX)) keys.push(k);
    }
    for (const key of keys) {
      let entry = null;
      try { entry = JSON.parse(localStorage.getItem(key) || "null"); } catch { entry = null; }
      if (!entry || typeof entry !== "object" || !entry.token) {
        localStorage.removeItem(key);
        continue;
      }
      const exp = Date.parse(entry.expires_at);
      if (!Number.isNaN(exp) && nowMs - exp > CLAIM_GRACE_MS) {
        localStorage.removeItem(key);
      }
    }
  } catch { /* ignore unavailable localStorage */ }
}

function storeClaimTokens({ work_id, token, label, expires_at, documents } = {}) {
  if (!token) return;
  pruneClaimTokens();
  const ids = [];
  for (const doc of documents || []) {
    const id = typeof doc === "string" ? doc : doc && doc.id;
    if (id) ids.push(String(id));
  }
  if (!ids.length && work_id) ids.push(String(work_id));
  const payload = JSON.stringify({
    token: String(token),
    work_id: String(work_id || ids[0] || ""),
    label: String(label || getTabLabel() || "unlabelled"),
    expires_at: expires_at || "",
  });
  try {
    for (const id of ids) localStorage.setItem(CLAIM_PREFIX + id, payload);
  } catch { /* ignore unavailable localStorage */ }
}

function updateClaimExpiry(workId, expiresAt) {
  if (!workId || !expiresAt) return;
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (!key || !key.startsWith(CLAIM_PREFIX)) continue;
      let entry = null;
      try { entry = JSON.parse(localStorage.getItem(key) || "null"); } catch { continue; }
      if (entry && (entry.work_id === workId || key === CLAIM_PREFIX + workId)) {
        entry.expires_at = expiresAt;
        localStorage.setItem(key, JSON.stringify(entry));
      }
    }
  } catch { /* ignore unavailable localStorage */ }
}

function clearStructureDrafts(workId=null,actId=null) {
  try {
    for(let i=sessionStorage.length-1;i>=0;i--){
      const key=sessionStorage.key(i);
      if(!key?.startsWith("oa-structure:"))continue;
      let draft;
      try {draft=JSON.parse(sessionStorage.getItem(key));} catch { /* discard unreadable drafts */ }
      if(!draft?.scope || ((!workId || draft.work===workId) && (!actId || draft.document===actId))){
        sessionStorage.removeItem(key);
      }
    }
  } catch { /* browser storage unavailable */ }
  for(const node of document.querySelectorAll("[data-structure-work]")){
    if((!workId || workId===node.dataset.structureWork) && (!actId || actId===node.dataset.structureDoc)){
      node.replaceChildren(el("p",{role:"alert",text:"Review access ended. Reload the document to check your assignment."}));
    }
  }
}

function removeClaimTokensForWork(workId) {
  if (!workId) return;
  clearStructureDrafts(workId);
  try {
    const remove = [];
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (!key || !key.startsWith(CLAIM_PREFIX)) continue;
      if (key === CLAIM_PREFIX + workId) { remove.push(key); continue; }
      try {
        const entry = JSON.parse(localStorage.getItem(key) || "null");
        if (entry && entry.work_id === workId) remove.push(key);
      } catch { /* skip malformed */ }
    }
    for (const key of remove) localStorage.removeItem(key);
  } catch { /* ignore unavailable localStorage */ }
}

function getClaimForDoc(actId) {
  if (!actId) return null;
  try {
    const entry = JSON.parse(localStorage.getItem(CLAIM_PREFIX + actId) || "null");
    return entry && entry.token ? entry : null;
  } catch { return null; }
}

function getClaimForWork(workId) {
  if (!workId) return null;
  const direct = getClaimForDoc(workId);
  if (direct) return direct;
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (!key || !key.startsWith(CLAIM_PREFIX)) continue;
      try {
        const entry = JSON.parse(localStorage.getItem(key) || "null");
        if (entry && entry.token && entry.work_id === workId) return entry;
      } catch { /* skip malformed */ }
    }
  } catch { /* ignore unavailable localStorage */ }
  return null;
}

function claimTokenForPath(path) {
  const clean = String(path || "");
  const docMatch = /^\/api\/documents\/([^/?#]+)/.exec(clean);
  if (docMatch) {
    const claim = getClaimForDoc(decodeURIComponent(docMatch[1]));
    return claim ? claim.token : null;
  }
  const claimMatch = /^\/api\/claims\/([^/?#]+)/.exec(clean);
  if (claimMatch) {
    const claim = getClaimForWork(decodeURIComponent(claimMatch[1]));
    return claim ? claim.token : null;
  }
  return null;
}

function stopClaimHeartbeat() {
  if (app.heartbeatTimer) {
    clearInterval(app.heartbeatTimer);
    app.heartbeatTimer = null;
  }
  app.heartbeatWorkId = null;
}

// Renews the lease every five minutes while the document is open. A refusal (the token is no longer
// valid, the label is blocked, the claim is gone) stops it and is told through onLost; so does signing
// out. An answer that arrives after this heartbeat was replaced or stopped changes nothing.
function startClaimHeartbeat(workId, onRenew, onLost) {
  stopClaimHeartbeat();
  if (!workId || !claimsOn()) return;
  let busy = false;
  const timer = setInterval(async () => {
    if (app.heartbeatTimer !== timer) return clearInterval(timer);
    if (busy) return; // the last renewal is still waiting (on a proxy sign-in, say): do not stack another
    busy = true;
    try {
      const result = await api(`/api/claims/${encodeURIComponent(workId)}/renew`, { method: "POST", body: {} });
      if (app.heartbeatTimer !== timer) return;
      if (result.ok && result.data && result.data.expires_at) {
        updateClaimExpiry(workId, result.data.expires_at);
        if (onRenew) onRenew(result.data.expires_at);
      } else if (!result.ok && result.status >= 400 && result.status < 500 && result.status !== 429) {
        stopClaimHeartbeat();
        clearStructureDrafts(workId);
        if (onLost) onLost(result);
      }
    } catch {
      // Signed out (api() answered a 401 by showing the sign-in page): stop. Otherwise a network error:
      // try again at the next interval.
      if (!app.me && app.heartbeatTimer === timer) stopClaimHeartbeat();
    } finally {
      busy = false;
    }
  }, HEARTBEAT_MS);
  app.heartbeatTimer = timer;
  app.heartbeatWorkId = workId;
}

async function api(path, { method = "GET", body } = {}) {
  // Freeze a save's words and decisions together. During proxy sign-in
  // Undo and Redo can change the live draft before the request resumes.
  return sendWorkbenchRequest(path, method, JSON.stringify(body));
}

// A request cut off because the page itself is going away (a reload, another address) has nothing to
// report and nobody to tell: it is left unanswered rather than raised as "could not be reached".
let leavingPage = false;
if (typeof window !== "undefined" && window.addEventListener) {
  window.addEventListener("pagehide", () => { leavingPage = true; });
  window.addEventListener("pageshow", () => { leavingPage = false; });   // back from the browser's page cache
}

async function sendWorkbenchRequest(path, method, payload) {
  const options = { method, credentials: "same-origin", headers: { ...BACKGROUND } };
  if (payload !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = payload;
  }
  if (method !== "GET") options.headers["X-CSRF-Token"] = app.csrf;
  const claimToken = claimsOn() ? claimTokenForPath(path) : null;
  if (claimToken) options.headers["X-Claim-Token"] = claimToken;
  let response, words;
  try {
    response = await fetch(path, options);
    words = await response.text(); // an answer cut off on its way is no answer, whatever its first line said
  } catch {
    // A reload may cut the request off a moment before the page is told that it is going.
    if (!leavingPage) await new Promise((resolve) => setTimeout(resolve, 50));
    if (leavingPage) return new Promise(() => {});
    // Unreachable, or a proxy redirect the CSP blocked. The request may have arrived, so it is not sent
    // again by itself: the person tries again once the notice has gone.
    offerRenewal(false);
    throw new Error("The workbench could not be reached. Nothing more was sent; try again once it is back.");
  }
  let data = null;
  try { data = JSON.parse(words); } catch { data = null; }
  if (response.status === 401 && (data === null || typeof data !== "object")) {
    // The proxy's session ended and the request never reached the workbench: send it again once renewed.
    await proxyRenewed();
    return sendWorkbenchRequest(path, method, payload);
  }
  if(response.status===401)clearStructureDrafts();
  const deniedStructure=response.status===403 && /^\/api\/documents\/([^/]+)\/structure(?:\/preview)?$/.exec(path);
  if(deniedStructure)clearStructureDrafts(null,decodeURIComponent(deniedStructure[1]));
  if (response.status === 401 && path !== "/api/me") {
    rememberForms();
    app.me = null;
    await showSignIn();
    throw new Error("signed out");
  }
  if (response.ok && data && typeof data === "object") {
    if (data.claim_token) {
      const docMatch = /^\/api\/documents\/([^/?#]+)/.exec(String(path || ""));
      const actId = docMatch ? decodeURIComponent(docMatch[1]) : "";
      const workId = data.claim_work_id || data.work_id || actId;
      const docs = (data.claim_documents && data.claim_documents.length)
        ? data.claim_documents
        : (data.documents && data.documents.length ? data.documents : (actId ? [actId] : []));
      storeClaimTokens({
        work_id: workId,
        token: data.claim_token,
        // A person's save takes the claim as "unlabelled" (claim_label), whatever this tab's label is.
        label: data.claim_label || (actId ? "unlabelled" : data.label || getTabLabel() || "unlabelled"),
        expires_at: data.claim_expires_at || data.expires_at || "",
        documents: docs,
      });
    } else if (data.expires_at) {
      const renewMatch = /^\/api\/claims\/([^/?#]+)\/renew/.exec(String(path || ""));
      if (renewMatch) updateClaimExpiry(decodeURIComponent(renewMatch[1]), data.expires_at);
    }
  }
  return { ok: response.ok, status: response.status, data };
}

// A view's own data. A failed answer stops the view: route() shows why in place of "Loading…". Requests that
// save, approve or check answers keep using api() and read result.ok themselves.
class ViewFailed extends Error {}
async function viewData(path) {
  const result = await api(path);
  if (result.ok) return result;
  throw new ViewFailed(result.status === 404
    ? "There is nothing at this address: the document or page may have been removed, or the link is mistyped."
    : message(result));
}

function message(result) {
  const detail = result.data || {};
  return detail.message || (typeof detail === "string" ? detail : `Request failed (${result.status})`);
}

// Resolves once the proxy lets requests through again, with the notice shown meanwhile. Every request
// that met the expired session waits on the same renewal.
function proxyRenewed() {
  if (!proxy.renewed) {
    const { promise, resolve } = Promise.withResolvers();
    proxy.renewed = promise;
    proxy.resolve = resolve;
  }
  offerRenewal(true);
  return proxy.renewed;
}

// The notice, with a button opening the proxy's own session refresh in a small window. The page checks
// every two seconds whether requests pass again, so a session renewed in another tab counts as well.
function offerRenewal(waiting) {
  let notice = document.getElementById("session");
  if (!notice) {
    notice = el("div", { id: "session", class: "session-notice", role: "alert" });
    document.body.prepend(notice);
  }
  const blocked = el("span", {
    hidden: true,
    text: "The browser blocked the window: open the workbench in a new tab and sign in there. This page carries on by itself.",
  });
  notice.replaceChildren(
    el("span", {
      text: waiting || proxy.renewed
        ? "Your Google session for the workbench has ended. Renew it to carry on: what you were doing is kept, and sent once it is renewed."
        : "The workbench could not be reached. If your Google session ended, renew it. Unsaved changes stay on this page.",
    }),
    el("button", {
      class: "primary small",
      text: "Renew Google session",
      on: { click: () => {
        proxy.window = window.open(RENEW_URL, "iap-session", "popup,width=520,height=680");
        blocked.hidden = Boolean(proxy.window);
      } },
    }),
    blocked,
  );
  notice.hidden = false;
  if (!proxy.poll) proxy.poll = setInterval(checkRenewed, 2000);
}

async function checkRenewed() {
  if (proxy.checking) return;
  proxy.checking = true;
  let passed = false;
  try {
    const response = await fetch("/api/me", { credentials: "same-origin", headers: { ...BACKGROUND } });
    const data = await response.json().catch(() => null);
    passed = response.status !== 401 || (data !== null && typeof data === "object");
  } catch {
    passed = false;
  } finally {
    proxy.checking = false;
  }
  if (!passed) return;
  clearInterval(proxy.poll);
  proxy.poll = null;
  if (proxy.window && !proxy.window.closed) proxy.window.close();
  proxy.window = null;
  const notice = document.getElementById("session");
  if (notice) notice.hidden = true;
  const resolve = proxy.resolve;
  proxy.renewed = null;
  proxy.resolve = null;
  if (resolve) resolve();
  else toast("The workbench is back: try again.");
}

function setCrumbs(...parts) {
  const crumbs = document.getElementById("crumbs");
  crumbs.replaceChildren(...parts.flatMap((part, i) => (i ? [" › ", part] : [part])));
  // The tab names the screen, most specific first: "Page 2 · Electricity Act, 2023 · Open Alvary Review".
  const names = parts.map((part) => (typeof part === "string" ? part : part.textContent || "")).filter(Boolean);
  crumbs.title = names.join(" › ");  // a long title is cut to one line: the whole of it on hover
  document.title = [...names.reverse().slice(0, 2), "Open Alvary Review"].join(" · ");
}

// A view starts for one address, and its answers may arrive after the person has moved on. So every view
// takes a turn as it starts (++app.turn), and after its last wait it stops if a later view has taken one,
// before it touches the crumbs, the title, app.view, app.dirty or the page. A saved change draws its view
// again only if the person is still on that address.
function main(...children) {
  // A child left out by a condition (null, false) is not drawn: replaceChildren would write "null".
  document.getElementById("main").replaceChildren(...children.filter((child) => child != null && child !== false));
  window.scrollTo(0, 0);
}

// Who to ask, wherever a role is missing.
const GIVES_ROLES = "An administrator of this workbench gives roles, in Operators.";

// A recorded time as it is kept, with its clock: "2026-12-27 09:05 UTC". People read these in several zones.
function stamp(iso) {
  const at = new Date(iso);
  return iso && !Number.isNaN(at.getTime()) ? `${at.toISOString().slice(0, 16).replace("T", " ")} UTC` : "";
}

const pill = (cls, text) => el("span", { class: `pill ${cls}`, text });
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
// An operator by display name where the workbench knows it (app.names, from /api/overview).
const operatorName = (email) => (app.names || {})[email] || (email || "").split("@")[0];

// --- sign-in -------------------------------------------------------------------------------------

async function loadMe() {
  const result = await api("/api/me");
  if (!result.ok) return result.data || {};
  app.me = result.data;
  app.csrf = result.data.csrf;
  barName("Open Alvary");
  ownTabLabel(result.data.email);
  const who = document.getElementById("who");
  who.replaceChildren(
    el("a", { class: "nav-link", href: "#/", text: "Documents" }),
    el("a", { class: "nav-link", href: "#/queue", text: "Work queue" }),
    el("a", { class: "nav-link", href: "#/series", text: "Series" }),
    el("a", { class: "nav-link", href: "#/identity", text: "Duplicates" }),
    result.data.agents ? el("a", { class: "nav-link", href: "#/agents", text: "Agents" }) : "",
    result.data.access ? el("a", { class: "nav-link", href: "#/access", text: "Access" }) : "",
    result.data.operators ? el("a", { class: "nav-link", href: "#/operators", text: "Operators" }) : "",
    result.data.reader_reports ? el("a", { class: "nav-link", href: "#/reports", text: "Reader reports" }) : "",
    result.data.traffic ? el("a", { class: "nav-link", href: "#/traffic", text: "Traffic" }) : "",
    result.data.publishing ? el("a", { class: "nav-link", href: "#/publishing", text: "Publishing" }) : "",
    el("span", { class: "who-name", text: result.data.name, title: `${result.data.email} · ${result.data.roles.join(", ")}` }),
    el("button", { class: "small", text: "Sign out", on: { click: signOut } }),
  );
  return null;
}

async function signOut() {
  if (app.dirty && !confirm("Discard unsaved changes and sign out?")) return;
  stopClaimHeartbeat();
  clearStructureDrafts();
  setTabLabel("");
  await api("/auth/logout", { method: "POST" });
  app.dirty = false;
  location.replace("/?signed_out=1");
}

// Sign-in leaves for Google and comes back to "/", without the #/… part of the address, which the server
// never sees. This tab remembers it for the way back; a link opened afterwards keeps its own place.
const SIGN_IN_PLACE = "signin-place";

function rememberPlace() {
  try {
    if (location.hash.startsWith("#/") && location.hash.length > 2) sessionStorage.setItem(SIGN_IN_PLACE, location.hash);
  } catch { /* no storage here: sign-in ends on the documents page */ }
}

// What was typed into a form and not saved when the session ended (after an idle hour) comes back after
// signing in again: the fields a person touched are kept in this tab's storage with the place and their
// position, and put back when that place is drawn again (findings 2026-11-16, item 28). Page text has its
// own draft; this is for details, event and citation cards, approval notes and the like.
const SIGN_IN_FORMS = "signin-forms";
for (const kind of ["input", "change"]) {
  document.addEventListener(kind, (event) => {
    if (event.isTrusted && event.target.closest && event.target.closest("#main")) event.target.dataset.touched = "1";
  }, true);
}
const formFields = () => [...document.querySelectorAll("#main input, #main textarea, #main select")]
  .filter((field) => !field.closest("[data-structure-work]") && !["hidden", "file", "password"].includes(field.type));
const fieldId = (field, index) => [index, field.tagName, field.type, field.name || field.getAttribute("aria-label") || field.placeholder || ""].join("|");

function rememberForms() {
  try {
    const kept = formFields().flatMap((field, index) => field.dataset.touched
      ? [{ id: fieldId(field, index), value: field.value, checked: field.checked }] : []);
    if (kept.length && location.hash.startsWith("#/")) sessionStorage.setItem(SIGN_IN_FORMS, JSON.stringify({ place: location.hash, kept }));
  } catch { /* no storage here: the typing is lost, as before */ }
}

function restoreForms() {
  let saved = null;
  try {
    saved = JSON.parse(sessionStorage.getItem(SIGN_IN_FORMS) || "null");
    if (saved && saved.place === location.hash) sessionStorage.removeItem(SIGN_IN_FORMS);
  } catch { return; }
  if (!saved || saved.place !== location.hash) return;
  const fields = formFields();
  let put = 0;
  for (const { id, value, checked } of saved.kept) {
    const index = parseInt(id, 10), field = fields[index];
    if (!field || fieldId(field, index) !== id) continue; // the form is not the one it was typed into
    if (field.type === "checkbox" || field.type === "radio") field.checked = checked;
    else field.value = value;
    field.dataset.touched = "1";
    field.dispatchEvent(new Event("input", { bubbles: true }));
    field.dispatchEvent(new Event("change", { bubbles: true }));
    put += 1;
  }
  if (put) toast(`Put back ${put} field${put === 1 ? "" : "s"} you had filled in before signing in again: check before saving`);
}

function returnToPlace() {
  try {
    const place = sessionStorage.getItem(SIGN_IN_PLACE);
    sessionStorage.removeItem(SIGN_IN_PLACE);
    if (place && place.startsWith("#/") && !location.hash) history.replaceState(null, "", place);
  } catch { /* as above */ }
}

// Why a sign-in ended back here (/auth/callback sends a code, never free text: a link cannot put
// words of its choosing on this page).
const SIGNIN_ERRORS = {
  other_browser: "Sign-in has to finish in the browser that started it. Start again here.",
  expired: "That sign-in took too long or was already used. Start again.",
  not_operator: "This Google account is not on the operator list. Ask an administrator to add you.",
  unverified: "Google has not verified this account's email address.",
  failed: "Sign-in did not complete. Start again; if it keeps failing, tell an administrator.",
};

function brandMark(size = 36) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  for (const [k, v] of Object.entries({ class: "brand-mark", width: size, height: size, viewBox: "0 0 64 64", "aria-hidden": "true", focusable: "false" })) svg.setAttribute(k, v);
  const g = document.createElementNS(ns, "g");
  // The site's mark (web/src/site.tsx, MARK_LINES.regular).
  g.setAttribute("fill", "none"); g.setAttribute("stroke", "currentColor"); g.setAttribute("stroke-width", "2.2");
  for (const points of ["32,6.59 19.59,33.04 32,41.01 44.41,33.04", "17.56,37.37 28.81,44.31 8.31,57.1", "46.44,37.37 55.69,57.1 35.19,44.31"]) {
    const polygon = document.createElementNS(ns, "polygon"); polygon.setAttribute("points", points); g.append(polygon);
  }
  svg.append(g);
  return svg;
}

// The bar's name: joined on the sign-in page, as the name on that page is (the owner, 2026-12-29).
const SIGN_IN_NAME = "OpenAlvary";
function barName(name) {
  const shown = document.querySelector(".bar .brand-name");
  if (shown) shown.textContent = name;
}

async function showSignIn(info) {
  ++app.turn; // nothing still on its way draws over this page
  stopClaimHeartbeat(); // signed out: no lease is renewed behind the sign-in page
  info = info || (await api("/api/me")).data || {};
  document.getElementById("who").replaceChildren();
  setCrumbs("");
  barName(SIGN_IN_NAME);
  document.title = `Sign in · ${SIGN_IN_NAME} Review`;
  const query = new URLSearchParams(location.search);
  const problem = SIGNIN_ERRORS[query.get("signin")];
  const panel = el("div", { class: "signin-panel" },
    el("div", { class: "signin-brand" }, brandMark(36), el("span", { class: "brand-name", text: SIGN_IN_NAME })),
    el("h1", { text: "Review workbench" }),
    el("p", { class: "muted", text: "Check machine readings of legal documents against the original, correct them, and approve them for publication." }),
    problem ? el("p", { class: "signin-error", role: "alert", text: problem }) : null,
    !problem && query.has("signed_out") ? el("p", { class: "signin-notice", role: "status", text: "You are signed out." }) : null);
  if (query.has("signin") || query.has("signed_out")) history.replaceState(null, "", "/" + location.hash);
  if (info.oidc) {
    panel.append(el("a", { class: "signin-button", href: "/auth/login", on: { click: rememberPlace } }, googleMark(), el("span", { text: "Sign in with Google" })));
  }
  if (info.dev_login) {
    const email = el("input", { type: "email", placeholder: "you@organisation.org", required: true, autocomplete: "username", "aria-label": "Operator email" });
    const error = el("p", { class: "signin-error", role: "alert", hidden: true });
    panel.append(
      info.oidc ? el("div", { class: "signin-or", text: "or, on this computer only" }) : el("p", { class: "signin-note", text: "Local trial sign-in: this computer only, no password." }),
      error,
      el("form", { class: "signin-form", on: { submit: async (event) => {
        event.preventDefault();
        const result = await api("/auth/dev", { method: "POST", body: { email: email.value } });
        if (!result.ok) { error.textContent = result.status === 403 ? "That email is not on the operator list." : message(result); error.hidden = false; return; }
        await start();
      } } }, email, el("button", { class: "primary", text: "Continue" })));
  }
  if (!info.oidc && !info.dev_login) panel.append(el("p", { class: "signin-error", text: "Sign-in is not configured on this server. Ask an administrator." }));
  panel.append(el("ul", { class: "signin-facts" },
    el("li", { text: "Operators on the allow-list only" }),
    el("li", { text: "Every save and approval is recorded with your name" }),
    el("li", { text: "Sessions end after an hour without activity" })));
  main(el("div", { class: "signin-page" }, panel));
  const field = panel.querySelector("input[type=email]");
  if (field) field.focus();
}

function googleMark() {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 18 18"); svg.setAttribute("width", "18"); svg.setAttribute("height", "18"); svg.setAttribute("aria-hidden", "true");
  [["#4285F4", "M17.6 9.2c0-.6-.1-1.2-.2-1.7H9v3.3h4.8a4.1 4.1 0 0 1-1.8 2.7v2.2h2.9c1.7-1.6 2.7-3.9 2.7-6.5z"],
   ["#34A853", "M9 18c2.4 0 4.5-.8 6-2.2l-2.9-2.2c-.8.5-1.8.9-3.1.9-2.4 0-4.4-1.6-5.1-3.8H.9v2.3A9 9 0 0 0 9 18z"],
   ["#FBBC05", "M3.9 10.7a5.4 5.4 0 0 1 0-3.4V5H.9a9 9 0 0 0 0 8l3-2.3z"],
   ["#EA4335", "M9 3.6c1.3 0 2.5.5 3.4 1.3l2.6-2.6A9 9 0 0 0 .9 5l3 2.3C4.6 5.2 6.6 3.6 9 3.6z"]].forEach(([fill, d]) => {
    const path = document.createElementNS(ns, "path"); path.setAttribute("fill", fill); path.setAttribute("d", d); svg.append(path);
  });
  return svg;
}

// --- dashboard -------------------------------------------------------------------------------------

const TYPE_LABEL = {
  act: "Act", bill: "Bill", regulation: "Regulation", order: "Order", judgment: "Judgment", gazette: "Gazette", treaty: "Treaty", other: "Document",
  constitution: "Constitution", law: "Law", organic_law: "Organic law", decree_law: "Decree-law", ordinance: "Ordinance",
  decree: "Decree", royal_decree: "Royal decree", presidential_order: "Presidential Order", prime_ministers_order: "Prime Minister's Order",
  ministerial_order: "Ministerial Order", regulations: "Regulations", instructions: "Instructions", agreement: "Agreement", convention: "Convention",
  ruling: "Ruling",
};
// A document's place in public view, in the list (workbench/publishing.py: short).
const PUBLICATION_PILL = { evidence_waits: ["warn", "public, check history"], public: ["ok", "public"], next_run: ["medium", "public at next run"], blocked: ["warn", "not publishable"], public_edited: ["medium", "public, change not approved"], taken_down_next: ["warn", "comes down at next run"], text_withdrawn: ["warn", "text withdrawn"], waiting_main: ["medium", "waiting for the main law"] };
const ACTION_LABEL = { page_saved: "saved", details_saved: "saved the details of", act_approved: "approved", act_revoked: "revoked approval of", signed_in: "signed in", signed_out: "signed out", operator_saved: "updated operator", sign_in_refused: "was refused sign-in", warning_looked_at: "looked at a warning in", warning_shown_again: "put back a warning in", reader_reports_closed: "closed reader reports on" };

const STATUS_CLASS = { "Approved": "ok", "Approval out of date": "warn", "Ready for approval": "ok", "Not started": "medium", "In review": "medium" };

function ago(iso) {
  const seconds = (Date.now() - new Date(iso).getTime()) / 1000;
  if (seconds < 60) return "just now";
  const steps = [[60, "minute"], [3600, "hour"], [86400, "day"], [604800, "week"]];
  let unit = ["minute", 60];
  for (const [size, name] of steps) if (seconds >= size) unit = [name, size];
  const n = Math.floor(seconds / unit[1]);
  return `${n} ${unit[0]}${n === 1 ? "" : "s"} ago`;
}

// Page numbers as runs: "1, 3–6". Accepts an Array or Set.
function pageRuns(pages) {
  const sorted = [...pages].sort((a, b) => a - b);
  const runs = [];
  for (const page of sorted) {
    const run = runs[runs.length - 1];
    if (run && page === run[1] + 1) run[1] = page; else runs.push([page, page]);
  }
  return runs.map(([a, b]) => (a === b ? String(a) : `${a}–${b}`)).join(", ");
}

function remember(key, value) {
  try { if (value === undefined) return localStorage.getItem(`oa-home:${key}`); localStorage.setItem(`oa-home:${key}`, value); } catch { return null; }
  return null;
}


// How this document's text was read, in plain words: its own text layer, or for scanned pages
// Google's OCR, checked by the Layout Parser and against the other language versions.
function readingDescription(data) {
  const primary = data.readers.primary;
  const checks = data.readers.checks || {};
  if (primary.reader === "web-page") {
    return `Read from the official web page, its text exactly as published (${primary.version.version}). No second reading checks it: review each page whole.`;
  }
  if (primary.reader !== "text-layer") {
    const version = primary.version && (primary.version.version || primary.version.tool);
    const against = Object.keys(checks);
    return `Read by ${data.readers.name || primary.reader}${version ? ` (${version})` : ""}${against.length ? `, checked against ${against.join(" and ")}` : ""}.`;
  }
  const pages = new Set(data.pages.map((p) => p.page));
  const ocr = (checks.scans_read_by_ocr || []).filter((n) => pages.has(n)).length;
  const layout = (checks.scans_read_by_docai || []).filter((n) => pages.has(n)).length;
  let text = !ocr ? "Read from the PDF's own text layer"
    : ocr === pages.size ? "Scanned pages, read by Google's OCR"
    : `Read from the PDF's own text layer; its ${ocr} scanned page${ocr === 1 ? "" : "s"} read by Google's OCR`;
  const checked = [];
  if (layout) checked.push("word by word against a second reading (Document AI Layout Parser)");
  if (checks.alignment) checked.push("against the other language versions");
  return `${text}${checked.length ? `, checked ${checked.join(" and ")}` : ""}.`;
}

function meter(share) {
  const bar = el("span");
  bar.style.width = `${share}%`; // CSSOM, allowed by the strict content policy
  return el("div", { class: "bar-meter", title: `${share}% checked` }, bar);
}

async function dashboard() {
  const turn = ++app.turn;
  setCrumbs("");
  document.title = "Documents · Open Alvary Review";
  const { data } = await viewData("/api/overview");
  if (turn !== app.turn) return;
  const t = data.totals;
  const share = t.pages ? Math.round((100 * t.checked) / t.pages) : 0;
  // The search and filters are the account's: another person signing in here sees the whole list.
  if (remember("owner") !== app.me.email) {
    for (const key of ["q", "type", "language", "status", "sort"]) remember(key, "");
    remember("owner", app.me.email);
  }
  const showReady = () => {
    search.value = typeSelect.value = languageSelect.value = ""; statusSelect.value = "Ready for approval";
    offset = 0; load(); statusSelect.focus();
  };
  const tiles = el("div", { class: "tiles" },
    el("div", { class: "tile" }, el("span", { class: "big", text: t.documents.toLocaleString() }), el("span", { text: "documents" })),
    el("div", { class: "tile" }, el("span", { class: "big", text: `${share}%` }), el("span", { text: `${t.checked.toLocaleString()} of ${t.pages.toLocaleString()} pages checked` }), meter(share)),
    el("div", { class: `tile ${t.open_high ? "alert" : ""}` }, el("span", { class: "big", text: t.open_high.toLocaleString() }), el("span", { text: "high flags open" })),
    el("div", { class: "tile" }, el("span", { class: "big", text: String(t.approved) }), el("span", {}, "approved", t.ready ? " · " : "",
      t.ready ? el("button", { type: "button", class: "text-link", text: `${t.ready} ready for approval`, title: "Show them in the list", on: { click: showReady } }) : null)));

  const resume = data.resume
    ? el("div", { class: "card resume" },
        el("div", {},
          el("div", { class: "muted", text: "Continue where you left off" }),
          el("strong", { text: `${data.resume.title}, page ${data.resume.page}` }),
          el("div", { class: "muted", text: `You last saved page ${data.resume.last_page} ${ago(data.resume.at)}.` })),
        el("a", { class: "link-button primary", href: `#/doc/${encodeURIComponent(data.resume.id)}/page/${data.resume.page}`, text: "Continue →" }))
    : null;

  const reasons = (d) => [
    d.open_high ? pill("high", plural(d.open_high, "high flag", "high flags")) : null,
    d.attention ? pill("warn", plural(d.attention, "page needs attention", "pages need attention")) : null,
    d.stale ? pill("warn", plural(d.stale, "page to recheck", "pages to recheck")) : null,
    d.approval === "out_of_date" ? pill("warn", "approval out of date") : null,
  ].filter(Boolean);
  const needs = data.attention.length
    ? el("div", { class: "card" }, el("h3", { text: "Needs attention" }),
        el("ul", { class: "plain" }, data.attention.map((d) => el("li", {},
          el("a", { href: `#/doc/${encodeURIComponent(d.id)}`, text: d.title }), " ", ...reasons(d).flatMap((r) => [r, " "])))))
    : null;

  // The list is searched, filtered and paged on the server: a corpus holds tens of thousands.
  const search = el("input", { type: "search", "aria-label": "Search titles and ids", placeholder: "Search titles and ids", value: remember("q") || "" });
  const typeSelect = el("select", { "aria-label": "Type" }, el("option", { value: "", text: "All types" }), data.types.map((type) => el("option", { value: type, text: TYPE_LABEL[type] || type.replace(/_/g, " ") })));
  const languageSelect = el("select", { "aria-label": "Language" }, el("option", { value: "", text: "All languages" }), data.languages.map((code) => el("option", { value: code, text: LANGUAGE_NAMES[code] || code })));
  const statusSelect = el("select", { "aria-label": "Status" }, ["All statuses", "Not started", "In review", "Ready for approval", "Approved", "Approval out of date"].map((label, i) => el("option", { value: i ? label : "", text: label })));
  const sortSelect = el("select", { "aria-label": "Sort by" }, [["recent", "Recently active"], ["title", "Title"], ["flags", "Most high flags"], ["progress", "Least checked"]].map(([value, label]) => el("option", { value, text: label })));
  typeSelect.value = remember("type") || ""; languageSelect.value = remember("language") || ""; statusSelect.value = remember("status") || ""; sortSelect.value = remember("sort") || "recent";
  const cards = el("div", { class: "doc-cards" });
  const pager = el("div", { class: "pager" });
  const PAGE = 48;
  let offset = 0, asked = 0;
  const load = async () => {
    remember("q", search.value); remember("type", typeSelect.value); remember("language", languageSelect.value); remember("status", statusSelect.value); remember("sort", sortSelect.value);
    const params = new URLSearchParams({ q: search.value.trim(), type: typeSelect.value, language: languageSelect.value, status: statusSelect.value, sort: sortSelect.value, offset: String(offset), limit: String(PAGE) });
    const ticket = ++asked;
    const [{ data: page }, reported] = await Promise.all([api(`/api/documents?${params}`), readerReportCounts()]);
    if (ticket !== asked) return; // a later search has been asked since
    cards.replaceChildren(...(page.documents.length ? page.documents.map((d) => {
      const pct = d.pages ? Math.round((100 * d.checked) / d.pages) : 0;
      return el("a", { class: "doc-card", href: `#/doc/${encodeURIComponent(d.id)}` },
        el("div", { class: "doc-meta" }, el("span", { class: "type", text: TYPE_LABEL[d.type] || d.type.replace(/_/g, " ") }), d.year ? el("span", { text: String(d.year) }) : null, d.language ? el("span", { text: d.language.toUpperCase() }) : null, d.jurisdiction ? el("span", { text: d.jurisdiction.toUpperCase() }) : null),
        el("strong", { class: "doc-title", text: d.title }),
        meter(pct),
        el("div", { class: "doc-foot" }, el("span", { class: "muted", text: d.text_held ? "Details only: text held" : `${d.checked} / ${d.pages} pages checked` }), pill(STATUS_CLASS[d.status] || "medium", d.status), d.open_high ? pill("high", `${d.open_high} high`) : null, d.publication ? pill(...PUBLICATION_PILL[d.publication]) : null, reported[d.id] ? pill("warn", `⚑ ${reported[d.id]} reader ${reported[d.id] === 1 ? "report" : "reports"}`) : null),
        outcomeLine(d.outcome),
        el("div", { class: "muted small", text: d.last ? `Last activity: ${operatorName(d.last.actor)}, ${ago(d.last.at)}` : "No review activity yet" }));
    }) : [el("p", { class: "muted", text: "No documents match." })]));
    const last = Math.min(page.offset + page.documents.length, page.total);
    pager.replaceChildren(
      el("span", { class: "muted", text: page.total ? `${(page.offset + 1).toLocaleString()}–${last.toLocaleString()} of ${page.total.toLocaleString()}` : "" }),
      el("button", { class: "small", text: "← Previous", disabled: page.offset === 0, on: { click: () => { offset = Math.max(0, offset - PAGE); load(); } } }),
      el("button", { class: "small", text: "Next →", disabled: last >= page.total, on: { click: () => { offset += PAGE; load(); } } }));
  };
  let typing;
  search.addEventListener("input", () => { clearTimeout(typing); typing = setTimeout(() => { offset = 0; load(); }, 250); });
  for (const control of [typeSelect, languageSelect, statusSelect, sortSelect]) control.addEventListener("input", () => { offset = 0; load(); });
  load();

  app.names = data.names || {};
  const titleOf = (e) => e.title || e.id || "";
  // Consecutive saves of one document by one person read as one line: "saved pages 1, 3–6".
  const groups = [];
  for (const e of data.activity) {
    const last = groups[groups.length - 1];
    if (last && last.actor === e.actor && last.action === e.action && last.id === e.id) {
      if (e.page) last.pages.add(e.page);
    } else {
      groups.push({ ...e, pages: new Set(e.page ? [e.page] : []) });
    }
  }
  const pageList = pageRuns;
  const activity = el("div", { class: "card activity" }, el("h3", { text: "Recent activity" }),
    groups.length ? el("ul", { class: "plain" }, groups.slice(0, 10).map((g) => el("li", {},
      el("div", {},
        el("strong", { text: operatorName(g.actor) }), ` ${ACTION_LABEL[g.action] || g.action.replace(/_/g, " ")} `,
        g.pages.size && g.id
          ? el("a", { href: `#/doc/${encodeURIComponent(g.id)}/page/${Math.max(...g.pages)}`, text: `${g.pages.size > 1 ? "pages" : "page"} ${pageList(g.pages)}` })
          : ""),
      titleOf(g) ? el("div", { class: "activity-title", text: titleOf(g) }) : "",
      el("div", { class: "muted small", text: ago(g.at) })))) : el("p", { class: "muted", text: "Nothing yet." }));

  main(el("div", { class: "home" },
    el("div", { class: "home-main" },
      el("div", { class: "home-head" }, el("h1", { text: "Review workbench" })),
      tiles, resume, needs,
      el("div", { class: "card" },
        el("div", { class: "doc-tools" }, el("h3", { text: "Documents" }), search, typeSelect, languageSelect, statusSelect, sortSelect),
        cards, pager)),
    el("aside", { class: "home-side" }, activity)));
}

// --- claim banner and release UI (§4.5, §4.8) ----------------------------------------------------

// Whose claim this is, as this tab sees it:
//  - mine, with a token: this browser holds the token (or the server shows no claim and the token may
//    still revive a lapsed one); the heartbeat renews it.
//  - mine, a person's own "unlabelled" claim: theirs whether or not a token is stored, because their next
//    save is never refused and brings a fresh token (contract 5). No heartbeat without a token.
//  - lost: the claim is this account's under this tab's label, but this browser has no token for it.
//  - someone else's.
function resolveClaimState(actId, serverClaim) {
  const local = getClaimForDoc(actId);
  const myEmail = app.me && app.me.email;
  const isAgent = Boolean(app.me && app.me.agent);
  const tabLabel = getTabLabel();
  const from = (claim, extra) => ({
    workId: (claim && claim.work_id) || (local && local.work_id) || actId,
    label: (claim && claim.label) || (local && local.label) || "",
    account: (claim && claim.account) || myEmail || "",
    expiresAt: (claim && claim.expires_at) || (local && local.expires_at) || "",
    task: (claim && claim.task) || "review",
    ...extra,
  });
  if (local) {
    const serverMatches = !serverClaim
      || (serverClaim.work_id === local.work_id
        && (!myEmail || serverClaim.account === myEmail)
        && serverClaim.label === local.label);
    if (serverMatches) return from(serverClaim, { mine: true, hasToken: true, lost: false });
  }
  const ownAccount = Boolean(serverClaim && myEmail && serverClaim.account === myEmail);
  if (ownAccount && serverClaim.label === "unlabelled" && !isAgent) {
    // A token stored under the work counts only if it is this unlabelled claim's.
    const ownToken = Boolean(local && local.label === "unlabelled" && local.work_id === serverClaim.work_id);
    return from(serverClaim, { mine: true, hasToken: ownToken, lost: false });
  }
  if (ownAccount && tabLabel && serverClaim.label === tabLabel) {
    return from(serverClaim, { mine: true, hasToken: false, lost: true });
  }
  if (serverClaim) return from(serverClaim, { mine: false, hasToken: false, lost: false });
  return null;
}

function claimBanner(actId, serverClaim, redraw, options = {}) {
  if (!claimsOn()) return null;
  const { workId = null, approved = false } = options || {};
  const roles = (app.me && app.me.roles) || [];
  const state = resolveClaimState(actId, serverClaim);
  if (!state) {
    // People can take a review claim before correcting an approved boundary.
    const agent = Boolean(app.me && app.me.agent);
    if (claimsMode() !== "enforce" || (approved && !agent && !options.boundaries) || !roles.includes("reviewer")) return null;
    const targetWorkId = workId || actId;
    const banner = el("div", { class: "claim-banner unclaimed" });
    // A label tells apart the agents that share an account. A person is one, and is never asked for it.
    const existingLabel = agent ? getTabLabel() : "";
    const status = el("span", { class: "claim-status field-error", role: "alert" });
    const labelInput = !agent || existingLabel ? null : el("input", {
      type: "text",
      name: "label",
      class: "claim-label-input",
      placeholder: "Label (e.g. claude-m1-07)",
      maxlength: "40",
      "aria-label": "Agent label",
      on: { input: () => { setTabLabel(labelInput.value); labelInput.setAttribute("aria-invalid", "false"); status.textContent = ""; } },
    });
    // "status" for legal status research or a Details-only fix: releasing a "review" claim as done draws
    // audit pages in the claimant's name, so claim for review only when the pages are being reviewed.
    // An agent account may only claim an approved work for status research.
    const statusOnly = approved && agent;
    // On the structure screen only a review claim helps, so there is no task to choose.
    const taskSelect = el("select", { name: "task", class: "claim-task-select", "aria-label": "Task", hidden: Boolean(options.reviewOnly) },
      statusOnly ? null : el("option", { value: "review", text: "review — pages and printed details" }),
      el("option", { value: "status", text: "status — legal status research" }));
    const claimBtn = el("button", { class: "small primary", text: "Claim this work", on: { click: async () => {
      const label = labelInput ? setTabLabel(labelInput.value) : existingLabel;
      if (agent && !label) {
        status.textContent = "Enter your label (3 to 40 letters, digits, or hyphens) before claiming.";
        labelInput.setAttribute("aria-invalid", "true");
        labelInput.focus();
        return;
      }
      claimBtn.disabled = true;
      status.textContent = "";
      try {
        const result = await api(`/api/claims/${encodeURIComponent(targetWorkId)}`, {
          method: "POST",
          body: { label, task: taskSelect.value || "review" },
        });
        if (!result.ok) {
          status.textContent = message(result);
          return;
        }
        const claimed = result.data || {};
        const claimedWorkId = claimed.work_id || targetWorkId;
        const claimedLabel = claimed.label || label || "unlabelled";
        storeClaimTokens({
          work_id: claimedWorkId,
          token: claimed.token,
          label: claimedLabel,
          expires_at: claimed.expires_at,
          documents: claimed.documents,
        });
        const heldFor = claimed.task || taskSelect.value || "review";
        // A status task is done on Status and changes: go there (the claim and its Release stay on the
        // document page).
        if (heldFor === "status" && !location.hash.endsWith("/changes")) {
          toast("You hold this work: its status and changes are on this page.");
          location.hash = `#/doc/${encodeURIComponent(actId)}/changes`;
          return;
        }
        toast("You hold this work.");
        if (options.boundaries) return redraw();
        banner.replaceWith(claimBanner(actId, {
          work_id: claimedWorkId,
          account: app.me && app.me.email,
          label: claimedLabel,
          task: heldFor,
          expires_at: claimed.expires_at,
        }, redraw, { workId: claimedWorkId, approved }));
      } finally {
        claimBtn.disabled = false;
      }
    } } });
    const messageText = !approved ? "This work is unclaimed."
      : statusOnly ? "This work is approved and unclaimed. You can claim it for legal status research only."
      : "This work is approved and unclaimed. You can claim it for boundary review or legal status research.";
    banner.append(el("div", { class: "claim-line" },
      el("span", { text: messageText }),
      el("span", { class: "claim-controls" },
        labelInput || (existingLabel ? el("span", { class: "muted claim-label-shown", text: `Label: ${existingLabel}` }) : null),
        taskSelect, claimBtn),
      status));
    return banner;
  }
  const expiresSpan = el("span", { class: "claim-expires", text: formatClockUtc(state.expiresAt), title: state.expiresAt || "" });
  const canForceRelease = !state.mine && (roles.includes("admin") || roles.includes("approver"));
  const banner = el("div", { class: `claim-banner ${state.lost ? "lost" : state.mine ? "mine" : "other"}` });
  const releaseForm = el("div", { class: "claim-release-form", hidden: true });
  const outcome = el("select", { "aria-label": "Release outcome" },
    el("option", { value: "done", text: "done — finished reviewing" }),
    el("option", { value: "parked", text: "parked — left for the owner" }),
    el("option", { value: "abandoned", text: "abandoned — return to queue" }));
  const reason = el("input", { type: "text", placeholder: "Reason (required when parked)", "aria-label": "Release reason" });
  const confirmBtn = el("button", { class: "small primary", text: "Confirm release", on: { click: async () => {
    const selected = outcome.value;
    const why = reason.value.trim();
    if (selected === "parked" && !why) return toast("Give a short reason why this work is parked.");
    confirmBtn.disabled = true;
    try {
      const result = await api(`/api/claims/${encodeURIComponent(state.workId)}/release`, {
        method: "POST",
        body: { outcome: selected, reason: why, label: state.label },
      });
      if (!result.ok) return toast(message(result));
      stopClaimHeartbeat();
      removeClaimTokensForWork(state.workId);
      toast(`Released (${selected})`);
      banner.remove();
      if (redraw) redraw();
    } finally {
      confirmBtn.disabled = false;
    }
  } } });
  const cancelBtn = el("button", { class: "small", text: "Cancel", on: { click: () => { releaseForm.hidden = true; } } });
  releaseForm.append(outcome, reason, confirmBtn, cancelBtn);

  // Claims the work again under this tab's label: a new token where this browser has none, or the work
  // kept for another hour after it went quiet. Only the banner is drawn again, so nothing typed is lost.
  const takeUpLine = (words) => {
    const status = el("span", { class: "claim-status", role: "status" });
    const takeUp = el("button", { class: "small primary", text: "Take it up again", on: { click: async () => {
      takeUp.disabled = true;
      try {
        const result = await api(`/api/claims/${encodeURIComponent(state.workId)}`, { method: "POST", body: { label: state.label, task: state.task } });
        if (!result.ok) {
          status.textContent = message(result);
          return;
        }
        storeClaimTokens({
          work_id: result.data.work_id || state.workId,
          token: result.data.token,
          label: state.label,
          expires_at: result.data.expires_at,
          documents: result.data.documents,
        });
        toast("You hold this work again.");
        banner.replaceWith(claimBanner(actId, { ...serverClaim, account: app.me && app.me.email, label: state.label, expires_at: result.data.expires_at || serverClaim.expires_at }, redraw, options));
      } finally {
        takeUp.disabled = false;
      }
    } } });
    return el("div", { class: "claim-line" }, el("span", { text: words }), takeUp, status);
  };

  if (state.lost) {
    // Same account and label hold the work, but this browser has no token: claiming it again re-issues one.
    banner.append(takeUpLine("This work is claimed under your label, but this browser has no claim token for it."));
    return banner;
  }

  const releaseBtn = (state.mine || canForceRelease)
    ? el("button", { class: "small", text: "Release", on: { click: () => { releaseForm.hidden = !releaseForm.hidden; if (!releaseForm.hidden) outcome.focus(); } } })
    : null;

  if (state.mine) {
    const line = el("div", { class: "claim-line" },
      el("span", {}, "You hold this work until ", expiresSpan, state.label && state.label !== "unlabelled" ? ` (${state.label})` : null),
      releaseBtn);
    banner.append(line, releaseForm);
    // A person's own unlabelled claim with no token here is renewed by their next save, not by a heartbeat.
    if (state.hasToken) {
      startClaimHeartbeat(state.workId, (nextExpires) => {
        expiresSpan.textContent = formatClockUtc(nextExpires);
        expiresSpan.title = nextExpires;
      }, (refused) => {
        releaseForm.hidden = true;
        // Gone quiet for an hour: say when the work goes back to the queue, and offer to keep it.
        if (refused.data && refused.data.code === "claim_idle" && state.label) {
          banner.classList.replace("mine", "lost");
          line.replaceWith(takeUpLine(message(refused)));
        } else {
          line.replaceChildren(el("span", { text: message(refused) }));
        }
      });
    }
  } else {
    // Element.append(null) would write "null": only the form that is offered is appended.
    const holder = state.label && state.label !== "unlabelled" ? `${state.label} (${state.account})` : operatorName(state.account);
    banner.append(el("div", { class: "claim-line" },
      el("span", {}, `Held by ${holder} until `, expiresSpan),
      releaseBtn));
    if (canForceRelease) banner.append(releaseForm);
  }
  return banner;
}

// --- one document: progress, pages, approval ------------------------------------------------------------

// The pages to put right first: until then the structure is read from the wrong lines.
function pageHintsNotice(actId, data) {
  const { joined = [], pictures = [] } = data.page_hints || {};
  if (data.act.text_held || data.approved || !(joined.length + pictures.length)) return null;
  const links = (pages) => pages.slice(0, 12).flatMap((n, i) => [i ? ", " : "", el("a", { href: `#/doc/${encodeURIComponent(actId)}/page/${n}`, text: String(n) })])
    .concat(pages.length > 12 ? [` and ${pages.length - 12} more`] : []);
  const line = (words, pages) => (pages.length ? el("div", {}, `${words}: page${pages.length === 1 ? "" : "s"} `, ...links(pages)) : null);
  return el("div", { class: "notice warn" }, el("strong", { text: "Put these pages right before the structure" }),
    line("A numbered list was read as one paragraph", joined),
    line("Words that may describe a picture", pictures));
}

async function actView(actId) {
  const turn = ++app.turn;
  const { data } = await viewData(`/api/documents/${encodeURIComponent(actId)}`);
  if (turn !== app.turn) return;
  const act = data.act;
  setCrumbs(el("a", { href: "#/", text: "Documents" }), act.title);
  const ready = data.readiness;
  // Under a routing decision each page says what it still needs: the whole page, or its flags. An audit
  // page is a page to review like any other (CPR-01: the reviewer is not told it was sampled).
  const routed = (page) => (!ready.routed ? "" : page.todo ? `todo-${page.todo}` : page.status === "checked" ? "" : "settled");
  const grid = el("div", { class: "pages" }, data.pages.map((page) => {
    const classes = [page.status || "", page.open_high ? "high" : "", page.stale ? "stale" : "", routed(page)].join(" ");
    const need = ready.routed ? (TODO_LABEL[page.todo] || (page.status === "checked" ? "" : "nothing to review")) : "";
    const tip = `${page.status || "not reviewed"}${need ? `, ${need}` : ""}${page.open_high ? `, ${plural(page.open_high, "high flag", "high flags")} open` : ""}${page.stale ? ", reading changed" : ""}`;
    return el("a", { class: classes, href: `#/doc/${encodeURIComponent(actId)}/page/${page.page}`, title: tip, text: String(page.page) });
  }));
  const nextTodo = data.pages.find((p) => p.todo);
  const head = data.approvals[0];
  const current = data.approved; // the approval covers exactly the current text and confirmed details
  const comp = (data.component && data.component.values) || {};
  const compRole = comp.component_role || "main";
  const compLabel = (data.component && data.component.display_label)
    || (compRole === "annex" ? "Annex" : compRole === "opinion" ? "Opinion" : "Main document");
  const siblings = (data.work_components || []).filter((s) => s.id !== actId);
  const compBar = (compRole !== "main" || siblings.length > 0)
    ? el("div", { class: "component-nav" },
        pill(compRole === "main" ? "ok" : "medium", compLabel),
        comp.component_status_override ? pill("warn", `Component status: ${comp.component_status_override.replace(/_/g, " ")}`) : null,
        siblings.length ? el("span", { class: "muted small", text: "In this work:" }) : null,
        ...siblings.map((s) => {
          const baseLabel = s.display_label || (s.component_role === "main" ? "Main" : s.component_role);
          const sLabel = `${baseLabel}${s.language ? ` (${s.language.toUpperCase()})` : ""}`;
          return el("a", { href: `#/doc/${encodeURIComponent(s.id)}`, class: "small", text: sLabel, title: s.title });
        }))
    : null;
  main(
    el("div", { class: "card" },
      el("h2", { text: act.title }),
      compBar,
      claimBanner(actId, data.claim, () => actView(actId), { boundaries: !act.text_held, workId: (act && act.work) || actId, approved: Boolean(current) }),
      el("p", { class: "muted", text: readingDescription(data) }),
      pageHintsNotice(actId, data),
      act.text_held ? el("div", { class: "notice warn" },
        el("strong", { text: "Text held: review the details only. " }),
        el("span", { text: `${act.text_held.note}. Its pages need no review, and its text will not be published.` })) : null,
      standingPanel(data.standing),
      approvalChecklist(actId, data, current, head),
      act.versions && !act.text_held ? languageNotice(actId) : null,
      publicationLine(data.publication),
      outcomeFacts(actId, data.publication.outcome),
      el("p", {},
        nextTodo && !act.text_held ? el("a", { class: "link-button primary", href: `#/doc/${encodeURIComponent(actId)}/page/${nextTodo.page}`, text: `Continue reviewing at page ${nextTodo.page}` }) : null, " ",
        el("a", { class: "link-button", href: `#/doc/${encodeURIComponent(actId)}/read`, text: "Read the whole document" }), " ",
        act.versions ? el("a", { class: "link-button", href: `#/doc/${encodeURIComponent(actId)}/languages`, text: "Compare the language versions" }) : null, " ",
        previewLink(actId)),
      el("h3", { text: "Pages" }),
      el("p", { class: "muted", text: "Green: checked. Yellow: needs attention. Red border: high flags open. Dashed: the machine reading changed since review." }),
      ready.routed ? el("p", { class: "muted", text: "Blue border: to review against the image. Dotted blue border: only its flags to resolve. Faded: nothing to review (the readings agree, or every flag is resolved)." }) : null,
      grid,
    ),
    detailsSummary(actId, ready, act),
    editorialSummary(actId),
    act.type === "judgment" || act.type === "ruling" ? citationsSummary(actId) : null,
    textCheckCard(actId, data.text_check, data.approved),
    act.text_held ? null : sourceCard(actId),
    // From structure.js. The document still opens if that script did not load.
    act.text_held || typeof boundaryCard !== "function" ? null : boundaryCard(actId, data),
    findReplaceCard(actId),
    approvalPanel(actId, data, current),
  );
}

// Whether the document is current, as the collection's texts and its country's official listing of the
// laws in force tell (standing.listing names it: "RLRC's listing"; a country with none, as Nigeria, has
// none named, and nothing of it is in force by this): repealed (and by what, with the words of the
// provision that does, and the last law of its line), in force, or not yet known; what amends it; a law it
// was made under that is since repealed; the instruments made under it. Each other document opens from its
// name. The panel says no more than was read: a Nigerian law's repeal is what a later text was read by
// machine to say, for a reviewer to confirm; "no later text repeals it" is "none was found to"; the last
// law of a line is "in force now" only where the listing files it so; and a text is "as published" only
// where it is a Gazette's.
function standingPanel(standing) {
  if (!standing) return null;
  const doc = (item) => (item.id ? el("a", { href: `#/doc/${encodeURIComponent(item.id)}`, text: item.title }) : el("span", { text: item.title }));
  const list = (items) => items.flatMap((item, i) => [i ? "; " : "", doc(item)]);
  const listing = standing.listing;
  const lines = [];
  const stateKind = standing.standing_state || "";
  if (stateKind === "superseded_by_review" && standing.confirmed_status) {
    lines.push(el("p", { class: "muted" },
      pill("ok", "Confirmed review"), " ",
      `Confirmed Details (${standing.confirmed_status.replace(/_/g, " ")}${standing.confirmed_as_of ? `, checked ${standing.confirmed_as_of}` : ""}) supersedes older ${listing || "imported"} snapshot (${standing.status || "in force"}).`));
  } else if (stateKind === "listing_omitted" && listing) {
    lines.push(el("p", { class: "muted" },
      pill("medium", "Informational"), " ",
      `${listing} has no entry for this law (common for bilateral ratification laws).`,
      standing.confirmed_status ? ` Confirmed Details records: ${standing.confirmed_status.replace(/_/g, " ")}.` : ""));
  } else if (standing.status === "repealed" && standing.repealed_by && !listing) {
    lines.push(el("p", { class: stateKind === "stale_warning" ? "warn" : "" }, "A later text says it is ", el("strong", { text: "repealed" }), ": ", ...list(standing.repealed_by), ". Read from that text by machine and not yet confirmed: check its words against the page they are on before recording the status."));
    if (!standing.repealed_by.some((by) => by.words)) lines.push(el("p", { class: "muted", text: "The words of its provision were not read: find them in that text." }));
  } else if (standing.status === "repealed" && standing.repealed_by) {
    lines.push(el("p", { class: stateKind === "stale_warning" ? "warn" : "" }, el("strong", { text: "Repealed" }), " by ", ...list(standing.repealed_by), "."));
  }
  if (standing.status === "repealed" && standing.repealed_by) {
    // The provision that repeals it, as printed in the later law, and the page it is on there.
    for (const item of standing.repealed_by.filter((by) => by.words)) {
      const at = item.page ? (item.id ? el("a", { href: `#/doc/${encodeURIComponent(item.id)}/page/${item.page}`, text: `p. ${item.page}`, title: "Open that page of the later law" }) : `p. ${item.page}`) : null;
      lines.push(el("p", { class: "muted" }, el("span", { class: "evidence", text: `“${item.words}”` }), at ? " (" : "", at, at ? ")" : ""));
    }
    // The last law of the line is in force only where its listing files it so; else it is the latest held.
    if (standing.latest) lines.push(el("p", {}, standing.latest.in_force ? "That law was repealed in turn. The law in force now: " : "That law was repealed in turn. The latest in its line that the collection holds: ", doc(standing.latest), "."));
    if (standing.disagrees) lines.push(el("p", { class: "warn", text: `But ${standing.disagrees}: check which is right before confirming the status.` }));
  } else if (stateKind === "superseded_by_review" || stateKind === "listing_omitted") {
    // Already rendered clearly above.
  } else if (standing.status === "repealed") {
    lines.push(el("p", {}, el("strong", { text: "Repealed" }), `, as ${listing || "its listing"} files it. No later text in the collection names it as repealed.`));
  } else if (standing.status === "in_force") {
    lines.push(el("p", {}, el("strong", { text: "In force" }), `, as ${listing || "its listing"} files it; no later text in the collection was found to repeal it.`));
  } else if (listing) {
    lines.push(el("p", { class: "muted" }, `${listing} has no entry for this law (common for bilateral ratification laws); no later text in the collection was found to repeal it.`));
  } else {
    lines.push(el("p", {}, el("strong", { text: "Not yet known" }), " whether it is in force: no later text in the collection was found to repeal it, and there is no official listing of the laws in force to check it against."));
  }
  if (standing.amended_by) lines.push(el("p", {}, "Amended by ", ...list(standing.amended_by), standing.as_published ? ". The text here is as published, before those amendments." : ". Check whether the text here includes those amendments: only a Gazette's copy is known to be as published."));
  for (const parent of standing.parents_repealed || []) {
    lines.push(el("p", { class: "warn" }, "Made under ", doc(parent), ", which ", ...list(parent.repealed_by), " has since repealed: check it is still in force."));
  }
  if (standing.enables) {
    const more = standing.enables.total - standing.enables.shown.length;
    lines.push(el("details", { class: "enables" },
      el("summary", { text: `${standing.enables.total} instrument${standing.enables.total === 1 ? " is" : "s are"} made under it` }),
      el("ul", {}, standing.enables.shown.map((item) => el("li", {}, doc(item)))),
      more > 0 ? el("p", { class: "muted", text: `and ${more} more` }) : null));
  }
  return el("div", { class: "standing" }, el("h3", { text: "Where it stands" }), ...lines);
}

// The steps to approval, each done or with what is left and a link to it.
// Where the document stands in public view: published, waiting for the next run, or why not.
function publicationLine(where, { link = true } = {}) {
  if (!where || where.state === "not_approved") return null;
  const tone = { public: "ok", public_edited: "medium", next_run: "medium", waiting_main: "medium", blocked: "warn", taken_down_next: "warn", taken_down: "warn", text_withdrawn: "warn" }[where.state] || "medium";
  const label = { evidence_waits: "Check history", public: "Public", public_edited: "Public as approved", next_run: "Next run", waiting_main: "Waiting for Main Law", blocked: "Not publishable", taken_down_next: "Comes down", taken_down: "Taken down", text_withdrawn: "Text withdrawn" }[where.state] || where.state;
  return el("div", { class: "publication-line" },
    pill(tone, label), " ", el("span", { text: where.words }),
    where.text ? el("div", { class: "muted small", text: where.text }) : null,
    link && app.me && app.me.publishing ? el("div", { class: "small" }, el("a", { href: "#/publishing", text: "Publishing" })) : null);
}

// The five facts of a document's way to readers, each on its own line (workbench/outcome.py). What the
// last run left public is a record of that run: `Check now` asks the public site itself.
function outcomeFacts(actId, facts) {
  if (!facts) return null;
  const when = (at) => (at ? el("span", { class: "muted", text: ` · ${stamp(at)}` }) : null);
  const now = el("span", { role: "status" });
  const check = el("button", { class: "small", text: "Check now", "aria-label": "Check now what the public version is", on: { click: async () => {
    check.disabled = true;
    now.textContent = "Asking the public site…";
    let said;
    try {
      const answer = await api(`/api/documents/${encodeURIComponent(actId)}/public-state`);
      said = answer.ok ? `${answer.data.words}${answer.data.why ? `. ${answer.data.why}` : ", checked just now."}` : `Public state unconfirmed. ${message(answer)}`;
    } catch (error) { said = `Public state unconfirmed. ${error.message}`; }
    now.textContent = said;
    check.disabled = false;
  } } });
  const left = facts.public.state === "public" && facts.last_run ? ", as the last run left it" : "";
  return el("dl", { class: "outcome" },
    el("dt", { text: "Approval" }), el("dd", {}, facts.approval.words, when(facts.approval.at)),
    el("dt", { text: "Public version" }), el("dd", {}, facts.public.words, left, ". ", check, " ", now),
    el("dt", { text: "Last run" }), el("dd", {}, facts.last_run ? [`Run ${facts.last_run.run ?? "—"}`, when(facts.last_run.at), facts.last_run.words ? ` · ${facts.last_run.words}` : null] : "No run has looked at it"),
    el("dt", { text: "Next" }), el("dd", { text: facts.next ? facts.next.words : "Nothing to do" }),
    el("dt", { text: "Who" }), el("dd", { text: facts.next ? facts.next.role : "Nobody" }));
}

// The same, in the width a list row has.
function outcomeLine(facts) {
  return facts && facts.public.state !== "never"
    ? el("div", { class: "muted small", text: [`Public: ${facts.public.words}`, facts.next ? `Next: ${facts.next.words} (${facts.next.role})` : null].filter(Boolean).join(" · ") }) : null;
}

function approvalChecklist(actId, data, current, head) {
  const ready = data.readiness;
  const page = (n) => el("a", { href: `#/doc/${encodeURIComponent(actId)}/page/${n}`, text: `page ${n}` });
  // "ready" (Ready for approval) is ticked green, as the Approval block's own pill is, but not dimmed as a
  // finished step is: the one thing left is to approve.
  const step = (done, label, action, tone = "") =>
    el("li", { class: done ? "done" : tone || "todo" },
      el("span", { class: "tick", "aria-hidden": "true", text: done || tone === "ready" ? "✓" : tone === "warn" ? "!" : "" }),
      el("span", {}, label, action ? el("span", { class: "muted" }, " · ", action) : null));
  // Confirmed, and making a valid record: the publishing run skips a document whose record does not build.
  const detailsStep = () => {
    const fix = el("a", { href: `#/doc/${encodeURIComponent(actId)}/details`, text: "review the details" });
    const { confirmed, status, record_problem: problem } = ready.details;
    if (confirmed && problem) return step(false, `Details confirmed but not a valid record: ${problem}`, fix, "warn");
    return step(confirmed, confirmed ? "Details confirmed" : status ? "Details not yet confirmed" : "Details not yet reviewed", confirmed ? null : fix);
  };
  const checked = ready.pages - ready.unchecked_pages.length;
  const highPages = unique(ready.open_high_flags.map((f) => f.page));
  const toApproval = el("button", { class: "small", text: "Go to approval", on: { click: () => document.getElementById("approval")?.scrollIntoView({ block: "start" }) } });
  const text = data.text_check;
  const toText = (label) => el("button", { class: "small", text: label, on: { click: () => document.getElementById("text-check")?.scrollIntoView({ block: "start" }) } });
  const toLookAt = text ? text.warnings.filter((w) => !w.looked).length : 0;
  const lookedAt = text ? text.warnings.length - toLookAt : 0;
  const toReview = ready.unchecked_pages, toResolve = ready.unresolved_flag_pages;
  // With the status gate on, a document may wait only for its legal status research.
  const statusStep = () => (ready.status_pending
    ? step(false, ready.status_pending_message || "Legal status: research pending.", el("a", { href: `#/doc/${encodeURIComponent(actId)}/changes`, text: "Status and changes" }), "warn")
    : null);
  if (ready.text_held) { // approved on its details alone: no page waits for review
    return el("ol", { class: "checklist", "aria-label": "Steps to approval" },
      step(true, "Text held: its pages need no review, and its text will not be published"),
      detailsStep(),
      statusStep(),
      current ? step(true, "Details approved", null)
        : head && head.decision === "approved" ? step(false, "Approval out of date: the details changed after they were approved. What is public stays as approved until you approve again", toApproval, "warn")
        : step(false, ready.ready ? "Ready to approve the details" : "Approval of the details", ready.ready ? toApproval : el("span", { text: "after the details are confirmed" }), ready.ready ? "ready" : ""));
  }
  const steps = [
    ready.routed
      ? step(!toReview.length, toReview.length ? `${plural(toReview.length, "page", "pages")} to review against the image` : "Every page to review is checked",
        toReview.length ? el("span", {}, "next: ", page(toReview[0])) : null)
      : step(!ready.unchecked_pages.length, `${checked} of ${ready.pages} pages checked`,
        ready.unchecked_pages.length ? el("span", {}, "next: ", page(ready.unchecked_pages[0])) : null),
    ready.routed
      ? step(!toResolve.length, toResolve.length ? `Flags to resolve on ${plural(toResolve.length, "page", "pages")}` : "Every flag on the flagged pages resolved",
        toResolve.length ? el("span", {}, "next: ", page(toResolve[0])) : null)
      : null,
    step(!highPages.length, highPages.length ? `High flags open on ${highPages.length} page${highPages.length === 1 ? "" : "s"}` : "No high flags open",
      highPages.length ? el("span", {}, "first: ", page(highPages[0])) : null),
    step(!ready.stale_pages.length, ready.stale_pages.length ? `${ready.stale_pages.length} page${ready.stale_pages.length === 1 ? "" : "s"} to recheck: the reading changed` : "No page needs rechecking",
      ready.stale_pages.length ? el("span", {}, "first: ", page(ready.stale_pages[0])) : null, ready.stale_pages.length ? "warn" : ""),
    ready.missing_checks.length ? step(false, `Check readings missing: ${ready.missing_checks.join(", ")}`, "rerun the batch", "warn") : null,
    text ? step(!text.errors.length,
      !text.rules ? "No structure rules for this kind of document: it cannot be approved until they are written"
        : text.errors.length ? `${text.errors.length} problem${text.errors.length === 1 ? "" : "s"} in the text's structure to fix` : `Text and structure: ${describeCounts(text.counts)}`,
      text.errors.length ? toText("See them") : toLookAt ? toText(`${toLookAt} to look at`) : lookedAt ? `${plural(lookedAt, "warning", "warnings")} looked at` : null) : null,
    current && (ready.left_out || []).length ? step(false, `Approved before ${plural(ready.left_out.length, "part", "parts")} left out of the text ${ready.left_out.length === 1 ? "was" : "were"} asked about: to answer at the next approval`, toText("See them"), "warn")
      : text && text.warnings.some((w) => w.code === "left_out") ? step(!(ready.left_out || []).length,
      (ready.left_out || []).length ? `${plural(ready.left_out.length, "part", "parts")} of the original left out of the text: say why, or put ${ready.left_out.length === 1 ? "it" : "them"} back` : "Every part left out of the text has a reason",
      (ready.left_out || []).length ? toText("See them") : null) : null,
    detailsStep(),
    statusStep(),
    data.publication_problem && !current ? step(false, "The official link or its publication name is missing: it can be approved, but publishing will skip it", el("a", { href: `#/doc/${encodeURIComponent(actId)}/details`, text: "Details" }), "warn") : null,
    current && data.publication_problem ? step(false, "Approved, but publishing will skip it: the official link or its publication name is missing", el("a", { href: `#/doc/${encodeURIComponent(actId)}/details`, text: "Details" }), "warn")
      : current ? step(true, "Approved", null)
      : head && head.decision === "approved" ? step(false, "Approval out of date: the text or details changed after it was approved. What is public stays as approved until you approve again", toApproval, "warn")
      : step(false, ready.ready ? "Ready for approval" : "Approval", ready.ready ? toApproval : el("span", { text: "after the steps above" }), ready.ready ? "ready" : ""),
  ];
  return el("ol", { class: "checklist", "aria-label": "Steps to approval" }, steps);
}

// What became of the original's words: read when it is opened, since it follows every region of every page.
function sourceCard(actId) {
  const id = encodeURIComponent(actId), body = el("div", { "aria-live": "polite" });
  const page = (n) => el("a", { href: `#/doc/${id}/page/${n}`, text: n });
  const pages = (numbers) => [numbers.length === 1 ? "page " : "pages ",
    ...numbers.slice(0, 20).flatMap((n, i) => [i ? ", " : "", page(n)]), numbers.length > 20 ? ` and ${numbers.length - 20} more` : ""];
  const load = async () => {
    body.replaceChildren(el("p", { class: "muted", text: "Following every part of the original…" }));
    const answer = await api(`/api/documents/${id}/source`);
    if (!card.isConnected) return;
    if (!answer.ok) {
      return body.replaceChildren(el("p", { class: "notice warn", role: "alert" }, message(answer), " ",
        el("button", { class: "small", text: "Try again", on: { click: load } })));
    }
    const d = answer.data, c = d.counts, faults = d.checks.filter((check) => check.page);
    const list = (title, items) => items.length ? [el("h4", { text: title }), el("ul", {}, items)] : [];
    body.replaceChildren(...[
      el("p", { text: `${plural(d.pages, "page", "pages")} read. ${plural(c.in_text + c.changed, "part is", "parts are")} in the text`
        + `${c.changed ? `, ${c.changed} of them changed in review` : ""}. ${c.left_out ? `${plural(c.left_out, "part was", "parts were")} left out in review.` : "Nothing was left out in review."}` }),
      ...list("To check on the page", faults.map((check) => el("li", {}, "Page ", page(check.page), ": ", check.message + "."))),
      ...list("Left out in review", d.left_out.map((row) => el("li", {}, "Page ", page(row.page), ": ", el("q", { dir: "auto", text: row.words })))),
      ...list("Left out as headers, footers and page numbers", d.furniture.slice(0, 20).map((row) => el("li", {}, el("q", { dir: "auto", text: row.words }), ", ", pages(row.pages)))),
      d.furniture.length > 20 ? el("p", { class: "muted small", text: `And ${d.furniture.length - 20} more.` }) : null,
      d.other_pages.length ? el("p", { class: "muted", text: `${plural(d.other_pages.length, "page", "pages")} between the first and last (${d.other_pages.slice(0, 20).join(", ")}${d.other_pages.length > 20 ? "…" : ""}) ${d.other_pages.length === 1 ? "is" : "are"} not in this text: the issue prints another language or another document there.` }) : null,
    ].filter(Boolean));
  };
  let asked = false;
  const card = el("details", { class: "card source-card" },
    el("summary", {}, el("h3", { text: "What is and is not in the text" })), body);
  card.addEventListener("toggle", () => { if (card.open && !asked) { asked = true; load(); } });
  return card;
}

// What publishing will write: the parts, sections and schedules found in the text as it now stands, and
// what to fix (errors block approval) or look at (warnings) first, each with its page.
const ISSUES = { // most consequential first
  left_out: "Words of the original left out of the text",
  stale_structure: "A saved structure correction to check again",
  no_structure_rules: "Layout not supported yet",
  contents_mostly_unmatched: "Contents the text does not match",
  provisions_missing: "No section or article found",
  incomplete_table: "Tables to complete before approval",
  repeated_provision: "Sections or articles numbered twice",
  sections_missing: "Section numbers missing from the text",
  missing_article: "Article numbers missing from the text",
  quotation_unclosed: "Quoted text with no end",
  quotation_closed_inside: "Words after a quotation's end",
  another_text: "Articles after the closing words",
  appended_instrument: "Another instrument after the schedules",
  join: "Page-break joins refused",
  note_without_words: "Margin notes beside no words",
  two_numbers: "Two numbers in a row",
  contents_unmatched: "Contents entries with no provision",
  contents_wrong: "Contents entries opening the wrong place",
  contents_shared: "Contents entries opening the same place",
  repeated_locator: "Numbers that repeat",
  section_order: "Sections out of order",
  article_order: "Articles out of order",
  paragraph_order: "Paragraphs out of order",
  number_not_read: "Numbers read as words",
  number_from_contents: "Numbers taken from the contents",
  unnumbered_division: "Headings printed without their number",
  unlettered_items: "Items with no printed letter",
  section_indented: "Sections set in too far",
  margin_note_in_words: "Margin notes left in the words",
  title_run_on: "Section titles run into the section before",
  title_assumed: "Lines taken for a section's title",
  heading_in_words: "Headings joined to the words after them",
  lower_case_alinea: "Paragraphs beginning in lower case",
  doubled_word: "Words doubled in editing",
  words_not_reconciled: "The text does not have exactly the reviewed words",
  page_repeated: "Pages with the same words as another",
  page_without_words: "Pages where no words were read",
  covered_cell_text: "Words in a merged cell's covered position",
  no_provisions: "No provisions found",
  outside_section: "Numbered outside any section",
  outside_article: "Text outside any article",
  outside_schedule: "Text before the first schedule",
  no_opinion: "No judgment or opinion heading found",
  contents_unclosed: "Contents without enacting words after them",
  running_head: "Running heads left in the text",
  cell_state: "Table cells marked as blank or unreadable",
  cell_state_with_words: "Marked table cells that have words",
  empty_table: "Tables with no words",
  empty_unit: "Empty units left out",
};
const ISSUE_ORDER = Object.keys(ISSUES);

function describeCounts(counts) {
  const parts = Object.entries(counts || {}).map(([kind, n]) => `${n} ${kind}${n === 1 ? "" : "s"}`);
  return parts.length ? parts.join(", ") : "no structure found";
}

// Structure corrections use immutable UTF-8 offsets. Each preview is recomputed by
// the server and must be signed independently. No page or margin note is rewritten.
function describeStructure(change) {
  const { parts, links, names } = change.told, incoming = change.incoming || [], pages = change.affected_pages || [];
  const list = (items) => (items.length ? el("ul", {}, items) : null);
  const words = (term, said) => (said ? [el("dt", { text: term }), el("dd", { dir: "auto", text: said })] : []);
  return el("div", {},
    el("p", { text: (change.word_changes ? "The words of the text changed." : "No words changed.")
      + (parts.length || links.length ? "" : " Every section starts and ends as the machine read it: an earlier correction was undone.")
      + (pages.length ? ` ${pages.length === 1 ? "Page" : "Pages"} to check: ${summarise(pages)}.` : "") }),
    list(parts.map((part) => el("li", {},
      el("strong", { dir: "auto", text: part.name }), `: ${part.changes.join(", ")}`
        + (part.page ? `, page ${part.page}${part.last_page > part.page ? `–${part.last_page}` : ""}` : ""),
      el("dl", { class: "before-after" }, words("Starts with", part.starts), words("Ends with", part.ends))))),
    list(links.map((link) => el("li", { dir: "auto", text: link.before === link.after
      ? `${link.entry} still opens ${link.after || "nothing"}: check that it is the right place.`
      : `${link.entry} opened ${link.before || "nothing"}, now opens ${link.after || "nothing"}.` }))),
    list(incoming.map((link) => el("li", { text: `${plural(link.count, link.kind, `${link.kind}s`)} to ${names[link.locator] || link.locator} must be checked again. Links are not moved for you.` }))));
}

// What changed since the last approval, for the person asked to approve again (E4). Text, structure,
// Details and reader links are apart: each is checked in its own way. Read when the card is drawn, since
// it builds the approved reading again.
function sinceApprovalCard(actId) {
  const id = encodeURIComponent(actId), address = location.hash;
  const body = el("div", { "aria-live": "polite" }, el("p", { class: "muted", text: "Comparing with the last approval…" }));
  const card = el("section", { class: "since-approval", "aria-labelledby": "since-approval-title" },
    el("h4", { id: "since-approval-title", text: "What changed since the last approval" }), body);
  const load = async () => {
    const answer = await api(`/api/documents/${id}/since-approval`);
    if (location.hash !== address || !card.isConnected) return;
    if (!answer.ok) {
      return body.replaceChildren(el("p", { class: "notice warn", role: "alert" }, message(answer), " ",
        el("button", { class: "small", text: "Try again", on: { click: load } })));
    }
    const c = answer.data.comparison;
    if (!c) return card.remove();
    const page = (n) => el("a", { href: `#/doc/${id}/page/${n}`, text: `Page ${n}` });
    const pair = (before, after) => el("dl", { class: "before-after" },
      el("dt", { text: "Approved" }), el("dd", { dir: "auto", text: before || "Nothing" }),
      el("dt", { text: "Now" }), el("dd", { dir: "auto", text: after || "Nothing" }));
    const rest = (group) => group.total > group.changes.length ? el("p", { class: "muted small", text: `The first ${group.changes.length} of ${group.total} are shown.` }) : null;
    const group = (title, total, unsure, ...children) => el("details", { open: total > 0 && total <= 12 },
      el("summary", {}, el("strong", { text: title }), " ", total ? pill("medium", plural(total, "change", "changes")) : el("span", { class: "muted", text: unsure ? "no change found" : "no change" })),
      unsure ? el("p", { class: "notice warn", text: unsure }) : null, ...children);
    const { text, structure, details, links, exact } = c;
    const notExact = (what) => `The approved ${what} cannot be built again exactly, because the machine reading or the rules have changed since. Differences below may come from that. Check them against the original page.`;
    const lines = (items) => items.length ? el("ul", {}, items) : null;
    body.replaceChildren(
      el("p", { class: "muted", text: `Compared with approval ${c.approved.revision}, ${stamp(c.approved.at)}, by ${operatorName(c.approved.by)}.` }),
      group("Text", text.total, exact.text ? "" : notExact("text"),
        text.returned.map((r) => el("p", { class: "notice warn" }, page(r.page), ` reads again as it did ${r.revision ? `at revision ${r.revision}` : "in the machine reading"}, before the correction that was approved. Check that the correction was not lost.`)),
        text.changes.map((change) => el("div", { class: "change" }, page(change.page), pair(change.before, change.after))), rest(text)),
      group("Structure", structure.total, exact.structure ? "" : notExact("structure"),
        lines(structure.changes.map((s) => el("li", { dir: "auto" }, el("strong", { text: s.part }), ` ${s.change}${s.what ? `: ${s.what.join(", ")}` : ""}`))), rest(structure)),
      group("Source and Details", details.total, exact.details ? "" : notExact("Details"),
        details.withholding ? el("p", { class: "notice warn", text: details.withholding === "withheld"
          ? "Something is now withheld. Readers will no longer get this record's text or details, and its public title and summary must name nobody withheld."
          : "Nothing is withheld any more. Readers will get this record's text and details, names included." }) : null,
        details.changes.map((change) => el("div", { class: "change" }, el("strong", { text: change.field }), pair(change.before, change.after))), rest(details),
        details.siblings.length ? el("div", {}, el("p", { text: "These files of the same law share the Details, so each needs its own approval again:" }),
          lines(details.siblings.map((s) => el("li", {}, el("a", { href: `#/doc/${encodeURIComponent(s.id)}`, text: s.title }), s.approved ? "" : el("span", { class: "muted", text: " · approval out of date" }))))) : null),
      group("Reader links", links.total, "",
        lines(links.entries.map((l) => el("li", { dir: "auto", text: `Contents entry “${l.entry}”: ${l.gone ? `is gone. It opened ${l.before || "nothing"}` : `opened ${l.before || "nothing"}, now opens ${l.after || "nothing"}`}` }))),
        links.lost.length ? el("p", {}, `Links and citations to ${links.lost.length === 1 ? "this part" : "these parts"} will no longer find ${links.lost.length === 1 ? "it" : "them"}: `, links.lost.join(", ")) : null,
        lines(links.incoming.map((l) => el("li", {}, `${plural(l.count, l.kind, `${l.kind}s`)} to ${l.part}: unresolved until someone checks it. It is not moved for you.`)))));
  };
  load().catch((error) => body.replaceChildren(el("p", { class: "notice warn", role: "alert", text: error.message })));
  return card;
}

function textCheckCard(actId, text, approved = false) {
  if (!text) return null;
  const page = (n) => (n ? el("a", { href: `#/doc/${encodeURIComponent(actId)}/page/${n}`, text: `page ${n}` }) : null);
  const canMark = app.me.roles.includes("reviewer") || app.me.roles.includes("approver");
  // A warning someone looked at leaves the list, in their name; "Show again" puts it back. The server makes
  // its key from the warning and the words it is about, so it comes back by itself when either changes.
  // Words of the original that review left out need a reason, not a look: approval waits for each (C08).
  // The same line left out of many pages (a running head) is asked about once, and answered for them all.
  const say = (issue, same = [issue]) => {
    // Approved before this was asked: the approval stands on what it signed, so there is nothing to press.
    if (approved) return el("span", { class: "muted", text: "To answer at the next approval." });
    // Named by its page and by how the words begin and end, where two long ones most often part.
    const lost = issue.words.replace(/^[^“]*“|”[^”]*$/g, "");
    const short = lost.length <= 120 ? lost : `${lost.slice(0, 60).replace(/\S*$/, "")}… ${lost.slice(-60).replace(/^\S*\s/, "")}`;
    const why = el("select", { "aria-label": `Why “${short}” ${issue.page ? `on page ${issue.page} ` : ""}is not in the text` },
      el("option", { value: "", text: "Why is it not in the text?" }),
      Object.entries(text.left_out_reasons || {}).map(([value, label]) => el("option", { value, text: label })));
    const button = mark(issue, true, () => why.value, same);
    if (!button) return null;
    button.disabled = true;
    why.addEventListener("change", () => { button.disabled = !why.value; });
    return el("span", { class: "left-out-reason" }, why, " ", button, " ",
      putBack(same));
  };
  // Every page a line was left out of, each a way to put it back; and each wording, where a page's number is in it.
  const putBack = (same) => el("span", {}, same.length > 1 ? "Put it back on " : "", same.flatMap((issue, i) => [i ? ", " : "",
    el("a", { href: `#/doc/${encodeURIComponent(actId)}/page/${issue.page}`, text: same.length > 1 ? `page ${issue.page}` : "Put it back on the page" })]));
  // A long passage is shown by its two ends, where two like ones most often part, and whole on request.
  const passage = (words) => (words.length <= 320 ? words : el("details", { class: "long-words" },
    el("summary", { text: `${words.slice(0, 160).replace(/\S*$/, "")}… ${words.slice(-120).replace(/^\S*\s/, "")}` }), el("div", { class: "muted", text: words })));
  const wordings = (same) => {
    const first = passage(same[0].words), others = [...new Set(same.map((issue) => issue.words))].slice(1);
    return others.length ? [first, el("span", { class: "muted" }, "; also ", others.map((words) => words.replace(/^[^“]*/, "")).join(", "))] : [first];
  };
  const alike = (list) => {
    const rows = new Map();
    for (const issue of list) rows.set(issue.like || issue.key, [...(rows.get(issue.like || issue.key) || []), issue]);
    return [...rows.values()];
  };
  const pagesOf = (same) => same.flatMap((issue, i) => [i ? ", " : "", page(issue.page)]);
  const mark = (issue, looked, reason = null, same = [issue]) => (canMark && issue.key
    ? el("button", { class: "small", type: "button", text: reason ? (same.length > 1 ? `Save the reason for all ${same.length} pages` : "Save the reason") : looked ? "Mark as looked at" : "Show again",
      title: reason ? "Records why these words are left out, in your name" : looked ? "The page prints it as the text has it: take this warning off the list" : "Put this warning back on the list",
      "aria-label": `${reason ? (same.length > 1 ? `Save the reason for all ${same.length} pages` : "Save the reason") : looked ? "Mark as looked at" : "Show again"}: ${issue.page ? `page ${issue.page}, ` : ""}${issue.words}`,
      on: { click: async (event) => {
        const button = event.currentTarget, address = location.hash;
        button.disabled = true;
        let result;
        try {
          result = await api(`/api/documents/${encodeURIComponent(actId)}/warnings`, { method: "POST", body: { key: issue.key, looked, ...(reason ? { reason: reason() } : {}), ...(same.length > 1 ? { also: same.slice(1).map((other) => other.key) } : {}) } });
        } catch (error) { button.disabled = false; return toast(error.message); }
        if (!result.ok) { button.disabled = false; return toast(message(result)); }
        toast(reason ? "Reason saved" : looked ? "Marked as looked at" : "Back on the list");
        if (location.hash !== address) return; // gone to another page meanwhile
        // The page is drawn again, with the same lists open and at the same place, so the next can be marked.
        const at = window.scrollY, groups = () => [...document.querySelectorAll("#text-check details")];
        const open = new Set(groups().filter((d) => d.open).map((d) => d.dataset.group));
        await actView(actId);
        for (const d of groups()) if (open.has(d.dataset.group)) d.open = true;
        window.scrollTo(0, at);
        const next = document.querySelector("#text-check details[open] :is(select, button:not(:disabled))") || document.querySelector("#text-check summary");
        if (next) next.focus({ preventScroll: true });
      } } })
    : null);
  const toLookAt = text.warnings.filter((w) => !w.looked), lookedAt = text.warnings.filter((w) => w.looked);
  const grouped = (issues, tone) => {
    const byCode = new Map();
    for (const issue of issues) byCode.set(issue.code, [...(byCode.get(issue.code) || []), issue]);
    const rank = (code) => (ISSUE_ORDER.includes(code) ? ISSUE_ORDER.indexOf(code) : ISSUE_ORDER.length);
    const ordered = [...byCode].sort(([a], [b]) => rank(a) - rank(b));
    return el("ul", { class: "issues" }, ordered.map(([code, list]) => el("li", { class: tone },
      el("details", { open: tone === "high" || code === "left_out" || undefined, "data-group": code },
        el("summary", { text: `${ISSUES[code] || code} (${code === "left_out" && tone === "warn" && alike(list).length < list.length
          ? `${plural(alike(list).length, "question", "questions")}, ${plural(list.length, "part", "parts")}` : list.length})` }),
        el("ul", {}, code === "left_out" && tone === "warn"
          ? alike(list).map((same) => el("li", {}, 
            // The page is linked once: by "Put it back" where that is offered.
            ...(canMark && !approved ? [same.length > 1 ? `Pages ${same.map((issue) => issue.page).join(", ")}` : `Page ${same[0].page}`] : pagesOf(same)),
            " · ", ...wordings(same), " ", say(same[0], same)))
          : list.slice(0, 25).map((issue) => el("li", {}, page(issue.page), page(issue.page) ? " · " : "", issue.words, tone === "warn" ? " " : null, tone === "warn" ? mark(issue, true) : null))),
        code !== "left_out" && list.length > 25 ? el("p", { class: "muted", text: `and ${list.length - 25} more` }) : null))));
  };
  return el("div", { class: "card", id: "text-check" },
    el("h3", { text: "Text and structure" }),
    el("p", { class: "muted", text: "What publishing will write from the pages as they now stand. Errors must be fixed before approval; warnings are worth a look, because nobody reads the whole text. Words of the original that review left out each need a reason before approval. Press “Mark as looked at” on a warning whose page prints it as the text has it: it leaves the list, and comes back if its words change." }),
    el("p", {}, `${describeCounts(text.counts)} · ${Math.max(1, Math.round(text.bytes / 1024))} KB of text · ${text.rules ? `rules ${text.rules}` : "no structure rules for this kind of document"}`),
    text.errors.length ? el("div", {}, el("h4", { text: "To fix before approval" }), grouped(text.errors, "high"),
      text.errors.some((issue) => issue.code === "stale_structure") ? el("p", {}, getClaimForDoc(actId)
        ? el("a", { class: "link-button", href: `#/doc/${encodeURIComponent(actId)}/structure`, text: "Check the correction again" })
        : el("span", { class: "muted small", text: "Claim this work to check it again." })) : null,
      text.errors.some((issue) => issue.code === "no_structure_rules") ? el("p", {},
        el("a", { class: "link-button", href: `#/doc/${encodeURIComponent(actId)}/details`, text: "Check the type in Details" }), " ",
        getClaimForDoc(actId) ? el("a", { class: "link-button", href: `#/doc/${encodeURIComponent(actId)}/structure`, text: "Send it to preparation" }) : el("span", { class: "muted small", text: "Claim this work to send it to preparation." })) : null) : null,
    toLookAt.length ? el("div", {}, el("h4", { text: "To look at" }), grouped(toLookAt, "warn")) : el("p", {}, pill("ok", lookedAt.length ? "Nothing left to look at" : "Nothing to look at")),
    lookedAt.length ? el("details", { class: "looked", "data-group": "looked" }, el("summary", { text: `Looked at (${lookedAt.length})` }),
      el("ul", { class: "issues" }, lookedAt.map((issue) => el("li", {}, page(issue.page), page(issue.page) ? " · " : "", issue.words,
        el("span", { class: "muted small", text: `${issue.looked.why ? ` · ${issue.looked.why}` : ""} · ${issue.looked.by}, ${ago(issue.looked.at)} ` }),
        approved && issue.code === "left_out" ? el("span", { class: "muted small", text: "Signed with the approval." }) : mark(issue, false))))) : null,
    el("p", {}, el("a", { href: `/api/documents/${encodeURIComponent(actId)}/canonical`, target: "_blank", rel: "noopener", text: "The text and structure as they would be published (JSON)" })));
}

function findReplaceCard(actId) {
  const find = el("input", { type: "text", placeholder: "Find across the document" });
  const replace = el("input", { type: "text", placeholder: "Replace with (optional)" });
  const caseBox = el("input", { type: "checkbox" });
  const wordBox = el("input", { type: "checkbox", checked: true });
  const results = el("div");
  let last = null;
  const run = async () => {
    const result = await api(`/api/documents/${encodeURIComponent(actId)}/search?${new URLSearchParams({ q: find.value, case: caseBox.checked, word: wordBox.checked })}`);
    if (!result.ok) return toast(message(result));
    last = { ...result.data, find: find.value, case: caseBox.checked, word: wordBox.checked };
    const byPage = new Map();
    for (const hit of result.data.hits) { if (!byPage.has(hit.page)) byPage.set(hit.page, []); byPage.get(hit.page).push(hit); }
    const boxes = [];
    const list = el("div", { class: "hits" }, [...byPage.entries()].map(([page, hits]) => {
      const box = el("input", { type: "checkbox", checked: true, "data-page": page });
      boxes.push(box);
      return el("div", { class: "hit" },
        el("label", {}, box, " ", el("a", { href: `#/doc/${encodeURIComponent(actId)}/page/${page}`, text: `Page ${page}` }), ` · ${hits.length}`),
        ...hits.slice(0, 5).map((h) => el("p", { class: "snippet" }, h.before, el("mark", { text: h.match }), h.after)));
    }));
    const apply = el("button", { class: "primary", text: "Replace in ticked pages", disabled: !app.me.roles.includes("reviewer") || !byPage.size, on: { click: async () => {
      const pages = Object.fromEntries(boxes.filter((b) => b.checked).map((b) => [b.dataset.page, last.revisions[b.dataset.page]]));
      if (!Object.keys(pages).length) return toast("Tick at least one page");
      if (!confirm(`Replace “${last.find}” with “${replace.value}” on ${Object.keys(pages).length} page(s)? Each becomes a new revision in your name.`)) return;
      const done = await api(`/api/documents/${encodeURIComponent(actId)}/replace`, { method: "POST", body: { find: last.find, replace: replace.value, case: last.case, word: last.word, pages } });
      if (!done.ok) return toast(message(done));
      const changed = done.data.changed.reduce((n, c) => n + c.replacements, 0);
      toast(`Replaced ${changed} on ${done.data.changed.length} page(s)${done.data.conflicts.length ? `; pages ${done.data.conflicts.join(", ")} changed meanwhile — search again` : ""}${(done.data.to_check || []).length ? `; pages ${done.data.to_check.join(", ")} must be checked again: their images cannot be shown` : ""}`);
      run();
    } } });
    results.replaceChildren(
      el("p", { class: "muted", text: result.data.hits.length ? `${result.data.hits.length} match(es) on ${byPage.size} page(s)${result.data.truncated ? " (first 500 shown)" : ""}.` : "No matches." }),
      list, byPage.size ? el("p", {}, apply) : null);
  };
  find.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); if (e.isComposing || e.keyCode === 229) return; run(); } });
  return el("div", { class: "card" }, el("h3", { text: "Find and replace across the document" }),
    el("div", { class: "findbar" }, find, replace, el("button", { text: "Find", on: { click: run } })),
    el("p", { class: "muted" }, el("label", {}, caseBox, " match case"), " ", el("label", {}, wordBox, " whole words only")),
    results);
}

// --- reading a whole document continuously -------------------------------------------------------------

function renderUnits(units) {
  const box = el("div", { class: "layout" });
  for (const unit of units) {
    if (unit.kind === "table") {
      // Laid out as the editor draws it: a merged cell once, across its rows and columns, and the
      // positions it covers left out.
      const { rows, header, extent, covered } = window.ReviewEditor.tableLayout(unit);
      const cellMarks = unit.cell_marks || {}, cellStates = unit.cell_states || {};
      const attributes = (key) => {
        const [rowspan, colspan] = extent.get(key) || [1, 1], state = cellStates[key];
        return { rowspan: rowspan > 1 && rowspan, colspan: colspan > 1 && colspan, "data-state": state, "data-label": state && window.ReviewEditor.CELL_STATE_LABELS[state] };
      };
      const table = el("table", {}, unit.caption ? el("caption", {}, ...formattedText(unit.caption, unit.caption_marks)) : null,
        rows.map((row, r) => el("tr", {}, row.flatMap((cell, c) => covered.has(`${r},${c}`) ? []
          : [el(r < header ? "th" : "td", attributes(`${r},${c}`), ...formattedText(cell, cellMarks[`${r},${c}`]))]))));
      box.append(table);
      continue;
    }
    const level = unit.level ?? depthOfText(unit.marker || unit.text);
    const body = readParagraph(unit);
    const css = [unit.kind === "heading" ? `h${unit.rank ? ` h${unit.rank}` : ""}` : level !== null ? `d${level}` : "", unit.align ? `align-${unit.align}` : ""].join(" ").trim();
    box.append(unit.notes && unit.notes.length
      ? el("div", { class: `unit ${css}` }, body, el("div", {}, unit.notes.map((n) => el("p", { class: "note", text: n }))))
      : el("div", { class: css }, body));
  }
  return box;
}

// A section number hangs in the margin as in the editor, whether it is a chip or the first words.
function readParagraph(unit) {
  const RE = window.ReviewEditor;
  if (unit.marker) {
    return el("p", { class: RE.hangClass(unit.kind, unit.marker) },
      el("span", { class: "restored lead", text: `${unit.marker} ` }), ...formattedText(unit.text, unit.marks));
  }
  const match = RE.SECTION_LEAD.exec(unit.text || "");
  const cls = match ? RE.hangClass(unit.kind, match[0].trim()) : "";
  if (!cls) return el("p", {}, ...formattedText(unit.text, unit.marks));
  const cut = match[0].length;
  const shift = (from, to) => (unit.marks || [])
    .map((m) => ({ ...m, start: Math.max(m.start, from) - from, end: Math.min(m.end, to) - from }))
    .filter((m) => m.end > m.start);
  return el("p", { class: cls },
    el("span", { class: "lead" }, ...formattedText(unit.text.slice(0, cut), shift(0, cut))),
    ...formattedText(unit.text.slice(cut), shift(cut, unit.text.length)));
}

const MARK_TAG = { bold: "strong", italic: "em", underline: "u", superscript: "sup", subscript: "sub" };

function formattedText(text, marks) {
  if (!marks || !marks.length) return [text];
  const cuts = [...new Set([0, text.length, ...marks.flatMap((m) => [m.start, m.end])])].sort((a, b) => a - b);
  const out = [];
  for (let i = 0; i + 1 < cuts.length; i++) {
    let node = document.createTextNode(text.slice(cuts[i], cuts[i + 1]));
    for (const mark of marks.filter((m) => m.start <= cuts[i] && m.end >= cuts[i + 1])) node = el(MARK_TAG[mark.type] || "span", {}, node);
    out.push(node);
  }
  return out;
}

function depthOfText(lead) {
  const text = (lead || "").trimStart();
  if (/^\d{1,3}[A-Z]?\./.test(text)) return 0;
  if (/^\(\d{1,3}[A-Z]?\)/.test(text)) return 1;
  if (/^\([ivxl]{2,6}\)/.test(text)) return 3;
  if (/^\([a-z]{1,2}\)/.test(text)) return 2;
  return null;
}

// --- a law's language versions side by side ------------------------------------------------------

const LANGUAGE_NAMES = { rw: "Ikinyarwanda", en: "English", fr: "Français", sw: "Kiswahili" };

async function languagesView(actId) {
  const turn = ++app.turn;
  const { ok, data } = await api(`/api/documents/${encodeURIComponent(actId)}/languages`);
  if (turn !== app.turn) return;
  if (!ok) return main(el("p", { text: message({ ok, data }) }));
  const own = data.instrument[Object.keys(data.instrument).find((l) => data.instrument[l].id === actId)] || {};
  setCrumbs(el("a", { href: "#/", text: "Documents" }), el("a", { href: `#/doc/${encodeURIComponent(actId)}`, text: own.title || actId }), "Language versions");
  const versionLink = (language, page) => `#/doc/${encodeURIComponent(data.instrument[language].id)}/page/${page}`;
  const instrument = el("table", { class: "instrument" },
    el("thead", {}, el("tr", {}, el("th", { text: "Version" }), el("th", { text: "Title as printed" }), el("th", { text: "Pages" }))),
    el("tbody", {}, data.languages.map((language) => {
      const v = data.instrument[language];
      return el("tr", {}, el("td", { text: LANGUAGE_NAMES[language] || language }),
        el("td", { lang: language }, el("a", { href: `#/doc/${encodeURIComponent(v.id)}`, text: v.title })),
        el("td", { text: v.pages ? `${v.pages[0]}–${v.pages[1]}` : "" }));
    })));
  const name = (language) => LANGUAGE_NAMES[language] || language;
  const read = data.languages.filter((language) => !data.unread.includes(language));
  const differs = data.rows.filter((row) => !row.complete).length;
  const only = el("input", { type: "checkbox", id: "only-differences" });
  const table = el("table", { class: "side-by-side" },
    el("thead", {}, el("tr", {}, el("th", { scope: "col", text: "Provision" }), read.map((language) => el("th", { scope: "col", lang: language, text: name(language) })))),
    el("tbody", {}, data.rows.map((row) => el("tr", { class: row.complete ? "" : "differs" },
      el("th", { scope: "row", class: "num", text: row.number }),
      read.map((language) => {
        const own = row.versions[language];
        if (!own) return el("td", { class: "absent", text: "Not found in this version" });
        return el("td", { lang: language, dir: "auto" },
          el("a", { href: versionLink(language, own.page), class: "art-head", title: `Edit page ${own.page}` },
            el("strong", { text: `${own.marker} ${own.title}`.trim() })),
          el("p", { text: own.text }));
      })))));
  only.addEventListener("change", () => table.classList.toggle("only-differences", only.checked));
  main(el("div", { class: "card languages" },
    el("h2", { text: "The language versions, provision by provision" }),
    el("p", { class: "muted", text: "Each version is reviewed on its own pages. They are set side by side here as they now read, so a missing, extra or misnumbered provision shows. Nothing is copied from one version to another." }),
    instrument,
    data.unread.length ? el("p", { class: "notice warn", text: `Not read into numbered provisions, so not compared: ${data.unread.map(name).join(", ")}.` }) : null,
    read.length > 1 ? languageGaps(data, name) : null,
    read.length > 1 && differs ? el("p", {}, el("label", { for: "only-differences" }, only, " Show only the provisions that differ")) : null,
    read.length ? table : null));
}

// What each version lacks that another has: the first thing to check, before reading the table.
function languageGaps(data, name) {
  const gaps = Object.entries(data.missing).filter(([, missing]) => missing.length);
  if (!gaps.length) return el("p", {}, pill("ok", `${plural(data.rows.length, "provision", "provisions")}, the same numbers in every version.`));
  const listed = (numbers) => numbers.slice(0, 12).join(", ") + (numbers.length > 12 ? ` and ${numbers.length - 12} more` : "");
  return el("div", { class: "notice warn" },
    el("ul", {}, gaps.map(([language, missing]) => el("li", { text: `${name(language)} has no ${listed(missing)}` }))),
    el("p", { text: "Check the printed page: correct the version if a provision was missed or misnumbered. If it is printed this way, leave it." }));
}

// The same finding on the document's own page, so it is met before approval and not only on request.
function languageNotice(actId) {
  const place = el("div", { "aria-live": "polite" }), id = encodeURIComponent(actId), address = location.hash;
  api(`/api/documents/${id}/languages`).then((answer) => {
    if (location.hash !== address || !answer.ok) return;
    const { data } = answer, own = data.languages.find((language) => data.instrument[language].id === actId);
    const missing = data.missing[own] || [];
    if (!missing.length || data.languages.length - data.unread.length < 2) return;
    place.append(el("p", { class: "notice warn" },
      `Another language version has ${plural(missing.length, "provision", "provisions")} not found in this one: ${missing.slice(0, 12).join(", ")}${missing.length > 12 ? "…" : ""}. `,
      el("a", { href: `#/doc/${id}/languages`, text: "Compare the language versions" })));
  });
  return place;
}

async function readView(actId) {
  const turn = ++app.turn;
  const { data } = await viewData(`/api/documents/${encodeURIComponent(actId)}`);
  if (turn !== app.turn) return;
  setCrumbs(el("a", { href: "#/", text: "Documents" }), el("a", { href: `#/doc/${encodeURIComponent(actId)}`, text: data.act.title }), "Read");
  const list = el("div", { class: "reading" });
  const sentinel = el("p", { class: "muted", text: "Loading…" });
  const canEdit = app.me.roles.includes("reviewer");
  let next = 1, total = Infinity, busy = false;
  const load = async () => {
    if (busy || next > total) return;
    busy = true;
    const { data: chunk } = await api(`/api/documents/${encodeURIComponent(actId)}/stream?start=${next}&count=6`);
    total = chunk.total;
    for (const page of chunk.pages) list.append(readPage(actId, page, canEdit));
    next += 6;
    busy = false;
    sentinel.textContent = next > total ? "End of the document." : "Loading…";
    if (next <= total && sentinel.getBoundingClientRect().top < window.innerHeight + 600) load();
  };
  main(el("div", { class: "card" },
    el("h2", { text: data.act.title }),
    el("p", { class: "muted", text: "The document as it now stands, page by page beside the original. Mark pages checked as you read; open a page to edit it." })),
    list, sentinel);
  new IntersectionObserver((entries) => { if (entries.some((e) => e.isIntersecting)) load(); }, { rootMargin: "600px" }).observe(sentinel);
  load();
}

function readPage(actId, page, canEdit) {
  const status = page.status === "checked" ? pill("ok", "checked") : page.status ? pill("warn", page.status) : pill("medium", "not reviewed");
  const flags = page.open_high ? pill("high", `${plural(page.open_high, "high flag", "high flags")} open`) : page.open ? pill("medium", `${plural(page.open, "flag", "flags")} open`) : null;
  const mark = canEdit && page.status !== "checked" && !page.open_high
    ? el("button", { class: "small", text: "Mark checked", on: { click: async (event) => {
        const result = await api(`/api/documents/${encodeURIComponent(actId)}/pages/${page.page}`, { method: "POST", body: { expected_revision: page.revision, units: page.units, status: "checked", resolutions: page.resolutions || {}, comment: "Checked while reading the whole document" } });
        // A refusal from the claim code says why in its own words; only a 409 without a code means the page changed.
        if (claimRefusal(result)) return toast(message(result));
        if (result.status === 409) return toast(`Page ${page.page} changed meanwhile; open it to check`);
        if (!result.ok) return toast(message(result));
        if (result.data.audited) return toast("Audit saved");
        page.revision = result.data.revision; page.status = "checked";
        event.currentTarget.replaceWith(pill("ok", "checked"));
      } } })
    : null;
  return el("section", { class: "readpage", id: `read-${page.page}` },
    el("div", { class: "viewer" }, originalPage(el("img", { loading: "lazy", src: `/api/documents/${encodeURIComponent(actId)}/pages/${page.page}/image`, alt: `Original page ${page.page}` }))),
    el("div", {},
      el("div", { class: "pagebar" }, el("strong", { text: `Page ${page.page}` }), status, flags,
        el("a", { class: "link-button small", href: `#/doc/${encodeURIComponent(actId)}/page/${page.page}`, text: "Edit page" }), mark),
      el("div", { class: "card" }, renderUnits(page.units))));
}

// The document as the public site will show it, in a new tab, from the latest saved pages.
function previewLink(actId, page, cls) {
  const id = encodeURIComponent(actId);
  const at = page ? `#/sources/${id}?page=${page}` : "";
  return el("a", { class: `link-button ${cls || ""}`.trim(), href: `/preview/${id}${at}`, target: "_blank", rel: "noopener", title: "How this document will look on the public site, from the latest saved pages (opens in a new tab)", text: "Preview on the web" });
}

// Structure is corrected on its own screen, by the reviewer who holds the work, where it is switched on.
// A token left from a claim that has run out, or that someone else has since taken, is not a claim.
function mayCorrectStructure(actId, data) {
  const claim = data.claim, held = getClaimForDoc(actId);
  return Boolean(data.structure_edit_enabled && claimsMode() === "enforce" && claim?.task === "review" && claim.account === app.me.email && held?.label === claim.label && app.me.roles.includes("reviewer"));
}

// Whether to show the way there without the claim: to a reviewer who could take it. An agent account
// may not change the structure of an approved document.
function seesStructure(data) {
  return Boolean(data.structure_edit_enabled && claimsMode() === "enforce" && app.me.roles.includes("reviewer") && !(app.me.agent && data.approved));
}

// The way from a page to the same page there, with how many issues wait. The number is asked for once for
// each saved text and structure: turning the pages does not ask again. Without it, the link still works.
function structureLink(actId, page, data) {
  const id = encodeURIComponent(actId);
  if (!mayCorrectStructure(actId, data)) {
    const mine = data.claim?.task === "review" && data.claim.account === app.me.email;
    return seesStructure(data) ? el("a", { class: "link-button small", href: `#/doc/${id}/structure?page=${page}`, title: "Check where each section starts and ends. " + (mine ? "You hold this work in another browser: continue on that page" : "Claim the work first: the button is on that page"), text: mine ? "Structure →" : "Structure (claim first) →" }) : null;
  }
  const link = el("a", { class: "link-button small", href: `#/doc/${id}/structure?page=${page}`, title: "Check where each section starts and ends, from this page", text: "Structure →" });
  const key = [actId, data.text_check?.structure_sha256, data.structure_revision].join(" ");
  if (app.structureIssues?.key !== key) {
    app.structureIssues = { key, count: api(`/api/documents/${id}/structure`).then((r) => (r.ok ? (r.data.stale ? "again" : r.data.issues.length) : null), () => null) };
  }
  app.structureIssues.count.then((n) => {
    if (n === "again") link.textContent = "Structure: check again →";
    else if (n !== null) link.textContent = n ? `Structure: ${n} issue${n === 1 ? "" : "s"} →` : "Structure: no issues →";
  });
  return link;
}

let approvalSaid = null;
function approvalPanel(actId, data, current) {
  const address = location.hash;
  const ready = data.readiness;
  const canApprove = app.me.roles.includes("approver");
  const panel = el("div", { class: "card", id: "approval" }, el("h3", { text: "Approval" }));
  const blockers = el("ul", { class: "ready" });
  if (ready.unchecked_pages.length) blockers.append(el("li", { text: `${ready.routed ? "Pages to review" : "Pages not yet checked"}: ${summarise(ready.unchecked_pages)}` }));
  if (ready.unresolved_flag_pages.length) blockers.append(el("li", { text: `Pages with flags to resolve: ${summarise(ready.unresolved_flag_pages)}` }));
  if (ready.open_high_flags.length) blockers.append(el("li", {}, "High flags open on pages ", ...unique(ready.open_high_flags.map((f) => f.page)).flatMap((p, i) => [i ? ", " : "", el("a", { href: `#/doc/${encodeURIComponent(actId)}/page/${p}`, text: String(p) })])));
  if (ready.stale_pages.length) blockers.append(el("li", { text: `Pages to recheck because the reading changed: ${summarise(ready.stale_pages)}` }));
  if (ready.missing_checks.length) blockers.append(el("li", { text: `Check readings missing: ${ready.missing_checks.join(", ")} — rerun the batch` }));
  if (!ready.details.confirmed) blockers.append(el("li", {}, "Document details ", el("a", { href: `#/doc/${encodeURIComponent(actId)}/details`, text: ready.details.status ? "not yet confirmed" : "not yet reviewed" })));
  if (ready.details.confirmed && ready.details.record_problem) blockers.append(el("li", {}, `Document details do not make a valid record (${ready.details.record_problem}): `, el("a", { href: `#/doc/${encodeURIComponent(actId)}/details`, text: "review the details" })));
  if (ready.text && ready.text.errors) blockers.append(el("li", { text: `${ready.text.errors} problem${ready.text.errors === 1 ? "" : "s"} in the text's structure: see Text and structure above` }));
  if (!current && (ready.left_out || []).length) blockers.append(el("li", { text: `${plural(ready.left_out.length, "part", "parts")} of the original left out of the text without a reason: see Text and structure above` }));
  if (ready.status_pending) blockers.append(el("li", {}, `${ready.status_pending_message || "Legal status: research pending."} `, el("a", { href: `#/doc/${encodeURIComponent(actId)}/changes`, text: "Status and changes" })));
  if(data.structure_tasks)blockers.append(el("li",{text:"Open structure tasks require a second reviewer. The existing publication decision is unchanged."}));
  // What was just recorded here stays on the page, where it was done, until the person leaves it.
  if (approvalSaid?.address === address) panel.append(el("p", { class: "notice", role: "status", text: approvalSaid.text }));
  approvalSaid = null;
  if (current && (ready.ready || !blockers.childElementCount)) panel.append(el("p", {}, pill(data.publication_problem ? "medium" : "ok", "Approved"), ` as it stands, ${stamp(data.approvals[0].created_at)}.`));
  else panel.append(ready.ready && !data.structure_tasks ? el("p", {}, data.publication_problem ? pill("medium", "Ready for approval, not for publishing") : pill("ok", "Ready for approval")) : el("div", {}, el("p", { text: "Before approval:" }), blockers));
  if (data.publication_problem) {
    panel.append(el("p", {
      class: "notice warn",
      text: "Publishing will skip this document. " + data.publication_problem,
    }));
  }
  if (!current && data.can_compare && data.approvals.some((a) => a.decision === "approved")) panel.append(sinceApprovalCard(actId));
  if (canApprove) {
    panel.append(waitingForCheck(actId));
    const edit = data.structure_comparison;
    if (edit) {
      panel.append(el("h4", { text: "Changes from the machine reading" }),
        el("p", { text: operatorName(edit.author) + " · revision " + edit.revision + " · " + edit.reason }),
        edit.stale ? el("p", { role:"alert", text:"Review the saved structure again before approval." })
          : describeStructure(edit));
    }
    const basis = el("textarea", { rows: 3, value: (data.approvals[0] && data.approvals[0].rights_basis) || data.act.rights_basis || "" });
    const boxes = Object.entries(data.materials).map(([key, label]) => {
      const box = el("input", { type: "checkbox", "data-key": key });
      return { key, box, row: el("label", {}, box, " ", label) };
    });
    const note = el("textarea", { rows: 2 });
    const expected = data.approvals.length ? data.approvals[0].revision : 0;
    const choice = data.reading_choice;
    const prefer = el("input",{type:"checkbox"});
    const independent = el("input",{type:"checkbox"});
    const reason = el("textarea",{rows:2,"aria-label":"Evidence for the reading choice"});
    if (choice?.unavailable) panel.append(el("p",{role:"alert",text:"Could not compare the other readings. Reload before approval."}));
    const parent = el("select",{"aria-label":"Earlier version"}, el("option",{value:"",text:"Choose an earlier version"}));
    if (choice?.existing_merge?.length) {
      const ids=choice.existing_merge.map(p=>p.version);
      panel.append(el("p",{text:"Signed relationship · Replaces "+ids.slice(0,-1).join(", ")+" and "+ids.at(-1)+". Check publication status separately."}));
    }
    const replacements=[];
    const competes = choice?.others?.length > 0 || choice?.parents?.length > 0;
    if (competes) {
      const different = !choice.rank && (choice.parents.length || choice.others.some(r=>r.different_words));
      panel.append(el("h4",{text:"Reading to open"}),
        el("p",{text:"Ordinary approval prefers "+choice.ordinary+" among the eligible readings."}),
        ...choice.others.map(r=>el("p",{},el("a",{href:"#/doc/"+encodeURIComponent(r.document),text:r.document}),
          " · approval "+r.revision+(r.waiting?" · last published reading, edit pending":"")+" · "+(r.different_words?"different words":r.different_structure?"different structure":"same reading"))),
        choice.others.length ? el("label",{},prefer," Open this reading instead ("+actId+")") : null);
      if (choice.parents.length) {
        for(const p of choice.parents) parent.append(el("option",{value:p.version,text:p.version+" · approval "+p.revision}));
        panel.append(el("label",{},"This corrects or revises a previously published version",parent));
      }
      if(choice.parents.length>1){
        const group=el("fieldset",{},el("legend",{text:"Replace several earlier versions together"}),
          el("p",{text:"Only for a replacement derived from every selected version. Each selected version will retire when the replacement becomes readable. No single predecessor or comparison will be shown publicly."}));
        for(const p of choice.parents){
          const input=el("input",{type:"checkbox",value:p.version});
          replacements.push(input);
          group.append(el("label",{},input," Replace "+p.version+" · approval "+p.revision));
        }
        panel.append(group);
      }
      if(different) panel.append(el("label",{},independent," This is an independent alternative in this edition. A separate edition needs its own record."));
      panel.append(el("label",{},"Evidence for the reading choice",reason));
    }
    let pendingDecision, cleared = [];
    const refused = el("p", { class: "notice warn", role: "alert", hidden: true });
    const refuse = (text) => { refused.textContent = text; refused.hidden = false; };
    // Revoking asks for its reason in place, kept with the decision, beside what it takes down.
    const why = el("textarea", { rows: 2, maxlength: 2000 });
    const whyMissing = el("p", { class: "field-error", role: "alert" });
    const openRevoke = el("button", { text: "Revoke approval", "aria-expanded": "false", on: { click: () => { revoking.hidden = false; openRevoke.setAttribute("aria-expanded", "true"); why.focus(); } } });
    const closeRevoke = () => { revoking.hidden = true; openRevoke.setAttribute("aria-expanded", "false"); openRevoke.focus(); };
    const revoking = el("div", { class: "notice warn", role: "group", "aria-label": "Revoke approval", hidden: true, on: { keydown: (event) => { if (event.key === "Escape") closeRevoke(); } } },
      el("p", { text: "What is public of this document comes down at the next run. Another approval puts it back." }),
      field("Reason for revoking", why), whyMissing,
      el("p", {},
        el("button", { class: "danger", text: "Revoke it", on: { click: () => { if (!why.value.trim()) { whyMissing.textContent = "Say why the approval is revoked."; return why.focus(); } whyMissing.textContent = ""; send("revoked"); } } }), " ",
        el("button", { text: "Keep the approval", on: { click: closeRevoke } })));
    const revocable = current || (data.approvals[0] && data.approvals[0].decision === "approved");
    const send = async (decision) => {
      refused.hidden = true;
      const materials = Object.fromEntries(boxes.map(({ key, box }) => [key, box.checked]));
      // What this page showed: the server approves only if the document is still exactly that.
      const shown = { content_sha256: data.content_sha256, details_sha256: data.details_sha256, text_sha256: data.text_check && data.text_check.text_sha256, structure_sha256: data.text_check?.structure_sha256, source_sha256: data.source_sha256, structure_revision: data.structure_revision };
      const path = `/api/documents/${encodeURIComponent(actId)}/approval`;
      const body = { expected_revision: expected, decision, rights_basis: basis.value, materials, note: decision === "revoked" ? why.value.trim() : note.value, ...(decision === "approved" ? { shown, comparison:data.comparison,
        ...(cleared.length ? { cleared: cleared.filter((c) => c.box.checked).flatMap((c) => c.ids) } : {}),
        ...(competes ? {open_reading:prefer.checked,revision_of:parent.value || null,
          ...(replacements.some(p=>p.checked)?{merged_from:replacements.filter(p=>p.checked).map(p=>p.value)}:{}),
          independent_reading:independent.checked,reading_reason:reason.value} : {}) } : {}) };
      const intent = JSON.stringify(body);
      if (pendingDecision?.intent !== intent) {
        const prepared=await api(path+"/preview",{method:"POST",body});
        if (!prepared.ok) return refuse(message(prepared));
        pendingDecision={intent,command:prepared.data.command};
      }
      const result=await api(path,{method:"POST",body:{...body,command:pendingDecision.command}});
      if (!result.ok) return refuse(message(result));
      const next = result.data.current?.publication?.next;
      let said = (decision === "approved" ? "Approved and recorded." : "Approval revoked and recorded.")
        + ` Receipt ${result.data.receipt.snapshot.slice(0, 12)}, approval ${result.data.revision}.`
        + (next ? ` Next: ${next.words} (${next.role}).` : "");
      if (result.data.replayed) {
        const current=result.data.current;
        said = ("Previously recorded at revision "+result.data.revision+". "+(current ?
          "Revision "+current.revision+" is "+(current.approved?"approved":current.decision==="revoked"?"revoked":"awaiting approval")+".":"Current state unconfirmed."));
      }
      if (location.hash !== address) return toast(said);
      approvalSaid = { address, text: said };
      actView(actId);
    };
    // Names withheld: the approver confirms what the catalogue will show, exactly as it will show it.
    const shown = data.withheld_wording;
    // What only a person can say of each text that will be public, always asked: one box for each kind.
    const tells = (what) => () => `I have read the ${what}: nobody and nothing withheld is in it`;
    const ASKED = { title: tells(shown?.citation === shown?.title ? "title and citation" : "title"), citation: tells("citation"),
      summary: tells("summary"), name: tells("other names"), link: (texts) => `I have read the official link: nobody and nothing withheld is in it: ${texts[0]}` };
    cleared = Object.entries(ASKED).map(([kind, words]) => {
      const items = (shown?.asked || []).filter((item) => item.kind === kind);
      if (!items.length) return null;
      const box = el("input", { type: "checkbox" });
      return { ids: items.map((item) => item.id), box, row: el("label", { class: "check" }, box, " ", words(items.map((item) => item.text))) };
    }).filter(Boolean);
    const wording = shown ? el("div", { class: "card withheld-wording" },
      el("h4", { text: "As it will be published, with names withheld" }),
      el("dl", {},
        el("dt", { text: "Title" }), el("dd", { text: shown.title || "—" }),
        el("dt", { text: "Citation" }), el("dd", { text: shown.citation || "—" }),
        el("dt", { text: "Summary" }), el("dd", { text: shown.summary || "None" }),
        el("dt", { text: "Other names" }), el("dd", { text: shown.aliases.length ? shown.aliases.join("; ") : "None" })),
      shown.names_left ? el("p", { class: "notice warn", text: "A withheld name is still in this wording or in the official link. Edit the details before approving." }) : null,
      cleared.length ? el("div", { class: "notice warn", role: "group", "aria-label": "What only you can say" },
        el("p", { text: "Tick each one only after reading it. A name can be written in ways no check finds: spaced out, in part, or as a judge, a child or a town. If one does tell, do not tick it: edit the details first." }),
        cleared.map((c) => c.row)) : null) : null;
    const held = data.source || {};
    const uncompared = held.comparable ? null : el("p", { class: "notice", text: held.original_pdf
      ? "Nothing records which file was retrieved, so the original held here cannot be compared with it. The approval will say so."
      : "The original file itself is not held in this workbench, only the pictures of its pages, so it cannot be compared with the file that was retrieved. The approval will say so." });
    const canSend = ready.ready && !ready.left_out?.length && !data.structure_tasks && !edit?.stale && !choice?.unavailable;
    const form = [
      ...(wording ? [wording] : []),
      uncompared,
      field("Rights basis", basis),
      el("h4", { text: `Verification (confirm each against ${data.act.type === "judgment" || data.act.type === "ruling" ? "the official source" : "the gazette"})` }), el("div", { class: "materials" }, boxes.map((b) => b.row)),
      field("Note for the record (optional)", note),
      el("p", {}, el("button", { class: "primary", text: current ? "Approve it again" : "Approve this document", disabled: !canSend, on: { click: () => send("approved") } }),
        canSend ? null : el("span", { class: "muted small", text: " First finish what is listed above." })),
    ];
    // An approval that stands needs no second one: the form waits behind its own words, and is not offered at
    // all where a new approval would be refused.
    if (!current) panel.append(...form.filter(Boolean));
    else if (canSend) panel.append(el("details", { class: "approve-again" }, el("summary", { text: "Approve it again" }),
      el("p", { class: "muted", text: "Only to change the rights basis or the note: the approval above stands as it is." }), ...form.filter(Boolean)));
    else panel.append(el("p", { class: "muted", text: "This approval stands and there is nothing to do now. What is listed is asked for once a page or the details change." }));
    panel.append(
      refused,
      el("p", {},
        // Offered while an approval stands, current or not: a document changed after its approval stays
        // public as approved, and revoking is how it is taken down.
        revocable ? openRevoke : null),
      ...(revocable ? [revoking] : []),
    );
  } else {
    panel.append(el("p", { class: "muted", text: "Approval needs the approver role. " + GIVES_ROLES }));
  }
  if (data.approvals.length) {
    panel.append(el("h4", { text: "Approval record" }), el("ul", {}, data.approvals.map((a) => el("li", {},
      `${stamp(a.created_at)} · ${a.decision} by ${a.author} · content ${a.content_sha256.slice(0, 12)}… `,
      a.content_sha256 !== data.content_sha256 ? pill("warn", "text changed since")
        // The words are the same, but where the sections start and end is not what was approved.
        : (a.structure_revision || 0) !== (data.structure_revision || 0) ? pill("warn", "section boundaries changed since")
        : a.details_sha256 !== data.details_sha256 ? pill("warn", a.details_sha256 ? "details changed since" : "details not part of this approval")
        : pill("ok", "matches current text and details"),
      // The approver's note was stored and shown nowhere: it belongs beside the decision it explains.
      a.note ? ` — ${a.note}` : null))));
  }
  panel.append(el("p", {},
    el("a", { href: `/api/documents/${encodeURIComponent(actId)}/export`, target: "_blank", rel: "noopener", text: "Reviewed content (JSON)" }), " · ",
    el("a", { href: `/api/documents/${encodeURIComponent(actId)}/text`, target: "_blank", rel: "noopener", text: "Plain text" }), " · ",
    el("a", { href: `/api/documents/${encodeURIComponent(actId)}/akn`, text: "Akoma Ntoso XML" }), " · ",
    el("a", { href: `#/audit/${encodeURIComponent(actId)}`, text: "Activity log" })));
  return panel;
}

// --- document details: the comprehensive record beside the text (standard DETAILS-1) -------------

const DETAIL_STATUS = { suggested: "Suggested from the document — not yet saved", draft: "Draft", confirmed: "Confirmed" };

function detailsSummary(actId, ready, act) {
  const decision = act.type === "judgment" || act.type === "ruling";
  const d = ready.details;
  const state = !d.status ? pill("medium", "details not started")
    : d.confirmed ? pill("ok", "details confirmed")
    : pill("warn", d.missing && d.missing.length ? `details: ${d.missing.length} to give or account for` : "details in draft");
  return el("div", { class: "card" },
    el("h3", { text: "Document details" }),
    el("p", { class: "muted", text: decision
      ? "Case name, court, division and seat, suit numbers, parties and their counsel, the bench, the date delivered, where it was published, its language. Confirmed details are approved with the text and shown to the public beside it."
      : "Title, number, the dates it passed, was assented to and commenced, its gazette, the form of this text, its status and related laws, its language. Confirmed details are approved with the text and shown to the public beside it." }),
    el("p", {}, state, " ",
      el("a", { class: `link-button${d.confirmed ? "" : " primary"}`, href: `#/doc/${encodeURIComponent(actId)}/details`, text: d.confirmed ? "Review the details" : "Review and confirm the details" })));
}

async function detailsView(actId) {
  const turn = ++app.turn, address = location.hash;
  const { data } = await viewData(`/api/documents/${encodeURIComponent(actId)}/details`);
  const doc = await viewData(`/api/documents/${encodeURIComponent(actId)}`);
  if (turn !== app.turn) return;
  const title = doc.data.act.title;
  setCrumbs(el("a", { href: "#/", text: "Documents" }), el("a", { href: `#/doc/${encodeURIComponent(actId)}`, text: title }), "Details");
  const { record, suggestions, related = {} } = data;
  let standard = data.standard;
  const firstEvidence = Object.values(suggestions).map((h) => h.page).filter(Boolean).sort((a, b) => a - b)[0];
  const original = sourcePanel(actId, doc.data.pages.map((p) => p.page), doc.data.source || {}, firstEvidence);
  const canEdit = app.me.roles.includes("reviewer");
  const values = structuredClone(record.details);
  const absent = { ...record.absent };
  const asideValues = {};
  const asideAbsent = {};
  const labels = new Map(standard.fields.map((f) => [f.key, f.label]));
  const rows = new Map();
  let currentKind = values["identity.type"] || data.document_type;
  let schemaTurn = 0;
  const currentFields = () => standard.fields.filter((f) => !f.types || f.types.includes(currentKind));

  const isEmpty = (v) => v === undefined || v === null || v === "" || (Array.isArray(v) && !v.length);
  const pageLink = (page, text = `p. ${page}`) => el("a", { href: `#/doc/${encodeURIComponent(actId)}/page/${page}`, text, title: "Show this page beside the details",
    on: { click: (event) => { event.preventDefault(); original.show(page); } } });
  const refresh = () => {
    let gaps = 0;
    for (const field of currentFields()) {
      const gap = field.required && isEmpty(values[field.key]) && !absent[field.key];
      rows.get(field.key)?.classList.toggle("missing", gap);
      gaps += gap ? 1 : 0;
    }
    counter.textContent = gaps ? `${gaps} detail${gaps === 1 ? "" : "s"} still to give or account for` : "Every detail is given or accounted for";
    counter.className = gaps ? "pill warn" : "pill ok";
    confirmButton.disabled = !canEdit || gaps > 0;
  };
  const detailsDraftKey = `oa-details-draft:${actId}`;
  let detailsDraftTimer = null;
  const detailsSnapshot = () => {
    const allowed = new Set(currentFields().map((f) => f.key));
    return {
      details: Object.fromEntries(Object.entries(values).filter(([k, v]) => allowed.has(k) && !isEmpty(v))),
      absent: Object.fromEntries(Object.entries(absent).filter(([k, r]) => allowed.has(k) && Boolean(r))),
      comment: comment.value,
    };
  };
  const writeDetailsDraft = () => {
    try {
      localStorage.setItem(detailsDraftKey, JSON.stringify({
        base: record.revision,
        author: (app.me && app.me.email) || "",
        at: new Date().toISOString(),
        kind: currentKind,
        values,
        absent,
        comment: comment.value,
      }));
    } catch { /* storage unavailable */ }
  };
  const saveDetailsDraft = () => {
    clearTimeout(detailsDraftTimer);
    detailsDraftTimer = setTimeout(writeDetailsDraft, 400);
  };
  const clearDetailsDraft = () => {
    clearTimeout(detailsDraftTimer);
    try { localStorage.removeItem(detailsDraftKey); } catch { /* nothing to clear */ }
  };
  const loadDetailsDraft = () => {
    let draft = null;
    try { draft = JSON.parse(localStorage.getItem(detailsDraftKey) || "null"); } catch { draft = null; }
    if (!draft || typeof draft !== "object") return null;
    if (draftExpired(draft)) { clearDetailsDraft(); return null; }
    const sameValues = JSON.stringify(draft.values || {}) === JSON.stringify(record.details || {});
    const sameAbsent = JSON.stringify(draft.absent || {}) === JSON.stringify(record.absent || {});
    const sameComment = !(draft.comment || "").trim();
    if (sameValues && sameAbsent && sameComment) { clearDetailsDraft(); return null; }
    return draft;
  };
  const touched = () => { app.dirty = true; refresh(); saveDetailsDraft(); };

  const setAsideSlot = el("div");
  const groupsSlot = el("div");
  const updateSetAside = () => {
    const allowed = new Set(currentFields().map((f) => f.key));
    const keys = [...new Set([
      ...Object.keys(asideValues).filter((k) => !isEmpty(asideValues[k])),
      ...Object.keys(asideAbsent).filter((k) => Boolean(asideAbsent[k])),
    ])].filter((k) => !allowed.has(k));
    if (!keys.length) return setAsideSlot.replaceChildren();
    const names = keys.map((k) => labels.get(k) || k);
    const text = `${keys.length} detail${keys.length === 1 ? " does" : "s do"} not apply to this kind and will not be saved: ${names.join(", ")}.`;
    setAsideSlot.replaceChildren(el("div", { class: "hint", text }));
  };
  const drawGroups = () => {
    rows.clear();
    const fields = currentFields();
    const cards = standard.groups.map((group) => {
      const groupFields = fields.filter((f) => f.group === group.key);
      // The legal status has a record of its own (Phase 1b): one panel in place of its three fields.
      const drawn = groupFields.map((f) => !STATUS_FIELDS.has(f.key) ? row(f) : f.key === "status.legal" ? statusSummary(actId) : null);
      // Which series the publication is in has a record of its own too (M11b-02): a line that leads to it.
      if (group.key === "publication" && groupFields.length) drawn.push(publicationsSummary(actId));
      return groupFields.length ? el("div", { class: "card details-group" }, el("h3", { text: group.label }), drawn) : null;
    });
    groupsSlot.replaceChildren(...cards.filter(Boolean));
  };
  const loadFields = async (family, kind) => {
    if (!family || !kind) return;
    const myTurn = ++schemaTurn;
    const result = await api(`/api/documents/${encodeURIComponent(actId)}/details/fields?family=${encodeURIComponent(family)}&kind=${encodeURIComponent(kind)}`);
    if (myTurn !== schemaTurn || turn !== app.turn) return;
    if (!result.ok) return toast(message(result));
    standard = result.data;
    currentKind = kind;
    for (const f of standard.fields) labels.set(f.key, f.label);
    const allowed = new Set(currentFields().map((f) => f.key));
    for (const k of Object.keys(values)) {
      if (!allowed.has(k)) {
        if (!isEmpty(values[k])) asideValues[k] = values[k];
        delete values[k];
      }
    }
    for (const k of Object.keys(absent)) {
      if (!allowed.has(k)) {
        if (absent[k]) asideAbsent[k] = absent[k];
        delete absent[k];
      }
    }
    for (const k of allowed) {
      if (k in asideValues) {
        if (isEmpty(values[k]) && !absent[k]) values[k] = asideValues[k];
        delete asideValues[k];
      }
      if (k in asideAbsent) {
        if (isEmpty(values[k]) && !absent[k]) absent[k] = asideAbsent[k];
        delete asideAbsent[k];
      }
    }
    drawGroups();
    updateSetAside();
    touched();
  };

  const control = (field) => {
    const set = (value) => {
      if (isEmpty(value)) { delete values[field.key]; }
      else { values[field.key] = value; delete absent[field.key]; why.value = ""; }
      touched();
    };
    const value = values[field.key];
    let input;
    if (field.kind === "choice") {
      input = el("select", { on: { change: () => {
        set(input.value);
        if (field.key === "identity.family") {
          const nextKind = (standard.kinds[input.value] || [])[0] || "";
          if (nextKind) values["identity.type"] = nextKind;
          else delete values["identity.type"];
          const kind = rows.get("identity.type")?.querySelector("select");
          if (kind) {
            kind.replaceChildren(el("option", { value: "", text: "—" }), (standard.kinds[input.value] || []).map((k) => el("option", { value: k, text: k.replace(/_/g, " ") })));
            kind.value = nextKind;
          }
          loadFields(input.value, nextKind);
        } else if (field.key === "identity.type") {
          loadFields(values["identity.family"] || "", input.value);
        }
      } } }, el("option", { value: "", text: "—" }),
        field.choices.map((c) => el("option", { value: c.value, text: c.label })));
      input.value = value || "";
    } else if (field.kind === "long") {
      // The Status note holds the whole status research (status.md: five parts, often 500–1,000 characters)
      // and the Summary a paragraph: each has a box of its own width that grows with the text (owner,
      // 2026-12-06). Other long fields keep two rows.
      const area = el("textarea", { rows: LONG_ROWS[field.key] || 2, maxlength: LONG_LIMIT[field.key] || null });
      const count = LONG_LIMIT[field.key] ? el("div", { class: "muted small counter" }) : null;
      const sized = () => {
        if (LONG_ROWS[field.key] && area.style && area.scrollHeight) { area.style.height = "auto"; area.style.height = `${area.scrollHeight + 2}px`; }
        if (count) count.textContent = `${area.value.length.toLocaleString()} / ${LONG_LIMIT[field.key].toLocaleString()} characters`;
      };
      area.addEventListener("input", () => { set(area.value); sized(); });
      area.addEventListener("change", () => set(area.value));
      area.value = value || "";
      if (field.key === "status.note") area.placeholder = STATUS_NOTE_PLACEHOLDER;
      input = count ? el("div", { class: "long-input" }, area, count) : area;
      if (typeof requestAnimationFrame === "function") requestAnimationFrame(sized); else sized();
    } else if (field.kind === "list") {
      input = el("input", { type: "text", placeholder: "Separate with commas", on: { input: () => set(input.value.split(",").map((x) => x.trim()).filter(Boolean)), change: () => set(input.value.split(",").map((x) => x.trim()).filter(Boolean)) } });
      input.value = (value || []).join(", ");
    } else if (field.kind === "subjects") {
      input = subjectsEditor(field.choices, value || [], (list) => set(list), canEdit);
    } else if (field.kind === "relations") {
      input = relationsEditor(standard, value || [], (links) => set(links), related);
    } else if (field.kind === "rows") {  // its suggestions are by row: a version's authority, by its language
      input = rowsEditor(field.columns, structuredClone(value || []), (rows) => set(rows), { suggested: suggestions[field.key] || {}, pageLink, canEdit });
    } else {
      const type = field.kind === "date" ? "date" : field.kind === "url" ? "url" : "text";
      input = el("input", { type, inputmode: field.kind === "year" ? "numeric" : undefined, on: { input: () => set(input.value), change: () => set(input.value) } });
      input.value = value || "";
    }
    if (!canEdit) (input.tagName === "DIV" && input.querySelector("textarea") ? input.querySelector("textarea") : input).setAttribute("disabled", "");
    const why = el("select", { class: "absent", title: "Why this detail is not given", "aria-label": `${field.label}: given, or why not`, disabled: !canEdit,
      on: { change: () => { if (why.value) { absent[field.key] = why.value; delete values[field.key]; if (input.tagName !== "DIV") input.value = ""; else if (input.classList.contains("long-input")) input.querySelector("textarea").value = ""; } else delete absent[field.key]; touched(); } } },
      el("option", { value: "", text: "given" }), Object.entries(standard.absent).map(([k, label]) => el("option", { value: k, text: label })));
    why.value = absent[field.key] || "";
    const hint = field.kind === "rows" ? null : suggestions[field.key];
    let note = field.kind === "rows" && CASED[field.key] && canEdit
      ? casedNames(field.key, () => values[field.key], suggestions[field.key], () => { rows.get(field.key).replaceWith(row(field)); touched(); })
      : null;
    if (hint) {
      const label = (value) => field.kind === "choice" ? (field.choices.find((c) => c.value === value) || { label: String(value) }).label : String(value);
      const shown = hint.absent ? standard.absent[hint.absent]
        : Array.isArray(hint.value) ? hint.value.map((l) => (typeof l === "object" ? Object.values(l).join(" ") : l)).join("; ")
        : label(hint.value);
      const differs = hint.absent ? absent[field.key] !== hint.absent : JSON.stringify(hint.value) !== JSON.stringify(values[field.key]);
      // Words printed in another law (the provision that repeals this one): that law and its page.
      const other = hint.source && related[hint.source.work];
      const where = hint.source ? `${hint.source.title}${hint.source.page ? `, p. ${hint.source.page}` : ""}` : "";
      note = el("div", { class: "hint" },
        hint.page ? pageLink(hint.page)
          : other && hint.source.page ? el("a", { href: `#/doc/${encodeURIComponent(other)}/page/${hint.source.page}`, text: where, title: "Open that page of the other law" })
          : el("span", { text: where || "From the collection" }), " · ",
        el("span", { class: "evidence", text: `“${hint.evidence}”` }),
        differs && canEdit ? el("button", { class: "small", title: shown.length > 60 ? shown : null, text: `Use: ${shown.length > 60 ? shown.slice(0, 60) + "…" : shown}`, on: { click: () => {
          if (hint.absent) { absent[field.key] = hint.absent; delete values[field.key]; why.value = hint.absent; }
          else { values[field.key] = structuredClone(hint.value); delete absent[field.key]; why.value = ""; }
          rows.get(field.key).replaceWith(row(field)); touched();
        } } }) : null,
        hint.secondary ? el("div", { class: "muted small", text: `Secondary source: ${label(hint.secondary.value)} — “${hint.secondary.evidence}”` }) : null,
        doubtfulNote(hint));
    }
    return { input, why, note };
  };
  const row = (field) => {
    const { input, why, note } = control(field);
    const accounted = (field.required || field.accountable) && !field.essential;
    // Related documents hold titles, which are long: where the row's last column would be empty, they take it.
    const wide = field.kind === "relations" && !accounted && !field.essential;
    const stacked = Boolean(LONG_ROWS[field.key]);
    // The label names the box beside it, or the group of boxes where the detail has several.
    const id = `detail-${++fieldCount}`;
    const box = input.classList.contains("long-input") ? input.querySelector("textarea") : input;
    const single = /^(INPUT|SELECT|TEXTAREA)$/.test(box.tagName);
    const label = el(single ? "label" : "span", { class: "detail-label", id: `${id}-label`, for: single ? id : null },
      field.label, field.required ? null : el("span", { class: "muted", text: " (optional)" }));
    box.id = id;
    if (!single) { box.setAttribute("role", "group"); box.setAttribute("aria-labelledby", label.id); }
    const line = el("div", { class: stacked ? "detail-row stacked" : wide ? "detail-row wide" : "detail-row", "data-key": field.key },
      label,
      el("div", { class: "detail-input" }, input, field.help ? el("div", { class: "muted small", text: field.help }) : null, note),
      wide ? null : accounted ? why : el("span", { class: "muted small", text: field.essential ? "must be given" : "" }));
    rows.set(field.key, line);
    return line;
  };

  const counter = el("span");
  // A note belongs to one save, so the box is empty again after each: say where the note went, or the
  // reviewer takes it for lost and saves again (owner, 2026-11-17).
  const comment = el("textarea", { rows: 2, placeholder: "Note for this save (optional)", on: { input: () => { app.dirty = true; saveDetailsDraft(); } } });
  const commentHelp = el("div", { class: "muted small", text: "The note is kept with this save and listed under “Details record” at the foot of this page, so this box is empty again after each save. Notes stay in the workbench: they are not published." });
  const save = async (status) => {
    const { details: detailsPayload, absent: absentPayload } = detailsSnapshot();
    const result = await api(`/api/documents/${encodeURIComponent(actId)}/details`, { method: "POST",
      body: { expected_revision: record.revision, status, details: detailsPayload, absent: absentPayload, comment: comment.value } });
    if (!result.ok) {
      if (result.data && result.data.missing) result.data.missing.forEach((key) => rows.get(key)?.classList.add("missing"));
      return toast(message(result));
    }
    clearDetailsDraft();
    toast(status === "confirmed" ? "Details confirmed and recorded" : "Draft saved");
    if (location.hash !== address) return;
    app.dirty = false;
    detailsView(actId);
  };
  const confirmButton = el("button", { class: "primary", text: "Confirm details", on: { click: () => save("confirmed") } });
  const detailsDraft = loadDetailsDraft();
  const detailsDraftBanner = detailsDraft ? (() => {
    const when = stamp(detailsDraft.at);
    const current = detailsDraft.base === record.revision;
    const banner = el("div", { class: "card draft" },
      el("strong", { text: "Unsaved changes found. " }),
      current ? `You were editing these details (${when}) and did not save.`
        : draftRevisionNotice(detailsDraft.base, when, record.revision, record.author, "Check the fields before saving."),
      " ",
      el("button", { class: "small primary", text: "Restore my changes", on: { click: async () => {
        if (detailsDraft.kind && detailsDraft.kind !== currentKind) {
          await loadFields(data.family, detailsDraft.kind);
        }
        for (const k of Object.keys(values)) delete values[k];
        Object.assign(values, structuredClone(detailsDraft.values || {}));
        for (const k of Object.keys(absent)) delete absent[k];
        Object.assign(absent, { ...(detailsDraft.absent || {}) });
        comment.value = detailsDraft.comment || "";
        drawGroups();
        updateSetAside();
        refresh();
        app.dirty = true;
        banner.remove();
      } } }), " ",
      el("button", { class: "small", text: "Discard them", on: { click: () => { clearDetailsDraft(); banner.remove(); } } }));
    return banner;
  })() : null;
  drawGroups();
  // "This document only" (Level 2, the component's own Details) and "Shared by the whole law" (Level
  // 1, the work's). The first starts from what was saved for this document alone: what the collection
  // says (a title it may have cut off, its page span) is offered under each field with a "Use" button,
  // as the other fields' suggestions are, and is never saved unless a reviewer takes it.
  const compInfo = data.component || { revision: 0, values: {}, defaults: {}, overrides: {} };
  const compDefaults = compInfo.defaults || {};
  const compVals = structuredClone(compInfo.overrides || {});
  const compSchema = data.component_schema || { roles: [], status_overrides: [] };
  const currentRole = compVals.component_role || compDefaults.component_role || "main";
  const judgment = data.family === "judgment";
  const treaty = ["treaty", "regional_instrument"].includes(data.family);
  const whole = judgment ? "case" : treaty ? "treaty" : ["legislation", "constitution", "bill", "subsidiary_legislation", "executive_instrument"].includes(data.family) ? "law" : null;
  const mainName = judgment ? "lead judgment" : `main ${whole || "document"}`;
  const compRoleSelect = el("select", { "aria-label": "Role", disabled: !canEdit,
    on: { change: () => { compVals.component_role = compRoleSelect.value; } } },
    (compSchema.roles.length ? compSchema.roles : [{ value: "main", label: "Main" }, { value: "annex", label: "Annex" }, { value: "opinion", label: "Opinion" }])
      .map((r) => el("option", { value: r.value, text: r.label, selected: currentRole === r.value })));
  const compOrderInput = el("input", { type: "number", min: "0", class: "narrow", "aria-label": "Order in the " + (whole || "work"), disabled: !canEdit,
    placeholder: String(compDefaults.component_order ?? 0),
    value: compVals.component_order !== undefined && compVals.component_order !== null ? String(compVals.component_order) : "",
    on: { input: () => {
      if (compOrderInput.value === "") delete compVals.component_order;
      else compVals.component_order = Number(compOrderInput.value);
    } } });
  const compTitleInput = el("input", { type: "text", "aria-label": "Title", disabled: !canEdit,
    value: compVals.component_title || "",
    on: { input: () => { compVals.component_title = compTitleInput.value; } } });
  const compPagesInput = el("input", { type: "text", "aria-label": "Pages", disabled: !canEdit,
    value: compVals.component_pages || "",
    on: { input: () => { compVals.component_pages = compPagesInput.value; } } });
  const compUrlInput = el("input", { type: "url", "aria-label": "Official copy online", disabled: !canEdit, placeholder: "https://",
    value: compVals.official_copy_url || "",
    on: { input: () => { compVals.official_copy_url = compUrlInput.value; } } });
  const compStatusNoteInput = el("input", { type: "text", "aria-label": "Why its status differs", disabled: !canEdit,
    placeholder: `Why it stands apart from the ${mainName}`,
    value: compVals.component_status_note || "",
    on: { input: () => { compVals.component_status_note = compStatusNoteInput.value; } } });
  const showStatusNote = () => { compStatusNoteInput.hidden = !compVals.component_status_override && !compStatusNoteInput.value; };
  const compStatusSelect = el("select", { "aria-label": "Status", disabled: !canEdit,
    on: { change: () => { compVals.component_status_override = compStatusSelect.value || null; showStatusNote(); } } },
    [el("option", { value: "", text: `Same as the ${mainName}`, selected: !compVals.component_status_override }),
      ...(compSchema.status_overrides || []).map((s) => el("option", { value: s.value, text: s.label, selected: compVals.component_status_override === s.value }))]);
  showStatusNote();
  // What the collection says, under its field, with a button that puts it in the box.
  const fromCollection = (value, input, key) => {
    if (value === undefined || value === null || value === "") return null;
    const shown = String(value);
    const cut = /…$|\.\.\.$/.test(shown.trim());
    return el("div", { class: "hint" },
      el("span", { text: cut ? "From the collection, cut off:" : "From the collection:" }),
      el("span", { class: "evidence", text: shown }),
      canEdit ? el("button", { class: "small", text: "Use", on: { click: () => { input.value = shown; compVals[key] = shown; } } }) : null);
  };
  const help = (text) => el("div", { class: "muted small", text });
  const compRow = (label, controls, side = "optional") =>
    el("div", { class: "detail-row" }, el("label", { text: label }), el("div", { class: "detail-input" }, ...controls),
      el("span", { class: "muted small", text: side }));
  const compCommentInput = el("input", { type: "text", "aria-label": "Note for this save", placeholder: "Note for this save (optional)" });
  const saveComponent = async () => {
    const result = await api(`/api/documents/${encodeURIComponent(actId)}/component-details`, {
      method: "POST",
      body: { expected_revision: compInfo.revision || 0, component: compVals, comment: compCommentInput.value },
    });
    if (!result.ok) return toast(message(result));
    toast("Saved for this document only");
    if (location.hash === address) detailsView(actId);
  };
  const workComponents = data.work_components || [];
  const ownWorkComp = workComponents.find((s) => s.id === actId);
  const ownLanguage = doc.data.act.language;
  const compRoleLabel = (ownWorkComp && ownWorkComp.display_label)
    || (currentRole === "annex" ? "Annex" : currentRole === "opinion" ? "Opinion" : "Main document");
  const componentSection = el("section", { class: "details-part", "aria-labelledby": "this-document-only" },
    el("h3", { id: "this-document-only", text: "This document only" }),
    el("p", { class: "muted small", text: `${compRoleLabel}${ownLanguage ? `, ${LANGUAGE_NAMES[ownLanguage] || ownLanguage}` : ""}. Saving here leaves the shared details below, and every other document's approval, as they are.` }),
    el("div", { class: "card details-group component-details" },
      compRow("Role", [compRoleSelect], "must be given"),
      compRow(`Order in the ${whole || "work"}`, [compOrderInput, help(currentRole === "main" ? `The ${mainName} comes first, at 0.` : `After the ${mainName}, which is 0.`)]),
      compRow("Title", [compTitleInput, fromCollection(compDefaults.component_title, compTitleInput, "component_title")]),
      compRow("Pages", [compPagesInput, fromCollection(compDefaults.component_pages, compPagesInput, "component_pages")]),
      compRow("Official copy online", [compUrlInput, compDefaults.official_copy_url
        ? fromCollection(compDefaults.official_copy_url, compUrlInput, "official_copy_url")
        : help(`Leave it empty to use the ${mainName}'s own official copy.`)]),
      compRow("Status", [compStatusSelect, compStatusNoteInput, help(`Choose another only if this document stands apart from the ${mainName}, then say why.`)]),
      canEdit ? el("div", { class: "component-save" }, el("button", { text: "Save this document", on: { click: saveComponent } }), compCommentInput) : null));
  // The documents that share the details below: each part of the work by its label, with its languages.
  const parts = [];
  for (const item of workComponents) {
    const last = parts.at(-1);
    if (last && last.role === item.component_role && last.display === item.display_label) last.items.push(item);
    else parts.push({ role: item.component_role, display: item.display_label, label: item.component_role === "main" ? mainName[0].toUpperCase() + mainName.slice(1) : item.display_label, items: [item] });
  }
  const sharedBy = parts.length > 1 || (parts[0] && parts[0].items.length > 1)
    ? el("p", { class: "work-parts" }, parts.map((part) => el("span", { class: part.items.some((i) => i.id === actId) ? "work-part here" : "work-part" },
        el("span", { text: part.label }), " ",
        part.items.map((i) => [" ", i.id === actId
          ? el("strong", { text: i.language || "·", title: "This document" })
          : el("a", { href: `#/doc/${encodeURIComponent(i.id)}/details`, text: i.language || "·", title: i.title })]).flat())))
    : null;
  const workHeaderBanner = el("section", { class: "details-part", "aria-labelledby": "shared-details" },
    el("h3", { id: "shared-details", text: whole ? `Shared by the whole ${whole}` : "Shared by all its documents" }),
    el("p", { class: "muted small", text: judgment
      ? "Give the case's own name, number and court here, as the lead judgment prints them, never an opinion's." + (sharedBy ? " Every document below shares them:" : "")
      : `Give the ${mainName}'s own title, number and pages here, never an annex's.` + (sharedBy ? " Every document below shares them:" : "") }),
    sharedBy);
  const history = data.history.length ? el("div", { class: "card" }, el("h3", { text: "Details record" }),
    el("ul", {}, data.history.map((h) => el("li", { text: `${stamp(h.at)} · revision ${h.revision} · ${h.status} by ${h.author}${h.comment ? ` — ${h.comment}` : ""}` })))) : null;
  main(
    el("div", { class: "details-layout" },
      el("div", { class: "details-form" },
        el("div", { class: "card details-head" },
          el("h2", { text: `${title}: details` }),
          claimBanner(actId, doc.data.claim, () => detailsView(actId), { workId: (doc.data.act && doc.data.act.work) || actId, approved: Boolean(doc.data.approved) }),
          detailsDraftBanner,
          el("p", { class: "muted", text: "Each detail was read from the document where it is printed; the page and words are shown beside it. Check each against the original beside the form (a page number opens that page there), correct it, or say why it is not given. Legal facts (what each language version is worth as law, when it commences, whether it is current, the laws it affects) are only suggested: none is filled in until you use the suggestion or give it yourself, and an authority left empty is published as unknown. Confirmed details are approved with the text and shown to the public." }),
          el("p", {}, pill(record.status === "confirmed" ? "ok" : record.status === "draft" ? "warn" : "medium", DETAIL_STATUS[record.status] + (record.revision ? ` · revision ${record.revision} by ${record.author}` : "")), " ", counter),
          ...(data.notices || []).map((notice) => el("div", { class: "hint", text: notice })),
          setAsideSlot,
          canEdit ? el("p", {}, el("button", { text: "Save draft", on: { click: () => save("draft") } }), " ", confirmButton, " ", previewLink(actId)) : el("p", { class: "muted", text: "Editing needs the reviewer role." }),
          canEdit ? comment : null,
          canEdit ? commentHelp : null),
        componentSection,
        workHeaderBanner,
        groupsSlot,
        history),
      original.panel),
  );
  refresh();
}

// A page image that does not load says so in words, with a way to ask again: never a browser's broken picture.
function originalPage(image, told = null) {
  const again = el("button", { class: "small", text: "Try again", on: { click: () => { const at = image.src; image.removeAttribute("src"); image.src = at; } } });
  const missing = el("p", { class: "page-missing", role: "status", hidden: true },
    "The original page did not load, so nothing here can be checked against it. ", again);
  const say = (seen) => { image.hidden = !seen; missing.hidden = seen; if (told) told(seen); };
  image.addEventListener("error", () => say(false));
  image.addEventListener("load", () => say(true));
  return [image, missing];
}

// A page printed sideways, as gazettes print their wide schedules, can be turned a quarter at a time to be
// read. The boxes drawn on the page turn with it. A page opens as it was scanned, or as it was last turned:
// `page` names the page shown now.
const turns = new Map();
function turning(frame, image, page) {
  const holder = el("div", {}, frame);
  const lay = () => {
    const turn = turns.get(page()) || 0;
    const side = turn % 2 === 1;
    const ratio = image.naturalWidth ? image.naturalHeight / image.naturalWidth : Math.SQRT2;
    frame.dataset.turn = turn;
    holder.style.aspectRatio = side ? String(ratio) : "";
    frame.style.width = side ? `${100 / ratio}%` : "";
    frame.style.transformOrigin = side ? "0 0" : "";
    frame.style.transform = ["", "rotate(90deg) translateY(-100%)", "rotate(180deg)", "rotate(-90deg) translateX(-100%)"][turn];
  };
  image.addEventListener("load", lay);
  const button = el("button", { class: "small", title: "Turn the page a quarter to the right, for a page printed sideways", text: "Turn", on: { click: () => { turns.set(page(), ((turns.get(page()) || 0) + 1) % 4); lay(); } } });
  lay();
  return { holder, button, lay };
}

// The original beside the details: its pages, turned by the evidence links, with the official source
// and the original file one click away, so every detail is checked against where it is printed. Pages
// go by their numbers in the reading: a law printed in a gazette issue keeps the issue's (45 to 52).
function sourcePanel(actId, numbers, source, first) {
  const id = encodeURIComponent(actId);
  const pages = numbers.length ? numbers : [1];
  const closest = (n) => pages.reduce((best, p, i) => (Math.abs(p - n) < Math.abs(pages[best] - n) ? i : best), 0);
  let at = closest(first || pages[0]);
  let page = pages[at];
  let zoom = 1;
  const image = el("img", { alt: "", draggable: "false" });
  const frame = el("div", { class: "frame" }, originalPage(image));
  const turned = turning(frame, image, () => `${actId}:${page}`);
  const sheet = el("div", { class: "sheet" });
  const pick = el("select", { title: "Page", "aria-label": "Page", on: { change: () => show(Number(pick.value)) } },
    pages.map((n) => el("option", { value: String(n), text: pages.at(-1) === pages.length ? `Page ${n} of ${pages.length}` : `Page ${n}` })));
  const editor = el("a", { title: "Open this page in the editor" });
  const label = el("span", { class: "muted zoom-label" });
  const setZoom = (value) => {
    zoom = Math.max(1, Math.min(4, value));
    sheet.style.setProperty("--zoom", zoom);
    label.textContent = `${Math.round(zoom * 100)}%`;
  };
  const show = (n) => {
    at = closest(n);
    page = pages[at];
    pick.value = String(page);
    image.src = `/api/documents/${id}/pages/${page}/image`;
    image.alt = `Original page ${page}`;
    turned.lay();
    editor.href = `#/doc/${id}/page/${page}`;
    editor.textContent = `Edit page ${page}`;
  };
  const links = el("p", { class: "source-links" },
    source.official_url
      ? el("a", {
          href: source.official_url,
          target: "_blank",
          rel: "noopener noreferrer",
          title: source.is_mirror
            ? `${source.mirror || "Retrieval mirror"} (${source.official_url}) — mirror copy, not an official publication link`
            : source.official_url,
          text: source.is_mirror ? "Retrieved copy (mirror) ↗" : "Official source ↗",
        })
      : el("span", { class: "muted", text: "No official address recorded" }),
    source.original_pdf ? [" · ", el("a", { href: `/api/documents/${id}/original.pdf`, target: "_blank", rel: "noopener", text: "Original PDF ↗" })] : null,
    " · ", editor);
  sheet.append(
    el("div", { class: "viewer-tools" },
      el("button", { class: "small", title: "Previous page", text: "←", on: { click: () => show(pages[Math.max(at - 1, 0)]) } }),
      pick,
      el("button", { class: "small", title: "Next page", text: "→", on: { click: () => show(pages[Math.min(at + 1, pages.length - 1)]) } }),
      el("button", { class: "small", title: "Zoom out", text: "−", on: { click: () => setZoom(zoom / 1.25) } }),
      label,
      el("button", { class: "small", title: "Zoom in", text: "+", on: { click: () => setZoom(zoom * 1.25) } }),
      el("button", { class: "small", title: "Fit the page width", text: "Fit", on: { click: () => setZoom(1) } }),
      turned.button),
    turned.holder);
  const viewer = el("div", { class: "viewer" }, sheet);
  setZoom(1);
  show(page);
  return { panel: el("aside", { class: "details-source", "aria-label": "The original document" }, el("h3", { text: "The original" }), links, viewer), show };
}

// Subjects from the shared list (oa-subjects-1, owner 2026-12-05): up to three, the main one first, picked
// from areas and their topics; an entry typed before the list existed stays as it was until removed.
function subjectsEditor(choices, list, onChange, canEdit) {
  const box = el("div", { class: "subjects" });
  const known = new Set(choices.map((c) => c.value));
  const onList = () => list.filter((v) => known.has(v)).length;
  const draw = () => {
    const groups = [...new Set(choices.map((c) => c.group))];
    const pick = el("select", { "aria-label": "Add a subject", disabled: !canEdit || onList() >= 3,
      on: { change: () => {
        if (pick.value && !list.includes(pick.value)) { list.push(pick.value); onChange(list); }
        draw();
      } } },
      el("option", { value: "", text: onList() >= 3 ? "Three subjects chosen" : "+ Add a subject…" }),
      groups.map((group) => el("optgroup", { label: group },
        choices.filter((c) => c.group === group).map((c) =>
          el("option", { value: c.value, text: c.value === group ? `${group} (the whole area)` : c.label, disabled: list.includes(c.value) })))));
    box.replaceChildren(
      el("div", { class: "subject-chips" },
        list.length ? list.map((v, i) => el("span", { class: known.has(v) ? "chip" : "chip free", title: known.has(v) ? "From the shared list" : "Typed before the shared list: replace it with a subject from the list" },
          `${i === 0 ? "Main: " : ""}${v}`,
          canEdit ? el("button", { class: "small", text: "×", "aria-label": `Remove ${v}`, on: { click: () => { list.splice(i, 1); onChange(list); draw(); } } }) : null))
          : el("span", { class: "muted small", text: "No subject yet" })),
      canEdit ? pick : null);
  };
  draw();
  return box;
}

const STATUS_FIELDS = new Set(["status.legal", "status.as_of", "status.note"]);

// A work's legal status (legal-status plan, Phase 1b, 2026-12-06): its own record, outside the text's
// approval. One account proposes it, another checks it unchanged (an approver when it says the law has
// ceased). The Details keep the status they were confirmed with; saving here never takes a text down.
// On Details: the law's status in one line and a link to Status and changes, where it is researched and
// recorded (status-and-changes plan, part 2). The Details keep only their copy of it, for their approval.
function statusSummary(actId) {
  const id = encodeURIComponent(actId);
  const box = el("div", { class: "detail-row stacked status-summary", "data-key": "status.legal" }, el("p", { class: "muted", text: "Loading the status…" }));
  api(`/api/documents/${id}/status`).then((result) => {
    if (!result.ok) return box.replaceChildren(el("p", { class: "muted", text: message(result) }));
    const data = result.data;
    const label = (v) => (data.choices.find((c) => c.value === v) || { label: v || "—" }).label;
    const checked = data.checked, latest = data.latest;
    const said = checked ? `${label(checked.legal_status)}${checked.as_of ? `, checked on ${checked.as_of}` : ""}` : "no checked status yet";
    const waiting = latest && latest.status === "proposed" ? ` · ${label(latest.legal_status)} proposed, waiting for a check` : "";
    box.replaceChildren(
      el("label", {}, "Legal status"),
      el("div", { class: "detail-input" },
        el("p", {}, el("strong", { text: said }), waiting),
        el("p", {}, el("a", { class: "link-button", href: `#/doc/${id}/changes`, text: "Status and changes" }), " ",
          el("span", { class: "muted small", text: "The status and the changes later laws make are researched and recorded there, apart from the Details: saving them never takes an approved text down." }))),
      el("span"));
  });
  return box;
}

// The Details page's line for the record's publications in a series (series.js has the page itself):
// what is recorded, and the way there.
function publicationsSummary(actId) {
  const id = encodeURIComponent(actId);
  const box = el("div", { class: "detail-row stacked", "data-key": "publications" }, el("p", { class: "muted", text: "Loading the series…" }));
  api(`/api/documents/${id}/publications`).then((result) => {
    if (!result.ok) return box.replaceChildren(el("p", { class: "muted", text: message(result) }));
    const all = result.data.appearances;
    const checked = all.filter((a) => a.in_force).length, waiting = all.filter((a) => !a.latest.decision).length;
    const said = !all.length ? "Not linked to a series yet" : `${checked} checked${waiting ? `, ${waiting} waiting for a check` : ""}`;
    box.replaceChildren(
      el("label", {}, "Series"),
      el("div", { class: "detail-input" },
        el("p", {}, el("strong", { text: said })),
        el("p", {}, el("a", { href: `#/doc/${id}/publications`, text: "Open Publications" }), " ",
          el("span", { class: "muted small", text: "Which gazette or journal series this is in is recorded there, apart from the Details." }))),
      el("span"));
  });
  return box;
}

function statusPanel(actId, lead, canEdit, hasChanges = false) {
  const id = encodeURIComponent(actId);
  const box = el("div", { class: "detail-row stacked status-panel", "data-key": "status.legal" }, el("p", { class: "muted", text: "Loading the status…" }));
  const draw = async () => {
    const result = await api(`/api/documents/${id}/status`);
    if (!result.ok) return box.replaceChildren(el("p", { class: "muted", text: message(result) }));
    const data = result.data;
    app.names = { ...(app.names || {}), ...data.names };
    lead = lead || (data.leads || {}).status;
    const later = ((data.leads || {}).relations || {}).value || [];
    const label = (v) => (data.choices.find((c) => c.value === v) || { label: v || "—" }).label;
    const latest = data.latest, checked = data.checked;
    const start = latest && latest.status !== "rejected" ? latest : checked || { legal_status: data.details_copy["status.legal"] || "unknown", as_of: data.details_copy["status.as_of"], note: data.details_copy["status.note"] };
    const legal = el("select", { disabled: !canEdit }, data.choices.map((c) => el("option", { value: c.value, text: c.label })));
    legal.value = start.legal_status || "unknown";
    const asOf = el("input", { type: "date", value: start.as_of || "", disabled: !canEdit, "aria-label": "Checked on" });
    const today = el("button", { class: "small", text: "Today", disabled: !canEdit, on: { click: () => { asOf.value = new Date().toISOString().slice(0, 10); } } });
    const note = el("textarea", { rows: 8, maxlength: data.note_limit, placeholder: STATUS_NOTE_PLACEHOLDER, disabled: !canEdit });
    note.value = start.note || "";
    const count = el("div", { class: "muted small counter" });
    const sized = () => { count.textContent = `${note.value.length.toLocaleString()} / ${data.note_limit.toLocaleString()} characters`; if (note.style && note.scrollHeight) { note.style.height = "auto"; note.style.height = `${note.scrollHeight + 2}px`; } };
    note.addEventListener("input", sized);
    const url = el("input", { type: "url", value: start.evidence_url || "", placeholder: "https://… the source that says so", disabled: !canEdit });
    const none = el("input", { type: "date", value: start.no_changes_found_as_of || "", disabled: !canEdit, "aria-label": hasChanges ? "No further changes found, as of" : "No later law changes it, as of" });
    const form = () => ({ legal_status: legal.value, as_of: optional(asOf.value), note: optional(note.value.trim()), evidence_url: optional(url.value.trim()), no_changes_found_as_of: optional(none.value) });
    const unchanged = () => latest && ["legal_status", "as_of", "note", "evidence_url", "no_changes_found_as_of"].every((k) => (latest[k] || null) === (form()[k] || null));
    const send = async (state) => {
      if (state === "proposed" && legal.value === "unknown" && !note.value.trim()) return toast("Choose the status, or say in the note what was searched and why it is not known");
      const body = { ...form(), status: state, expected_revision: latest ? latest.revision : 0 };
      const saved = await api(`/api/documents/${id}/status`, { method: "POST", body });
      if (!saved.ok) return toast(message(saved));
      toast(state === "checked" ? "Status checked, in your name" : state === "rejected" ? "Proposal rejected" : "Status proposed: another account checks it");
      draw();
    };
    const mine = latest && app.me && latest.author === app.me.email;
    // An approver confirms or rejects another account's proposal in its approval pass, approver-only
    // accounts included (owner, 2026-12-10: Review → Approval); proposing and editing stay with reviewers.
    const isApprover = app.me.roles.includes("approver");
    const canCheck = (canEdit || isApprover) && latest && latest.status === "proposed" && !mine;
    const lines = [];
    lines.push(el("p", {}, el("strong", { text: "Checked: " }), checked
      ? `${label(checked.legal_status)}${checked.as_of ? `, checked on ${checked.as_of}` : ""} (by ${checked.author === "moved-from-details" ? "the move from Details" : operatorName(checked.author)})`
      : "no checked status yet."));
    if (latest && latest.status === "proposed") lines.push(el("p", { class: "warn" }, `Proposed by ${operatorName(latest.author)}, ${ago(latest.created_at)}: ${label(latest.legal_status)}. ${mine ? "Another account checks it." : "Check it against its sources, then confirm it unchanged."}`));
    if (lead && lead.evidence) lines.push(el("div", { class: "hint" }, el("span", { text: "Read by machine: " }), el("span", { class: "evidence", text: `“${lead.evidence}”` })));
    // Later laws the text and the collection name: leads to check, recorded below as changes, never filled in.
    if (later.length) lines.push(el("div", { class: "hint" }, el("span", { text: "Later laws named by machine: " }),
      el("span", { text: later.map((l) => `${spaced(l.kind)} ${l.target || l.target_id}`).join("; ") })));
    sized();
    box.replaceChildren(
      el("label", {}, "Legal status"),
      el("div", { class: "detail-input" },
        ...lines,
        el("div", { class: "editor-grid" },
          el("label", { class: "editor-field" }, el("span", { class: "editor-label", text: "Legal status" }), legal),
          el("label", { class: "editor-field" }, el("span", { class: "editor-label", text: "Checked on" }), el("span", { class: "inline" }, asOf, " ", today)),
          el("label", { class: "editor-field" }, el("span", { class: "editor-label", text: hasChanges ? "No further changes found, as of (optional)" : "No later law changes it, as of (optional)" }), none)),
        el("label", { class: "editor-field" }, el("span", { class: "editor-label", text: "Status note" }), note, count),
        el("label", { class: "editor-field" }, el("span", { class: "editor-label", text: "Evidence: the address that says so (optional)" }), url),
        canEdit || canCheck ? el("p", { class: "editor-actions" },
          canEdit ? el("button", { text: latest && latest.status === "proposed" && mine ? "Save the proposal again" : "Propose this status", on: { click: () => send("proposed") } }) : null,
          canCheck ? el("button", { class: "primary", text: "Confirm as checked", title: "Confirms the proposal exactly as it stands, in your name", on: { click: () => (unchanged() ? send("checked") : toast("You changed it: propose it again, and another account checks it")) } }) : null,
          canCheck && isApprover ? el("button", { class: "danger", text: "Reject the proposal", on: { click: () => send("rejected") } }) : null) : null,
        el("p", { class: "muted small", text: `Kept apart from the Details: saving the status never takes an approved text down. ${data.details_copy["status.legal"] ? `The Details keep the status they were confirmed with (${label(data.details_copy["status.legal"])}), for their approval.` : "Once checked, it is copied into the Details when they are next confirmed."} Publishing takes the checked status.` })),
      el("span"));
  };
  draw();
  return box;
}

// Long Details fields drawn across the whole pane, with their rows and limits (record_view: status.note 4,000).
const LONG_ROWS = { "status.note": 8, "text.summary.text": 4 };
const LONG_LIMIT = { "status.note": 4000 };
const STATUS_NOTE_PLACEHOLDER = "What you checked and what each source said, with dates (the official list, the Gazette, later laws), and how far the search reached. Published as written. The sections later laws change go on Status and changes, one row each, not here; if a law amends it and you don't know which sections yet, say so.";

const LATER_KINDS = new Set(["amended_by", "repealed_by", "superseded_by", "commenced_by"]);

function relationsEditor(standard, links, onChange, related = {}) {
  const box = el("div", { class: "relations" });
  const draw = () => {
    box.replaceChildren(
      ...links.map((link, i) => {
        // A later law that changed this one is recorded on Status and changes, outside the approval: in the
        // Details it would put an approved law's approval out of date (status-and-changes plan, part 2).
        const later = el("p", { class: "warn small" });
        const warnLater = () => { later.textContent = LATER_KINDS.has(kind.value) ? "A later law that amends, repeals, replaces or commences this one: record its changes on Status and changes instead. In the Details of an approved law it puts the approval out of date, and the change waits for a new approval." : ""; };
        const kind = el("select", { "aria-label": "How the two documents are related", on: { change: () => { link.kind = kind.value; warnLater(); onChange(links); } } }, standard.relations.map((r) => el("option", { value: r.value, text: r.label })));
        kind.value = link.kind;
        warnLater();
        const target = el("input", { type: "text", class: "target", placeholder: "Title or citation of the other law", "aria-label": "Title or citation of the other law", value: link.target || "", on: { input: () => { link.target = target.value; onChange(links); } } });
        const id = el("input", { type: "text", class: "id", placeholder: "Catalogue id, if known", "aria-label": "Catalogue id of the other law, if known", title: "The other document's id in the catalogue. Leave it empty if you do not have it: a title does not go here.", value: link.target_id || "", on: { input: () => { if (id.value) link.target_id = id.value; else delete link.target_id; onChange(links); } } });
        const noteCount = el("span", { class: "muted small", text: `${(link.note || "").length} / 300` });
        // Where the sections an amending law changes are written ("ss. 2, 21 and 44; inserts s. 41A"):
        // a box of its own line, as wide as the row (owner, 2026-12-06).
        const note = el("textarea", { class: "note", rows: 2, maxlength: 300, placeholder: "Note (optional). The sections a later law changes go on Status and changes, one row each", "aria-label": "Note on this link", on: { input: () => { if (note.value) link.note = note.value; else delete link.note; noteCount.textContent = `${note.value.length} / 300`; onChange(links); } } });
        note.value = link.note || "";
        const other = related[link.target_id];  // the other law, if the workbench holds it
        // Two lines a row: the title has a line to itself beside the kind, so no window width leaves it
        // without room. On one line it had none between about 1,200 and 2,100 px, and titles were typed
        // into the id box (owner's screenshot, 2026-11-17).
        return el("div", { class: "relation" },
          el("div", { class: "relation-line" }, kind, target),
          el("div", { class: "relation-line relation-note" }, note, noteCount),
          later,
          el("div", { class: "relation-line" }, id,
            el("span", { class: "relation-actions" },
              other ? el("a", { href: `#/doc/${encodeURIComponent(other)}/details`, text: "Open", title: "Open the other law's details" }) : null,
              el("button", { class: "small", text: "Remove", on: { click: () => { links.splice(i, 1); onChange(links); draw(); } } }))));
      }),
      el("button", { class: "small", text: "+ Add a related law", on: { click: () => { links.push({ kind: "amends", target: "" }); onChange(links); draw(); } } }));
  };
  draw();
  return box;
}

// A small table of rows (language versions, parties, bench): one input per column. A column may have
// The parties' and judges' names as cases are cited (ingestion/cited_names.py), where a reviewer saved them
// in the capitals they are printed in: a cell is offered only where it is the suggestion but for its
// capitals, so a name or counsel the reviewer changed otherwise is never touched, nor any other column.
const CASED = { "profile.parties": ["name", "represented_by"], "profile.bench": ["name"] };

function casedCells(key, rows, suggested) {
  const out = [];
  if (!Array.isArray(rows) || !Array.isArray(suggested) || rows.length !== suggested.length) return out;
  rows.forEach((row, i) => CASED[key].forEach((column) => {
    const saved = row && row[column], cited = suggested[i] && suggested[i][column];
    if (typeof saved === "string" && typeof cited === "string" && saved !== cited && saved.toLowerCase() === cited.toLowerCase()) {
      out.push([i, column, cited]);
    }
  }));
  return out;
}

function doubtfulNote(hint) {
  return hint && hint.doubtful && hint.doubtful.length
    ? el("div", { class: "muted small", text: `Capitals kept as printed: ${hint.doubtful.join(", ")}. Check them against the page.` })
    : null;
}

function casedNames(key, current, hint, redraw) {
  if (!hint || !Array.isArray(hint.value)) return null;
  const cells = casedCells(key, current(), hint.value);
  const doubtful = doubtfulNote(hint);
  if (!cells.length) return doubtful;
  const names = hint.value.map((r) => r && r.name).filter(Boolean).join("; ");
  return el("div", { class: "hint" },
    el("span", { text: "As cases are cited: " }), el("span", { class: "evidence", text: names.length > 80 ? names.slice(0, 80) + "…" : names }), " ",
    el("button", { class: "small", text: "Use these capitals", title: "Changes only the capitals of the names and counsel shown; nothing else", on: { click: () => {
      const rows = current();  // as the reviewer has it now, edits since the form was drawn included
      casedCells(key, rows, hint.value).forEach(([i, column, cited]) => { rows[i][column] = cited; });
      redraw();
    } } }),
    doubtful);
}

// suggestions by row (a version's authority, by its language): each is shown under its row with the
// words that state it and their page, and is applied only when the reviewer presses "Use suggestion".
function rowsEditor(columns, rows, onChange, { suggested = {}, pageLink = null, canEdit = false } = {}) {
  const box = el("div", { class: "rows-editor" });
  const use = (row, key, hint) => {
    row[key] = hint.value;
    if (key === "authority") {  // with where it is stated: its page and words in this document
      row.authority_page = hint.page ? String(hint.page) : "";
      row.authority_words = hint.evidence || "";
      delete row.authority_url;
    }
  };
  const suggestion = (row) => columns.filter((column) => suggested[column.key] && suggested[column.key][row.language]).map((column) => {
    const hint = suggested[column.key][row.language];
    const label = ((column.choices || []).find((c) => c.value === hint.value) || { label: String(hint.value) }).label;
    return el("div", { class: "hint row-suggestion", "data-column": column.key, "data-language": row.language },
      el("span", { text: `Suggested: ${label.toLowerCase()} —` }),
      el("span", { class: "evidence", text: `“${hint.evidence}”` }),
      hint.page && pageLink ? pageLink(hint.page, `(p. ${hint.page})`) : null,
      canEdit && row[column.key] !== hint.value
        ? el("button", { class: "small", text: "Use suggestion", on: { click: () => { use(row, column.key, hint); onChange(rows); draw(); } } })
        : null);
  });
  const draw = () => {
    box.replaceChildren(
      ...rows.flatMap((row, i) => [el("div", { class: "row-line" },
        ...columns.map((column) => {
          let cell;
          if (column.choices && column.choices.length) {
            cell = el("select", { title: column.label, "aria-label": `${column.label}, row ${i + 1}`, "data-key": column.key, on: { change: () => { row[column.key] = cell.value; onChange(rows); if (suggested[column.key]) draw(); } } },
              el("option", { value: "", text: column.label }), column.choices.map((c) => el("option", { value: c.value, text: c.label })));
          } else {
            cell = el("input", { type: column.kind === "date" ? "date" : "text", placeholder: column.label, title: column.label, "aria-label": `${column.label}, row ${i + 1}`, "data-key": column.key,
              on: { input: () => { row[column.key] = cell.value; onChange(rows); } } });
          }
          cell.value = row[column.key] || "";
          return cell;
        }),
        el("button", { class: "small", text: "Remove", on: { click: () => { rows.splice(i, 1); onChange(rows); draw(); } } })), ...suggestion(row)]),
      el("button", { class: "small", text: "+ Add", on: { click: () => { rows.push({}); onChange(rows); draw(); } } }));
  };
  draw();
  return box;
}

// --- the work queue (CPR-06) ------------------------------------------------------------------------

const TASK_PRIORITY = { high: ["high", "high flags"], full: ["medium", "review"], flags: ["warn", "flags"], proposal: ["role", "proposal"] };
const TASK_KINDS = [["", "All work"], ["review", "Pages to review"], ["details", "Details only (text held)"], ["flags", "Flags to resolve"], ["events", "Legal events"], ["instructions", "Amendment instructions"], ["citations", "Citations"], ["propositions", "What judgments decided"], ["findings", "How judgments treat one another"], ["dated", "Wording by date"], ["structure", "Structure and preparation"]];

// Legal reviews (workbench/queue.py LEGAL): in the singular, in the plural, and the page where they are decided.
const LEGAL_TASK = {
  propositions: ["entry on what was decided", "entries on what was decided", "propositions"],
  findings: ["finding", "findings", "findings"],
  dated: ["entry on wording by date", "entries on wording by date", "dated"],
};

// One task in words, with a link to where it is done. Pages to review are listed alike whatever the
// reason (an audit page is one of them: CPR-01).
function taskLine(t) {
  const id = encodeURIComponent(t.id);
  const s = t.count === 1 ? "" : "s";
  if (t.kind === "details") return el("a", { href: `#/doc/${id}/details`, text: "Details to confirm: the text is held" });
  if (!t.started && !t.pages) return el("a", { href: `#/doc/${id}`, text: `Not started: ${t.count} page${s}` });
  if (t.kind === "review" || t.kind === "flags") {
    const what = t.kind === "review" ? `${t.count} page${s} to review against the image` : `Flags to resolve on ${t.count} page${s}`;
    return el("span", {}, el("a", { href: `#/doc/${id}/page/${t.pages[0]}`, text: what }), el("span", { class: "muted", text: ` · pages ${pageRuns(t.pages.slice(0, 60))}${t.pages.length > 60 ? "…" : ""}` }));
  }
  if (t.kind === "events") return el("a", { href: `#/doc/${id}/events`, text: `${t.count} legal event${s} to review` });
  if (LEGAL_TASK[t.kind]) {
    const [one, many, view] = LEGAL_TASK[t.kind], what = `${t.count} ${t.count === 1 ? one : many}`;
    return el("span", {}, el("a", { href: `#/doc/${id}/${view}`, text: t.step === "again" ? `${what} to look at again` : `${what} to approve or reject` }),
      t.step === "again" ? el("span", { class: "muted", text: ` · ${t.why.join(" ")}` }) : null);
  }
  if (t.kind === "structure") return el("a",{href:"#/doc/"+id,text:t.count+" structure task"+s+" for a second reviewer"});
  if (t.kind === "citations") return el("a", { href: `#/doc/${id}/citations`, text: `${t.count} citation${s} to confirm or reject` });
  return el("a", { href: `#/doc/${id}/instructions`, text: t.step === "second_review" ? `${t.count} instruction${s} awaiting a second editor` : `${t.count} instruction${s} to review` });
}

function claimNextPanel({ standalone = false } = {}) {
  const { query } = parseHash(location.hash);
  const agent = Boolean(app.me && app.me.agent);   // only an agent names itself: see claimBanner
  const initialLabel = agent ? captureTabLabel() : "";
  // No "audit" task yet: the audit screens (the drawn pages, the auditor's reading) are not built.
  const initialTask = ["review", "status"].includes(query.get("task")) ? query.get("task") : "review";
  const labelInput = el("input", {
    type: "text",
    name: "label",
    value: initialLabel,
    placeholder: "e.g. claude-m1-07",
    maxlength: "40",
    "aria-label": "Agent label",
    on: { input: () => setTabLabel(labelInput.value) },
  });
  const taskSelect = el("select", { name: "task", "aria-label": "Task" },
    el("option", { value: "review", text: "review — pages and printed details" }),
    el("option", { value: "status", text: "status — legal status research" }));
  taskSelect.value = initialTask;
  const jurisdictionInput = el("input", {
    type: "text",
    name: "jurisdiction",
    value: query.get("jurisdiction") || "",
    placeholder: "Jurisdiction (optional, e.g. rw, ng)",
    "aria-label": "Jurisdiction",
  });
  const kindInput = el("input", {
    type: "text",
    name: "kind",
    value: query.get("kind") || "",
    placeholder: "Document kind (optional)",
    "aria-label": "Document kind",
  });
  const maxPagesInput = el("input", {
    type: "number",
    name: "max_pages",
    min: "1",
    value: query.get("max_pages") || "",
    placeholder: "Max pages (optional)",
    "aria-label": "Maximum pages",
  });
  const statusLine = el("p", { class: "muted claim-status", role: "status", hidden: true });
  const submitBtn = el("button", { type: "submit", class: "primary", text: "Claim next" });

  const formNode = el("form", {
    class: "claim-form",
    on: {
      submit: async (event) => {
        event.preventDefault();
        const label = agent ? setTabLabel(labelInput.value) : "";
        if (agent && !label) {
          statusLine.textContent = "Enter your label (3 to 40 letters, digits, or hyphens) before claiming.";
          statusLine.className = "claim-status warn";
          statusLine.hidden = false;
          labelInput.focus();
          return;
        }
        const payload = {
          label,
          task: taskSelect.value || "review",
          jurisdiction: jurisdictionInput.value.trim(),
          kind: kindInput.value.trim(),
        };
        if (maxPagesInput.value.trim()) payload.max_pages = Number(maxPagesInput.value.trim());
        submitBtn.disabled = true;
        statusLine.hidden = true;
        try {
          const result = await api("/api/queue/claim-next", { method: "POST", body: payload });
          if (!result.ok) {
            const msg = message(result);
            statusLine.textContent = msg;
            statusLine.className = "claim-status warn";
            statusLine.hidden = false;
            toast(msg);
            return;
          }
          const claimed = result.data;
          storeClaimTokens({
            work_id: claimed.work_id,
            token: claimed.token,
            label: claimed.label || label || "unlabelled",
            expires_at: claimed.expires_at,
            documents: claimed.documents,
          });
          const first = (claimed.documents || [])[0];
          // A status task is done on Status and changes; any other starts at the document.
          const base = first ? (first.address || `#/doc/${encodeURIComponent(first.id)}`) : `#/doc/${encodeURIComponent(claimed.work_id)}`;
          const target = claimed.task === "status" && first ? `#/doc/${encodeURIComponent(first.id)}/changes` : base;
          toast(`Claimed ${claimed.work_id}`);
          location.hash = target;
        } finally {
          submitBtn.disabled = false;
        }
      },
    },
  },
  el("div", { class: "claim-fields" },
    agent ? el("label", { class: "editor-field" }, el("span", { class: "editor-label", text: "Label" }), labelInput) : null,
    el("label", { class: "editor-field" }, el("span", { class: "editor-label", text: "Task" }), taskSelect),
    el("label", { class: "editor-field" }, el("span", { class: "editor-label", text: "Jurisdiction" }), jurisdictionInput),
    el("label", { class: "editor-field" }, el("span", { class: "editor-label", text: "Kind" }), kindInput),
    el("label", { class: "editor-field" }, el("span", { class: "editor-label", text: "Max pages" }), maxPagesInput)),
  el("p", { class: "claim-actions" },
    submitBtn,
    standalone ? el("a", { href: "#/queue", class: "muted small", text: "Open full work queue" }) : null),
  statusLine);

  return el("div", { class: "card claim-panel" },
    el("h3", { text: standalone ? "Claim next work" : "Claim next" }),
    el("p", { class: "muted", text: "Claims one whole work (every language version and its shared Details), so no two reviewers edit the same law." }),
    formNode);
}

async function claimView() {
  ++app.turn;
  setCrumbs("Claim next");
  if (!app.me.roles.includes("reviewer")) {
    return main(el("div", { class: "card" }, el("h2", { text: "Claim next" }), el("p", { class: "muted", text: "Claiming work needs the reviewer role." })));
  }
  if (!claimsOn()) {
    return main(el("div", { class: "card" }, el("h2", { text: "Claim next" }),
      el("p", { text: "Claims are switched off on this workbench: take work from the work queue instead." }),
      el("p", {}, el("a", { href: "#/queue", text: "Open the work queue" }))));
  }
  main(claimNextPanel({ standalone: true }));
}

async function queueView() {
  ++app.turn;
  setCrumbs("Work queue");
  const kind = el("select", { "aria-label": "Kind of task" }, TASK_KINDS.map(([value, label]) => el("option", { value, text: label })));
  kind.value = remember("queue-kind") || "";
  const rows = el("tbody", { role: "rowgroup" });
  const pager = el("div", { class: "pager" });
  const notice = el("div");
  const summary = el("p", { class: "muted", text: "Work in documents already started first, the pages with high flags at the top, then pages to review, flags to resolve, and proposals to review; within each, what has waited longest." });
  const PAGE = 100;
  let offset = 0;
  let asked = 0;
  const inPlace = (...children) => rows.replaceChildren(el("tr", {}, el("td", { colspan: 4 }, ...children)));
  const load = async () => {
    remember("queue-kind", kind.value);
    const turn = ++asked;
    // Says it is loading, at once the first time and otherwise only if the answer takes a moment; then
    // why, if it takes long: a copy of the workbench that has just started may still be reading.
    const waiting = (text) => inPlace(el("div", { class: "loading", role: "status" }, el("span", { class: "spinner" }), text));
    if (turn === 1) waiting("Loading the work queue…");
    const timers = [
      setTimeout(() => waiting("Loading the work queue…"), 400),
      setTimeout(() => waiting("Still loading. After a release the workbench first reads every document in progress, which can take a few minutes. The queue will appear here by itself."), 6000),
    ];
    let result;
    try {
      result = await api(`/api/queue?${new URLSearchParams({ kind: kind.value, offset: String(offset), limit: String(PAGE) })}`);
    } catch (error) {
      if (error.message === "signed out") throw error;
      result = { ok: false, data: { message: error.message } };
    } finally {
      timers.forEach(clearTimeout);
    }
    if (turn !== asked) return; // another kind or page was asked for meanwhile
    if (!result.ok) {
      pager.replaceChildren();
      inPlace(el("p", { role: "alert", text: `The work queue could not be loaded. ${message(result)}` }),
        el("button", { class: "small", text: "Try again", on: { click: () => load() } }));
      return;
    }
    const { data } = result;
    const c = data.counts;
    // The collections' list of documents could not be checked at this start (workbench.inventory): what
    // is shown is the last checked list, never an empty queue taken for no work.
    const updating = data.inventory && data.inventory.state === "updating";
    const checked = data.inventory ? stamp(data.inventory.checked_at) : "";
    notice.replaceChildren(...(updating
      ? [el("p", { role: "status", class: "pill warn", text: data.total
        ? `The list of documents is updating: this is the last checked list${checked ? `, in use since ${checked}` : ""}.`
        : "The list of documents is updating. Work will appear here once it is checked." })]
      : checked ? [el("p", { class: "muted", text: `List of documents checked ${checked}.` })] : []));
    for (const option of kind.options) option.textContent = `${TASK_KINDS.find(([v]) => v === option.value)[1]}${option.value ? ` (${c[option.value] || 0})` : ""}`;
    rows.replaceChildren(...(data.tasks.length ? data.tasks.map((t) => {
      const claimPill = t.claim && claimsOn()
        ? el("span", { class: "pill medium", title: [t.claim.account, t.claim.expires_at].filter(Boolean).join(" · "), text: `held by ${t.claim.label} until ${formatClockUtc(t.claim.expires_at)}` })
        : null;
      return el("tr", { role: "row" },
        el("td", { role: "cell" }, pill(...TASK_PRIORITY[t.priority])),
        el("td", { role: "cell" }, taskLine(t), claimPill ? " " : null, claimPill),
        el("td", { role: "cell" }, el("a", { href: `#/doc/${encodeURIComponent(t.id)}`, text: t.title }),
          t.publication ? [" ", pill(...PUBLICATION_PILL[t.publication])] : null, outcomeLine(t.outcome)),
        el("td", { role: "cell", class: "muted", "data-label": t.since ? "Waiting since" : null, text: t.since ? ago(t.since) : "not started", title: stamp(t.since) }));
    })
      : [el("tr", { role: "row" }, el("td", { role: "cell", colspan: 4, class: "muted", text: updating ? "Updating…" : "Nothing waiting." }))]));
    const last = Math.min(data.offset + data.tasks.length, data.total);
    pager.replaceChildren(
      el("span", { class: "muted", text: data.total ? `${data.offset + 1}–${last} of ${data.total}` : "" }),
      el("button", { class: "small", text: "← Previous", disabled: data.offset === 0, on: { click: () => { offset = Math.max(0, offset - PAGE); load(); } } }),
      el("button", { class: "small", text: "Next →", disabled: last >= data.total, on: { click: () => { offset += PAGE; load(); } } }));
  };
  kind.addEventListener("input", () => { offset = 0; load(); });
  main(
    app.me.roles.includes("reviewer") && claimsOn() ? claimNextPanel() : null,
    // From dated.js. The queue still loads if that script did not.
    typeof datedDueNotice === "function" ? datedDueNotice() : null,
    typeof lapsedNotice === "function" ? lapsedNotice() : null,
    el("div", { class: "card" },
      el("div", { class: "doc-tools" }, el("h3", { text: "Work queue" }), kind),
      notice,
      summary,
      el("div", { class: "scroll-x" }, el("table", { class: "list queue", role: "table" }, el("thead", { role: "rowgroup" }, el("tr", { role: "row" }, ["Priority", "Task", "Document", "Waiting since"].map((h) => el("th", { role: "columnheader", text: h })))), rows)),
      pager),
    caseLawProgress());
  await load();
}

// How far the review of case law has come (EDT-07): read only when opened, a line for each country and
// language, and never a share of a court, since nobody has listed the decisions a court made.
function caseLawProgress() {
  const body = el("div", { role: "status" });
  const box = el("details", { class: "card case-law-progress" }, el("summary", { text: "Case law: how far the review has come" }), body);
  const columns = [["held", "Judgments held"], ["readable", "With a text to read"], ["cited", "With citations recorded"], ["waiting", "Citations to confirm"],
    ["citations", "Confirmed citations of judgments"], ["assessed", "Of these, with a finding"], ["contested", "Reviewers disagree"], ["again", "To look at again"]];
  const load = async () => {
    body.replaceChildren("Loading…");
    const result = await api("/api/case-law/progress");
    if (!result.ok) return body.replaceChildren(el("p", { role: "alert", text: `The counts could not be loaded. ${message(result)}` }), el("button", { class: "small", text: "Try again", on: { click: load } }));
    const { lines, as_of } = result.data;
    if (!lines.length) return body.replaceChildren(el("p", { class: "muted", text: "No judgments are held." }));
    body.replaceChildren(
      el("p", { class: "muted", text: `As at ${as_of}. These count the judgments held. How many each court has decided is not recorded, so they are never a share of a court. A judgment with no citations recorded may not have been checked for any.` }),
      el("div", { class: "scroll-x", role: "region", "aria-label": "Case law counts", tabindex: 0 }, el("table", { class: "list" },
        el("thead", {}, el("tr", {}, ["Country", "Language", ...columns.map(([, label]) => label)].map((h) => el("th", { scope: "col", text: h })))),
        el("tbody", {}, lines.map((line) => el("tr", {}, el("th", { scope: "row", text: line.jurisdiction || "not stated" }), el("td", { text: line.language || "not stated" }),
          columns.map(([key]) => el("td", { text: line[key] }))))))));
  };
  box.addEventListener("toggle", () => { if (box.open) load(); });
  return box;
}

// An approved item that a change of the text, of a decision or of a register has overtaken.
const lookAgain = (why) => why ? el("p", { class: "warn", text: `To look at again: ${why} Withdraw it, and propose a fresh one.` }) : null;

// --- legal events and amendment instructions (CPR-02, CPR-03) ----------------------------------------

const EVENT_STATUS = { proposed: ["medium", "proposed"], reviewed: ["ok", "reviewed"], rejected: ["warn", "rejected"] };
const INSTRUCTION_STATUS = { proposed: ["medium", "proposed"], reviewed: ["warn", "reviewed: awaiting a second editor"], second_reviewed: ["ok", "reviewed by two editors"], rejected: ["warn", "rejected"] };
const OPERATION_LABEL = { substitute: "Substitute the provision", insert: "Insert new provisions", repeal: "Repeal the provision", renumber: "Renumber the provision", amend_words: "Amend words in it" };
const spaced = (value) => String(value || "").replace(/_/g, " ");

// In the approval box: the legal status and the changes another account proposed. The approver confirms or
// rejects them in the approval pass (owner, 2026-12-10), so an approval never leaves one behind unseen.
function waitingForCheck(actId) {
  const id = encodeURIComponent(actId);
  const line = el("div");
  const say = (cls, ...words) => line.replaceChildren(el("p", { class: cls }, ...words, " ", el("a", { href: `#/doc/${id}/changes`, text: "Status and changes" })));
  Promise.all([api(`/api/documents/${id}/status`), api(`/api/documents/${id}/events`)]).then(([status, events]) => {
    if (!status.ok || !events.ok) return say("muted", "Could not tell whether a legal status or a change is waiting for your check. Look at");
    app.names = { ...(app.names || {}), ...(events.data.names || {}), ...(status.data.names || {}) };
    const others = (item) => item && item.status === "proposed" && item.author !== app.me.email;
    const { latest, choices } = status.data, changes = events.data.events.filter(others).length;
    const waiting = [
      others(latest) ? `the legal status (${(choices.find((c) => c.value === latest.legal_status) || { label: latest.legal_status }).label}, proposed by ${operatorName(latest.author)})` : "",
      changes ? plural(changes, "legal event or change", "legal events and changes") : "",
    ].filter(Boolean);
    if (waiting.length) say("notice warn", `Waiting for your check: ${waiting.join(" and ")}. Confirm or reject before you approve:`);
  }, () => say("muted", "Could not tell whether a legal status or a change is waiting for your check. Look at"));
  return line;
}

// On the document's page: what its work's events and instructions are waiting for, and where to edit them.
function editorialSummary(actId) {
  const id = encodeURIComponent(actId);
  const line = el("p", { class: "muted", text: "Loading…" });
  const tally = (items, labels) => {
    const counts = {};
    for (const item of items) counts[item.status] = (counts[item.status] || 0) + 1;
    return Object.entries(counts).map(([status, n]) => `${n} ${labels[status][1]}`).join(", ") || "none yet";
  };
  Promise.all([api(`/api/documents/${id}/events`), api(`/api/documents/${id}/instructions`)]).then(([events, instructions]) => {
    if (!events.ok || !instructions.ok) { line.textContent = ""; return; }
    line.textContent = `Legal events: ${tally(events.data.events, EVENT_STATUS)}. Amendment instructions: ${tally(instructions.data.instructions, INSTRUCTION_STATUS)}.`;
  }, () => { if(line.isConnected)line.textContent="The event and amendment counts could not be loaded. Reopen the document to retry."; });
  return el("div", { class: "card" },
    el("h3", { text: "Legal events and amendments" }),
    el("p", { class: "muted", text: "When this law and its provisions came into force, were repealed or suspended (proposed from its text, checked by you), and, for an amending law, the instructions that consolidate the law it amends." }),
    line,
    el("p", {},
      el("a", { class: "link-button", href: `#/doc/${id}/changes`, text: "Status and changes" }), " ",
      el("a", { class: "link-button", href: `#/doc/${id}/events`, text: "Legal events" }), " ",
      el("a", { class: "link-button", href: `#/doc/${id}/instructions`, text: "Amendment instructions" })));
}

// A labelled control. The label names it and the hint describes it: a hint inside the label would be read
// out as part of the control's name. A control made of several (a picker) is a named group.
let fieldCount = 0;
function field(label, control, hint) {
  const id = control.id || `field-${++fieldCount}`;
  control.id = id;
  const note = hint ? el("span", { class: "muted small", id: `${id}-hint`, text: hint }) : null;
  if (note) control.setAttribute("aria-describedby", note.id);
  if (/^(INPUT|SELECT|TEXTAREA)$/.test(control.tagName)) {
    return el("div", { class: "editor-field" }, el("label", { class: "editor-label", for: id, text: label }), control, note);
  }
  control.setAttribute("role", "group");
  control.setAttribute("aria-labelledby", `${id}-label`);
  return el("div", { class: "editor-field" }, el("span", { class: "editor-label", id: `${id}-label`, text: label }), control, note);
}
const optional = (value) => (value === "" ? null : value);

function historyList(item) {
  return el("details", { class: "editor-history" }, el("summary", { text: `History (${item.history.length})` }),
    el("ul", {}, item.history.map((h) => el("li", { text: `${stamp(h.at)} · revision ${h.revision} · ${spaced(h.status)} by ${operatorName(h.author)}${h.comment ? ` — ${h.comment}` : ""}` }))));
}

// The provisions of this law, to choose some (the affected-provision picker), with a filter.
function provisionPicker(provisions, chosen, onChange) {
  const picked = new Set(chosen);
  const filter = el("input", { type: "search", placeholder: "Filter provisions" });
  const list = el("div", { class: "picker" });
  let all = false;  // a long law's provisions beyond the first 400 are drawn on asking (owner, 2026-12-06)
  const draw = () => {
    const words = filter.value.toLowerCase();
    const shown = provisions.filter((p) => !words || `${p.locator} ${p.label} ${p.heading}`.toLowerCase().includes(words));
    const more = !all && shown.length > 400 ? el("button", { class: "small", text: `Show all ${shown.length} provisions`, on: { click: () => { all = true; draw(); } } }) : null;
    list.replaceChildren(...(all ? shown : shown.slice(0, 400)).map((p) => {
      const box = el("input", { type: "checkbox", checked: picked.has(p.locator), on: { change: () => { if (box.checked) picked.add(p.locator); else picked.delete(p.locator); onChange([...picked]); } } });
      return el("label", { class: "picker-row" }, box, el("code", { text: p.locator }), el("span", { class: "muted", text: ` ${p.label} ${p.heading}`.trimEnd() }));
    }), ...(more ? [more] : []));
  };
  filter.addEventListener("input", draw);
  draw();
  return el("div", {}, filter, list);
}

function provisionSelect(provisions, value) {
  const select = el("select", {}, el("option", { value: "", text: "—" }),
    provisions.map((p) => el("option", { value: p.locator, text: `${p.locator}${p.label || p.heading ? ` · ${[p.label, p.heading].filter(Boolean).join(" ")}` : ""}`.slice(0, 90) })));
  select.value = value || "";
  return select;
}

// After one card is saved, that card alone is drawn again from a fresh listing, so what is typed and unsaved
// in the others stays (findings 2026-11-16, item 28); the page's counts catch up on the next visit. Answers
// false when the card cannot be found again (the caller then redraws the whole view).
async function redrawCard(node, path, list, key, wanted, card, address) {
  const fresh = await api(path);
  if (!fresh.ok || location.hash !== address || !node || !node.isConnected) return location.hash !== address;
  const next = fresh.data[list].find((item) => item[key] === wanted);
  if (!next) return false;
  node.replaceWith(card(next));
  return true;
}

async function eventsView(actId) {
  const id = encodeURIComponent(actId);
  const turn = ++app.turn, address = location.hash;
  const [listing, doc] = await Promise.all([api(`/api/documents/${id}/events`), viewData(`/api/documents/${id}`)]);
  if (turn !== app.turn) return;
  if (!listing.ok) return main(el("p", { text: message(listing) }));
  const data = listing.data;
  app.names = { ...(app.names || {}), ...data.names };
  setCrumbs(el("a", { href: "#/", text: "Documents" }), el("a", { href: `#/doc/${id}`, text: doc.data.act.title }), "Legal events");
  const original = sourcePanel(actId, doc.data.pages.map((p) => p.page), doc.data.source || {}, 1);
  const canPropose = app.me.roles.includes("reviewer"), canReview = app.me.roles.includes("approver");
  const pageOf = Object.fromEntries(data.provisions.map((p) => [p.locator, p.page]));
  const cards = el("div");
  const unsaved = new Set(); // the cards with edits not yet saved
  const card = (item) => {
    const e = item ? item.event : { type: "commenced", affected_work: data.work, scope: "whole", locators: [], precision: "day", evidence: { url: data.source_url } };
    let locators = [...(e.locators || [])];
    let node = null;
    const touched = () => { unsaved.add(node); app.dirty = true; };
    const type = el("select", { on: { change: touched } }, data.types.map((t) => el("option", { value: t, text: spaced(t) })));
    type.value = e.type;
    const affected = el("input", { type: "text", value: e.affected_work || "", placeholder: "the affected law's record id", on: { input: () => { touched(); drawScope(); } } });
    const scope = el("select", { on: { change: () => { touched(); drawScope(); } } }, el("option", { value: "whole", text: "the whole law" }), el("option", { value: "explicit_nodes", text: "chosen provisions" }));
    scope.value = e.scope;
    const scopeBox = el("div");
    const typed = el("input", { type: "text", placeholder: "locators, separated by commas (sec_5, sec_6__subsec_2)", on: { input: () => { touched(); locators = typed.value.split(",").map((x) => x.trim()).filter(Boolean); } } });
    const drawScope = () => {
      if (scope.value !== "explicit_nodes") return scopeBox.replaceChildren();
      if (affected.value.trim() === data.work) return scopeBox.replaceChildren(provisionPicker(data.provisions, locators, (chosen) => { locators = chosen; touched(); }));
      typed.value = locators.join(", ");
      scopeBox.replaceChildren(field("Provisions of the affected law", typed, "Checked against its published text when the events are published"));
    };
    const from = el("input", { type: "date", value: e.date_from || "", on: { input: touched } });
    const to = el("input", { type: "date", value: e.date_to || "", on: { input: touched } });
    const precision = el("select", { on: { change: touched } }, data.precisions.map((p) => el("option", { value: p, text: p })));
    precision.value = e.precision || "unknown";
    const conditions = el("textarea", { rows: 2, value: e.conditions || "", placeholder: "A condition, when no date is known (“on a date the Minister appoints”)", on: { input: touched } });
    const evidence = e.evidence || {};
    const anchor = provisionSelect(data.provisions, evidence.locator);
    const showAnchor = el("button", { class: "small", text: "Show its page", on: { click: () => { if (pageOf[anchor.value]) original.show(pageOf[anchor.value]); } } });
    anchor.addEventListener("change", touched);
    const quote = el("textarea", { rows: 3, value: evidence.quote || "", placeholder: "The words that say so (not published)", on: { input: touched } });
    const url = el("input", { type: "url", value: evidence.url || "", on: { input: touched } });
    // The law that makes the change (asserting work). Empty means this law, as before; an amendment recorded
    // on the amended law names the amending law here, so the record no longer says the law amends itself.
    const asserting = el("input", { type: "text", value: e.asserting_work && e.asserting_work !== data.work ? e.asserting_work : "", placeholder: "empty: this law; else the amending law's record id", on: { input: () => { touched(); drawAnchor(); } } });
    const typedAnchor = el("input", { type: "text", value: evidence.locator || "", placeholder: "its provision, as a locator (sec_3)", on: { input: touched } });
    const anchorBox = el("div", { class: "editor-field" });
    const drawAnchor = () => {
      const other = asserting.value.trim() && asserting.value.trim() !== data.work;
      anchorBox.replaceChildren(el("span", { class: "editor-label", text: other ? "Evidence: the amending law's provision that says so" : "Evidence: the provision that says so" }),
        ...(other ? [typedAnchor] : [anchor, showAnchor]));
    };
    drawAnchor();
    const supersedes = el("input", { type: "text", value: e.supersedes || "", placeholder: "evt_… (optional)", on: { input: touched } });
    // What the change does to the law's words (legal-status plan, Phase 1): kept in the workbench for now.
    const ch = e.change || {};
    const effect = el("select", { on: { change: () => { touched(); if (effect.value) type.value = effect.value === "repealed" ? "repealed" : "amended"; drawInserted(); } } },
      el("option", { value: "", text: "— not a change to its words" }), (data.effects || []).map((x) => el("option", { value: x, text: spaced(x) })));
    effect.value = ch.effect || "";
    const citation = el("input", { type: "text", value: ch.asserting_citation || "", placeholder: "Finance Act, 2024", on: { input: touched } });
    const section = el("input", { type: "text", value: ch.asserting_provision || "", placeholder: "s. 3", on: { input: touched } });
    const insertedNames = el("input", { type: "text", value: (ch.inserted || []).join(", "), placeholder: "s. 41A, s. 41B", on: { input: touched } });
    const after = provisionSelect(data.provisions, ch.insert_after);
    after.addEventListener("change", touched);
    const insertedBox = el("div", { class: "editor-grid" });
    const drawInserted = () => insertedBox.replaceChildren(...(effect.value === "inserted"
      ? [field("Inserted provisions", insertedNames, "their numbers, as the amending law gives them"), field("Inserted after", after)] : []));
    drawInserted();
    // "In this text?" is answered for the text shown here, and only when this is the changed law: the
    // server keeps the answer for this document (another edition with the same words keeps its own).
    const ownText = () => (affected.value.trim() || data.work) === data.work;
    const inText = el("select", { on: { change: touched } }, (data.in_this_text || []).map((x) => el("option", { value: x, text: IN_TEXT_LABEL[x] || x })));
    inText.value = (ch.in_texts || {})[data.text_sha256] || "unknown";
    // A hint, never an answer: a copy from another version, an answer the event or the words moved past,
    // or one kept before answers were per edition.
    const known = (item && item.inclusion) || {};
    const standing = known.status === "proposed" ? " (proposed: another account reviews it before it is published)"
      : known.status === "reviewed" ? " (reviewed)" : "";
    const hint = standing + (known.suggested ? ` (${known.stale ? "answered before the change or the text was edited" : "copied from another version"}: ${IN_TEXT_LABEL[known.suggested] || known.suggested}; choose to confirm)`
      : known.legacy ? ` (answered earlier, before each edition was answered on its own: ${IN_TEXT_LABEL[known.legacy] || known.legacy}; choose to confirm)` : "");
    const changeNote = el("textarea", { rows: 2, maxlength: 1000, value: ch.note || "", placeholder: "What the boxes above cannot say (optional)", on: { input: touched } });
    const newWords = el("textarea", { rows: 5, value: ch.amending_words || "", placeholder: "The amending law's words that make this change, copied exactly", on: { input: touched } });
    const changeOf = () => {
      const names = insertedNames.value.split(",").map((x) => x.trim()).filter(Boolean);
      const given = { effect: optional(effect.value), asserting_citation: optional(citation.value.trim()), asserting_provision: optional(section.value.trim()),
        inserted: effect.value === "inserted" ? names : [], insert_after: effect.value === "inserted" ? optional(after.value) : null,
        note: optional(changeNote.value.trim()), amending_words: optional(newWords.value.trim()) };
      if (ownText()) given.in_this_text = inText.value;
      const any = given.effect || given.asserting_citation || given.asserting_provision || given.note || given.amending_words || (given.in_this_text && given.in_this_text !== "unknown") || Object.keys(ch.in_texts || {}).length;
      return any ? given : null;
    };
    const comment = el("textarea", { rows: 1, placeholder: "Note for the record (optional)" });
    const otherLaw = () => asserting.value.trim() && asserting.value.trim() !== data.work;
    // An insertion names its new provisions and the one it follows (in "change"), never a changed one.
    const inserting = () => effect.value === "inserted";
    const read = () => ({
      type: type.value, affected_work: affected.value.trim() || null,
      // An amending law named only by its citation is not this law: no asserting work, rather than this one.
      asserting_work: asserting.value.trim() || (citation.value.trim() ? null : data.work),
      scope: inserting() ? "explicit_nodes" : scope.value, locators: inserting() ? [] : scope.value === "explicit_nodes" ? locators : [],
      change: changeOf(),
      date_from: optional(from.value), date_to: optional(to.value), precision: precision.value, conditions: optional(conditions.value.trim()),
      evidence: { url: optional(url.value.trim()), locator: optional(otherLaw() ? typedAnchor.value.trim() : anchor.value), quote: optional(quote.value.trim()) }, supersedes: optional(supersedes.value.trim()),
    });
    const send = async (status) => {
      if (status === "rejected" && !confirm("Reject this event? It stays in the record and is never exported.")) return;
      const body = { expected_revision: item ? item.revision : 0, status, event: read(), comment: comment.value };
      // The answer's revision this tab showed: a save over an answer someone gave since is refused (409).
      if (item && item.inclusion) body.inclusion_revision = item.inclusion.revision;
      if (item) body.event_id = item.event_id;
      const result = await api(`/api/documents/${id}/events`, { method: "POST", body });
      if (!result.ok) return toast(message(result));
      toast(status === "reviewed" ? "Reviewed and recorded in your name" : status === "rejected" ? "Rejected" : "Saved");
      if (location.hash !== address) return;
      unsaved.delete(node);
      app.dirty = unsaved.size > 0;
      if (!(await redrawCard(node, `/api/documents/${id}/events`, "events", "event_id", result.data.event_id, card, address))) eventsView(actId);
    };
    drawScope();
    const [tone, label] = item ? EVENT_STATUS[item.status] : ["medium", "new"];
    return node = el("div", { class: `card editor-card status-${item ? item.status : "new"}` },
      el("div", { class: "editor-head" }, pill(tone, label),
        el("span", { class: "muted", text: item ? `revision ${item.revision} by ${operatorName(item.author)}, ${ago(item.at)}${item.comment ? ` — ${item.comment}` : ""}` : "not saved yet" }),
        item && item.recorded_on && item.recorded_on !== data.work ? el("span", { class: "muted", text: `recorded on ${item.recorded_on}` }) : null),
      el("div", { class: "editor-grid" },
        field("Event", type),
        field("Affected law", affected, affected.value === data.work ? "this law" : "a record id, as published"),
        field("Law that makes the change", asserting, "empty: this law"),
        field("Scope", scope),
        field("From", from), field("Until (optional)", to), field("Precision of the date", precision)),
      scopeBox,
      field("Condition", conditions),
      field("Address of the text that says so", url),
      el("div", { class: "editor-grid" }, anchorBox, field("Corrects a published event", supersedes)),
      field("The words that say so", quote),
      el("div", { class: "editor-subhead", text: "What it does to the words of the law" }),
      el("div", { class: "editor-grid" },
        field("Kind of change", effect),
        field("Amending law, as cited", citation, "needed when the workbench does not hold it"),
        field("Its section", section),
        ownText() ? field("In this text?", inText, `does the text shown here include this change${hint}`) : null),
      insertedBox,
      field("Amending words", newWords, "published under this law and read by Ask: exactly as the official text prints them"),
      field("Note on the change", changeNote),
      comment,
      el("p", { class: "editor-actions" },
        canPropose ? el("button", { text: item ? "Save as proposed" : "Save the proposal", on: { click: () => send("proposed") } }) : null,
        canReview ? el("button", { class: "primary", text: "Mark reviewed", title: "Records you as its reviewer, now", on: { click: () => send("reviewed") } }) : null,
        canReview && item && item.status !== "rejected" ? el("button", { class: "danger", text: "Reject", on: { click: () => send("rejected") } }) : null,
        !canReview ? el("span", { class: "muted", text: "Marking an event reviewed needs the approver role. " + GIVES_ROLES }) : null),
      item ? el("a", { id: item.event_id, class: "anchor" }) : null,
      item ? historyList(item) : null);
  };
  cards.replaceChildren(...data.events.map(card));
  const propose = async () => {
    const result = await api(`/api/documents/${id}/events/proposals`, { method: "POST" });
    if (!result.ok) return toast(message(result));
    toast(result.data.added.length ? `${result.data.added.length} proposal${result.data.added.length === 1 ? "" : "s"} recorded from the text` : "No new proposals in the text");
    if (location.hash === address) eventsView(actId);
  };
  const reviewed = data.events.filter((e) => e.status === "reviewed").length;
  main(el("div", { class: "details-layout" },
    el("div", {},
      el("div", { class: "card" },
        el("h2", { text: "Legal events" }),
        el("p", { class: "muted", text: "When this law, or provisions of it, came into force, were repealed, suspended or revived. Proposals are read from the text's commencement and repeal provisions; check each against the original beside it, complete it, and mark it reviewed, or reject it. Only reviewed events are exported for publishing." }),
        el("p", {},
          canPropose ? el("button", { class: "primary", text: "Propose from the text", on: { click: propose } }) : null, " ",
          canPropose ? el("button", { text: "+ Add an event", on: { click: () => cards.prepend(card(null)) } }) : null, " ",
          el("a", { class: "link-button", href: `#/doc/${id}/changes`, text: "Status and changes" }), " ",
          el("a", { href: `/api/documents/${id}/events/export`, text: `Export the ${reviewed} reviewed event${reviewed === 1 ? "" : "s"} (JSON, for the publishing step)` }))),
      cards,
      data.events.length ? null : el("p", { class: "muted", text: "No events recorded for this law yet." })),
    original.panel));
}

const IN_TEXT_LABEL = { yes: "yes, included", no: "no, not included", partly: "partly", unknown: "not checked" };
const FORCE_TYPES = ["commenced", "amended", "repealed", "suspended", "revived", "expired", "declared_invalid", "disapplied"];

// "Changes to this law" (legal-status plan, Phase 1, 2026-12-06): every change made to this law, from any
// law, in one table, grouped by the law that makes it, the legislation.gov.uk pattern; and a form to enter
// the many changes one amending law makes, once for the law and once per section. Each row is a legal event,
// edited on the Legal events page; agents propose, approvers review.
async function lawChangesView(actId) {
  const id = encodeURIComponent(actId);
  const turn = ++app.turn, address = location.hash;
  const [listing, doc] = await Promise.all([api(`/api/documents/${id}/events`), viewData(`/api/documents/${id}`)]);
  if (turn !== app.turn) return;
  if (!listing.ok) return main(el("p", { text: message(listing) }));
  const data = listing.data;
  app.names = { ...(app.names || {}), ...data.names };
  setCrumbs(el("a", { href: "#/", text: "Documents" }), el("a", { href: `#/doc/${id}`, text: doc.data.act.title }), "Status and changes");
  const original = sourcePanel(actId, doc.data.pages.map((p) => p.page), doc.data.source || {}, 1);
  const canPropose = app.me.roles.includes("reviewer");
  const isApprover = app.me.roles.includes("approver");
  const act = doc.data.act;
  // What the record is, as its Details have it: a judgment is published as decided, and a gazette issue, a
  // compilation (laws taken from their own copies) or a press release (evidence, never law) has no status or
  // changes of its own; guidance or a policy can still be withdrawn. The catalogue's type is the fallback
  // for a document whose family is not known.
  const family = doc.data.family || (["judgment", "ruling"].includes(act.type) ? "judgment" : null);
  const kind = doc.data.document_type || act.type;
  const judgment = family === "judgment";
  const notLaw = family === "gazette" || (family === "official_document" && ["compilation", "press_release"].includes(kind));
  const noStatus = judgment || notLaw;
  // Each language version is its own text: "In this text?" is answered for the one open here.
  const versions = Object.entries(act.versions || {});
  const switcher = versions.length > 1 ? el("p", { class: "toolbar-line" }, el("span", { class: "muted", text: "Text: " }),
    ...versions.map(([language, other]) => other === actId
      ? el("strong", { text: ` ${language} ` })
      : el("a", { href: `#/doc/${encodeURIComponent(other)}/changes`, text: ` ${language} ` }))) : null;
  const own = Object.fromEntries(data.provisions.map((p) => [p.locator, p]));
  // A provision as a reader cites it: "1. Objectives of the Act", or a part of one as "s. 1(a)".
  const label = new Proxy({}, { get: (_, locator) => {
    const p = own[locator];
    if (!p) return locator;
    const [top, ...rest] = String(locator).split("__");
    if (!rest.length) return [p.label, p.heading].filter(Boolean).join(" ") || locator;
    const number = ((own[top] || {}).label || "").replace(/\.$/, "");
    return number ? `s. ${number}${p.label || ""}` : `${p.label || ""} of ${top}`;
  } });
  const changes = data.events.filter((e) => e.event.affected_work === data.work && (e.event.change || FORCE_TYPES.includes(e.event.type)));
  const lawOf = (e) => {
    const c = e.event.change || {};
    return c.asserting_citation || (e.event.asserting_work && e.event.asserting_work !== data.work ? e.event.asserting_work : "Not named yet");
  };
  const whereOf = (e) => {
    const c = e.event.change || {};
    if (c.effect === "inserted") return `${(c.inserted || []).join(", ")} (after ${label[c.insert_after] || c.insert_after || "?"})`;
    return e.event.scope === "whole" ? "the whole law" : (e.event.locators || []).map((x) => label[x] || x).join(", ");
  };
  const inTextOf = (e) => {
    const c = e.event.change || {};
    if (!e.event.change) return "—";
    return IN_TEXT_LABEL[(c.in_texts || {})[data.text_sha256] || "unknown"];
  };
  // An approver reviews or rejects a proposal here, unchanged, as on Legal events; editing stays there.
  const decide = async (e, status) => {
    if (status === "rejected" && !confirm("Reject this change? It stays in the record and is never published.")) return;
    const result = await api(`/api/documents/${id}/events`, { method: "POST", body: { event_id: e.event_id, expected_revision: e.revision, status, event: e.event, comment: "",
      ...(e.inclusion ? { inclusion_revision: e.inclusion.revision } : {}) } });
    if (!result.ok) return toast(message(result));
    toast(status === "reviewed" ? "Reviewed and recorded in your name" : "Rejected");
    if (location.hash === address) lawChangesView(actId);
  };
  const rowActions = (e) => {
    const open = el("a", { href: `#/doc/${id}/events`, text: "Open", title: "Edit it on the Legal events page" });
    const mine = app.me && e.author === app.me.email;
    if (!isApprover || e.status !== "proposed" || mine || e.recorded_on !== data.work) return [open];
    // A change with no address can't be reviewed until one is given (on Legal events).
    if (!(e.event.evidence || {}).url) return [el("span", { class: "muted small", text: "No address yet: add it on Legal events " }), open];
    return [el("button", { class: "small primary", text: "Review", title: "Records you as its reviewer, now, exactly as proposed", on: { click: () => decide(e, "reviewed") } }), " ",
      el("button", { class: "small danger", text: "Reject", on: { click: () => decide(e, "rejected") } }), " ", open];
  };
  const filter = el("input", { type: "search", "aria-label": "Filter by section, law or change", placeholder: "Filter by section, law or change" });
  const stateFilter = el("select", { "aria-label": "State" }, el("option", { value: "", text: "Every state" }), Object.keys(EVENT_STATUS).map((s) => el("option", { value: s, text: s })));
  const table = el("div", { class: "changes-box" });
  const draw = () => {
    const words = filter.value.toLowerCase();
    const shown = changes.filter((e) => (!stateFilter.value || e.status === stateFilter.value)
      && (!words || `${whereOf(e)} ${lawOf(e)} ${(e.event.change || {}).effect || e.event.type}`.toLowerCase().includes(words)));
    const groups = {};
    for (const e of shown) (groups[lawOf(e)] ||= []).push(e);
    table.replaceChildren(...(shown.length ? Object.entries(groups).map(([law, rows]) => el("div", { class: "changes-group" },
      el("h3", { text: `${law} · ${rows.length} change${rows.length === 1 ? "" : "s"}` }),
      el("table", { class: "changes" },
        el("thead", {}, el("tr", {}, ["Provision", "Change", "By its section", "From", "In this text?", "State", ""].map((h) => el("th", { text: h })))),
        el("tbody", {}, rows.map((e) => {
          const c = e.event.change || {};
          const [tone, word] = EVENT_STATUS[e.status] || ["medium", e.status];
          return el("tr", {},
            el("td", { text: whereOf(e) }),
            el("td", { "data-label": "Change" }, spaced(c.effect || e.event.type),
              c.amending_words ? el("details", { class: "amending-words" }, el("summary", { text: "Amending words" }), el("div", { text: c.amending_words })) : null),
            el("td", { "data-label": "By its section", text: c.asserting_provision || (e.event.evidence || {}).locator || "—" }),
            el("td", { "data-label": "From", text: e.event.date_from || (e.event.conditions ? "on a condition" : "—") }),
            el("td", { "data-label": "In this text?", text: inTextOf(e) }),
            el("td", { "data-label": "State" }, pill(tone, word)),
            el("td", {}, ...rowActions(e)));
        }))))) : [el("p", { class: "muted", text: changes.length ? "No change matches." : "No changes are recorded for this law yet." })]));
  };
  filter.addEventListener("input", draw);
  stateFilter.addEventListener("change", draw);
  draw();
  const hasChanges = changes.some((e) => e.status === "reviewed");
  main(el("div", { class: "details-layout" },
    el("div", {},
      el("div", { class: "card" },
        el("h2", { text: "Status and changes" }),
        switcher,
        el("p", { class: "toolbar-line" }, el("a", { class: "link-button", href: `#/doc/${id}/details`, text: "Details" }), " ",
          el("a", { class: "link-button", href: `#/doc/${id}`, text: "Document" }), " ",
          noStatus ? null : el("a", { class: "link-button", href: `#/doc/${id}/dated`, text: "Wording by date" }))),
      el("div", { class: "card" },
        el("h3", { text: noStatus ? "Status" : "Is it in force?" }),
        judgment
          ? el("p", { class: "muted", text: "A judgment is published as decided: its status is not researched and later laws make no changes to it." })
          : notLaw
            ? el("p", { class: "muted", text: family === "gazette"
              ? "A gazette issue is not a law: its status is not researched. The laws it prints have their own status, on their own records."
              : kind === "compilation"
                ? "A compilation is not published as one text: the laws it binds together have their own status, on their own records."
                : "A press release is evidence, not law: its status is not researched. Cite it on the status of the law it announces." })
            : statusPanel(actId, null, canPropose, hasChanges)),
      noStatus ? null : el("div", { class: "card" },
        el("h3", { text: "Changes to this law" }),
        el("p", { class: "muted", text: "Every change later laws make to this one: which provisions, what kind of change, by which law and section, from when, and whether the text shown already includes it. Enter the changes one amending law makes together below. Agents propose; an approver reviews each, here or on the Legal events page, where changes are edited. Reviewed changes are published every night: readers and AI assistants are told of each one beside the words it changes." }),
        el("p", { class: "toolbar-line" }, filter, " ", stateFilter, " ", el("a", { class: "link-button", href: `#/doc/${id}/events`, text: "Legal events" }))),
      noStatus ? null : el("div", { class: "card" }, table),
      canPropose && !noStatus ? batchForm(data, id, () => { if (location.hash === address) lawChangesView(actId); }) : null),
    original.panel));
}

// Pasted change rows, one per line, columns split by tabs (from a spreadsheet) or by " | ": change,
// provisions of this law, its section, its locator, the words that say so, note, amending words. An inserted provision's column
// reads "s. 41A after sec_41". A first line naming the columns is skipped. Nothing is added unless
// every line reads: the errors name each line that doesn't.
function readPastedRows(text, effects, locators) {
  const known = new Set(locators);
  const effectOf = (cell) => {
    const wanted = cell.trim().toLowerCase().replace(/\s+/g, "_");
    return effects.find((x) => x === wanted) || null;
  };
  const rows = [], errors = [];
  text.split(/\r?\n/).forEach((raw, index) => {
    if (!raw.trim()) return;
    const cells = (raw.includes("\t") ? raw.split("\t") : raw.split(" | ")).map((c) => c.trim());
    if (index === 0 && cells[0].toLowerCase() === "change") return;
    const line = `Line ${index + 1}`;
    const effect = effectOf(cells[0] || "");
    if (!effect) return errors.push(`${line}: "${cells[0]}" is not a change (${effects.map(spaced).join(", ")})`);
    const [, place = "", section = "", sectionAt = "", quote = "", note = "", words = ""] = cells;
    if (!place) return errors.push(`${line}: no provision of this law`);
    if (cells.length > 7) return errors.push(`${line}: ${cells.length} columns, at most 7`);
    const row = { effect, section, sectionAt, quote, note, words };
    if (effect === "inserted") {
      const split = place.match(/^(.*?)\s+after\s+(\S+)$/i);
      if (!split) return errors.push(`${line}: an inserted provision reads "s. 41A after sec_41"`);
      if (!known.has(split[2])) return errors.push(`${line}: "${split[2]}" is not a provision of this law`);
      row.names = split[1];
      row.after = split[2];
    } else {
      const unknown = place.toLowerCase() === "whole" ? [] : place.split(",").map((x) => x.trim()).filter((x) => x && !known.has(x));
      if (unknown.length) return errors.push(`${line}: ${unknown.map((x) => `"${x}"`).join(", ")} not a provision of this law`);
      row.where = place;
    }
    rows.push(row);
  });
  return { rows, errors };
}

// The changes one amending law makes, entered together: the law, date, evidence and "in this text?" once,
// then a row per change. Every row is checked by the server before any is saved.
function batchForm(data, id, done) {
  const lawId = el("input", { type: "text", placeholder: "record id, if the workbench holds it (ng-finance-act-2024)" });
  const citation = el("input", { type: "text", placeholder: "Finance Act, 2024" });
  const from = el("input", { type: "date" });
  const precision = el("select", {}, data.precisions.map((p) => el("option", { value: p, text: p })));
  precision.value = "day";
  const conditions = el("textarea", { rows: 1, placeholder: "A condition, when no date is known (optional)" });
  const url = el("input", { type: "url", placeholder: "https://… the amending law's text" });
  const inText = el("select", {}, data.in_this_text.map((x) => el("option", { value: x, text: IN_TEXT_LABEL[x] || x })));
  inText.value = "no";
  // The same answer for the law's other language versions (pilot, 2026-12-09): off unless asked for, since
  // one version may show a change another does not. Each answer is still kept against its own text.
  const others = data.other_versions || [];
  const allVersions = el("input", { type: "checkbox" });
  const allVersionsBox = others.length ? el("label", { class: "muted small" }, allVersions,
    ` Give this answer for the other language version${others.length === 1 ? "" : "s"} too (${others.join(", ")})`) : null;
  // The amending law's own sections, when the workbench holds it: each row may name the one that makes
  // its change, so assistants can be sent to the new words (legal-status plan, Phase 2B).
  const amendingList = el("datalist", { id: "amending-provisions" });
  let amendingFor = "";
  lawId.addEventListener("change", async () => {
    const wanted = lawId.value.trim();
    if (wanted === amendingFor) return;
    amendingFor = wanted;
    amendingList.replaceChildren();
    if (!wanted) return;
    // A work's id names no document of its own when it has several language versions
    // (rw-law-001-2024 → rw-law-001-2024-en): one of its documents, in this text's language if it has one;
    // else the id is a document's own.
    const listing = await api(`/api/documents?q=${encodeURIComponent(wanted)}&limit=20`);
    const docs = listing.ok ? listing.data.documents.filter((d) => d.id === wanted || d.id.startsWith(`${wanted}-`)) : [];
    const here = (data.text_language || "").toLowerCase();
    const pick = docs.find((d) => d.id === wanted) || docs.find((d) => (d.language || "") === here) || docs[0];
    if (!pick) return;
    const found = await api(`/api/documents/${encodeURIComponent(pick.id)}/events`);
    if (!found.ok || lawId.value.trim() !== wanted) return;
    amendingList.replaceChildren(...found.data.provisions.map((p) => el("option", { value: p.locator, text: [p.label, p.heading].filter(Boolean).join(" ") })));
  });
  const rowsBox = el("div", { class: "batch-rows" });
  const rows = [];
  const addRow = (given = {}) => {
    const effect = el("select", {}, data.effects.map((x) => el("option", { value: x, text: spaced(x) })));
    const where = el("input", { type: "text", placeholder: "sec_5, sec_6__subsec_2, or: whole", list: "changes-provisions" });
    const names = el("input", { type: "text", placeholder: "s. 41A" });
    const after = provisionSelect(data.provisions, "");
    const section = el("input", { type: "text", placeholder: "s. 3" });
    const sectionAt = el("input", { type: "text", placeholder: "its locator (sec_3), if held", list: "amending-provisions" });
    const quote = el("input", { type: "text", placeholder: "the words that say so (optional, not published)" });
    const note = el("input", { type: "text", placeholder: "note (optional)" });
    const words = el("textarea", { rows: 5, class: "batch-words", placeholder: "Amending words, copied exactly (published under this law)" });
    const target = el("div", { class: "batch-target" });
    if (given.effect) effect.value = given.effect;
    for (const [box, name] of [[effect, "Change"], [where, "Provisions changed"], [names, "Provisions inserted"], [after, "Inserted after"],
      [section, "The amending law's section"], [sectionAt, "That section's locator"], [quote, "The words that say so"], [note, "Note"], [words, "Amending words"]]) box.setAttribute("aria-label", name);
    for (const [box, value] of [[where, given.where], [names, given.names], [after, given.after], [section, given.section], [sectionAt, given.sectionAt], [quote, given.quote], [note, given.note], [words, given.words]]) {
      if (value) box.value = value;
    }
    const drawTarget = () => target.replaceChildren(...(effect.value === "inserted" ? [names, el("span", { class: "muted small", text: "after" }), after] : [where]));
    effect.addEventListener("change", drawTarget);
    drawTarget();
    const row = { effect, where, names, after, section, sectionAt, quote, note, words };
    const line = el("div", { class: "batch-row" }, effect, target, el("div", { class: "batch-target" }, section, sectionAt), quote, note,
      el("button", { class: "small", text: "Remove", on: { click: () => { rows.splice(rows.indexOf(row), 1); line.remove(); count(); } } }), words);
    rows.push(row);
    rowsBox.append(line);
    count();
  };
  const send = el("button", { class: "primary" });
  const count = () => { send.textContent = `Propose ${rows.length} change${rows.length === 1 ? "" : "s"}`; };
  send.addEventListener("click", async () => {
    if (!citation.value.trim() && !lawId.value.trim()) return toast("Name the amending law");
    if (!url.value.trim()) return toast("Give the address of the amending law's text: each change is checked against it");
    const body = {
      amending: { work: optional(lawId.value.trim()), citation: optional(citation.value.trim()) },
      date_from: optional(from.value), precision: from.value ? precision.value : "unknown", conditions: optional(conditions.value.trim()),
      evidence: { url: optional(url.value.trim()) }, in_this_text: inText.value,
      in_this_text_all_versions: allVersions.checked,
      rows: rows.map((r) => ({
        effect: r.effect.value,
        whole: r.effect.value !== "inserted" && r.where.value.trim().toLowerCase() === "whole",
        provisions: r.effect.value === "inserted" || r.where.value.trim().toLowerCase() === "whole" ? [] : r.where.value.split(",").map((x) => x.trim()).filter(Boolean),
        inserted: r.effect.value === "inserted" ? r.names.value.split(",").map((x) => x.trim()).filter(Boolean) : [],
        insert_after: r.effect.value === "inserted" ? optional(r.after.value) : null,
        asserting_provision: optional(r.section.value.trim()), evidence_locator: optional(r.sectionAt.value.trim()),
        quote: optional(r.quote.value.trim()), note: optional(r.note.value.trim()), amending_words: optional(r.words.value.trim()),
      })),
    };
    const result = await api(`/api/documents/${id}/changes/batch`, { method: "POST", body });
    if (!result.ok) return toast(message(result));
    toast(`${result.data.added.length} change${result.data.added.length === 1 ? "" : "s"} proposed`);
    done();
  });
  addRow();
  // Many rows at once: pasted, read, and added as ordinary rows to check on screen before proposing.
  const pasted = el("textarea", { rows: 4, placeholder: "words amended\tsec_5__subsec_2\ts. 3\tsec_3\t\"bank\" for \"institution\"\nrepealed\tsec_9\ts. 4\ninserted\ts. 41A after sec_41\ts. 6" });
  const paste = el("details", { class: "batch-paste" },
    el("summary", { text: "Paste rows" }),
    el("p", { class: "muted small", text: "One change per line; columns separated by tabs (from a spreadsheet) or \" | \": change, provisions of this law, its section, its locator, the words that say so, note, amending words. An inserted provision: \"s. 41A after sec_41\". The rows are added below: check each one there before proposing." }),
    pasted,
    el("p", { class: "editor-actions" }, el("button", { text: "Add these rows", on: { click: () => {
      const { rows: read, errors } = readPastedRows(pasted.value, data.effects, data.provisions.map((p) => p.locator));
      if (errors.length) return toast(errors.slice(0, 3).join("; ") + (errors.length > 3 ? `; and ${errors.length - 3} more` : ""));
      if (!read.length) return toast("Nothing to add");
      const blank = rows.length === 1 && !["where", "names", "section", "sectionAt", "quote", "note", "words"].some((k) => rows[0][k].value.trim());
      if (blank) { rows.length = 0; rowsBox.replaceChildren(); }
      read.forEach((r) => addRow(r));
      pasted.value = "";
      toast(`${read.length} row${read.length === 1 ? "" : "s"} added: check them before proposing`);
    } } })));
  return el("div", { class: "card" },
    el("h3", { text: "Add the changes one amending law makes" }),
    el("datalist", { id: "changes-provisions" }, data.provisions.map((p) => el("option", { value: p.locator, text: [p.label, p.heading].filter(Boolean).join(" ") }))),
    amendingList,
    el("div", { class: "editor-grid" },
      field("Amending law, as cited", citation), field("Its record id (optional)", lawId),
      field("In force from", from), field("Precision of the date", precision)),
    field("Condition", conditions),
    el("div", { class: "editor-grid" }, field("Address of the amending law's text (needed)", url), field("In this text?", inText, "does the text shown include these changes")),
    allVersionsBox,
    el("div", { class: "batch-box" }, el("div", { class: "batch-row batch-head" }, ["Change", "Provisions of this law", "Its section", "Words that say so", "Note", ""].map((h) => el("span", { class: "editor-label", text: h })))),
    // A change is what the later law does to this law's words; there is no "superseded" change (owner
    // pilot, 2026-12-09): whatever ends the whole law is one "repealed" row on "whole", and the status
    // panel above says whether the law is Repealed or Superseded.
    el("p", { class: "muted small", text: "A later law that ends this whole law (repeals it, replaces it, or says it ceases to have effect): one row, “repealed” on “whole”. Whether the law is Repealed or Superseded is said in “Is it in force?” above." }),
    rowsBox,
    paste,
    el("p", { class: "editor-actions" }, el("button", { text: "+ Another change", on: { click: () => addRow() } }), " ", send));
}

async function instructionsView(actId) {
  const id = encodeURIComponent(actId);
  const turn = ++app.turn, address = location.hash;
  const [listing, doc] = await Promise.all([api(`/api/documents/${id}/instructions`), viewData(`/api/documents/${id}`)]);
  if (turn !== app.turn) return;
  if (!listing.ok) return main(el("p", { text: message(listing) }));
  const data = listing.data;
  app.names = { ...(app.names || {}), ...data.names };
  setCrumbs(el("a", { href: "#/", text: "Documents" }), el("a", { href: `#/doc/${id}`, text: doc.data.act.title }), "Amendment instructions");
  const original = sourcePanel(actId, doc.data.pages.map((p) => p.page), doc.data.source || {}, 1);
  const isReviewer = app.me.roles.includes("reviewer"), isApprover = app.me.roles.includes("approver");
  const pageOf = Object.fromEntries(data.provisions.map((p) => [p.locator, p.page]));
  const cards = el("div");
  const unsaved = new Set(); // the cards with edits not yet saved
  const card = (item) => {
    const i = item ? item.instruction : { operation: "amend_words", occurrences: 1, amending: {} };
    let node = null;
    const touched = () => { unsaved.add(node); app.dirty = true; };
    const target = el("input", { type: "text", value: item ? item.target_work : "", placeholder: "the amended law's record id", on: { input: touched } });
    const operation = el("select", { on: { change: () => { touched(); show(); } } }, Object.entries(OPERATION_LABEL).map(([value, text]) => el("option", { value, text })));
    operation.value = i.operation;
    const locator = el("input", { type: "text", value: i.target || "", placeholder: "sec_5, sec_5__subsec_2", on: { input: touched } });
    const effective = el("input", { type: "date", value: i.effective_date || "", on: { input: touched } });
    const position = el("select", { on: { change: touched } }, el("option", { value: "after", text: "after it" }), el("option", { value: "before", text: "before it" }));
    position.value = i.position || "after";
    // New text: one paragraph per line; units the editor has not touched are kept as they were.
    const units = i.units || [];
    const initial = units.map((u) => [u.marker, u.text].filter(Boolean).join(" ")).join("\n");
    const firstNote = (units[0] && units[0].notes && units[0].notes[0]) || "";
    const text = el("textarea", { rows: 4, value: initial, placeholder: "The new text, one paragraph per line (“5A. A loan may be deferred.”)", on: { input: touched } });
    const note = el("input", { type: "text", value: firstNote, placeholder: "Margin note of the first paragraph (optional)", on: { input: touched } });
    const remove = el("textarea", { rows: 3, value: i.words_delete || "", on: { input: touched } });
    const add = el("textarea", { rows: 3, value: i.words_insert || "", on: { input: touched } });
    const times = el("input", { type: "number", min: "1", max: "100", value: String(i.occurrences || 1), on: { input: touched } });
    const labelFrom = el("input", { type: "text", value: i.label_from || "", placeholder: "5.", on: { input: touched } });
    const labelTo = el("input", { type: "text", value: i.label_to || "", placeholder: "6.", on: { input: touched } });
    const amending = i.amending || {};
    const anchor = provisionSelect(data.provisions, amending.locator);
    anchor.addEventListener("change", touched);
    const citation = el("input", { type: "text", value: amending.citation || "", placeholder: "Example (Amendment) Act, 2024, s. 1", on: { input: touched } });
    const comment = el("textarea", { rows: 1, placeholder: "Note for the record (optional)" });
    const newText = el("div", { class: "editor-grid wide" }, field("New text", text), field("Margin note", note));
    const words = el("div", {}, el("div", { class: "editor-grid wide-pair" }, field("Words to delete", remove), field("Words to insert (empty: delete only)", add)), el("div", { class: "editor-grid" }, field("Times they occur", times)));
    const numbers = el("div", { class: "editor-grid" }, field("Number from", labelFrom), field("Number to", labelTo));
    const where = field("Insert", position);
    const show = () => {
      const op = operation.value;
      newText.hidden = !["substitute", "insert"].includes(op); where.hidden = op !== "insert";
      words.hidden = op !== "amend_words"; numbers.hidden = op !== "renumber";
    };
    const read = () => {
      const op = operation.value;
      let built = [];
      if (["substitute", "insert"].includes(op)) {
        built = text.value === initial && note.value === firstNote ? units
          : text.value.split("\n").map((line) => line.trim()).filter(Boolean).map((line) => ({ kind: "paragraph", text: line }));
        if (built !== units && note.value.trim() && built[0]) built[0].notes = [note.value.trim()];
      }
      return {
        operation: op, target: locator.value.trim(), effective_date: optional(effective.value), units: built,
        position: op === "insert" ? position.value : null,
        words_delete: op === "amend_words" ? optional(remove.value) : null, words_insert: op === "amend_words" ? add.value : "",
        occurrences: op === "amend_words" ? Number(times.value || 1) : 1,
        label_from: op === "renumber" ? optional(labelFrom.value.trim()) : null, label_to: op === "renumber" ? optional(labelTo.value.trim()) : null,
        amending: { locator: anchor.value, citation: citation.value.trim() },
      };
    };
    const send = async (status) => {
      if (status === "rejected" && !confirm("Reject this instruction? It stays in the record and is never exported.")) return;
      const body = { expected_revision: item ? item.revision : 0, status, target_work: target.value.trim(), instruction: read(), comment: comment.value };
      if (item) body.instruction_id = item.instruction_id;
      const result = await api(`/api/documents/${id}/instructions`, { method: "POST", body });
      if (!result.ok) return toast(message(result));
      toast(status === "second_reviewed" ? "Second review recorded: it now exports" : status === "reviewed" ? "Reviewed: another editor confirms it next" : status === "rejected" ? "Rejected" : "Saved");
      if (location.hash !== address) return;
      unsaved.delete(node);
      app.dirty = unsaved.size > 0;
      if (!(await redrawCard(node, `/api/documents/${id}/instructions`, "instructions", "instruction_id", result.data.instruction_id, card, address))) instructionsView(actId);
    };
    show();
    // The second review confirms the instruction exactly as the first editor saved it (EDT-04).
    const second = item && item.status === "reviewed" && isApprover;
    const mine = item && item.author === app.me.email;
    const [tone, label] = item ? INSTRUCTION_STATUS[item.status] : ["medium", "new"];
    const held = item && data.targets[item.target_work];
    return node = el("div", { class: `card editor-card status-${item ? item.status : "new"}` },
      el("div", { class: "editor-head" }, pill(tone, label),
        el("span", { class: "muted", text: item ? `revision ${item.revision} by ${operatorName(item.author)}, ${ago(item.at)}${item.comment ? ` — ${item.comment}` : ""}` : "not saved yet" }),
        held ? el("a", { href: `#/doc/${encodeURIComponent(held)}`, text: "Open the amended law" }) : null),
      el("div", { class: "editor-grid" },
        field("Amended law", target, "its record id"),
        field("Operation", operation),
        field("Target provision", locator, "its locator in the amended law, as it stands when this applies"),
        field("In force from", effective)),
      where, newText, words, numbers,
      el("div", { class: "editor-grid" },
        el("div", { class: "editor-field" }, el("span", { class: "editor-label", text: "Amending provision (in this law)" }), anchor,
          el("button", { class: "small", text: "Show its page", on: { click: () => { if (pageOf[anchor.value]) original.show(pageOf[anchor.value]); } } })),
        field("Its citation", citation)),
      comment,
      el("p", { class: "editor-actions" },
        isReviewer ? el("button", { text: item ? "Save as proposed" : "Save the proposal", on: { click: () => send("proposed") } }) : null,
        isReviewer ? el("button", { class: second ? "" : "primary", text: "Save as reviewed", title: "Your review; a second editor confirms it", on: { click: () => send("reviewed") } }) : null,
        second ? el("button", { class: "primary", text: "Confirm: second review", disabled: mine, title: mine ? "You reviewed it: another editor gives the second review" : "Confirms it exactly as reviewed", on: { click: () => send("second_reviewed") } }) : null,
        isApprover && item && item.status !== "rejected" ? el("button", { class: "danger", text: "Reject", on: { click: () => send("rejected") } }) : null),
      item ? historyList(item) : null);
  };
  cards.replaceChildren(...data.instructions.map(card));
  const exports = Object.keys(data.targets).map((work) => el("li", {},
    el("a", { href: `/api/instructions/export?${new URLSearchParams({ target: work })}`, text: `Instructions amending ${work} (JSON)` })));
  main(el("div", { class: "details-layout" },
    el("div", {},
      el("div", { class: "card" },
        el("h2", { text: "Amendment instructions" }),
        el("p", { class: "muted", text: "For an amending law: what each of its provisions does to the law it amends, read from its text. An editor reviews each instruction; a second editor confirms it unchanged. Only then is it exported to build an unofficial consolidation of the amended law (with every law that amends it)." }),
        isReviewer ? el("p", {}, el("button", { class: "primary", text: "+ Add an instruction", on: { click: () => cards.prepend(card(null)) } })) : null,
        exports.length ? el("ul", {}, exports) : null),
      cards,
      data.instructions.length ? null : el("p", { class: "muted", text: "No instructions recorded from this law yet." })),
    original.panel));
}

// --- a judgment's citations (EDT-01) -----------------------------------

const CITATION_STATUS = { proposed: ["medium", "proposed"], confirmed: ["ok", "confirmed"], rejected: ["warn", "rejected"], withdrawn: ["warn", "withdrawn"] };

// On a judgment's page: how many of its citations wait for review, and where to review them.
function citationsSummary(actId) {
  const id = encodeURIComponent(actId);
  const line = el("p", { class: "muted", text: "Loading…" });
  api(`/api/documents/${id}/citations`).then((listing) => {
    if (!listing.ok) { line.textContent = ""; return; }
    const counts = {};
    for (const c of listing.data.citations) counts[c.status] = (counts[c.status] || 0) + 1;
    line.textContent = `Citations: ${Object.entries(counts).map(([status, n]) => `${n} ${CITATION_STATUS[status][1]}`).join(", ") || "none yet"}.`;
  });
  return el("div", { class: "card" },
    el("h3", { text: "Citations" }),
    el("p", { class: "muted", text: "The provisions and judgments this judgment's paragraphs cite (proposed from its published text, confirmed by you)." }),
    line,
    el("p", {}, el("a", { class: "link-button", href: `#/doc/${id}/citations`, text: "Citations" })));
}

async function citationsView(actId) {
  const id = encodeURIComponent(actId);
  const turn = ++app.turn, address = location.hash;
  const [listing, doc] = await Promise.all([api(`/api/documents/${id}/citations`), viewData(`/api/documents/${id}`)]);
  if (turn !== app.turn) return;
  if (!listing.ok) return main(el("p", { text: message(listing) }));
  const data = listing.data;
  app.names = { ...(app.names || {}), ...data.names };
  setCrumbs(el("a", { href: "#/", text: "Documents" }), el("a", { href: `#/doc/${id}`, text: doc.data.act.title }), "Citations");
  const original = sourcePanel(actId, doc.data.pages.map((p) => p.page), doc.data.source || {}, 1);
  const canImport = app.me.roles.includes("reviewer"), canReview = app.me.roles.includes("approver");
  const paragraphOf = Object.fromEntries(data.paragraphs.map((p) => [p.locator, p]));
  const card = (item) => {
    const c = item.citation;
    let node = null;
    const again = async () => {
      if (location.hash !== address) return;
      if (!(await redrawCard(node, `/api/documents/${id}/citations`, "citations", "citation_id", item.citation_id, card, address))) citationsView(actId);
    };
    const paragraph = paragraphOf[c.citing_locator] || {};
    const role = el("input", { type: "text", placeholder: "such as owner or Nigerian advocate" });
    const comment = el("textarea", { rows: 1, placeholder: "Note for the record (optional)" });
    const decide = async (status) => {
      if (status === "rejected" && !confirm("Reject this citation? It stays in the record and is never exported.")) return;
      if (status === "withdrawn" && !confirm("Withdraw this citation? Publishing then takes it out of public view.")) return;
      const body = { citation_id: item.citation_id, expected_revision: item.revision, status, reviewer_role: role.value, comment: comment.value };
      const result = await api(`/api/documents/${id}/citations`, { method: "POST", body });
      if (!result.ok) return toast(message(result));
      toast(status === "confirmed" ? "Confirmed and recorded in your name" : status === "rejected" ? "Rejected" : "Withdrawn");
      await again();
    };
    const cited = c.cited_locator
      ? `${c.cited_pinpoint || c.cited_locator} of ${c.cited_title || c.cited_work}`
      : `${c.cited_title || c.cited_work}, as a whole${c.unresolved_pinpoint ? ` (its pinpoint names no part: ${spaced(c.unresolved_pinpoint)})` : ""}`;
    const [tone, label] = CITATION_STATUS[item.status];
    return node = el("div", { class: `card editor-card status-${item.status}` },
      el("div", { class: "editor-head" }, pill(tone, label),
        el("span", { class: "muted", text: `revision ${item.revision} by ${operatorName(item.author)}, ${ago(item.at)}${item.comment ? ` — ${item.comment}` : ""}` })),
      el("p", {}, el("strong", { text: c.citing_pinpoint || paragraph.label || c.citing_locator }),
        el("span", { class: "muted", text: ` ${c.citing_locator}${paragraph.opinion ? ` · ${paragraph.opinion} opinion` : ""} ` }),
        paragraph.page ? el("button", { class: "small", text: "Show its page", on: { click: () => original.show(paragraph.page) } }) : null),
      el("p", {}, "Cites ", el("strong", { text: cited }), el("span", { class: "muted", text: ` (${c.cited_work}${c.cited_citation ? `, ${c.cited_citation}` : ""})` })),
      el("p", {}, "As written: ", el("q", { text: c.printed })),
      el("blockquote", { class: "muted", text: c.quote }),
      c.review ? el("p", { class: "muted", text: `Confirmed by ${operatorName(c.review.reviewed_by)} (${c.review.reviewer_role}), ${ago(c.review.reviewed_at)}` }) : null,
      item.status === "proposed" && canReview ? el("div", {},
        field("Your role (a structural review: whether the paragraph cites this; no qualification is needed)", role),
        comment,
        el("p", { class: "editor-actions" },
          el("button", { class: "primary", text: "Confirm: the paragraph cites this", on: { click: () => decide("confirmed") } }), " ",
          el("button", { class: "danger", text: "Reject", on: { click: () => decide("rejected") } }))) : null,
      item.status === "proposed" && !canReview ? el("p", { class: "muted", text: "Confirming a citation needs the approver role. " + GIVES_ROLES }) : null,
      item.status === "confirmed" && canReview ? el("p", { class: "editor-actions" }, el("button", { class: "danger small", text: "Withdraw the citation", on: { click: () => decide("withdrawn") } })) : null,
      historyList(item));
  };
  const file = el("input", { type: "file", accept: "application/json,.json" });
  const importProposals = async () => {
    const chosen = file.files[0];
    if (!chosen) return toast("Choose a proposals file first");
    let body;
    try { body = JSON.parse(await chosen.text()); } catch { return toast("That file is not JSON"); }
    const result = await api(`/api/documents/${id}/citations/proposals`, { method: "POST", body });
    if (!result.ok) return toast(message(result));
    const { added, skipped } = result.data;
    toast(`${added.length} proposal${added.length === 1 ? "" : "s"} recorded${skipped.length ? `; ${skipped.length} left out (${unique(skipped.map((s) => s.reason)).join("; ")})` : ""}`);
    if (location.hash === address) citationsView(actId);
  };
  const exported = data.citations.filter((c) => c.status === "confirmed" || c.status === "withdrawn").length;
  main(el("div", { class: "details-layout" },
    el("div", {},
      el("div", { class: "card" },
        el("h2", { text: "Citations" }),
        el("p", { class: "muted", text: "The provisions and judgments each paragraph of this judgment cites. Proposals are read from its published text by machine. Check each against the paragraph beside it, and confirm or reject it. How the judgment treats a judgment it cites is not recorded here: it is a separate finding on the published citation, proposed by one account and approved by another. Only confirmed and withdrawn citations are exported for publishing." }),
        data.judgment ? null : el("p", { class: "warn", text: "This document is not read as a judgment's paragraphs, so it has no citations to review here." }),
        canImport && data.judgment ? el("p", { class: "toolbar-line" }, el("label", {}, "Proposals file ", file), " ", el("button", { class: "primary", text: "Import proposals", on: { click: importProposals } })) : null,
        el("p", {}, el("a", { href: `#/doc/${id}/propositions`, text: "What it decided: its propositions and their authority in a court" })),
        el("p", {}, el("a", { href: `#/doc/${id}/findings`, text: "Findings: how this judgment treats the judgments it cites" })),
        el("p", {}, el("a", { href: `/api/documents/${id}/citations/export`, text: `Export the ${exported} confirmed or withdrawn citation${exported === 1 ? "" : "s"} (JSON, for the publishing step)` }))),
      ...data.citations.map(card),
      data.citations.length ? null : el("p", { class: "muted", text: "No citations recorded for this judgment yet." })),
    original.panel));
}

// --- scoped findings on a judgment's confirmed citations (EDT-07) -----------------------------------

const FINDING_STATUS = { proposed: ["medium", "proposed"], approved: ["ok", "approved"], rejected: ["warn", "rejected"], contested: ["medium", "contested"], withdrawn: ["warn", "withdrawn"] };
const FINDING_OPINIONS = [["majority", "Majority"], ["concurrence", "Concurrence"], ["dissent", "Dissent"], ["plurality", "Plurality"], ["order", "Order"], ["unknown", "Not known"]];
const FINDING_TREATMENTS = [["follows", "Follows"], ["applies", "Applies"], ["distinguishes", "Distinguishes"], ["doubts", "Doubts"], ["overrules", "Overrules"]];
const FINDING_DIRECTIONS = [["positive", "Positive"], ["negative", "Negative"], ["neutral", "Neutral"]];
const FINDING_OUTCOMES = [["affirmed", "Affirmed"], ["reversed", "Reversed"], ["varied", "Varied"], ["remitted", "Remitted"], ["dismissed", "Dismissed"]];
const labelOf = (pairs, value) => (pairs.find(([v]) => v === value) || [value, value])[1];
const choice = (pairs, value) => el("select", {}, pairs.map(([v, text]) => el("option", { value: v, text, selected: v === value })));

// What a finding says, in one sentence.
function findingSentence(f, paragraph) {
  const where = `${labelOf(FINDING_OPINIONS, f.opinion)} opinion, paragraph ${(paragraph && paragraph.label) || f.locator}`;
  const limit = [f.forum ? `in ${f.forum}` : "", f.matter ? `for ${f.matter} matters` : ""].filter(Boolean).join(", ");
  const what = f.family === "procedure"
    ? `the order was ${f.outcome} (${f.order_scope})`
    : `${labelOf(FINDING_TREATMENTS, f.treatment).toLowerCase()} proposition ${f.proposition} (revision ${f.proposition_revision}). Direction: ${f.direction}`;
  return `${where}: ${what}. Issue: ${f.issue}${limit ? `. Limited to: ${limit}` : ""}.`;
}

async function findingsView(actId) {
  const id = encodeURIComponent(actId);
  const turn = ++app.turn, address = location.hash;
  const [listing, cites, doc] = await Promise.all([api(`/api/documents/${id}/findings`), api(`/api/documents/${id}/citations`), viewData(`/api/documents/${id}`)]);
  if (turn !== app.turn) return;
  if (!listing.ok) return main(el("p", { role: "alert", text: message(listing) }));
  const data = listing.data;
  app.names = { ...(app.names || {}), ...data.names };
  setCrumbs(el("a", { href: "#/", text: "Documents" }), el("a", { href: `#/doc/${id}`, text: doc.data.act.title }), el("a", { href: `#/doc/${id}/citations`, text: "Citations" }), "Findings");
  const original = sourcePanel(actId, doc.data.pages.map((p) => p.page), doc.data.source || {}, 1);
  const paragraphs = cites.ok ? cites.data.paragraphs : [];
  const paragraphOf = Object.fromEntries(paragraphs.map((p) => [p.locator, p]));
  const roles = (app.me && app.me.roles) || [], agent = Boolean(app.me && app.me.agent);
  const canPropose = roles.includes("reviewer") && !agent, canApprove = roles.includes("approver") && !agent;
  const mine = (email) => Boolean(app.me && app.me.email && email && app.me.email.toLowerCase() === email.toLowerCase());
  const redraw = () => { if (location.hash === address) findingsView(actId); };

  const card = (item) => {
    const f = item.finding, [tone, label] = FINDING_STATUS[item.status];
    const paragraph = paragraphOf[f.locator] || {};
    const problem = el("p", { class: "warn", role: "alert", hidden: true });
    const fail = (text) => { problem.textContent = text; problem.hidden = false; };
    const qualification = el("input", { type: "text", autocomplete: "off" });
    const note = el("textarea", { rows: 2 });
    const send = async (status, done) => {
      problem.hidden = true;
      if (status === "approved" && !qualification.value.trim()) { qualification.focus(); return fail("State your legal qualification for this jurisdiction."); }
      if ((status === "contested" || status === "withdrawn") && !note.value.trim()) { note.focus(); return fail("Say why, for the record."); }
      if (status === "rejected" && !confirm("Reject this proposal? It stays in the record and is never exported.")) return;
      if (status === "withdrawn" && !confirm("Withdraw this finding? Once staged, it is no longer served.")) return;
      const body = { finding_id: item.finding_id, expected_revision: item.revision, status, approver_qualification: qualification.value, comment: note.value };
      const result = await api(`/api/documents/${id}/findings`, { method: "POST", body });
      if (!result.ok) return fail(message(result));
      toast(done);
      redraw();
    };
    const own = mine(f.proposed_by);
    const actions = [];
    if (item.status === "proposed" && canApprove && !own) actions.push(
      field("Your legal qualification for this jurisdiction", qualification, "Recorded with the approval, for example: Barrister and Solicitor of the Supreme Court of Nigeria."),
      field("Note for the record (optional)", note),
      el("p", { class: "editor-actions" },
        el("button", { class: "primary", text: "Approve this finding", on: { click: () => send("approved", "Approved and recorded in your name") } }), " ",
        el("button", { class: "danger", text: "Reject", on: { click: () => send("rejected", "Rejected") } })));
    if (item.status === "proposed" && own) actions.push(el("p", { class: "muted", text: "You proposed this finding. Another account approves or rejects it." }));
    if (item.status === "proposed" && !own && !canApprove) actions.push(el("p", { class: "muted", text: "Approving a finding needs the approver role. " + GIVES_ROLES }));
    if ((item.status === "approved" || item.status === "contested") && canApprove) actions.push(
      el("details", { class: "finding-more" }, el("summary", { text: item.status === "approved" ? "Contest or withdraw this finding" : "Withdraw this finding" }),
        el("p", { class: "muted", text: "An approved finding is never edited. Mark it contested when reviewers disagree, or withdraw it. A different conclusion is a new finding." }),
        field("Why", note),
        el("p", { class: "editor-actions" },
          item.status === "approved" ? el("button", { text: "Mark as contested", on: { click: () => send("contested", "Marked as contested: no conclusion is told") } }) : null, " ",
          el("button", { class: "danger small", text: "Withdraw the finding", on: { click: () => send("withdrawn", "Withdrawn") } }))));
    return el("div", { class: `card editor-card status-${item.status}` },
      el("div", { class: "editor-head" }, pill(tone, label),
        el("span", { class: "muted", text: `revision ${item.revision} by ${operatorName(item.author)}, ${ago(item.at)}${item.comment ? ` — ${item.comment}` : ""}` })),
      lookAgain((data.again || {})[item.finding_id]),
      el("p", {}, el("strong", { text: f.family === "procedure" ? "What happened to the order" : "How the law is treated" })),
      el("p", { text: findingSentence(f, paragraph) }),
      el("blockquote", { class: "muted", text: f.quote }),
      paragraph.page ? el("p", {}, el("button", { class: "small", text: `Show the page of ${paragraph.label || f.locator}`, on: { click: () => original.show(paragraph.page) } })) : null,
      el("p", { class: "muted", text: `Reasons: ${f.reasons}` }),
      el("p", { class: "muted", text: `Assessed on ${f.assessed_on}. Proposed by ${operatorName(f.proposed_by)}${f.approval ? `. Approved by ${operatorName(f.approval.approved_by)} (${f.approval.approver_qualification}), ${ago(f.approval.approved_at)}` : ""}.` }),
      item.status === "contested" ? el("p", { class: "muted", text: "Contested: reviewers disagree, so no conclusion is told to readers." }) : null,
      ...actions, problem, historyList(item));
  };

  const proposeForm = (c) => {
    const family = choice([["treatment", "How the law is treated"], ["procedure", "What happened to the order"]], "treatment");
    const opinion = choice(FINDING_OPINIONS, "majority");
    const locator = el("select", {}, paragraphs.map((p) => el("option", { value: p.locator, text: `${p.label || p.locator}${p.opinion ? ` (${p.opinion})` : ""}`, selected: p.locator === c.citing_locator })));
    const quote = el("textarea", { rows: 3, required: true });
    // The approved propositions of the cited judgment, to choose from: its ID and revision are never typed.
    const offered = (data.propositions || {})[c.cited_work] || [];
    const clip = (words) => (words.length > 90 ? `${words.slice(0, 90)}…` : words);
    const proposition = el("select", {},
      el("option", { value: "", text: offered.length ? "Choose a proposition" : "None approved yet" }),
      offered.map((p) => el("option", { value: p.id, text: `${p.locator}${p.opinion ? ` (${p.opinion})` : ""}: ${p.issue || ""} — “${clip(p.quote || "")}”` })));
    const revisionOf = () => (offered.find((p) => p.id === proposition.value) || {}).revision || null;
    const treatment = choice(FINDING_TREATMENTS, "follows"), direction = choice(FINDING_DIRECTIONS, "positive");
    const outcome = choice(FINDING_OUTCOMES, "affirmed");
    const orderScope = el("input", { type: "text", placeholder: "such as the whole order, or the order for costs only" });
    const issue = el("input", { type: "text", required: true });
    const forum = el("input", { type: "text" }), forumJurisdiction = el("input", { type: "text" }), matter = el("input", { type: "text" });
    const assessed = el("input", { type: "date", value: new Date().toISOString().slice(0, 10), required: true });
    const reasons = el("textarea", { rows: 2, required: true });
    const law = el("div", {},
      field("Proposition of the cited judgment", proposition, offered.length
        ? "The approved proposition this passage is about. A finding is about one proposition, not the whole case."
        : "The cited judgment has no approved proposition yet. Record and approve one on its What it decided page first: a finding is about one proposition, not the whole case."),
      field("Treatment", treatment, "An overruling is recorded only from the majority opinion."),
      field("Direction", direction));
    const order = el("div", { hidden: true },
      field("What the court did to the order", outcome, "This says nothing about the law of the cited judgment."),
      field("How much of the order", orderScope));
    family.addEventListener("change", () => { law.hidden = family.value !== "treatment"; order.hidden = family.value === "treatment"; if (family.value === "procedure") opinion.value = "order"; });
    const problem = el("p", { class: "warn", role: "alert", hidden: true });
    const submit = el("button", { class: "primary", type: "submit", text: "Propose this finding" });
    const form = el("form", { on: { submit: async (event) => {
      event.preventDefault();
      problem.hidden = true;
      const isLaw = family.value === "treatment";
      if (isLaw && !proposition.value) {
        problem.textContent = "Proposition of the cited judgment: choose the proposition this passage is about.";
        problem.hidden = false;
        proposition.focus();
        return;
      }
      const finding = { citation: c.citation_id, family: family.value, opinion: opinion.value, locator: locator.value, quote: quote.value, issue: issue.value,
        assessed_on: assessed.value, reasons: reasons.value, forum: optional(forum.value.trim()), forum_jurisdiction: optional(forumJurisdiction.value.trim()), matter: optional(matter.value.trim()),
        ...(isLaw ? { proposition: proposition.value, proposition_revision: revisionOf(), treatment: treatment.value, direction: direction.value }
          : { outcome: outcome.value, order_scope: optional(orderScope.value.trim()) }) };
      submit.disabled = true;
      const result = await api(`/api/documents/${id}/findings/proposals`, { method: "POST", body: { finding } });
      submit.disabled = false;
      if (!result.ok) { problem.textContent = message(result); problem.hidden = false; return; }
      toast("Proposed. Another account approves it.");
      redraw();
    } } },
      field("Kind of finding", family),
      field("Opinion the passage is in", opinion),
      field("Citing paragraph", locator),
      field("The passage, in the paragraph's own words", quote, "Copy it from the judgment. It is checked against the paragraph."),
      law, order,
      field("Issue", issue, "A short name for the point decided."),
      el("details", {}, el("summary", { text: "Limit to one court or matter (optional)" }),
        field("Court (forum code)", forum), field("Court's jurisdiction", forumJurisdiction, "Needed when a court is named."), field("Matter", matter)),
      field("Assessed on", assessed, "Nothing decided after this day is taken into account."),
      field("Reasons", reasons, "Kept in the record. Not shown to readers."),
      problem,
      el("p", { class: "editor-actions" }, submit));
    return el("details", { class: "card finding-more" }, el("summary", { text: "Propose a finding on this citation" }), form);
  };

  const byCitation = {};
  for (const item of data.findings) (byCitation[item.finding.citation] ||= []).push(item);
  const listed = new Set(data.citations.map((c) => c.citation_id));
  const orphans = data.findings.filter((item) => !listed.has(item.finding.citation));
  const exportable = data.findings.filter((f) => ["approved", "contested", "withdrawn"].includes(f.status)).length;
  const section = (c) => {
    const paragraph = paragraphOf[c.citing_locator] || {};
    const items = byCitation[c.citation_id] || [];
    return el("section", {},
      el("h3", { text: `${paragraph.label || c.citing_locator} cites ${c.cited_title || c.cited_work}` }),
      el("p", { class: "muted", text: `As written: “${c.printed}” · ${c.cited_work}` }),
      ...items.map(card),
      items.length ? null : el("p", { class: "muted", text: "No finding on this citation yet. A citation alone says nothing about agreement." }),
      canPropose ? proposeForm(c) : null);
  };
  main(el("div", { class: "details-layout" },
    el("div", {},
      el("div", { class: "card" },
        el("h2", { text: "Findings" }),
        el("p", { class: "muted", text: "How this judgment treats each judgment it cites. One finding is one fact: one opinion, one passage, one proposition of the cited judgment. A reviewer proposes it; another account, with a legal qualification, approves it. Different opinions can hold different findings side by side." }),
        canPropose ? null : el("p", { class: "muted", text: agent ? "Agent accounts do not record findings." : "Proposing a finding needs the reviewer role." }),
        el("p", {}, el("a", { href: `/api/documents/${id}/findings/export`, text: `Export the ${exportable} approved, contested or withdrawn finding${exportable === 1 ? "" : "s"} (JSON, for the publishing step)` }))),
      ...data.citations.map(section),
      data.citations.length ? null : el("div", { class: "card" }, el("p", { text: "This judgment has no confirmed citation of another judgment yet." }),
        el("p", {}, el("a", { href: `#/doc/${id}/citations`, text: "Confirm its citations first" }))),
      orphans.length ? el("section", {}, el("h3", { text: "Findings on citations no longer confirmed" }), ...orphans.map(card)) : null),
    original.panel));
}

// --- what a judgment decided, and where it has authority (EDT-06) -----------------------------------

const DECISION_STATUS = { proposed: ["medium", "proposed"], approved: ["ok", "approved"], rejected: ["warn", "rejected"], withdrawn: ["warn", "withdrawn"] };
const PROPOSITION_ROLES = [["holding", "Holding"], ["obiter", "Said in passing (obiter)"], ["other", "Other"]];
const ASSESSMENT_OUTCOMES = [["binding", "Binding"], ["persuasive", "Persuasive"], ["not_binding", "Not binding"], ["unresolved", "Unresolved"]];

async function propositionsView(actId) {
  const id = encodeURIComponent(actId);
  const turn = ++app.turn, address = location.hash;
  const [listing, cites, doc] = await Promise.all([api(`/api/documents/${id}/propositions`), api(`/api/documents/${id}/citations`), viewData(`/api/documents/${id}`)]);
  if (turn !== app.turn) return;
  if (!listing.ok) return main(el("p", { role: "alert", text: message(listing) }));
  const data = listing.data;
  app.names = { ...(app.names || {}), ...data.names };
  setCrumbs(el("a", { href: "#/", text: "Documents" }), el("a", { href: `#/doc/${id}`, text: doc.data.act.title }), "What it decided");
  const original = sourcePanel(actId, doc.data.pages.map((p) => p.page), doc.data.source || {}, 1);
  const paragraphs = cites.ok ? cites.data.paragraphs : [];
  const paragraphOf = Object.fromEntries(paragraphs.map((p) => [p.locator, p]));
  const roles = (app.me && app.me.roles) || [], agent = Boolean(app.me && app.me.agent);
  const canPropose = roles.includes("reviewer") && !agent, canApprove = roles.includes("approver") && !agent;
  const mine = (email) => Boolean(app.me && app.me.email && email && app.me.email.toLowerCase() === email.toLowerCase());
  const redraw = () => { if (location.hash === address) propositionsView(actId); };

  // The steps after a proposal, the same for a proposition and an assessment.
  const steps = (kind, item, held) => {
    const key = `${kind}_id`;
    const problem = el("p", { class: "warn", role: "alert", hidden: true });
    const fail = (text) => { problem.textContent = text; problem.hidden = false; };
    const qualification = el("input", { type: "text", autocomplete: "off" });
    const note = el("textarea", { rows: 2 });
    const send = async (status, done) => {
      problem.hidden = true;
      if (status === "approved" && !qualification.value.trim()) { qualification.focus(); return fail("State your legal qualification for this jurisdiction."); }
      if (status === "withdrawn" && !note.value.trim()) { note.focus(); return fail("Say why, for the record."); }
      if (status === "rejected" && !confirm(`Reject this proposal? It stays in the record and is never exported.`)) return;
      if (status === "withdrawn" && !confirm(`Withdraw this ${kind}? Once staged, it is no longer told to readers.`)) return;
      const body = { [key]: item[key], expected_revision: item.revision, status, approver_qualification: qualification.value, comment: note.value };
      const result = await api(`/api/documents/${id}/${kind}s`, { method: "POST", body });
      if (!result.ok) return fail(message(result));
      toast(done);
      redraw();
    };
    const own = mine(held.proposed_by), out = [];
    if (item.status === "proposed" && canApprove && !own) out.push(
      field("Your legal qualification for this jurisdiction", qualification, "Recorded with the approval."),
      field("Note for the record (optional)", note),
      el("p", { class: "editor-actions" },
        el("button", { class: "primary", text: `Approve this ${kind}`, on: { click: () => send("approved", "Approved and recorded in your name") } }), " ",
        el("button", { class: "danger", text: "Reject", on: { click: () => send("rejected", "Rejected") } })));
    if (item.status === "proposed" && own) out.push(el("p", { class: "muted", text: `You proposed this ${kind}. Another account approves or rejects it.` }));
    if (item.status === "proposed" && !own && !canApprove) out.push(el("p", { class: "muted", text: "Approving needs the approver role. " + GIVES_ROLES }));
    if (item.status === "approved" && canApprove) out.push(
      el("details", { class: "finding-more" }, el("summary", { text: `Withdraw this ${kind}` }),
        el("p", { class: "muted", text: `An approved ${kind} is never edited. Withdraw it, and propose a corrected one.` }),
        field("Why", note),
        el("p", { class: "editor-actions" }, el("button", { class: "danger small", text: `Withdraw the ${kind}`, on: { click: () => send("withdrawn", "Withdrawn") } }))));
    const approval = held.approval;
    return [
      el("p", { class: "muted", text: `Proposed by ${operatorName(held.proposed_by)}${approval ? `. Approved by ${operatorName(approval.approved_by)} (${approval.approver_qualification}), ${ago(approval.approved_at)}` : ""}.` }),
      ...out, problem, historyList(item)];
  };
  const head = (item) => {
    const [tone, label] = DECISION_STATUS[item.status];
    return el("div", { class: "editor-head" }, pill(tone, label),
      el("span", { class: "muted", text: `revision ${item.revision} by ${operatorName(item.author)}, ${ago(item.at)}${item.comment ? ` — ${item.comment}` : ""}` }));
  };

  // Registers, read once each: the judgment's own comes with the page.
  const registers = { [data.jurisdiction]: data.register };
  const registerOf = async (code) => {
    if (!registers[code]) {
      const got = await api(`/api/court-registers/${encodeURIComponent(code)}`);
      registers[code] = got.ok ? got.data.register : { courts: [], matters: [], entries: [] };
    }
    return registers[code];
  };

  const assessmentCard = (item) => {
    const a = item.assessment;
    const until = a.valid_until ? ` until ${a.valid_until}` : "";
    return el("div", { class: `card editor-card status-${item.status}` }, head(item),
      lookAgain((data.again || {})[item.assessment_id]),
      el("p", {}, el("strong", { text: `${labelOf(ASSESSMENT_OUTCOMES, a.outcome)} in ${a.forum} (${a.forum_jurisdiction})${a.matter ? `, ${a.matter} matters` : ""}` })),
      el("p", { class: "muted", text: `From ${a.valid_from}${until}. Rests on the register's: ${Object.keys(a.rests_on).join(", ")}.` }),
      el("p", { class: "muted", text: `Reasons (not published): ${a.reasons}` }),
      (a.contrary_considered || []).length ? el("p", { class: "muted", text: `Contrary authority considered: ${a.contrary_considered.join("; ")}` }) : null,
      ...steps("assessment", item, a));
  };

  const assessForm = (p) => {
    const place = el("input", { type: "text", value: data.jurisdiction, autocomplete: "off" });
    const forum = el("select", { required: true }), matter = el("select", {}), rests = el("div", {});
    const outcome = choice(p.proposition.role === "holding" ? ASSESSMENT_OUTCOMES : ASSESSMENT_OUTCOMES.slice(1), p.proposition.role === "holding" ? "binding" : "persuasive");
    const from = el("input", { type: "date", required: true, value: p.proposition.decided_on });
    const until = el("input", { type: "date" });
    const reasons = el("textarea", { rows: 2, required: true }), contrary = el("textarea", { rows: 2 });
    const none = el("p", { class: "warn", hidden: true, text: "No court register is written for this jurisdiction, so nothing can be assessed there yet." });
    const fill = async () => {
      const book = await registerOf(place.value.trim().toLowerCase());
      forum.replaceChildren(...book.courts.map((c) => el("option", { value: c.id, text: `${c.name} (${c.id})` })));
      matter.replaceChildren(el("option", { value: "", text: "Any matter" }), ...book.matters.map((m) => el("option", { value: m.id, text: m.name })));
      rests.replaceChildren(...book.entries.map((e) => el("label", { class: "check" },
        el("input", { type: "checkbox", value: e.id, disabled: !e.reviewed }), ` ${e.label}${e.reviewed ? "" : " (not reviewed: nothing rests on it)"}`)));
      none.hidden = book.courts.length > 0;
    };
    place.addEventListener("change", fill);
    const problem = el("p", { class: "warn", role: "alert", hidden: true });
    const submit = el("button", { class: "primary", type: "submit", text: "Propose this assessment" });
    const form = el("form", { on: { submit: async (event) => {
      event.preventDefault();
      problem.hidden = true;
      const chosen = [...rests.querySelectorAll("input:checked")].map((box) => box.value);
      if (!chosen.length) { problem.textContent = "Tick the register entries the assessment rests on."; problem.hidden = false; return; }
      const assessment = { proposition: p.proposition_id, forum: forum.value, forum_jurisdiction: place.value.trim().toLowerCase(), matter: optional(matter.value),
        valid_from: from.value, valid_until: optional(until.value), outcome: outcome.value, reasons: reasons.value,
        contrary_considered: contrary.value.split("\n").map((line) => line.trim()).filter(Boolean), rests_on: chosen };
      submit.disabled = true;
      const result = await api(`/api/documents/${id}/assessments/proposals`, { method: "POST", body: { assessment } });
      submit.disabled = false;
      if (!result.ok) { problem.textContent = message(result); problem.hidden = false; return; }
      toast("Proposed. Another account approves it.");
      redraw();
    } } },
      field("Jurisdiction of the court", place, "A place code, such as ng. Change it for a court of another jurisdiction."),
      none,
      field("Court", forum),
      field("Matter", matter, "Leave at any matter unless the answer is for one matter only."),
      field("Authority of this proposition there", outcome, "Only a holding can be binding. A binding court does not by itself make this passage binding: say what this passage is."),
      field("From", from), field("Until (optional)", until),
      el("fieldset", {}, el("legend", { text: "Rests on these entries of the court register" }), rests,
        el("p", { class: "muted", text: "They are recorded as they are now. When one changes, this assessment stops answering until it is assessed again." })),
      field("Reasons", reasons, "Kept in the record. Not published."),
      field("Contrary authority considered (one per line, optional)", contrary),
      problem,
      el("p", { class: "editor-actions" }, submit));
    return el("details", { class: "finding-more", on: { toggle: (event) => { if (event.target.open && !forum.options.length) fill(); } } },
      el("summary", { text: "Assess its authority in a court" }), form);
  };

  const byProposition = {};
  for (const item of data.assessments) (byProposition[item.assessment.proposition] ||= []).push(item);
  const propositionCard = (item) => {
    const p = item.proposition, paragraph = paragraphOf[p.locator] || {};
    const assessed = byProposition[item.proposition_id] || [];
    return el("div", { class: `card editor-card status-${item.status}` }, head(item),
      lookAgain((data.again || {})[item.proposition_id]),
      el("p", {}, el("strong", { text: `${labelOf(PROPOSITION_ROLES, p.role)} · ${labelOf(FINDING_OPINIONS, p.opinion)} opinion, paragraph ${paragraph.label || p.locator}` })),
      el("p", { text: `Issue: ${p.issue}` }),
      el("blockquote", { class: "muted", text: p.quote }),
      paragraph.page ? el("p", {}, el("button", { class: "small", text: `Show the page of ${paragraph.label || p.locator}`, on: { click: () => original.show(paragraph.page) } })) : null,
      el("p", { class: "muted", text: `Reviewers' statement (not published): ${p.statement}` }),
      el("p", { class: "muted", text: `Decided by ${p.court} on ${p.decided_on}.` }),
      item.status === "approved" ? el("p", { class: "muted" }, "ID, for a finding on a citation of this judgment: ", el("code", { text: item.proposition_id })) : null,
      ...steps("proposition", item, p),
      assessed.length ? el("h4", { text: "Its authority in a court" }) : null,
      ...assessed.map(assessmentCard),
      item.status === "approved" && canPropose ? assessForm(item) : null);
  };

  const proposeForm = () => {
    const courts = data.register.courts;
    const court = courts.length ? el("select", { required: true }, courts.map((c) => el("option", { value: c.id, text: `${c.name} (${c.id})` })))
      : el("input", { type: "text", required: true, autocomplete: "off" });
    const decided = el("input", { type: "date", required: true });
    const opinion = choice(FINDING_OPINIONS.filter(([v]) => v !== "order"), "majority");
    const shared = el("input", { type: "checkbox" });
    const sharedRow = el("label", { class: "check", hidden: true }, shared, " The opinions that make the result share this reasoning (verified)");
    const locator = el("select", {}, paragraphs.map((p) => el("option", { value: p.locator, text: `${p.label || p.locator}${p.opinion ? ` (${p.opinion})` : ""}` })));
    const quote = el("textarea", { rows: 3, required: true });
    const role = choice(PROPOSITION_ROLES, "holding");
    const issue = el("input", { type: "text", required: true });
    const statement = el("textarea", { rows: 2, required: true });
    const language = el("input", { type: "text", value: "en", required: true });
    opinion.addEventListener("change", () => { sharedRow.hidden = opinion.value !== "plurality"; });
    const problem = el("p", { class: "warn", role: "alert", hidden: true });
    const submit = el("button", { class: "primary", type: "submit", text: "Propose this proposition" });
    const form = el("form", { on: { submit: async (event) => {
      event.preventDefault();
      problem.hidden = true;
      const proposition = { court: court.value.trim(), decided_on: decided.value, opinion: opinion.value, shared_rationale_verified: opinion.value === "plurality" && shared.checked,
        locator: locator.value, quote: quote.value, language: language.value.trim(), role: role.value, issue: issue.value, statement: statement.value };
      submit.disabled = true;
      const result = await api(`/api/documents/${id}/propositions/proposals`, { method: "POST", body: { proposition } });
      submit.disabled = false;
      if (!result.ok) { problem.textContent = message(result); problem.hidden = false; return; }
      toast("Proposed. Another account approves it.");
      redraw();
    } } },
      field("Paragraph", locator),
      field("The passage, in the paragraph's own words", quote, "Copy it from the judgment. It is checked against the paragraph. Only these words are published."),
      field("Opinion the passage is in", opinion), sharedRow,
      field("What the passage is", role, "A holding is recorded only from the majority, or from a plurality whose shared reasoning is verified."),
      field("Issue", issue, "A short name for the point decided."),
      field("Your statement of what it decides", statement, "For reviewers. Kept in the record, not published."),
      field("Court that decided it", court, courts.length ? "From the court register." : `No register is written for ${data.jurisdiction}: type the court's ID.`),
      field("Decided on", decided),
      field("Language of the passage", language),
      problem,
      el("p", { class: "editor-actions" }, submit));
    return el("details", { class: "card finding-more" }, el("summary", { text: "Propose a proposition" }), form);
  };

  const order = Object.fromEntries(paragraphs.map((p, n) => [p.locator, n]));
  const listed = [...data.propositions].sort((a, b) => (order[a.proposition.locator] ?? 1e9) - (order[b.proposition.locator] ?? 1e9));
  const exportable = [...data.propositions, ...data.assessments].filter((item) => ["approved", "withdrawn"].includes(item.status)).length;
  main(el("div", { class: "details-layout" },
    el("div", {},
      el("div", { class: "card" },
        el("h2", { text: "What it decided" }),
        el("p", { class: "muted", text: "A proposition is one passage, in the judgment's own words, where one opinion decides one issue. A reviewer proposes it; another account, with a legal qualification, approves it. Whether it has authority in a court is assessed apart, for one court at a time. Only the judgment's words are published: your statement and reasons stay in the record." }),
        canPropose ? null : el("p", { class: "muted", text: agent ? "Agent accounts do not record propositions." : "Proposing needs the reviewer role." }),
        el("p", {}, el("a", { href: `/api/documents/${id}/propositions/export`, text: `Export the ${exportable} approved or withdrawn item${exportable === 1 ? "" : "s"} (JSON, for the publishing step)` })),
        el("p", {}, el("a", { href: `#/doc/${id}/findings`, text: "Findings: how this judgment treats the judgments it cites" }))),
      ...listed.map(propositionCard),
      listed.length ? null : el("p", { class: "muted", text: "No proposition is recorded for this judgment yet." }),
      canPropose ? proposeForm() : null),
    original.panel));
}

function unique(values) { return [...new Set(values)]; }
function summarise(pages) { return pages.length > 20 ? `${pages.slice(0, 20).join(", ")} and ${pages.length - 20} more` : pages.join(", "); }

// --- one page: image, flags, document surface ------------------------------------------------------

const words = (value) => (String(value || "").match(/\S+/g) || []);
const fold = (value) => words(value).slice(0, 6).map((w) => w.toLowerCase().replace(/[^0-9a-z]/g, "")).filter(Boolean).join(" ");

function unitText(unit) {
  if (unit.kind === "table") return [unit.caption || "", ...unit.rows.map((r) => r.join(" "))].join(" ");
  return [unit.marker || "", unit.text || ""].join(" ").trim();
}

async function pageView(actId, pageNumber) {
  const turn = ++app.turn, address = location.hash;
  const [actResult, pageResult] = await Promise.all([
    viewData(`/api/documents/${encodeURIComponent(actId)}`),
    api(`/api/documents/${encodeURIComponent(actId)}/pages/${pageNumber}`),
  ]);
  if (turn !== app.turn) return;
  if (!pageResult.ok) return main(el("p", { text: message(pageResult) }));
  const detail = actResult.data;
  const page = pageResult.data;
  const latest = page.latest;
  const view = {
    actId, pageNumber, address, detail, page,
    machineUnits: page.machine_units,
    units: structuredClone(latest ? latest.units : page.machine_units),
    resolutions: structuredClone(latest ? latest.resolutions : {}),
    comment: latest ? latest.comment : "",
    expected: latest ? latest.revision : 0,
    join: joinOf(latest ? latest.units : page.machine_units),
    tab: "edit",
    showLow: false,
    surface: null,
  };
  app.view = view;
  app.dirty = false;
  setCrumbs(el("a", { href: "#/", text: "Documents" }), el("a", { href: `#/doc/${encodeURIComponent(actId)}`, text: detail.act.title }), `Page ${pageNumber}`);
  renderPage(view);
  showReportedWords();
}

// Every edit counts (view.edits), so a save can tell whether the page changed while it was being sent.
function changed(view, { immediate = false } = {}) {
  view.edits = (view.edits || 0) + 1;
  app.dirty = true; if (view.dirtyBadge) view.dirtyBadge.hidden = false; saveDraft(view, { immediate });
}

// Under a routing decision: what this page needs, in a sentence (nothing for a page to review whole,
// which is reviewed as before, whether it was routed there or sampled for the audit).
function routedNeed(view) {
  if (!view.detail.readiness.routed) return "";
  const here = view.detail.pages.find((p) => p.page === view.pageNumber) || {};
  if (here.todo === "flags") return "Only the flags on this page need you: resolve each one against the image, then save. The rest of the page does not need proofreading.";
  if (!here.todo && here.status !== "checked") return view.page.flags.length ? "Every flag on this page is resolved: nothing more to review here." : "Nothing to review on this page: the readings agree on every word.";
  return "";
}

// The working units: from the surface while it is open, otherwise the last snapshot.
function currentUnits(view) {
  if (view.surface) view.units = view.surface.units();
  view.units = withJoin(view.units, view.join);
  return view.units;
}

// A paragraph running over from the previous page is joined in the published text only where the
// reviewer says so (TXP-02 rule 8). The page view keeps the mark; the page's first paragraph carries it.
const firstWords = (units) => (units || []).findIndex((u) => u.kind !== "table" && ((u.text || "").trim() || u.marker));
// Mirrors _NUMBERED in workbench/serialize.py so the page never offers a join the server will refuse.
const NUMBERED_START = /^(?:\d{1,3}[A-Z]{0,2}\.|\([\p{L}\p{N}_]{1,5}\))(?=\s|$)/u;

function joinOf(units) {
  const first = (units || [])[firstWords(units)];
  if (!first || !first.continues_previous) return null;
  if (first.dehyphenate) return "dehyphenate";
  if (first.keep_hyphen) return "keep_hyphen";
  return "space";
}

function withJoin(units, join) {
  const at = firstWords(units);
  return (units || []).map((unit, i) => {
    const { continues_previous: _joined, dehyphenate: _hyphen, keep_hyphen: _keep, ...rest } = unit;
    if (i !== at || !join) return rest;
    return {
      ...rest,
      continues_previous: true,
      ...(join === "dehyphenate" ? { dehyphenate: true } : {}),
      ...(join === "keep_hyphen" ? { keep_hyphen: true } : {}),
    };
  });
}

function refreshJoin(view) {
  if (!view.joinSlot) return;
  const before = view.page.previous_end;
  const first = (view.units || [])[firstWords(view.units)];
  const set = (join) => { view.join = join; currentUnits(view); changed(view, { immediate: true }); refreshJoin(view); };
  if (!before || !first) return view.joinSlot.replaceChildren();
  const tail = `“…${before.text.slice(-60)}”`;
  if (view.join) {
    const how = view.join === "dehyphenate"
      ? "(its hyphen removed)"
      : view.join === "keep_hyphen"
        ? "(hyphen kept, no space)"
        : "(with a space)";
    return view.joinSlot.replaceChildren(el("div", { class: "joinbar on" },
      el("span", { text: `Joined to page ${before.page}'s last paragraph ${how}: ${tail}` }),
      el("button", { class: "small", text: "Keep separate", on: { click: () => set(null) } })));
  }
  const text = (first.text || "").trim();
  const lower = /^\p{Ll}/u.test(text);
  // After ";", ":" or a dash the next page usually starts a new item, so the join is offered only before lower
  // case, and never as the likely answer.
  const afterClause = before.ends_clause && lower;
  const joinableKind = first.kind === "paragraph" || first.kind === "list_item";
  const hasNotes = Array.isArray(first.notes) && first.notes.some((n) => String(n || "").trim());
  if (
    (before.ends_sentence && !afterClause)
    || view.joinDismissed
    || !joinableKind
    || first.marker
    || !text
    || NUMBERED_START.test(text)
    || hasNotes
  ) return view.joinSlot.replaceChildren();
  const saved = view.page.latest;
  if (saved && saved.status === "checked" && !view.joinAsked) {  // the question was answered when the page was saved
    return view.joinSlot.replaceChildren(el("div", { class: "joinbar on" },
      el("span", { text: `Checked and saved apart from page ${before.page}'s last paragraph.` }),
      el("button", { class: "small", text: "Change", on: { click: () => { view.joinAsked = true; refreshJoin(view); } } })));
  }
  const head = `“${text.length > 60 ? `${text.slice(0, 60).trimEnd()}…` : text}”`;
  const prompt = afterClause
    ? `Page ${before.page} ends ${tail} and this page starts ${head}. Join them only if they are printed as one paragraph, not if this is a new item.`
    : lower
    ? `Page ${before.page} ends mid-sentence (${tail}) and this page starts in lower case. The same paragraph?`
    : `Page ${before.page} ends mid-sentence (${tail}). This page starts ${head}. The same paragraph?`;
  view.joinSlot.replaceChildren(el("div", { class: "joinbar" },
    el("span", { text: prompt }),
    el("button", { class: lower && !afterClause ? "small primary" : "small", text: "Join with a space", on: { click: () => set("space") } }),
    before.hyphen ? el("button", { class: "small", text: "Join, removing the hyphen", on: { click: () => set("dehyphenate") } }) : null,
    before.hyphen ? el("button", { class: "small", text: "Join, keeping the hyphen", on: { click: () => set("keep_hyphen") } }) : null,
    el("button", { class: "small", text: "Keep separate", on: { click: () => { view.joinDismissed = true; if (app.dirty) saveDraft(view); refreshJoin(view); } } })));
}

function renderPage(view) {
  const { detail, page, actId, pageNumber } = view;
  const numbers = detail.pages.map((p) => p.page);
  const index = numbers.indexOf(pageNumber);
  const go = (n) => { location.hash = `#/doc/${encodeURIComponent(actId)}/page/${n}`; };
  const nextTodo = detail.pages.find((p) => p.page > pageNumber && p.todo);
  const picker = el("select", { "aria-label": "Page", on: { change: (e) => go(e.target.value) } }, numbers.map((n) => el("option", { value: n, text: `Page ${n}`, selected: n === pageNumber })));
  view.dirtyBadge = el("span", { class: "pill warn", text: "unsaved changes", hidden: !app.dirty });
  const latest = page.latest;
  const pagebar = el("div", { class: "pagebar" },
    el("button", { text: "← Previous", disabled: index <= 0, on: { click: () => go(numbers[index - 1]) } }),
    picker,
    el("button", { text: "Next →", disabled: index >= numbers.length - 1, on: { click: () => go(numbers[index + 1]) } }),
    nextTodo ? el("button", { text: `Next to review (${nextTodo.page})`, on: { click: () => go(nextTodo.page) } }) : null,
    latest ? pill(latest.status === "checked" ? "ok" : "warn", `revision ${latest.revision}: ${latest.status} by ${operatorName(latest.author)}`) : pill("medium", "not reviewed"),
    view.dirtyBadge,
    previewLink(actId, view.pageNumber, "small"),
    structureLink(actId, view.pageNumber, detail),
  );
  const viewer = buildViewer(view);
  const right = el("div");
  const heldBanner = claimBanner(actId, detail.claim, () => pageView(actId, pageNumber), { workId: (detail.act && detail.act.work) || actId, approved: Boolean(detail.approved) });
  if (heldBanner) right.append(heldBanner);
  const draft = loadDraft(view);
  if (draft && !view.draftHandled) right.append(draftBanner(view, draft));
  if (latest && latest.stale) right.append(el("div", { class: "card", text: "The machine reading of this page changed after it was reviewed (a re-read). Compare the Machine reading tab and save again to confirm." }));
  const need = routedNeed(view);
  if (need) right.append(el("div", { class: "card routed-note", text: need }));
  const tabs = el("div", { class: "tabs" });
  const body = el("div");
  const tabNames = [["edit", "Review and edit"], ["changes", "Changes"], ["machine", "Machine reading"], ["checks", "Check readings"], ["history", `History (${page.history.length})`]];
  // Inspecting Changes must not discard Undo or Redo. Only resume history
  // within this page. Restoring a draft or resetting the reading starts fresh.
  let pausedState;
  const show = (name) => {
    if (view.surface) {
      if (name !== "edit") {
        currentUnits(view);
        pausedState = view.surface.view.state;
      }
      view.surface.destroy();
      view.surface = null;
    }
    view.tab = name;
    tabs.replaceChildren(...tabNames.map(([key, label]) => el("button", { class: key === name ? "on" : "", text: label, on: { click: () => { if (key !== name) show(key); } } })));
    if (name === "edit") {
      body.replaceChildren(...editTab(view, pausedState));
      pausedState = undefined;
    }
    if (name === "changes") body.replaceChildren(changesView(view));
    if (name === "machine") { const box = el("div", { class: "card layout" }); box.innerHTML = page.machine_html; body.replaceChildren(box); }
    if (name === "checks") body.replaceChildren(...Object.entries(page.checks).map(([reader, text]) => el("div", {}, el("h4", { text: reader }), el("pre", { class: "check", text }))));
    if (name === "history") body.replaceChildren(page.history.length ? el("ul", {}, page.history.map((h) => el("li", { text: `Revision ${h.revision} · ${h.status} · ${h.author} · ${stamp(h.created_at)}${h.comment ? ` — ${h.comment}` : ""}` }))) : el("p", { class: "muted", text: "Not reviewed yet." }));
  };
  view.showTab = (name) => { pausedState = undefined; show(name); };
  view.joinSlot = el("div");
  right.append(pagebar, view.joinSlot, tabs, body);
  refreshJoin(view);
  main(el("div", { class: "review" }, viewer, right));
  show(view.tab);
  if (view.opened === undefined && !app.dirty) view.opened = pageState(view); // what "nothing changed" is measured against
}

// --- the page image: zoom, pan, follow -------------------------------------------------------------

function buildViewer(view) {
  const { actId, pageNumber } = view;
  view.image = el("img", { src: `/api/documents/${encodeURIComponent(actId)}/pages/${pageNumber}/image`, alt: `Original page ${pageNumber}`, draggable: "false" });
  view.overlay = el("div", { class: "region", hidden: true });
  view.lineOverlay = el("div", { class: "region line", hidden: true });
  const frame = el("div", { class: "frame" }, originalPage(view.image, (seen) => { view.pageSeen = seen; if (view.refreshSave) view.refreshSave(); }), view.overlay, view.lineOverlay);
  const turned = turning(frame, view.image, () => `${view.actId}:${view.pageNumber}`);
  const label = el("span", { class: "muted zoom-label" });
  // The sheet is as wide as the zoomed page, so the tools can stay in view while the page is moved sideways.
  const sheet = el("div", { class: "sheet" });
  const viewer = el("div", { class: "viewer" }, sheet);
  const setZoom = (value, anchor) => {
    const before = { w: turned.holder.offsetWidth, h: turned.holder.offsetHeight };
    app.zoom = Math.max(1, Math.min(4, value));
    sheet.style.setProperty("--zoom", app.zoom);
    label.textContent = `${Math.round(app.zoom * 100)}%`;
    if (anchor) { // keep the point under the pointer where it was
      const ratio = turned.holder.offsetWidth / before.w;
      viewer.scrollLeft = (viewer.scrollLeft + anchor.x) * ratio - anchor.x;
      viewer.scrollTop = (viewer.scrollTop + anchor.y) * (turned.holder.offsetHeight / before.h) - anchor.y;
    }
  };
  const follow = el("input", { type: "checkbox", checked: app.follow !== false, on: { change: (e) => { app.follow = e.target.checked; } } });
  sheet.append(
    el("div", { class: "viewer-tools" },
      el("button", { class: "small", title: "Zoom out", text: "−", on: { click: () => setZoom(app.zoom / 1.25) } }),
      label,
      el("button", { class: "small", title: "Zoom in (or Ctrl/Cmd + scroll)", text: "+", on: { click: () => setZoom(app.zoom * 1.25) } }),
      el("button", { class: "small", title: "Fit the page width", text: "Fit", on: { click: () => setZoom(1) } }),
      turned.button,
      el("label", { class: "muted", title: "Keep the image on the text you are reading" }, follow, " follow text"),
      el("span", { class: "muted hint", text: "Drag to move when zoomed. Click the page to find its text." }),
      view.detail.source.official_url
        ? el("a", {
            href: view.detail.source.official_url,
            target: "_blank",
            rel: "noopener noreferrer",
            title: view.detail.source.is_mirror
              ? `${view.detail.source.mirror || "Retrieval mirror"} (${view.detail.source.official_url}) — mirror copy, not an official publication link`
              : view.detail.source.official_url,
            text: view.detail.source.is_mirror ? "Retrieved copy (mirror) ↗" : "Official source ↗",
          })
        : null),
    turned.holder);
  viewer.addEventListener("wheel", (event) => {
    if (!event.ctrlKey && !event.metaKey) return;
    event.preventDefault();
    const box = viewer.getBoundingClientRect();
    setZoom(app.zoom * (event.deltaY < 0 ? 1.12 : 1 / 1.12), { x: event.clientX - box.left, y: event.clientY - box.top });
  }, { passive: false });
  let drag = null;
  frame.addEventListener("pointerdown", (event) => { drag = { x: event.clientX, y: event.clientY, left: viewer.scrollLeft, top: viewer.scrollTop, moved: false }; });
  window.addEventListener("pointermove", (event) => {
    if (!drag) return;
    const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
    if (Math.abs(dx) + Math.abs(dy) > 4) drag.moved = true;
    if (drag.moved && app.zoom > 1) { viewer.scrollLeft = drag.left - dx; viewer.scrollTop = drag.top - dy; frame.classList.add("dragging"); }
  });
  window.addEventListener("pointerup", (event) => {
    if (drag && !drag.moved && frame.contains(event.target)) imageClicked(view, event);
    drag = null;
    frame.classList.remove("dragging");
  });
  setZoom(app.zoom || 1);
  return viewer;
}

const norm = (value) => words(value).map((w) => w.toLowerCase().replace(/[^0-9a-z]/g, "")).filter(Boolean);

// The printed line the cursor is on. The same word is often printed more than once (a date, "Act",
// "2%"), so every place it stands is weighed by the words around it, across the line ends.
function showLine(view) {
  if (!view.surface || !view.page.lines || !view.page.lines.length) return;
  const { before, after } = view.surface.caretContext();
  // The whole word at the cursor (it may sit mid-word), with its neighbours either side.
  const left = norm(before), right = norm(after);
  const midWord = /\S$/.test(before) && /^\S/.test(after);
  const word = midWord ? (left.pop() || "") + (right.shift() || "") : right.shift() || left.pop() || "";
  const region = view.overlay.hidden ? null : view.currentRegion;
  const inside = (line) => region && line.box[1] >= region.box[1] - 0.01 && line.box[3] <= region.box[3] + 0.01;
  const printed = view.page.lines.flatMap((line) => norm(line.text).map((text) => ({ text, line })));
  // A neighbour counts most in its own place, and still counts a word or two off it: a reading may drop or split a word.
  const agree = (at, words, step) => words.slice(0, 8).reduce((sum, text, k) => {
    const place = at + step * (k + 1);
    if (printed[place] && printed[place].text === text) return sum + (k ? 1 : 2);
    return sum + ([-2, -1, 1, 2].some((off) => (place + off - at) * step > 0 && printed[place + off] && printed[place + off].text === text) ? 0.5 : 0);
  }, 0);
  left.reverse();
  let best = null;
  if (word) printed.forEach(({ text, line }, at) => {
    const score = (text === word ? 3 : 0) + agree(at, left, -1) + agree(at, right, 1) + (inside(line) ? 0.75 : 0);
    if (score < 3 || (best && score <= best.score)) return;
    // A word the check reading lacks is shown by the line of the word after it, or before it.
    const beside = text === word ? null : [[at + 1, right[0]], [at - 1, left[0]]].find(([place, words]) => words && printed[place] && printed[place].text === words);
    best = { score, line: beside ? printed[beside[0]].line : line };
  });
  if (best) placeBox(view.lineOverlay, best.line.box);
  else view.lineOverlay.hidden = true;
}

function placeBox(box, [x0, y0, x1, y1]) {
  Object.assign(box.style, { left: `${x0 * 100}%`, top: `${y0 * 100}%`, width: `${(x1 - x0) * 100}%`, height: `${(y1 - y0) * 100}%` });
  box.hidden = false;
}

let followTimer = null;
window.addEventListener("scroll", () => {
  const view = app.view;
  if (!view || app.follow === false || view.tab !== "edit" || !view.surface || !location.hash.includes("/page/")) return;
  clearTimeout(followTimer);
  followTimer = setTimeout(() => {
    const blocks = [...document.querySelectorAll(".surface .ProseMirror > *")];
    const index = blocks.findIndex((b) => b.getBoundingClientRect().bottom > 140);
    const units = view.surface.units();
    if (index >= 0 && units[index]) showRegion(view, regionFor(view, units[index]));
  }, 120);
}, { passive: true });

// --- drafts: unsaved work survives a crash or an accidental close ----------------------------------

const DRAFT_MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000;
const draftKey = (view) => `oa-draft:${view.actId}:${view.pageNumber}`;

function draftExpired(draft) {
  const ts = draft && draft.at ? Date.parse(draft.at) : NaN;
  return !Number.isFinite(ts) || (Date.now() - ts > DRAFT_MAX_AGE_MS);
}

function isSameAuthor(author) {
  if (!author || !app.me) return false;
  return author === app.me.email || author === app.me.name;
}

function draftRevisionNotice(base, when, expected, latestAuthor, checkHint) {
  if (isSameAuthor(latestAuthor)) {
    return `You were editing revision ${base} (${when}); revision ${expected} was already saved under your account. Discard this older draft unless you want to put it back.`;
  }
  const who = latestAuthor ? operatorName(latestAuthor) : "someone";
  return `You were editing revision ${base} (${when}); ${who} has since saved revision ${expected}. Restoring puts your version back — ${checkHint}`;
}

const pageState = (view) => JSON.stringify([currentUnits(view), view.resolutions, view.comment || ""]);

function writeDraft(view) {
  try {
    localStorage.setItem(draftKey(view), JSON.stringify({
      base: view.expected,
      author: (app.me && app.me.email) || "",
      at: new Date().toISOString(),
      units: currentUnits(view),
      resolutions: view.resolutions,
      comment: view.comment,
      apart: Boolean(view.joinDismissed),
    }));
    if (view.opened && pageState(view) === view.opened) {
      // Everything was undone: the page is as it was opened, so there is nothing to lose or to restore.
      clearDraft(view);
      app.dirty = false;
      if (view.dirtyBadge) view.dirtyBadge.hidden = true;
    }
  } catch { /* storage unavailable: the unload warning still protects the work */ }
}

function saveDraft(view, { immediate = false } = {}) {
  clearTimeout(view.draftTimer);
  if (immediate) return writeDraft(view);
  view.draftTimer = setTimeout(() => writeDraft(view), 700);
}

function loadDraft(view) {
  let draft = null;
  try { draft = JSON.parse(localStorage.getItem(draftKey(view)) || "null"); } catch { draft = null; }
  if (!draft || typeof draft !== "object") return null;
  if (draftExpired(draft)) { clearDraft(view); return null; }
  const sameUnits = JSON.stringify(draft.units || []) === JSON.stringify(view.units || []);
  const sameRes = JSON.stringify(draft.resolutions || {}) === JSON.stringify(view.resolutions || {});
  const sameComment = (draft.comment || "") === (view.comment || "");
  if (sameUnits && sameRes && sameComment) { clearDraft(view); return null; }
  return draft;
}

function clearDraft(view) {
  clearTimeout(view.draftTimer);
  try { localStorage.removeItem(draftKey(view)); } catch { /* nothing to clear */ }
}

function draftBanner(view, draft) {
  const when = stamp(draft.at);
  const current = draft.base === view.expected;
  const latestAuthor = view.page.latest && view.page.latest.author;
  const banner = el("div", { class: "card draft" },
    el("strong", { text: "Unsaved changes found. " }),
    current ? `You were editing this page (${when}) and did not save.`
      : draftRevisionNotice(draft.base, when, view.expected, latestAuthor, "check the Changes tab before saving."),
    " ",
    el("button", { class: "small primary", text: "Restore my changes", on: { click: () => {
      view.units = draft.units; view.resolutions = draft.resolutions || {}; view.comment = draft.comment || "";
      view.join = joinOf(draft.units); view.joinDismissed = Boolean(draft.apart);
      view.draftHandled = true; app.dirty = true;
      banner.remove(); view.showTab("edit"); view.dirtyBadge.hidden = false; refreshJoin(view);
    } } }), " ",
    el("button", { class: "small", text: "Discard them", on: { click: () => { clearDraft(view); view.draftHandled = true; banner.remove(); } } }));
  return banner;
}

// --- keyboard flag review ---------------------------------------------------------------------------

function visibleOpenFlags(view) {
  if (!view.surface) return [];
  const known = new Map(view.page.flags.map((f) => [f.id, f]));
  return view.surface.openFlags().map((d) => known.get(d.id)).filter((f) => f && !view.resolutions[f.id] && (view.showLow || f.severity !== "low"));
}

function gotoFlag(view, step) {
  const flags = visibleOpenFlags(view);
  if (!flags.length) {
    const open = view.page.flags.filter((f) => !view.resolutions[f.id] && (view.showLow || f.severity !== "low")).length;
    return toast(open ? `${plural(open, "open flag has", "open flags have")} no place in the text: decide ${open === 1 ? "it" : "them"} in the flag list` : "No open flags on this page");
  }
  const at = flags.findIndex((f) => f.id === view.openFlagId);
  // A flag just decided has left the list, and the one after it stands in its place.
  const to = at >= 0 ? at + step : (view.flagAt || 0) + Math.min(step, 0);
  view.flagAt = (to + flags.length) % flags.length;
  const next = flags[view.flagAt];
  view.surface.reveal(next.id);
  setTimeout(() => {
    // A flag with no words of its own (an article missing from this version) has no place in the
    // text: its card opens under the flag bar instead.
    const node = view.surface.flagElement(next.id) || document.querySelector(".flag-bar");
    if (node) { node.scrollIntoView({ block: "center" }); openFlag(view, next.id, node.getBoundingClientRect()); }
  }, 0);
}

function actOnFlag(code) {
  const pop = document.querySelector(".popover");
  if (!pop) return toast(`Open a flag first (${FLAG_KEYS}N)`);
  const buttons = [...pop.querySelectorAll("button")];
  const pick = (test) => buttons.find((b) => test(b.textContent));
  const choice = {
    KeyK: () => pick((t) => t.startsWith("Keep as read")),
    KeyD: () => pick((t) => t === "Dismiss"),
    KeyE: () => pick((t) => t === "I corrected it"),
  }[code];
  // Unavailable readings still occupy their row. Do not shift a shortcut
  // onto the next reader when the current reader has no safe replacement.
  const button = choice ? choice() : buttons.find(b => b.getAttribute("data-reading-key") === code);
  if (button) { button.click(); if (app.view) setTimeout(() => gotoFlag(app.view, 0), 50); }
}

// What ingestion/compare.py calls a low flag.
const MINOR = "Minor flags are punctuation and capitals, words read in another place, and words only one check reading has differently.";

function showMinor(view, on) {
  view.showLow = on; currentUnits(view); view.showTab("edit");
}

function resolveLow(view) {
  const low = view.page.flags.filter((f) => f.severity === "low" && !view.resolutions[f.id]);
  if (low.length && !view.showLow) {  // nothing is kept that was never on the screen
    showMinor(view, true);
    return toast(`${plural(low.length, "minor flag is", "minor flags are")} now shown: compare with the page, then keep`);
  }
  if (low.length) view.surface.resolve(low.map(f => f.id), { decision: "keep", reader: "", note: "minor difference" });
  toast(low.length ? `Kept ${plural(low.length, "minor difference", "minor differences")} as read` : "No minor flags open");
}

// The flag shortcuts. On a Mac, Option with a letter types a character (Option+E is the accent of é), so
// there they are Ctrl+Shift, which types nothing and is no system or screen-reader key; elsewhere Alt with a
// letter types nothing, and they are Alt (findings 2026-11-16, item 22).
const MAC = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
const FLAG_KEYS = MAC ? "Ctrl+Shift+" : "Alt+";
const flagKeys = (event) =>
  MAC ? event.ctrlKey && event.shiftKey && !event.altKey && !event.metaKey : event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey;

document.addEventListener("keydown", (event) => {
  const view = app.view;
  if (!view || view.tab !== "edit" || !view.surface || !location.hash.includes("/page/")) return;
  if (!flagKeys(event)) return;
  const actions = {
    KeyN: () => gotoFlag(view, 1), KeyP: () => gotoFlag(view, -1), KeyL: () => resolveLow(view),
    KeyK: () => actOnFlag("KeyK"), KeyD: () => actOnFlag("KeyD"), KeyE: () => actOnFlag("KeyE"),
    Digit1: () => actOnFlag("Digit1"), Digit2: () => actOnFlag("Digit2"), Digit3: () => actOnFlag("Digit3"),
  };
  const action = actions[event.code];
  if (!action) return;
  event.preventDefault();
  event.stopPropagation();
  action();
}, true);

// --- linking text and image ---------------------------------------------------------------------------

function regionFor(view, unit) {
  const target = fold(unitText(unit));
  if (!target) return null;
  return view.page.regions.find((r) => r.role !== "pageHeader" && r.role !== "pageFooter" && fold(r.text) && (fold(r.text).startsWith(target) || target.startsWith(fold(r.text))))
    || view.page.regions.find((r) => fold(r.text).split(" ").slice(0, 3).join(" ") === target.split(" ").slice(0, 3).join(" "));
}

function showRegion(view, region) {
  view.currentRegion = region;
  if (!region) { view.overlay.hidden = true; return; }
  placeBox(view.overlay, region.box);
  const viewer = view.overlay.closest(".viewer");
  // Where the box belongs, not where it is drawn: it is still gliding there from the last one.
  const page = view.overlay.closest(".frame"), at = page.getBoundingClientRect(), pane = viewer.getBoundingClientRect();
  const [x0, y0, x1, y1] = region.box;
  const [across, down, share] = [[x0, y0, x1 - x0], [1 - y1, x0, y1 - y0], [1 - x1, 1 - y1, x1 - x0], [y0, 1 - x1, y1 - y0]][page.dataset.turn || 0];
  const top = at.top + down * at.height - pane.top + viewer.scrollTop, left = at.left + across * at.width - pane.left + viewer.scrollLeft, width = share * at.width;
  const outside = top < viewer.scrollTop + 30 || top > viewer.scrollTop + viewer.clientHeight - 60
    || left < viewer.scrollLeft || left + Math.min(width, viewer.clientWidth) > viewer.scrollLeft + viewer.clientWidth;
  if (outside) viewer.scrollTo({ top: top - viewer.clientHeight / 3, left: Math.max(0, left - 20), behavior: "smooth" });
}

function imageClicked(view, event) {
  const rect = view.image.getBoundingClientRect();
  const across = (event.clientX - rect.left) / rect.width, down = (event.clientY - rect.top) / rect.height;
  const [x, y] = [[across, down], [down, 1 - across], [1 - across, 1 - down], [1 - down, across]][view.image.closest(".frame").dataset.turn || 0];
  const region = view.page.regions.find((r) => x >= r.box[0] && x <= r.box[2] && y >= r.box[1] && y <= r.box[3]);
  if (!region) return;
  showRegion(view, region);
  if (view.tab !== "edit" || !view.surface) return;
  const target = fold(region.text);
  const units = view.surface.units();
  const index = units.findIndex((u) => { const t = fold(unitText(u)); return t && (t.startsWith(target) || target.startsWith(t)); });
  if (index >= 0) showUnit(view, index);
}

// --- the editing tab --------------------------------------------------------------------------------

// A toolbar button for an editing command. It keeps the text selection when clicked; `on` and
// `can` read the editor's status (updateToolbar), so it shows where it applies and whether it is on.
function tool(view, { label, name, title, command, on, can, cls = "" }) {
  const button = el("button", { type: "button", class: `small ${cls}`.trim(), title, "aria-label": name, "aria-pressed": on ? "false" : null }, label);
  button.addEventListener("mousedown", (event) => event.preventDefault());
  button.addEventListener("click", () => { view.surface.run(command); updateToolbar(view); });
  view.tools.push({ button, on, can });
  return button;
}

function updateToolbar(view) {
  if (!view.surface || !view.toolbar) return;
  const status = view.surface.status();
  const editable = app.me.roles.includes("reviewer");
  for (const { button, on, can } of view.tools) {
    button.disabled = !editable || (can ? !can(status) : false);
    if (on) {
      const pressed = Boolean(on(status));
      button.classList.toggle("on", pressed);
      button.setAttribute("aria-pressed", String(pressed));
    }
  }
  view.headingTools.classList.toggle("on", status.kind === "heading");
  view.tableTools.classList.toggle("on", status.inTable);
  rove(view.toolbar);
  if (view.findBar && !view.findBar.hidden) showFindStatus(view, status.find);
}

// The toolbar is one stop for Tab; the arrow keys move along it (WAI-ARIA toolbar pattern), Escape
// goes back to the text. In the text, Escape or Alt+F10 comes to the toolbar.
const shown = (item) => {
  if (item.closest("[hidden]")) return false;
  const menu = item.closest("details");
  return !menu || menu.open || item.localName === "summary";
};
const toolbarItems = (toolbar) => [...toolbar.querySelectorAll("button, input[type=checkbox], summary")].filter((item) => !item.disabled && shown(item));

function rove(toolbar, focus) {
  const items = toolbarItems(toolbar);
  const current = focus || items.find((item) => item.tabIndex === 0) || items[0];
  for (const item of toolbar.querySelectorAll("button, input[type=checkbox], summary")) item.tabIndex = item === current ? 0 : -1;
  if (focus) focus.focus();
}

function toolbarKeys(view, event) {
  if (event.target.matches("input[type=text], input[type=search]")) return;
  const items = toolbarItems(view.toolbar);
  const at = items.indexOf(document.activeElement);
  const move = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: items.length - 1 }[event.key];
  if (move !== undefined) {
    event.preventDefault();
    rove(view.toolbar, items[(move + items.length) % items.length]);
  } else if (event.key === "Escape") {
    event.preventDefault();
    view.surface.view.focus();
  }
}

function focusToolbar(view) {
  const items = toolbarItems(view.toolbar);
  rove(view.toolbar, items.find((item) => item.tabIndex === 0) || items[0]);
}

// Find and replace on this page (Ctrl/Cmd+F). The document page finds and replaces across every page.
function findBar(view) {
  const canEdit = app.me.roles.includes("reviewer");
  const query = el("input", { type: "search", placeholder: "Find on this page", "aria-label": "Find on this page" });
  const replacement = el("input", { type: "text", placeholder: "Replace with", "aria-label": "Replace with", disabled: !canEdit });
  const matchCase = el("input", { type: "checkbox", "aria-label": "Match case" });
  const wholeWord = el("input", { type: "checkbox", "aria-label": "Whole words" });
  const count = el("span", { class: "muted find-count", "aria-live": "polite" });
  const S = () => view.surface, C = window.ReviewEditor.commands;
  const search = () => showFindStatus(view, S().find(query.value, { matchCase: matchCase.checked, wholeWord: wholeWord.checked }));
  const step = (direction) => { S().run(C.findNext(direction), { focus: false }); showFindStatus(view, S().findStatus()); };
  const replaceAll = () => {
    const { count: total } = S().findStatus();
    if (total && S().run(C.replaceAll(replacement.value), { focus: false })) toast(`Replaced ${total} on this page (one undo takes it back)`);
    search();
  };
  query.addEventListener("input", search);
  query.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); if (event.isComposing || event.keyCode === 229) return; step(event.shiftKey ? -1 : 1); } });
  replacement.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); if (event.isComposing || event.keyCode === 229) return; S().run(C.replaceOne(replacement.value), { focus: false }); search(); } });
  [matchCase, wholeWord].forEach((box) => box.addEventListener("change", search));
  const bar = el("div", { class: "findbar-page", role: "search", hidden: true },
    query, el("button", { type: "button", class: "small", title: "Previous match (Shift+Enter)", "aria-label": "Previous match", text: "↑", on: { click: () => step(-1) } }),
    el("button", { type: "button", class: "small", title: "Next match (Enter, or Ctrl/Cmd+G in the text)", "aria-label": "Next match", text: "↓", on: { click: () => step(1) } }),
    count, replacement,
    el("button", { type: "button", class: "small", text: "Replace", disabled: !canEdit, on: { click: () => { S().run(C.replaceOne(replacement.value), { focus: false }); search(); } } }),
    el("button", { type: "button", class: "small", text: "Replace all", disabled: !canEdit, on: { click: replaceAll } }),
    el("label", { class: "muted small" }, matchCase, " Match case"),
    el("label", { class: "muted small" }, wholeWord, " Whole words"),
    el("button", { type: "button", class: "small", title: "Close (Escape)", "aria-label": "Close find", text: "✕", on: { click: () => closeFind(view) } }));
  bar.addEventListener("keydown", (event) => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); closeFind(view); } });
  bar.query = query;
  bar.count = count;
  bar.search = search;
  return bar;
}

function showFindStatus(view, { count, current }) {
  const bar = view.findBar;
  bar.count.textContent = !bar.query.value ? "" : !count ? "No matches" : current ? `${current} of ${count}` : `${count} match${count === 1 ? "" : "es"}`;
}

function openFind(view) {
  const bar = view.findBar;
  bar.hidden = false;
  // The words selected (on one line) are what to find, as in a word processor.
  const { from, to } = view.surface.view.state.selection;
  const selected = view.surface.view.state.doc.textBetween(from, to, "\n");
  if (selected && selected.length <= 200 && !selected.includes("\n")) bar.query.value = selected;
  bar.query.focus();
  bar.query.select();
  bar.search();
}

function closeFind(view) {
  view.findBar.hidden = true;
  view.surface.find("");
  view.surface.view.focus();
}

function alignIcon(side) {
  // Four lines of text drawn in SVG (inline elements are allowed; inline styles are not).
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 16 14");
  svg.setAttribute("width", "16");
  svg.setAttribute("height", "14");
  svg.setAttribute("aria-hidden", "true");
  [[16, 2], [10, 6], [14, 10], [8, 13]].forEach(([width, y], i) => {
    const line = document.createElementNS(ns, "rect");
    if (side === "justify") width = 16;
    const x = side === "left" || side === "justify" ? 0 : side === "right" ? 16 - width : (16 - width) / 2;
    line.setAttribute("x", x); line.setAttribute("y", y - (i === 3 ? 0 : 1)); line.setAttribute("width", width); line.setAttribute("height", "1.6");
    line.setAttribute("fill", "currentColor");
    svg.append(line);
  });
  return svg;
}

function editTab(view, pausedState) {
  const canEdit = app.me.roles.includes("reviewer");
  // The version's language, so the browser checks spelling and hyphenates in Kinyarwanda or French.
  const mount = el("div", { class: `surface layout ${remember("restored") === "1" ? "show-restored" : ""}`, lang: view.detail.act.language || undefined });
  const surface = window.ReviewEditor.createEditor(mount, {
    pausedState,
    units: view.units,
    machineUnits: view.machineUnits,
    flags: view.page.flags,
    visibleFlag: (f) => !view.resolutions[f.id] && (view.showLow || f.severity !== "low"),
    editable: canEdit,
    label: `Text of page ${view.pageNumber}`,
    onChange: (readings, highlightsChanged) => {
      // Apply, Undo and Redo must update the same decisions used by the
      // high-flag warning, the draft and the next save.
      for (const { id, resolution } of readings) {
        if (resolution === null) delete view.resolutions[id];
        else view.resolutions[id] = resolution;
      }
      if (readings.length || highlightsChanged) refreshFlags(view);
      if (canEdit) drawPageHints(view);
      changed(view, { immediate: Boolean(readings.length) });
    },
    onFlagClick: (id, rect) => openFlag(view, id, rect),
    onUnitFocus: (index) => { const units = view.surface ? view.surface.units() : view.units; showRegion(view, units[index] ? regionFor(view, units[index]) : null); },
    onSelect: () => setTimeout(() => { showLine(view); updateToolbar(view); }, 0),
    onMarkerEdit: (value, apply, rect) => openMarkerEditor(view, value, apply, rect),
    onFind: () => openFind(view),
    onEscape: () => focusToolbar(view),
    onNotice: (message) => toast(message),
  });
  view.surface = surface;
  view.tools = [];
  const C = window.ReviewEditor.commands;
  const t = (spec) => tool(view, spec);
  const format = (type, label, name, keys) => t({ label, name, title: `${name} (${keys})`, cls: `mark-${type}`, command: C.mark(type), on: (s) => s.formats[type].on,
    can: (s) => s.formats[type].can });
  const group = (label, ...buttons) => el("div", { class: "tool-group", role: "group", "aria-label": label, title: label }, buttons);
  // The heading ranks and the table commands are menus, so the toolbar keeps its size when the
  // cursor enters a table.
  const toolMenu = (name, title, ...buttons) => {
    const menu = el("details", { class: "tool-menu" }, el("summary", { class: "small", title, text: `${name} ▾` }),
      el("div", { role: "group", "aria-label": name }, buttons));
    menu.addEventListener("click", (event) => { if (event.target.closest("button")) menu.open = false; });
    menu.addEventListener("keydown", (event) => { if (event.key === "Escape" && menu.open) { event.stopPropagation(); menu.open = false; menu.querySelector("summary").focus(); } });
    return menu;
  };
  const RANK_USE = { 1: "the title", 2: "a part or chapter", 3: "an article or section title; a heading with no rank is shown as this", 4: "a heading under those" };
  view.headingTools = toolMenu("Heading", "Heading and its rank as printed (Ctrl/Cmd+Alt+1 makes a heading; pressed again on a heading, the next rank down)",
    ...window.ReviewEditor.RANKS.map((rank) => t({ label: `Heading ${rank}`, cls: `rank-${rank}`, title: `Heading ${rank}: ${RANK_USE[rank]}`, command: C.rank(rank),
      on: (s) => s.kind === "heading" && s.rank === rank })));
  view.tableTools = toolMenu("Table", "Table commands: put the cursor in a table, or select cells by dragging across them",
    t({ label: "Insert paragraph above", title: "Start a paragraph above this table: for words printed before a table that begins the page", command: C.addParagraphBefore, can: (s) => s.can.addParagraphBefore }),
    t({ label: "Insert paragraph below", title: "Start a paragraph below this table: for words printed after a table that ends the page", command: C.addParagraphAfter, can: (s) => s.can.addParagraphAfter }),
    t({ label: "Insert row above", title: "Insert a row above", command: C.addRowBefore, can: (s) => s.can.addRowBefore }),
    t({ label: "Insert row below", title: "Insert a row below (Tab in the last cell)", command: C.addRowAfter, can: (s) => s.can.addRowAfter }),
    t({ label: "Insert column left", title: "Insert a column to the left", command: C.addColumnBefore, can: (s) => s.can.addColumnBefore }),
    t({ label: "Insert column right", title: "Insert a column to the right", command: C.addColumnAfter, can: (s) => s.can.addColumnAfter }),
    t({ label: "Merge cells", title: "Merge the selected cells (drag across cells, or Shift+arrow keys, to select them); their words are kept", command: C.mergeCells, can: (s) => s.can.mergeCells }),
    t({ label: "Split cell", title: "Split a merged cell back into its rows and columns", command: C.splitCell, can: (s) => s.can.splitCell }),
    t({ label: "Header row", title: "Make this row (and those above it) header rows, or this row (and those below it) body rows", command: C.toggleHeaderRow, on: (s) => s.headerRow, can: (s) => s.can.toggleHeaderRow }),
    t({ label: "Mark illegible", title: "Mark the selected cells illegible: words are printed there but cannot be read on the page. A marked cell is empty in the published text; in an operative or schedule table it stops approval until it is filled", command: C.markIllegible, on: (s) => s.cellState === "illegible", can: (s) => s.can.markIllegible }),
    t({ label: "Mark unsupported", title: "Mark the selected cells unsupported: what is printed there is not text, such as a figure, map, seal or signature", command: C.markUnsupported, on: (s) => s.cellState === "unsupported", can: (s) => s.can.markUnsupported }),
    t({ label: "Clear state", title: "Take the illegible or unsupported mark off the selected cells", command: C.clearCellState, can: (s) => s.can.clearCellState }),
    t({ label: "Delete row", title: "Delete the selected rows", command: C.deleteRow, cls: "danger-text", can: (s) => s.can.deleteRow }),
    t({ label: "Delete column", title: "Delete the selected columns", command: C.deleteColumn, cls: "danger-text", can: (s) => s.can.deleteColumn }),
    t({ label: "Delete table", title: "Delete this table", command: C.deleteTable, cls: "danger-text", can: (s) => s.can.deleteTable }));
  view.findBar = findBar(view);
  const toolbar = el("div", { class: "toolbar", role: "toolbar", "aria-label": "Editing" },
    group("Structure",
      view.headingTools,
      t({ label: "Paragraph", title: "Paragraph (Ctrl/Cmd+Alt+2)", command: C.kind("paragraph"), on: (s) => s.kind === "paragraph" }),
      t({ label: "List item", title: "List item (Ctrl/Cmd+Alt+3)", command: C.kind("list_item"), on: (s) => s.kind === "list_item" }),
      t({ label: "⇤", name: "Outdent", title: "Outdent (Shift+Tab)", command: C.level(-1), can: (s) => Boolean(s.kind) }),
      t({ label: "⇥", name: "Indent", title: "Indent (Tab)", command: C.level(1), can: (s) => Boolean(s.kind) }),
      t({ label: "Split into lines", title: "Give each item of the list the cursor is in its own line: for a list that was read as one paragraph (“1. … 2. … 3. …”)", command: C.splitItems, can: (s) => s.can.splitItems })),
    group("Text",
      format("strong", "B", "Bold", "Ctrl/Cmd+B"),
      format("em", "I", "Italic", "Ctrl/Cmd+I"),
      format("underline", "U", "Underline", "Ctrl/Cmd+U"),
      format("sup", "x²", "Superscript", "Ctrl/Cmd+."),
      format("sub", "x₂", "Subscript", "Ctrl/Cmd+,")),
    group("Alignment",
      t({ label: alignIcon("left"), name: "Align left", title: "Align left (Ctrl/Cmd+Alt+L)", cls: "icon", command: C.align("left"), on: (s) => s.align === "left", can: (s) => Boolean(s.kind) }),
      t({ label: alignIcon("center"), name: "Centre", title: "Centre (Ctrl/Cmd+Alt+E)", cls: "icon", command: C.align("center"), on: (s) => s.align === "center", can: (s) => Boolean(s.kind) }),
      t({ label: alignIcon("right"), name: "Align right", title: "Align right (Ctrl/Cmd+Alt+R)", cls: "icon", command: C.align("right"), on: (s) => s.align === "right", can: (s) => Boolean(s.kind) }),
      t({ label: alignIcon("justify"), name: "Justify", title: "Justify (Ctrl/Cmd+Alt+J). Select several paragraphs, or Ctrl/Cmd+A, to change them all.", cls: "icon", command: C.align("justify"), on: (s) => s.align === "justify", can: (s) => Boolean(s.kind) })),
    group("Insert",
      t({ label: "+ Margin note", title: "Add a margin note (Ctrl/Cmd+Alt+N)", command: C.addNote, can: (s) => s.can.addNote }),
      t({ label: "Note ↑", name: "Move note up", title: "Move this margin note to the previous paragraph (Alt+Shift+↑)", command: C.moveNote(-1), can: (s) => s.inNote }),
      t({ label: "Note ↓", name: "Move note down", title: "Move this margin note to the next paragraph (Alt+Shift+↓)", command: C.moveNote(1), can: (s) => s.inNote }),
      t({ label: "+ Table", title: "Insert a table after this unit", command: C.insertTable, can: (s) => s.can.insertTable }),
      view.tableTools),
    group("History",
      t({ label: "↶", name: "Undo", title: "Undo (Ctrl/Cmd+Z)", command: C.undo }),
      t({ label: "↷", name: "Redo", title: "Redo (Ctrl/Cmd+Shift+Z)", command: C.redo })),
    el("button", { type: "button", class: "small", title: "Find and replace on this page (Ctrl/Cmd+F)", text: "Find", on: { click: () => openFind(view) } }),
    el("label", { class: "muted small", title: "Numbers the main reading missed and the check readings supplied" },
      el("input", { type: "checkbox", checked: remember("restored") === "1", on: { change: (e) => { remember("restored", e.target.checked ? "1" : "0"); mount.classList.toggle("show-restored", e.target.checked); } } }),
      " mark restored numbers"),
    el("details", { class: "keys" }, el("summary", { text: "Keys" }),
      el("div", { class: "muted", tabindex: "0", role: "region", "aria-label": "Keys" },
        el("p", { text: "Type to correct words. Enter splits a paragraph (at its very start, it opens an empty one above); Backspace at its start joins it to the one above, Delete at its end joins the one below. Tab / Shift+Tab change the level. Ctrl/Cmd+Alt+L, E, R, J align left, centre, right or justify; with several paragraphs selected (or Ctrl/Cmd+A) they all change. Double-click a section number to change it." }),
        el("p", { text: "Headings: Ctrl/Cmd+Alt+1 makes a heading; pressed again on a heading, it steps the rank down (Heading 1, 2, 3, 4, then 1 again). Heading ▾ sets the rank as printed: 1 the title, 2 a part or chapter, 3 an article or section title. Ctrl/Cmd+Alt+2 makes a paragraph and Ctrl/Cmd+Alt+3 a list item; neither has a rank." }),
        el("p", { text: "Bold, italic and the rest work as in a word processor: on a selection that is only partly bold, B makes all of it bold. They apply to words in paragraphs, table cells and captions (select several cells to format them all), not to section numbers or margin notes (those hold plain text)." }),
        el("p", { text: "Tables: Tab / Shift+Tab move between cells (Tab in the last cell adds a row). Drag across cells, or Shift+arrow keys, to select several; then Table ▾ › Merge cells, or type to replace their words. The Table menu also adds and deletes rows and columns, splits merged cells, marks header rows, and marks cells illegible or unsupported when they cannot be transcribed. To write before a table that begins the page or after one that ends it, put the cursor in the table: Table ▾ › Insert paragraph above, or below." }),
        el("p", { text: "Paste: text from Word, a web page or a PDF becomes paragraphs, headings, list items and tables; bold, italic, underline, superscript and subscript are kept, fonts and colours are not." }),
        el("p", { text: "Margin notes: click into a note, then Note ↑ / Note ↓ (Alt+Shift+↑ / ↓) moves it to the paragraph it belongs beside." }),
        el("p", { text: `Flags: ${FLAG_KEYS}N next, ${FLAG_KEYS}P previous; then ${FLAG_KEYS}1 / ${FLAG_KEYS}2 / ${FLAG_KEYS}3 use the first, second or third check reading when available, ${FLAG_KEYS}K keep as read, ${FLAG_KEYS}E I corrected it, ${FLAG_KEYS}D dismiss. ${FLAG_KEYS}L keeps all punctuation-only differences.` }),
        el("p", { text: "Ctrl/Cmd+F find and replace on this page (Ctrl/Cmd+G next match). Escape or Alt+F10 goes to the toolbar; there the arrow keys move along it and Escape returns to the text. Ctrl/Cmd+S save as checked; Ctrl/Cmd+Enter save as checked and go to the next page. Ctrl/Cmd + scroll zooms the page image." }))),
    // Far from the save buttons: it discards this page's corrections (after asking; nothing is saved).
    canEdit ? el("button", { type: "button", class: "small restore", title: "Puts back the machine reading of this page only, as it was before anyone edited it. Unsaved edits and flag decisions on this page are cleared. Nothing changes until you save, and earlier revisions stay in History.", text: "Reset page to machine reading…", on: { click: () => restoreMachineReading(view) } }) : null,
    view.findBar);
  toolbar.addEventListener("keydown", (event) => toolbarKeys(view, event));
  view.toolbar = toolbar;
  updateToolbar(view);
  const list = flagList(view);
  view.hintBar = el("div", { class: "page-hints", "aria-live": "polite" });
  if (canEdit) drawPageHints(view);
  return [list, view.hintBar, toolbar, mount, saveBar(view)];
}

// The cursor goes to a paragraph, and the paragraph to where it can be read: between the bars that stay on
// the screen. The editor itself only brings it into the window, which on a phone is behind them.
function showUnit(view, index) {
  view.surface.focusUnit(index);
  const at = document.getSelection().anchorNode;
  const words = at && (at.nodeType === Node.ELEMENT_NODE ? at : at.parentElement);
  const save = document.querySelector(".savebar");
  if (!words) return;
  words.scrollIntoView({ block: "center" });
  const above = Math.max(0, view.toolbar.getBoundingClientRect().bottom) + 8;
  const below = Math.min(window.innerHeight, save ? save.getBoundingClientRect().top : Infinity) - 8;
  const box = words.getBoundingClientRect();
  // Its first line first, where the space between the bars is less than the paragraph.
  if (box.top < above || box.bottom > below) window.scrollBy(0, box.top - above);
}

// What the machine got wrong about the page itself, each with the way to put it right. It goes once the text
// no longer has it. Nothing is changed unasked: the page image says whether the law prints it so.
function drawPageHints(view) {
  const { lists, pictures } = view.surface.hints();
  const key = JSON.stringify([lists, pictures]);
  if (view.hintsShown === key) return;
  view.hintsShown = key;
  const press = (text, command, cls = "") => el("button", { type: "button", class: `small ${cls}`.trim(), text, on: { click: () => { view.surface.run(command); updateToolbar(view); } } });
  const C = window.ReviewEditor.commands;
  view.hintBar.replaceChildren(
    ...(lists ? [el("div", { class: "notice warn" },
      el("span", { text: `${lists === 1 ? "A list on this page was" : `${lists} lists on this page were`} read as one paragraph${lists === 1 ? "" : " each"}. If the page prints each item on its own line, split ${lists === 1 ? "it" : "them"}. ` }),
      press("Split into lines", C.splitAllItems, "primary"))] : []),
    ...pictures.map(({ index, words }) => el("div", { class: "notice warn" },
      el("span", { text: `“${words.length > 90 ? `${words.slice(0, 90)}…` : words}” may be the machine's description of a picture. If the page does not print these words, remove them. ` }),
      el("button", { type: "button", class: "small", text: "Show", on: { click: () => showUnit(view, index) } }), " ",
      press("Remove", C.removeUnit(index)))));
}

// A slim bar above the text: flags are worked where they are highlighted, details in a pop-up.
function flagList(view) {
  const all = view.page.flags;
  const shown = all.filter((f) => view.showLow || f.severity !== "low");
  const open = shown.filter((f) => !view.resolutions[f.id]);
  const high = open.filter((f) => f.severity === "high").length;
  const openLow = all.filter((f) => f.severity === "low" && !view.resolutions[f.id]).length;
  const offText = open.filter((f) => !(view.surface && view.surface.highlighted(f.id)));
  const bar = el("div", { class: "flag-bar" });
  if (!open.length) {
    bar.append(el("span", { class: "muted", text: openLow ? `Only minor flags are open (${openLow}).` : all.length ? "All flags on this page are resolved." : "No flags on this page — compare the text with the image." }));
  } else {
    // (DOM append writes a null as the word "null": only the parts present are added.)
    bar.append(...[
      el("strong", { text: `${open.length} open flag${open.length === 1 ? "" : "s"}` }),
      high ? pill("high", `${high} high`) : null,
      el("button", { class: "small", title: `Previous flag (${FLAG_KEYS}P)`, text: "◀", on: { click: () => gotoFlag(view, -1) } }),
      el("button", { class: "small primary", title: `Next flag (${FLAG_KEYS}N)`, text: "Next flag ▶", on: { click: () => gotoFlag(view, 1) } }),
    ].filter(Boolean));
  }
  for (const flag of offText) {
    bar.append(el("button", { class: `small chip ${flag.severity}`, title: "Not highlighted in the text: open it here",
      text: `${flag.severity}: ${(flag.primary || Object.values(flag.checks).find(Boolean) || "missing words").slice(0, 24)}`,
      on: { click: (event) => openFlag(view, flag.id, event.currentTarget.getBoundingClientRect()) } }));
  }
  // The tick box that shows the minor flags stands with the flags. The button that keeps them all comes
  // only once they are shown, alone at the far end: clicks meant for something else have pressed it twice.
  if (all.some((f) => f.severity === "low")) {
    bar.append(el("label", { class: "muted small" }, el("input", { type: "checkbox", checked: view.showLow, title: MINOR, on: { change: (e) => showMinor(view, e.target.checked) } }), " show minor"));
  }
  bar.append(el("span", { class: "spacer" }));
  if (openLow && view.showLow) bar.append(el("button", { class: "small keep-low", title: MINOR, text: `Keep ${openLow} minor (${FLAG_KEYS}L)`, on: { click: () => resolveLow(view) } }));
  return bar;
}

function flagCard(view, flag, inList) {
  const resolution = view.resolutions[flag.id];
  const highlighted = view.surface && view.surface.highlighted(flag.id);
  const close = () => { document.querySelectorAll(".popover").forEach((p) => p.remove()); };
  const resolve = (decision) => {
    if (view.surface && !view.resolutions[flag.id]) view.surface.resolve([flag.id], { decision, reader: "", note: "" });
    close();
  };
  const reads = el("div", { class: "reads" }, el("span", { class: "muted", text: flag.compare ? "This version" : "Main reading" }),
    el("q", { text: flag.primary || (flag.missing ? `no article ${flag.missing} found` : "—") }), el("span"));
  for (const [index, [reader, text]] of Object.entries(flag.checks).entries()) {
    // Another language's text is shown for comparison only, never offered as a replacement.
    const usable = !flag.compare && !resolution && highlighted && view.surface.applicable(flag.id, text, reader);
    const label = flag.kind === "marker_conflict" ? `Number ${text}` : text ? `Use ${reader}` : "Remove words";
    reads.append(el("span", { class: "muted", text: reader }), el("q", { text: text || "—" }),
      usable ? el("button", { class: "small", text: label, "data-reading-key": `Digit${index + 1}`, on: { click: () => {
        if (!view.surface.applyReading(flag.id, text, reader)) toast("The flagged words have changed. Check the page before resolving this flag.");
        close();
      } } }) : el("span"));
  }
  const actions = resolution
    ? el("div", { class: "actions" }, pill("ok", DECISION_LABEL[resolution.decision] + (resolution.reader ? ` (${resolution.reader})` : "")),
        el("button", { class: "small", text: "Reopen", on: { click: () => { delete view.resolutions[flag.id]; changed(view, { immediate: true }); currentUnits(view); view.showTab("edit"); } } }))
    : el("div", { class: "actions" },
        el("button", { class: "small", text: "Keep as read (printed so)", on: { click: () => resolve("keep") } }),
        el("button", { class: "small", text: "I corrected it", on: { click: () => resolve("edited") } }),
        el("button", { class: "small", text: "Dismiss", on: { click: () => resolve("dismissed") } }));
  return el("div", { class: `flag ${flag.severity} ${resolution ? "resolved" : ""}`, "data-card": flag.id },
    el("div", {}, pill(flag.severity, flag.severity), " ", KIND_LABEL[flag.kind] || flag.kind,
      !highlighted && !resolution ? el("span", { class: "muted", text: ` · ${whyNotHighlighted(view, flag)}` }) : null),
    reads, actions);
}

function whyNotHighlighted(view, flag) {
  if (flag.kind === "marker_conflict") return "the unit it belongs to has been edited: set the number by hand";
  const units = view.surface ? view.surface.units() : view.units;
  const edited = units.length !== view.machineUnits.length || units.some((u, i) => JSON.stringify(u) !== JSON.stringify(view.machineUnits[i]));
  return edited ? "not highlighted: the text around it has been edited" : "not highlighted: it covers a number or crosses into the next unit";
}

function refreshFlags(view) {
  const bar = document.querySelector(".flag-bar");
  if (bar) bar.replaceWith(flagList(view));
}

function openFlag(view, id, rect) {
  document.querySelectorAll(".popover").forEach((p) => p.remove());
  const flag = view.page.flags.find((f) => f.id === id);
  if (!flag) return;
  view.openFlagId = id;
  view.flagAt = Math.max(0, visibleOpenFlags(view).findIndex((f) => f.id === id));
  const pop = el("div", { class: "popover" }, flagCard(view, flag, false),
    el("button", { class: "small close", text: "Close", on: { click: () => pop.remove() } }));
  document.body.append(pop);
  const top = window.scrollY + rect.bottom + 6;
  const left = Math.min(window.scrollX + rect.left, window.scrollX + document.documentElement.clientWidth - pop.offsetWidth - 12);
  Object.assign(pop.style, { top: `${top}px`, left: `${Math.max(8, left)}px` });
}

function openMarkerEditor(view, value, apply, rect) {
  document.querySelectorAll(".popover").forEach((p) => p.remove());
  const close = () => { pop.remove(); if (view.surface && view.surface.view) view.surface.view.focus(); };
  const input = el("input", {
    type: "text",
    value: value || "",
    "aria-label": "Section or paragraph number",
    placeholder: "e.g. (ii) or 12.",
  });
  const submit = () => { const next = input.value.trim(); pop.remove(); apply(next); };
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") { event.preventDefault(); if (event.isComposing || event.keyCode === 229) return; submit(); }
    else if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); close(); }
  });
  const pop = el("div", { class: "popover marker-editor", role: "dialog", "aria-label": "Edit section or paragraph number" },
    el("label", { class: "small muted", text: "Section or paragraph number" }),
    input,
    el("div", { class: "actions" },
      el("button", { type: "button", class: "small primary", text: "Save", on: { click: submit } }),
      el("button", { type: "button", class: "small", text: "Remove", on: { click: () => { pop.remove(); apply(""); } } }),
      el("button", { type: "button", class: "small", text: "Cancel", on: { click: close } })));
  document.body.append(pop);
  const anchor = rect || (view.toolbar && view.toolbar.getBoundingClientRect()) || { bottom: 120, left: 120 };
  const top = window.scrollY + anchor.bottom + 6;
  const left = Math.min(window.scrollX + anchor.left, window.scrollX + document.documentElement.clientWidth - pop.offsetWidth - 12);
  Object.assign(pop.style, { top: `${top}px`, left: `${Math.max(8, left)}px` });
  input.focus();
  input.select();
}

document.addEventListener("keydown", (event) => { if (event.key === "Escape") document.querySelectorAll(".popover").forEach((p) => p.remove()); });

// --- changes against the machine reading --------------------------------------------------------------

function diffWords(before, after) {
  const a = words(before), b = words(after);
  const n = a.length, m = b.length;
  const table = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) table[i][j] = a[i] === b[j] ? table[i + 1][j + 1] + 1 : Math.max(table[i + 1][j], table[i][j + 1]);
  const out = [];
  let i = 0, j = 0;
  while (i < n && j < m) {
    if (a[i] === b[j]) { out.push(["same", a[i]]); i++; j++; }
    else if (table[i + 1][j] >= table[i][j + 1]) out.push(["del", a[i++]]);
    else out.push(["ins", b[j++]]);
  }
  while (i < n) out.push(["del", a[i++]]);
  while (j < m) out.push(["ins", b[j++]]);
  return out;
}

function changesView(view) {
  const now = currentUnits(view), notes = (units) => units.flatMap((u) => u.notes || []).join("\n");
  const parts = diffWords(view.machineUnits.map(unitText).join("\n"), now.map(unitText).join("\n"));
  const margin = diffWords(notes(view.machineUnits), notes(now));
  const changes = [...parts, ...margin].filter(([kind]) => kind !== "same").length;
  const box = el("div", { class: "card changes" },
    el("p", { class: "muted", text: changes ? `${changes} word changes from the machine reading (struck out: removed; underlined: added). Structure changes are not shown here.` : "No word changes from the machine reading." }));
  const shown = (list) => el("p", { class: "diff" }, list.flatMap(([kind, word]) =>
    (kind === "same" ? [`${word} `] : [el(kind === "ins" ? "ins" : "del", { text: word }), " "])));
  box.append(shown(parts));
  if (margin.some(([kind]) => kind !== "same")) box.append(el("h4", { text: "Margin notes" }), shown(margin));
  return box;
}

// --- saving -------------------------------------------------------------------------------------------

function restoreMachineReading(view) {
  if (!confirm("Reset this page to the machine reading? Your unsaved edits and flag decisions on this page are cleared. Other pages are not affected. Nothing changes until you save, and earlier revisions stay in History.")) return;
  view.units = structuredClone(view.machineUnits);
  view.resolutions = {};
  changed(view); view.showTab("edit");
}

function saveBar(view) {
  const comment = el("textarea", { rows: 1, value: view.comment, placeholder: "Comment (optional)", "aria-label": "Comment for this revision (optional)", on: { input: (e) => { view.comment = e.target.value; changed(view); } } });
  // One save at a time: the buttons (and so Ctrl/Cmd+S and +Enter, which press them) wait for the answer.
  const save = async (status, thenNext = false) => {
    if (view.saving) return;
    const high = view.page.flags.filter((f) => f.severity === "high" && !view.resolutions[f.id]);
    if (status === "checked" && high.length && !confirm(`${high.length} high flag(s) are not resolved. Save as checked anyway? (The document cannot be approved until they are.)`)) return;
    view.saving = true;
    refresh();
    const sent = view.edits || 0;
    let result;
    try {
      result = await api(`/api/documents/${encodeURIComponent(view.actId)}/pages/${view.pageNumber}`, {
        method: "POST",
        body: { expected_revision: view.expected, units: currentUnits(view), status, resolutions: view.resolutions, comment: view.comment },
      });
    } finally {
      view.saving = false;
      refresh();
    }
    // The old page stays up while the next one loads, so the address may have moved on before this save was sent.
    const left = location.hash !== view.address;
    // A refusal from the claim code (claim held, lost or required, label blocked, approved document) is
    // not a revision conflict: say why in the server's words and keep the text, the draft and the
    // unsaved mark as they are.
    if (claimRefusal(result)) return toast(message(result));
    if (result.status === 409 && left) return toast(`Page ${view.pageNumber} was not saved: someone saved it first.`);
    if (result.status === 409) { toast("Someone saved this page first. Reloading their version."); app.dirty = false; return pageView(view.actId, view.pageNumber); }
    if (!result.ok) return toast(message(result));
    if (result.data.audited) {
      // An audit is recorded beside the reviewer's revision, not as a new one: the page keeps the
      // auditor's reading on screen. (The audit screens themselves are not built yet.)
      clearDraft(view);
      toast("Audit saved");
      view.opened = null;
      if (!left) { app.dirty = false; if (view.dirtyBadge) view.dirtyBadge.hidden = true; }
      return;
    }
    if (!left && (view.edits || 0) !== sent) {
      // Words typed while the save was on its way are newer than what was saved: they stay on screen,
      // unsaved, and the next save builds on the revision just made.
      view.expected = result.data.revision;
      view.opened = null; // what was opened is no longer what is saved
      saveDraft(view);
      return toast(`Saved revision ${result.data.revision}. What you typed since is not saved yet.`);
    }
    clearDraft(view);
    toast(`Saved revision ${result.data.revision}`);
    if (left) return;
    app.dirty = false;
    const numbers = view.detail.pages.map((p) => p.page);
    const next = numbers[numbers.indexOf(view.pageNumber) + 1];
    if (thenNext && next) location.hash = `#/doc/${encodeURIComponent(view.actId)}/page/${next}`;
    else {
      const address=location.hash;
      try { await pageView(view.actId,view.pageNumber); }
      catch {
        if(location.hash===address && app.me){
          view.expected=result.data.revision;
          toast("The revision was saved. Reopen this page to check the latest reading.");
        }
      }
    }
  };
  const canEdit = app.me.roles.includes("reviewer");
  // Under a routing decision a flagged page is done once every flag is resolved (CPR-01): saved without
  // marking the whole page checked. It is the main action there (Ctrl/Cmd+S).
  const here = view.detail.pages.find((p) => p.page === view.pageNumber) || {};
  const spans = view.detail.readiness.routed && here.todo !== "review" && view.page.flags.length > 0;
  const flagsDone = () => {
    const open = view.page.flags.filter((f) => !view.resolutions[f.id]).length;
    if (open) return toast(`Resolve every flag first: ${open} still open${view.showLow ? "" : " (tick “show minor” to see them all)"}`);
    save("edited");
  };
  // These say the page was compared with the original, so they wait until the original has loaded.
  const compared = [
    spans ? el("button", { class: "primary", text: "Save: flags resolved", title: "Records your decision on each flag; the rest of the page needs no proofreading", on: { click: flagsDone } }) : null,
    el("button", { class: spans ? "" : "primary", text: "Save as checked", on: { click: () => save("checked") } }),
    el("button", { text: "Checked → next page", on: { click: () => save("checked", true) } })].filter(Boolean);
  const attention = el("button", { text: "Save: needs attention", on: { click: () => save("attention") } });
  const unseen = el("span", { class: "muted", id: "original-unseen", role: "status" });
  const refresh = () => {
    const wait = view.pageSeen !== true;
    for (const b of compared) {
      b.disabled = !canEdit || view.saving || wait;
      if (canEdit && wait) b.setAttribute("aria-describedby", unseen.id); else b.removeAttribute("aria-describedby");
    }
    attention.disabled = !canEdit || Boolean(view.saving);
    unseen.textContent = canEdit && view.pageSeen === false ? "The original page did not load, so this page can be saved only as “needs attention”." : "";
  };
  const bar = el("div", { class: "savebar" }, comment, ...compared, attention, unseen,
    canEdit ? null : el("span", { class: "muted", text: "Editing needs the reviewer role." }));
  view.refreshSave = refresh;
  if (view.image && view.image.complete) view.pageSeen = view.image.naturalWidth > 0;
  refresh();
  return bar;
}

// --- activity log ---------------------------------------------------------------------------------

async function auditView(actId) {
  const turn = ++app.turn;
  const { data } = await viewData(`/api/audit?act=${encodeURIComponent(actId)}`);
  if (turn !== app.turn) return;
  setCrumbs(el("a", { href: "#/", text: "Documents" }), el("a", { href: `#/doc/${encodeURIComponent(actId)}`, text: actId }), "Activity");
  main(el("div", { class: "card" }, el("h3", { text: "Activity log" }),
    el("table", { class: "list" }, el("tbody", {}, data.map((e) => el("tr", {},
      el("td", { text: e.at.slice(0, 19).replace("T", " ") }), el("td", { text: e.actor }), el("td", { text: e.action }),
      el("td", { text: e.page ? `page ${e.page}` : "" }), el("td", { class: "muted", text: JSON.stringify(e.detail) })))))));
}

// --- routing -------------------------------------------------------------------------------------

let lastHash = location.hash;
// --- publishing ----------------------------------------------------------------------------------

const RUN_STATUS = { requested: ["medium", "waiting to start"], running: ["medium", "running"], succeeded: ["ok", "done"], failed: ["high", "failed"], covered: ["low", "covered by the next"] };

function runWords(run) {
  const parts = [];
  for (const [code, country] of Object.entries((run.summary || {}).countries || {})) {
    const r = country.records || {}, t = country.texts || {};
    const n = (count, one, many) => `${count} ${count === 1 ? one : many}`;
    const down = [];
    if (r.taken_down) down.push(`${n(r.taken_down, "document", "documents")} taken down`);
    if (t.withdrawn) down.push(`${n(t.withdrawn, "text", "texts")} withdrawn`);
    if (t.superseded) down.push(`${n(t.superseded, "text", "texts")} replaced by a correction`);
    // Public texts the website's record page cannot show (operations.record_page): published, and named here.
    const large = Object.entries(country.texts_too_large || {});
    const tooLarge = large.length ? [`${n(t.too_large_for_record_page || large.length, "public text", "public texts")} too large for the record page, which links the official copy instead: ${large.map(([text, why]) => `${text} (${why})`).join("; ")}`] : [];
    if (country.blocked) { parts.push(`${code.toUpperCase()}: nothing new published (no country decision)${down.length + tooLarge.length ? `; ${[...down, ...tooLarge].join(", ")}` : ""}`); continue; }
    const bits = [`${n((r.published || 0) + (r.updated || 0), "document's details", "documents' details")} public`, ...down];
    const skipped = Object.entries(country.records_skipped || {});
    if (skipped.length) bits.push(`not published: ${skipped.map(([work, why]) => `${work} (${why})`).join("; ")}`);
    if (t.published) bits.push(`${n(t.published, "text", "texts")} published`);
    if (t.blocked) bits.push("no text decision");
    // Files of one law with the same words, read differently: the latest approval is published, and a person is told.
    const differ = Object.entries(country.texts_disagree || {});
    if (differ.length) bits.push(`read differently in two approved files: ${differ.map(([document, why]) => `${document} (${why})`).join("; ")}`);
    bits.push(...tooLarge);
    parts.push(`${code.toUpperCase()}: ${bits.join(", ")}`);
  }
  if (run.summary && run.summary.covered_by) parts.push(`included in run ${run.summary.covered_by}`);
  if (run.summary && (run.summary.not_in_collection || []).length) parts.push(`approved but not in the collection: ${run.summary.not_in_collection.join(", ")}`);
  const missing = run.summary?.publication_evidence_missing || [];
  if (missing.length) parts.push(`Check approval history for ${missing.length} public ${missing.length === 1 ? "document" : "documents"} (${missing.join(", ")})`);
  for (const [doc, versions] of Object.entries(run.summary?.publication_versions_to_check || {})) {
    parts.push(`Compare ${doc} with ${versions.join(", ")}`);
  }
  if (run.error) parts.push(run.error);
  return parts.join(" · ") || "—";
}

async function publishingView() {
  const turn = ++app.turn;
  setCrumbs("Publishing");
  const { data } = await viewData("/api/publishing");
  if (turn !== app.turn) return;
  const load = () => publishingView();
  const runButton = data.can_run && !data.waiting
    ? el("button", { class: "primary", text: "Publish now", on: { click: async (event) => { event.target.disabled = true; await change("/api/publishing/run", {}, load); event.target.disabled = false; } } })
    : null;
  const head = el("div", { class: "card" },
    el("h2", { text: "Publishing" }),
    el("p", { text: `Approved documents go public at the nightly run (${data.schedule}), within your decisions for each country: details where you decided for the country, texts only where your text decision covers them.` }),
    data.waiting ? el("p", {}, pill(...RUN_STATUS[data.waiting.status]), ` A run asked for ${ago(data.waiting.requested_at)}${data.waiting.requested_by_name ? ` by ${data.waiting.requested_by_name}` : ""}: its result appears below when it ends.`) : null,
    runButton ? el("p", {}, runButton, el("span", { class: "muted", text: " Starts a run now, after a passkey check." })) : null,
    !data.configured ? el("p", { class: "muted", text: "No publish job is set up for this workbench (a local trial): the deployment sets it." }) : null);
  const countries = data.countries.map((country) => {
    const d = country.decisions;
    const decided = (found, what) => found.refused ? el("li", { class: "warn" }, `${what}: none. `, el("span", { class: "muted", text: found.refused })) : el("li", { text: `${what}: by ${found.by}, until ${found.until}${found.types ? ` (${found.types.join(", ")})` : ""}` });
    const rows = country.documents.map((doc) => el("tr", {},
      el("td", {}, el("a", { href: `#/doc/${encodeURIComponent(doc.id)}`, text: doc.title }), el("div", { class: "row-id", text: doc.id })),
      el("td", {}, publicationLine(doc, { link: false }),
        el("details", {}, el("summary", { text: "Approval, public version, last run, next" }), outcomeFacts(doc.id, doc.outcome)))));
    return el("div", { class: "card" },
      el("h3", { text: country.name }),
      el("ul", {}, decided(d.catalogue, "Details decision"), decided(d.text, "Text decision")),
      rows.length ? el("table", { class: "publishing" }, el("thead", {}, el("tr", {}, el("th", { text: "Approved document" }), el("th", { text: "In public view" }))), el("tbody", {}, rows))
        : el("p", { class: "muted", text: "No approved documents yet." }));
  });
  const runs = el("div", { class: "card" },
    el("h3", { text: "Runs" }),
    data.runs.length ? el("table", { class: "publishing" },
      el("thead", {}, el("tr", {}, el("th", { text: "Asked" }), el("th", { text: "By" }), el("th", { text: "Status" }), el("th", { text: "What it did" }))),
      el("tbody", {}, data.runs.map((run) => el("tr", {},
        el("td", { "data-label": "Asked", text: stamp(run.requested_at) }),
        el("td", { "data-label": "By", text: run.trigger === "schedule" ? "nightly run" : run.requested_by_name || run.requested_by || "—" }),
        el("td", { "data-label": "Status" }, pill(...(RUN_STATUS[run.status] || ["medium", run.status]))),
        el("td", { class: "small", "data-label": "What it did", text: runWords(run) })))))
      : el("p", { class: "muted", text: "No run yet: the first nightly run will appear here." }));
  main(head, ...countries, runs);
}

// --- admin: Agents & Operators sessions (§3.3, §7.5, §10) ----------------------------------------

async function privilegedGet(path) {
  let result = await api(path);
  if (result.status === 403 && result.data && result.data.code === "passkey_required" && typeof passkeyCheck === "function") {
    try {
      await passkeyCheck();
    } catch (error) {
      toast(error.name === "NotAllowedError" ? "Passkey check cancelled." : error.message);
      return { ok: false, status: 403, data: { message: "Passkey check cancelled." } };
    }
    result = await api(path);
  }
  return result;
}

async function agentsView() {
  const turn = ++app.turn;
  setCrumbs("Agents");
  const [bar, claimsRes, reportRes] = await Promise.all([
    typeof passkeyBar === "function" ? passkeyBar().catch(() => null) : Promise.resolve(null),
    api("/api/claims"),
    api("/api/agents/report"),
  ]);
  if (turn !== app.turn) return;
  const reload = () => agentsView();
  const sendPrivileged = async (path, body) => {
    if (typeof change === "function") return change(path, body, reload);
    const res = await api(path, { method: "POST", body });
    if (!res.ok) { toast(message(res)); return null; }
    toast("Done.");
    await reload();
    return res.data;
  };

  const claimsList = claimsRes.ok
    ? (Array.isArray(claimsRes.data) ? claimsRes.data : (claimsRes.data && claimsRes.data.claims) || [])
    : [];
  const report = reportRes.ok && reportRes.data && typeof reportRes.data === "object" ? reportRes.data : {};

  // Live claims card
  const claimsCard = el("div", { class: "card" },
    el("h3", { text: `Live claims (${claimsList.length})` }),
    !claimsRes.ok
      ? el("p", { class: "warn", text: message(claimsRes) })
      : claimsList.length
        ? el("table", { class: "list" },
          el("thead", {}, el("tr", {}, ["Work", "Account", "Label", "Task", "Claimed", "Expires (UTC)", ""].map((h) => el("th", { text: h })))),
          el("tbody", {}, claimsList.map((c) => el("tr", {},
            el("td", {}, el("a", { href: `#/doc/${encodeURIComponent(c.work_id)}`, text: c.work_id })),
            el("td", { text: c.account || "" }),
            el("td", {}, el("strong", { text: c.label || "" })),
            el("td", {}, pill("role", c.task || "review")),
            el("td", { class: "muted", text: c.claimed_at ? ago(c.claimed_at) : "—" }),
            el("td", { text: c.expires_at ? formatClock(c.expires_at) : "—", title: c.expires_at || "" }),
            el("td", {}, el("button", { class: "small danger", text: "Release", on: { click: async () => {
              if (!confirm(`Release ${c.work_id} held by ${c.label}?`)) return;
              const res = await api(`/api/claims/${encodeURIComponent(c.work_id)}/release`, {
                method: "POST",
                body: { outcome: "abandoned", reason: "Released by administrator" },
              });
              if (!res.ok) return toast(message(res));
              removeClaimTokensForWork(c.work_id);
              toast(`Released ${c.work_id}`);
              reload();
            } } }))))))
        : el("p", { class: "muted", text: "No live claims right now." }));

  // Pace & audit summary card
  const paceRows = Array.isArray(report.pace) ? report.pace : [];
  const auditRows = Array.isArray(report.audit_windows)
    ? report.audit_windows
    : (Array.isArray(report.audits) ? report.audits : (Array.isArray(report.audit) ? report.audit : []));
  const blockedList = Array.isArray(report.blocked_labels) ? report.blocked_labels : [];

  const reportCard = el("div", { class: "card" },
    el("h3", { text: "Pace and audit summary" }),
    !reportRes.ok
      ? el("p", { class: "warn", text: message(reportRes) })
      : el("div", {},
        el("h4", { text: "Pace" }),
        paceRows.length
          ? el("table", { class: "list" },
            el("thead", {}, el("tr", {}, ["Account", "Label", "Pages saved", "Median seconds", "Fast full pages", "Status"].map((h) => el("th", { text: h })))),
            el("tbody", {}, paceRows.map((p) => {
              const fast = p.fast_full_pages ?? p.fast_pages ?? 0;
              return el("tr", {},
                el("td", { text: p.author || p.account || "" }),
                el("td", { text: p.label || "—" }),
                el("td", { text: String(p.pages_saved ?? p.pages ?? 0) }),
                el("td", { text: p.median_seconds != null ? `${Math.round(p.median_seconds)}s` : "—" }),
                el("td", { text: String(fast) }),
                el("td", {}, fast > 0 || p.flagged ? pill("high", "flagged") : pill("ok", "ok")));
            })))
          : el("p", { class: "muted", text: "No pace data yet." }),
        el("h4", { text: "Audit results" }),
        auditRows.length
          ? el("table", { class: "list" },
            el("thead", {}, el("tr", {}, ["Account", "Label", "Clean", "Minor", "Material", "Status"].map((h) => el("th", { text: h })))),
            el("tbody", {}, auditRows.map((a) => {
              const status = a.status || (a.breached ? "breached" : "pass");
              const tone = status === "breached" ? "high" : status === "pass" ? "ok" : "medium";
              return el("tr", {},
                el("td", { text: a.reviewer || a.account || "" }),
                el("td", { text: a.reviewer_label || a.label || "—" }),
                el("td", { text: String(a.clean ?? 0) }),
                el("td", { text: String(a.minor ?? 0) }),
                el("td", { text: String(a.material ?? 0) }),
                el("td", {}, pill(tone, status)));
            })))
          : el("p", { class: "muted", text: "No audit results yet." })));

  // Emergency pause & label block/unblock controls
  const blockAccount = el("input", { type: "email", placeholder: "agent@organisation.org", required: true, "aria-label": "Account to block" });
  const blockLabelInput = el("input", { type: "text", placeholder: "claude-m1-07", maxlength: "40", required: true, "aria-label": "Label to block" });
  const blockReason = el("input", { type: "text", placeholder: "Reason (optional)", maxlength: "500", "aria-label": "Block reason" });
  const blockForm = el("form", {
    class: "agents-inline-form",
    on: { submit: async (event) => {
      event.preventDefault();
      await sendPrivileged("/api/labels/block", {
        account: blockAccount.value.trim(),
        label: blockLabelInput.value.trim(),
        reason: blockReason.value.trim(),
      });
    } },
  }, blockAccount, blockLabelInput, blockReason, el("button", { type: "submit", class: "danger", text: "Block label" }));

  const unblockAccount = el("input", { type: "email", placeholder: "agent@organisation.org", required: true, "aria-label": "Account to unblock" });
  const unblockLabelInput = el("input", { type: "text", placeholder: "claude-m1-07", maxlength: "40", required: true, "aria-label": "Label to unblock" });
  const unblockForm = el("form", {
    class: "agents-inline-form",
    on: { submit: async (event) => {
      event.preventDefault();
      await sendPrivileged("/api/labels/unblock", {
        account: unblockAccount.value.trim(),
        label: unblockLabelInput.value.trim(),
      });
    } },
  }, unblockAccount, unblockLabelInput, el("button", { type: "submit", text: "Unblock label" }));

  const controlsCard = el("div", { class: "card" },
    el("h3", { text: "Controls" }),
    el("p", {},
      el("button", { class: "danger", text: "Pause all agents", on: { click: async () => {
        if (!confirm("Pause all agent accounts? Every active agent account will be deactivated and its sessions ended.")) return;
        await sendPrivileged("/api/agents/pause-all", {});
      } } }),
      " ",
      el("span", { class: "muted", text: "Switches off every agent account in one step (passkey required)." })),
    el("h4", { text: "Block a label" }),
    blockForm,
    el("h4", { text: "Unblock a label" }),
    unblockForm,
    blockedList.length
      ? el("div", {},
        el("h4", { text: `Blocked labels (${blockedList.length})` }),
        el("ul", { class: "plain" }, blockedList.map((b) => el("li", {},
          el("strong", { text: b.label }), ` (${b.account})`, b.reason ? ` — ${b.reason}` : "", " ",
          el("button", { class: "small", text: "Unblock", on: { click: () => sendPrivileged("/api/labels/unblock", { account: b.account, label: b.label }) } })))))
      : null);

  main(bar, controlsCard, claimsCard, reportCard);
}

async function agentsOperatorsView() {
  const turn = ++app.turn;
  setCrumbs("Operators");
  const [bar, listed] = await Promise.all([
    typeof passkeyBar === "function" ? passkeyBar() : Promise.resolve(null),
    api("/api/operators"),
  ]);
  if (turn !== app.turn) return;
  if (!listed.ok) return main(el("p", { text: message(listed) }));
  const { operators, roles, iap_group: group } = listed.data;
  const again = () => route();
  const codeBox = el("div", { class: "code-box", hidden: true });
  const showCode = (email) => (data) => {
    codeBox.replaceChildren(
      el("p", {}, "One-time code for ", el("strong", { text: email }), " (once, within 24 hours):"),
      el("code", { class: "enrolment-code", text: data.code }),
      el("p", { class: "muted", text: "Shown only now. Give it to them yourself; they enter it on the Access or Operators page to register their passkey." }));
    codeBox.hidden = false;
    codeBox.scrollIntoView({ block: "center" });
  };

  const sessionsBox = (o) => {
    const path = `/api/operators/${encodeURIComponent(o.email)}`;
    const body = el("div", { class: "operator-sessions" });
    const loadSessions = async () => {
      body.replaceChildren(el("span", { class: "muted small", text: "Loading sessions…" }));
      const res = await privilegedGet(`${path}/sessions`);
      if (!res.ok) {
        body.replaceChildren(el("p", { class: "warn small", text: message(res) }));
        return;
      }
      const list = (res.data && res.data.sessions) || [];
      if (!list.length) {
        body.replaceChildren(el("p", { class: "muted small", text: "No active sessions." }));
        return;
      }
      body.replaceChildren(
        el("p", {},
          el("button", { class: "small danger", text: "End all", on: { click: () => change(`${path}/sessions/end-all`, {}, loadSessions) } })),
        el("ul", { class: "plain" }, list.map((s) => el("li", { class: "small" },
          el("code", { text: s.id }),
          ` · started ${s.created_at ? ago(s.created_at) : "—"} · last used ${s.last_seen ? ago(s.last_seen) : "—"} `,
          el("button", { class: "small danger", text: "End", on: { click: () => change(`${path}/sessions/${encodeURIComponent(s.id)}/end`, {}, loadSessions) } })))));
    };
    return el("details", { class: "sessions-details" },
      el("summary", { text: "Sessions" }),
      el("p", {}, el("button", { class: "small", text: "Load sessions", on: { click: loadSessions } })),
      body);
  };

  const roleLabels = typeof ROLE_LABELS !== "undefined" ? ROLE_LABELS : {
    reviewer: ["Reviewer", "checks and corrects pages"],
    approver: ["Approver", "approves documents for publication"],
    admin: ["Administrator", "manages operators"],
    access_admin: ["Access administrator", "the Access section: developer accounts and API access"],
  };
  const makeRoleChoice = (chosen) => {
    if (typeof roleChoice === "function") return roleChoice(roles, chosen);
    const boxes = roles.map((role) => {
      const box = el("input", { type: "checkbox", value: role, checked: chosen.includes(role) });
      return el("label", { class: "role-choice" }, box, el("span", { text: (roleLabels[role] || [role])[0] }));
    });
    const grp = el("div", { class: "role-choices" }, boxes);
    grp.read = () => boxes.map((l) => l.querySelector("input")).filter((b) => b.checked).map((b) => b.value);
    return grp;
  };

  const rows = operators.map((o) => {
    const path = `/api/operators/${encodeURIComponent(o.email)}`;
    const agentBox = el("input", { type: "checkbox", checked: Boolean(o.agent) });
    const approvedBox = el("input", { type: "checkbox", checked: Boolean(o.may_change_approved) });
    const actions = el("details", {}, el("summary", { text: "Change" }),
      form("Name, roles and flags", [
        ["name", "Name", el("input", { type: "text", value: o.name, maxlength: "200" })],
        ["roles", "Roles", makeRoleChoice(o.roles)],
        ["agent", "Agent account (reviewer only)", agentBox],
        ["may_change_approved", "May change approved documents", approvedBox],
      ], "Save",
      (v) => change("/api/operators", {
        email: o.email,
        name: v.name,
        roles: v.roles,
        agent: Boolean(v.agent),
        may_change_approved: Boolean(v.may_change_approved),
      }, again), { evidence: false, reason: false }),
      o.active && o.roles.some((role) => role === "admin" || role === "access_admin")
        ? form("", [], o.passkeys ? "Replace a lost passkey: new code" : "Issue a passkey code",
          () => change(`${path}/enrolment`, { replace: o.passkeys > 0 }, showCode(o.email)), { evidence: false, reason: false })
        : null,
      form("", [], o.active ? "Deactivate" : "Reactivate", () => change(`${path}/active`, { active: !o.active }, again), { evidence: false, reason: false, danger: o.active }));
    return el("tr", { class: o.active ? "" : "inactive" },
      el("td", {},
        el("strong", { text: o.name }),
        el("div", { class: "muted small", text: o.email })),
      el("td", {},
        ...o.roles.map((role) => pill("role", (roleLabels[role] || [role])[0])),
        o.agent ? pill("medium", "agent") : null,
        o.may_change_approved ? pill("warn", "may change approved") : null),
      el("td", {}, pill(o.active ? "ok" : "warn", o.active ? "active" : "inactive")),
      el("td", { class: "muted", text: o.last_sign_in ? `${ago(o.last_sign_in)}` : "never" }),
      el("td", { text: o.passkeys ? `${o.passkeys}` : "—" }),
      el("td", {}, actions, sessionsBox(o)));
  });

  const email = el("input", { type: "email", placeholder: "their.name@gmail.com or @ruhu.ai", maxlength: "320" });
  const name = el("input", { type: "text", placeholder: "Full name", maxlength: "200" });
  const addAgent = el("input", { type: "checkbox", checked: false });
  const addMayApproved = el("input", { type: "checkbox", checked: false });
  main(
    bar,
    codeBox,
    el("div", { class: "card" },
      el("h3", { text: `Operators (${operators.filter((o) => o.active).length} active)` }),
      el("table", { class: "list operators" },
        el("thead", {}, el("tr", {}, ["Person", "Roles & flags", "Status", "Last sign-in", "Passkeys", ""].map((h) => el("th", { text: h })))),
        el("tbody", {}, rows))),
    el("div", { class: "card" },
      el("h3", { text: "Add a person or agent account" }),
      el("p", { class: "muted", text: "Use the Google account they sign in with: a Workspace address or a personal one such as Gmail." }),
      form("", [
        ["email", "Google account", email],
        ["name", "Name", name],
        ["roles", "Roles", makeRoleChoice(["reviewer"])],
        ["agent", "Agent account (reviewer only)", addAgent],
        ["may_change_approved", "May change approved documents", addMayApproved],
      ], "Add",
      (v) => change("/api/operators", {
        email: v.email,
        name: v.name,
        roles: v.roles,
        agent: Boolean(v.agent),
        may_change_approved: Boolean(v.may_change_approved),
      }, again), { evidence: false, reason: false })),
    el("div", { class: "card muted-card" },
      el("h3", { text: "Reaching the workbench" }),
      el("p", {}, "People also pass Google's sign-in gate (IAP) before they see this page. ",
        group
          ? el("span", {}, "Add their Google account to ", el("strong", { text: group }), " in Google Workspace too, and remove it when they leave.")
          : el("span", { text: "Ask the project's owner to let them through (deployment/gcp/workbench.sh operator)." }))),
  );
}

// An address that opens nothing says so: the documents list in its place would look like the answer.
function unknownPage() {
  setCrumbs(el("a", { href: "#/", text: "Documents" }), "Not found");
  main(el("div", { class: "card" }, el("h2", { text: "There is no page at this address" }),
    el("p", { text: "It may be mistyped, or it is a section your account does not open." }),
    el("p", {}, el("a", { class: "link-button", href: "#/", text: "Go to the documents" }))));
}

async function route() {
  if (app.dirty && location.hash !== lastHash && !confirm("You have unsaved changes on this page. Leave without saving?")) {
    history.replaceState(null, "", lastHash);
    return;
  }
  stopClaimHeartbeat();
  app.dirty = false;
  const address = lastHash = location.hash;
  captureTabLabel();
  const { parts } = parseHash(location.hash);
  if (!location.hash.includes("/page/") || !document.querySelector(".review")) main(el("div", { class: "loading" }, el("span", { class: "spinner" }), "Loading…"));
  for (const link of document.querySelectorAll("#who .nav-link")) {
    const section = ["access", "operators", "agents", "reports", "traffic", "queue", "publishing", "series", "identity"].includes(parts[0]) ? `#/${parts[0]}` : parts[0] === "lapsed" ? "#/queue" : "#/";
    link.classList.toggle("on", link.hash === section);
  }
  try {
    if (parts[0] === "doc" && parts[2] === "page") return await pageView(parts[1], Number(parts[3]));
    if (parts[0] === "doc" && parts[2] === "read") return await readView(parts[1]);
    if (parts[0] === "doc" && parts[2] === "details") return await detailsView(parts[1]);
    if (parts[0] === "doc" && parts[2] === "languages") return await languagesView(parts[1]);
    if (parts[0] === "doc" && parts[2] === "events") return await eventsView(parts[1]);
    if (parts[0] === "doc" && parts[2] === "changes") return await lawChangesView(parts[1]);
    if (parts[0] === "doc" && parts[2] === "instructions") return await instructionsView(parts[1]);
    if (parts[0] === "doc" && parts[2] === "citations") return await citationsView(parts[1]);
    if (parts[0] === "doc" && parts[2] === "publications") return await publicationsView(parts[1]);
    if (parts[0] === "series") return await seriesView(parts.slice(1));
    if (parts[0] === "lapsed") return await lapsedView();
    if (parts[0] === "identity") return await identityView(parts.slice(1));
    if (parts[0] === "doc" && parts[2] === "findings") return await findingsView(parts[1]);
    if (parts[0] === "doc" && parts[2] === "dated") return await datedView(parts[1]);
    if (parts[0] === "doc" && parts[2] === "structure") return await structureView(parts[1]);
    if (parts[0] === "doc" && parts[2] === "propositions") return await propositionsView(parts[1]);
    if (parts[0] === "claim") return await claimView();
    if (parts[0] === "queue") return await queueView();
    if (parts[0] === "doc" && parts[1]) return await actView(parts[1]);
    if (parts[0] === "audit" && parts[1]) return await auditView(parts[1]);
    if (parts[0] === "access" && app.me.access) return await accessView(parts.slice(1));
    if (parts[0] === "operators" && app.me.operators) return await agentsOperatorsView();
    if (parts[0] === "agents" && app.me.agents) return await agentsView();
    if (parts[0] === "reports" && parts[1] && app.me.reader_reports) return await readerReportView(parts[1]);
    if (parts[0] === "reports" && app.me.reader_reports) return await readerReportsView();
    if (parts[0] === "traffic" && app.me.traffic) return await trafficView();
    if (parts[0] === "publishing" && app.me.publishing) return await publishingView();
    if (parts[0]) return unknownPage();
    return await dashboard();
  } catch (error) {
    if (error.message === "signed out" || location.hash !== address) return;
    // A view that could not be drawn says why where it would have been, rather than "Loading…" for good.
    if (error instanceof ViewFailed || document.querySelector("#main > .loading")) viewFailed(error.message);
    else toast(error.message);
  }
}

function viewFailed(text) {
  app.view = null;
  setCrumbs(el("a", { href: "#/", text: "Documents" }), "Not shown");
  main(el("div", { class: "card" },
    el("h2", { text: "This could not be shown" }),
    el("p", { text }),
    el("p", {}, el("a", { href: "#/", text: "Back to the documents" }))));
}

window.addEventListener("beforeunload", (event) => { if (app.dirty) { event.preventDefault(); event.returnValue = ""; } });
document.addEventListener("keydown", (event) => {
  if (!(event.metaKey || event.ctrlKey) || !app.view || !location.hash.includes("/page/")) return;
  if (event.key === "s") { event.preventDefault(); document.querySelector(".savebar .primary")?.click(); }
  if (event.key === "Enter") { event.preventDefault(); [...document.querySelectorAll(".savebar button")].find((b) => b.textContent.startsWith("Checked →"))?.click(); }
}, true);

async function start() {
  captureTabLabel();
  const signedOut = await loadMe();
  if (signedOut) return showSignIn(signedOut);
  returnToPlace();
  captureTabLabel();
  if (!start.listening) { window.addEventListener("hashchange", route); start.listening = true; }
  await route();
  restoreForms();
}

start();
