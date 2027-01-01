// A published text on its record page: one language at a time, laid out from the structure the
// website's data path serves (published-text.ts), with a Contents panel beside it. The look is the
// review workbench's reader (document.tsx). Text is rendered as React text, never as HTML.
//
// The page is sent one text at a time as `reader-1` (/site/v1/sources/{id}/text): the server
// chooses the text to open (the one a link names, else the record's own language) and says what a
// link asked for that the record does not have. The switch fetches another text when it is asked
// for. Every state a reader can meet is named here; none shows a status number alone.
//
// Under the switch the page says what the record itself states about its languages (which version
// prevails where they differ, what each is worth as law), and nothing where it states nothing. That
// comes with every text and is the same for each: the text opened is only what is shown first.

import {
  createContext,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { flushSync } from "react-dom";
import { provisions, validReview, dateLines, type DatedReview } from "./provision";
import { ChevronDown } from "lucide-react";
import {
  anchorForLocator,
  foldsAway,
  languageStatement,
  layoutText,
  missingPart,
  nodesFor,
  type Edition,
  type Laid,
  type LanguageRule,
  type Piece,
  type TextNode,
  type TextVersion,
} from "./published-text";
import { LANGUAGE_NAMES } from "./site";

const SCHEMA = "reader-1";

// A public text of the record without its words, for the switch.
export type ListedText = {
  id: string;
  language?: string | null;
  effective_from?: string | null;
  retrieved_at: string;
  component_role?: "main" | "annex" | "opinion" | null;
  component_key?: string | null;
  component_order?: number | null;
  component_title?: string | null;
  component_pages?: string | null;
  component_status_override?: string | null;
  component_status_note?: string | null;
  document_id?: string | null;
};
type Missed = ("version" | "language")[];
export type ReaderAnswer = {
  quote_provisions?: boolean;
  dated_passages?: boolean;
  dated_readings?: boolean;
  coverage_statements?: boolean;
  dated_context?: DatedReview;
  schema: string;
  text: Omit<TextVersion, "canonical_text"> | null; // null: the record has no public text
  texts: ListedText[];
  missed: Missed | null;
  canonical_text?: string;
  nodes: TextNode[];
  // What the record states about its languages (PRD-10); absent from an answer made before them.
  language_rule?: LanguageRule | null;
  editions?: Edition[];
};

export type Reading = {
  datedPassages?: boolean;
  coverageStated?: boolean;
  comparable?: boolean;
  datedNotice?: string;
  provisions: TextNode[];
  texts: ListedText[];
  version: TextVersion;
  laid: Laid | null; // null: the text has no structure, and is shown as plain text
  pending: string | null; // the text being fetched, by its ID, while the one before it stays shown
  failed: boolean; // the text last asked for could not be fetched
  line: string | null; // what the link asked for that the record does not have
  stated: string[]; // what the record states about its languages; empty where it states nothing
  choose: (text: ListedText) => void;
};

// An answer's text, with its nodes and its layout; null where it holds no text.
function laidOut(answer: ReaderAnswer) {
  if (!answer.text) return null;
  const version = {
    ...answer.text,
    canonical_text: answer.canonical_text ?? "",
  };
  const nodes = nodesFor(version, answer.nodes);
  return {
    version,
    nodes,
    laid: nodes.length ? layoutText(version.canonical_text, nodes) : null,
  };
}

function statedBy(answer: ReaderAnswer) {
  return languageStatement(
    answer.language_rule,
    answer.editions,
    answer.texts.map((listed) => listed.language),
    languageName,
  );
}

// One answer read on its own, as the review workbench previews a text that is not published: laid out
// as a published one is, with no other text to switch to and nothing to quote or pin.
export function previewReading(answer: ReaderAnswer): Reading | null {
  const out = laidOut(answer);
  return (
    out && {
      version: out.version,
      laid: out.laid,
      provisions: [],
      texts: answer.texts,
      pending: null,
      failed: false,
      line: null,
      stated: statedBy(answer),
      choose: () => {},
    }
  );
}

// Why there is no text to read. "none": the record has no public text. "gone": the record is not
// public (any more). "outdated": the data path speaks a newer contract than this page.
export type TextState =
  | "loading"
  | "ready"
  | "none"
  | "gone"
  | "dated-unavailable"
  | "outdated"
  | "too-large"
  | "busy"
  | "failed";

// What the data path takes for a version or a language: an ID.
const NAMED = /^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,159}$/;

// What the address asks for. A value that is not an ID is not sent, and counts as something the
// record does not have.
function asked() {
  const query = new URLSearchParams(location.search);
  const read = (name: "version" | "lang") => {
    const value = query.get(name);
    return {
      value: value && NAMED.test(value) ? value : null,
      odd: value !== null && !NAMED.test(value),
    };
  };
  return { version: read("version"), language: read("lang") };
}

// The address names the text shown (?lang=fr); a language with several texts names the text too.
function nameInAddress(
  text: { id: string; language?: string | null },
  texts: ListedText[],
  keepAnchor: boolean,
) {
  const query = new URLSearchParams(location.search);
  if (!keepAnchor) {
    query.delete("pin");
    query.delete("on");
  }
  if (text.language) query.set("lang", text.language);
  else query.delete("lang");
  if (query.has("pin") || texts.filter((other) => other.language === text.language).length > 1)
    query.set("version", text.id);
  else query.delete("version");
  const named = query.toString();
  history.replaceState(
    history.state,
    "",
    location.pathname +
      (named ? "?" + named : "") +
      (keepAnchor ? location.hash : ""),
  );
}

function languageName(code?: string | null) {
  return (code && LANGUAGE_NAMES[code.toLowerCase()]) || null;
}

// The line for a link that asked for a text the record does not have (PRD-03). It never repeats a
// value the site has no name for.
function missedLine(
  missed: Missed,
  askedLanguage: string | null,
  shown: string | null | undefined,
) {
  const showing = languageName(shown)
    ? `Showing the ${languageName(shown)} text.`
    : "Showing the available text.";
  if (missed.includes("version"))
    return `The text this link names is not here. ${showing}`;
  const name = languageName(askedLanguage);
  return name
    ? `This record has no ${name} text. ${showing}`
    : `This record has no text in that language. ${showing}`;
}

class Refused extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    // What is unresolved about the day asked for, in the words the site gives (Q04.4).
    readonly question: string | null = null,
  ) {
    super(code);
  }
}

// What a refusal means for the reader, by its code and never by its status alone.
function stateOf(problem: unknown): TextState {
  if (!(problem instanceof Refused)) return "failed";
  if (problem.code === "dated_unavailable") return "dated-unavailable";
  if (problem.status === 404 || problem.code === "unavailable") return "gone";
  if (problem.code === "result_too_large") return "too-large";
  if (
    ["rate_limited", "capacity_exhausted", "temporarily_unavailable"].includes(
      problem.code,
    )
  )
    return "busy";
  return "failed";
}

type Held = {
  source: string;
  state: TextState;
  answer?: ReaderAnswer;
  question?: string | null;
  line?: string | null;
  pending?: string;
  failed?: boolean;
};

// Require a fresh server echo when a service worker controls the reader.
// A replay of old headers and bytes cannot re-enable a disabled address.
async function freshReading(url: string, signal: AbortSignal) {
  const headers = new Headers();
  const controlled = navigator.serviceWorker?.controller;
  if (controlled) {
    const nonce = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("");
    headers.set("X-Reader-Request", nonce);
  }
  const response = await fetch(url, { cache: "no-store", headers, signal });
  if (response.ok && (controlled !== navigator.serviceWorker?.controller ||
      (controlled && headers.get("X-Reader-Request") !== response.headers.get("X-Reader-Request"))))
    throw new Refused(503, "temporarily_unavailable");
  return response;
}

// The text being read and its layout, fetched one text at a time. A text already read in this visit
// to the record is kept in memory unless the server requires revalidation. The cache ends
// when the reader leaves the record, and nothing is stored in the browser.
export function useReading(source: string): {
  reading: Reading | null;
  state: TextState;
  question: string | null;
  retry: () => void;
} {
  // The text chosen with the switch (until then, whatever the address names), and each new try.
  const [want, setWant] = useState<{
    source: string;
    version: string | null;
    attempt: number;
    anchor?: string;
  }>({ source, version: null, attempt: 0 });
  const [held, setHeld] = useState<Held>({ source: "", state: "loading" });
  const read = useRef({ source, answers: new Map<string, ReaderAnswer>() });
  useEffect(() => {
    const leave = (event: PageTransitionEvent) => {
      if (!event.persisted) return;
      read.current.answers.clear();
      document.querySelectorAll<HTMLElement>(".pub-reader").forEach(node => { node.hidden = true; });
    };
    const restore = (event: PageTransitionEvent) => {
      if (event.persisted) location.reload();
    };
    window.addEventListener("pagehide", leave);
    window.addEventListener("pageshow", restore);
    return () => {
      window.removeEventListener("pagehide", leave);
      window.removeEventListener("pageshow", restore);
    };
  }, []);
  const version = want.source === source ? want.version : null;
  const attempt = want.source === source ? want.attempt : 0;
  useEffect(() => {
    if (read.current.source !== source)
      read.current = { source, answers: new Map() };
    const answers = read.current.answers;
    const kept = version && !navigator.serviceWorker?.controller ? answers.get(version) : undefined;
    if (kept?.text) {
      setHeld({ source, state: "ready", answer: kept });
      nameInAddress(kept.text, kept.texts, false);
      return;
    }
    const link = asked();
    const query = new URLSearchParams();
    if (version) query.set("version", version);
    else {
      if (link.version.value) query.set("version", link.version.value);
      if (link.language.value) query.set("language", link.language.value);
    }
    const controller = new AbortController();
    setHeld((before) =>
      before.source === source && before.answer?.text && version
        ? { ...before, pending: version, failed: false }
        : { source, state: "loading" },
    );
    let reusable = true;
    freshReading(
      "/site/v1/sources/" +
        encodeURIComponent(source) +
        "/text" +
        (query.size ? "?" + query.toString() : ""),
      controller.signal,
    )
      .then(async (response) => {
        if (response.ok) {
          reusable = response.headers.get("X-Reader-Revalidate") !== "1";
          if (!reusable) answers.clear();
          const initial = await response.json() as ReaderAnswer;
          const params = new URLSearchParams(location.search);
          const day = params.get("on");
          if (version || !params.has("on")) return initial;
          if (!initial.dated_readings) {
            // Pinned source links carry their own unchecked-date warning.
            if (params.has("pin")) return initial;
            throw new Refused(409, "dated_unavailable");
          }
          // Do not paint the ordinary default, even briefly, during a dated lookup.
          if (!day || !link.language.value || link.version.odd ||
              ["on","lang","pin","version"].some(k => params.getAll(k).length > 1))
            throw new Refused(400, "dated_unavailable");
          query.set("as_of", day);
          // The provision the link names: a law can have reviews of several.
          if (params.get("pin")) query.set("anchor", params.get("pin")!);
          const selected = await freshReading("/site/v1/sources/" + encodeURIComponent(source) +
            "/text?" + query, controller.signal);
          if (!selected.ok) {
            if (selected.status === 429 || selected.status >= 500)
              throw new Refused(selected.status, "temporarily_unavailable");
            const why = await selected.json().catch(() => ({}));
            const told = why?.reason_code && why.code === "unavailable" && typeof why.detail === "string";
            throw new Refused(selected.status, "dated_unavailable", told ? why.detail : null);
          }
          const checked = await selected.json() as ReaderAnswer;
          const review = checked.dated_context;
          if (!checked.text || checked.missed?.length || checked.text.language !== link.language.value ||
              (link.version.value && link.version.value !== checked.text.id) ||
              !validReview(review, day, checked.text.id, link.language.value) ||
              (params.has("pin") && review.anchor !== params.get("pin")) ||
              !checked.nodes.some(n => n.id === review.anchor && n.locator === review.locator))
            throw new Refused(409, "dated_unavailable");
          return checked;
        }
        const problem = await response.json().catch(() => ({}));
        throw new Refused(response.status, String(problem?.code ?? ""));
      })
      .then((answer) => {
        if (controller.signal.aborted) return;
        if (answer?.schema !== SCHEMA)
          return setHeld({ source, state: "outdated" });
        if (!answer.text && new URLSearchParams(location.search).has("pin"))
          return setHeld({ source, state: "gone" });
        if (!answer.text) return setHeld({ source, state: "none", answer });
        const pin = new URLSearchParams(location.search);
        if (!version && pin.has("pin")) {
          const candidate = {
            ...answer.text,
            canonical_text: answer.canonical_text ?? "",
          };
          const node = provisions(nodesFor(candidate, answer.nodes)).find(
            (n) => n.id === pin.get("pin"),
          );
          if (
            !node?.locator ||
            answer.missed?.length ||
            answer.text.id !== pin.get("version") ||
            ["pin", "version", "lang", "on"].some((k) => pin.getAll(k).length > 1) ||
            (pin.has("lang") && pin.get("lang") !== answer.text.language) ||
            (pin.has("on") &&
              !/^\d{4}-\d{2}-\d{2}$/.test(pin.get("on") ?? "")) ||
            location.hash !== "#" + anchorForLocator(node.locator)
          )
            return setHeld({ source, state: "gone" });
        }
        if (reusable) answers.set(answer.text.id, answer);
        if (version) {
          setHeld({ source, state: "ready", answer });
          return nameInAddress(answer.text, answer.texts, false);
        }
        // Opened from a link. What it asked for that is not there, in one line; and an address
        // that names the text shown. The anchor stays only if the text it belongs to was found.
        const missed: Missed = [
          ...(answer.missed ?? []),
          ...(link.version.odd && !answer.missed?.includes("version")
            ? (["version"] as const)
            : []),
          ...(link.language.odd && !answer.missed?.includes("language")
            ? (["language"] as const)
            : []),
        ];
        const line = missed.length
          ? missedLine(missed, link.language.value, answer.text.language)
          : null;
        setHeld({ source, state: "ready", answer, line });
        const named = new URLSearchParams(location.search);
        const other =
          (named.get("lang") ?? answer.text.language ?? "").toLowerCase() !==
          (answer.text.language ?? "").toLowerCase();
        if (missed.length || other)
          nameInAddress(answer.text, answer.texts, !missed.length);
      })
      .catch((problem) => {
        if (controller.signal.aborted || problem.name === "AbortError") return;
        const state = stateOf(problem);
        // A record that has gone takes its text with it. Any other failure of a switch leaves the
        // text being read where it is.
        setHeld((before) =>
          version &&
          before.source === source &&
          before.answer?.text &&
          state !== "gone"
            ? { ...before, pending: undefined, failed: true }
            : { source, state, question: problem instanceof Refused ? problem.question : null },
        );
      });
    return () => controller.abort();
  }, [source, version, attempt]);

  const mine: Held =
    held.source === source ? held : { source, state: "loading" };
  const answer = mine.answer;
  const out = useMemo(() => (answer ? laidOut(answer) : null), [answer]);
  const text = out?.version ?? null;
  const laid = out?.laid ?? null;
  // Only carry a Contents destination shared by both texts. The previous text's
  // pin and date have already been cleared, even when the translation was cached.
  useLayoutEffect(() => {
    const id = want.anchor;
    if (text?.id === version && id && laid?.contents.some((entry) => entry.id === id))
      goToHeading(id, location.pathname + location.search);
  }, [text, version, laid, want.anchor]);
  return {
    state: mine.state,
    question: mine.question ?? null,
    retry: () => setWant({ source, version, attempt: attempt + 1 }),
    reading:
      answer && text && mine.state === "ready"
        ? {
            datedPassages: answer.dated_passages === true,
            comparable: answer.dated_readings === true || answer.dated_context !== undefined,
            coverageStated: answer.coverage_statements === true,
            datedNotice: answer.dated_context
              ? [...dateLines(answer.dated_context), ...answer.dated_context.warnings].join(" · ")
              : undefined,
            provisions: answer.quote_provisions === false ? [] : provisions(out!.nodes),
            texts: answer.texts,
            version: text,
            laid,
            pending: mine.pending ?? null,
            failed: Boolean(mine.failed),
            line: mine.line ?? null,
            stated: statedBy(answer),
            choose: (next) => {
              if (next.id === text.id && !mine.failed) return;
              // The line belonged to the link that was opened: it goes with the first choice.
              setHeld((before) => ({ ...before, line: null }));
              const id = location.hash.slice(1);
              const anchor =
                next.language !== text.language &&
                next.component_key === text.component_key &&
                next.component_role === text.component_role &&
                laid?.contents.some((entry) => entry.id === id)
                  ? id
                  : undefined;
              setWant({ source, version: next.id, attempt: attempt + 1, anchor });
            },
          }
        : null,
  };
}

// Why there is no text, in words, with what the reader can do about it.
export function TextProblem({
  state,
  official,
  retry,
}: {
  state: TextState;
  official: string;
  retry: () => void;
}) {
  if (state === "loading")
    return (
      <div className="notice" role="status">
        Loading the text…
      </div>
    );
  const again = (
    <button type="button" className="button secondary" onClick={retry}>
      Try again
    </button>
  );
  return (
    <div className="notice pub-problem" role="alert">
      {state === "too-large" ? (
        <p>
          This text is too large to show on this page. Read the{" "}
          <a href={official} target="_blank" rel="noreferrer">
            official copy
          </a>
          .
        </p>
      ) : state === "outdated" ? (
        <>
          <p>This page is out of date.</p>
          <button
            type="button"
            className="button secondary"
            onClick={() => location.reload()}
          >
            Reload
          </button>
        </>
      ) : state === "busy" ? (
        <>
          <p>The text cannot be sent right now. Please try again shortly.</p>
          {again}
        </>
      ) : (
        <>
          <p>This text could not be loaded. Please try again.</p>
          {again}
        </>
      )}
    </div>
  );
}

// The record's texts by language; a language with several texts tells them apart by date.
export function TextLanguages({ reading }: { reading: Reading }) {
  const { texts, version: current } = reading;
  if (texts.length < 2) return null;
  const hasComponents = texts.some(
    (t) => t.component_role && t.component_role !== "main",
  );
  if (hasComponents) {
    const activeLang = (current.language ?? "").toLowerCase();
    // Group by component_key (null/"main" for main document), sorted strictly by integer component_order.
    const groups = new Map<string, ListedText[]>();
    for (const t of texts) {
      const key =
        t.component_role && t.component_role !== "main"
          ? t.component_key || t.id
          : "__main__";
      const list = groups.get(key) ?? [];
      list.push(t);
      groups.set(key, list);
    }
    // By order, then by key: a judgment's opinions all share one order, and their tabs keep one place.
    const orderedGroups = [...groups.entries()].sort((a, b) => {
      const ao = a[0] === "__main__" ? 0 : (a[1][0].component_order ?? 1);
      const bo = b[0] === "__main__" ? 0 : (b[1][0].component_order ?? 1);
      return ao - bo || (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0);
    });
    const currentGroupKey =
      current.component_role && current.component_role !== "main"
        ? current.component_key || current.id
        : "__main__";
    const currentGroup = groups.get(currentGroupKey) ?? [];
    const keysOf = (role: string) =>
      orderedGroups
        .filter(
          ([k, list]) => k !== "__main__" && list[0]?.component_role === role,
        )
        .map(([k]) => k);
    const annexKeys = keysOf("annex");
    const opinionKeys = keysOf("opinion");
    // Numbered within this record, never by the Gazette issue's own count ("annex-7" of a law's only annex).
    const numbered = (word: string, keys: string[], key: string) =>
      keys.length <= 1 ? word : `${word} ${keys.indexOf(key) + 1}`;
    return (
      <div className="pub-component-switcher">
        <nav
          className="doc-languages pub-components"
          aria-label="Document components"
        >
          {orderedGroups.map(([key, groupTexts]) => {
            // Prefer the version matching the active language; gracefully fall back to available language with badge.
            const preferred =
              groupTexts.find(
                (t) => (t.language ?? "").toLowerCase() === activeLang,
              ) ?? groupTexts[0];
            const isFallbackLang =
              Boolean(activeLang) &&
              (preferred.language ?? "").toLowerCase() !== activeLang;
            const isCurrent = key === currentGroupKey;
            // A title only where a reviewer gave one (the publisher sends no other).
            const label =
              key === "__main__"
                ? opinionKeys.length
                  ? "Lead judgment"
                  : "Main text"
                : preferred.component_title ||
                  (preferred.component_role === "annex"
                    ? numbered("Annex", annexKeys, key)
                    : numbered("Opinion", opinionKeys, key));
            return (
              <a
                key={key}
                href={`?lang=${encodeURIComponent(preferred.language ?? "")}&version=${encodeURIComponent(preferred.id)}`}
                aria-current={isCurrent ? "true" : undefined}
                className={isCurrent ? "current" : undefined}
                onClick={(event) => {
                  if (
                    event.metaKey ||
                    event.ctrlKey ||
                    event.shiftKey ||
                    event.altKey
                  )
                    return;
                  event.preventDefault();
                  reading.choose(preferred);
                }}
              >
                {label}
                {isFallbackLang && preferred.language ? (
                  <span className="doc-languages-note" lang="en">
                    {` (${preferred.language.toUpperCase()})`}
                  </span>
                ) : null}
                {preferred.component_status_override ? (
                  <span className="doc-languages-note" lang="en">
                    {` · ${preferred.component_status_override.replace(/_/g, " ")}`}
                  </span>
                ) : null}
              </a>
            );
          })}
        </nav>
        {currentGroup.length > 1 ? (
          <nav
            className="doc-languages pub-languages"
            aria-label="Language versions"
          >
            {currentGroup.map((text) => (
              <a
                key={text.id}
                href={`?lang=${encodeURIComponent(text.language ?? "")}&version=${encodeURIComponent(text.id)}`}
                lang={text.language ?? undefined}
                hrefLang={text.language ?? undefined}
                aria-current={text.id === current.id ? "true" : undefined}
                className={text.id === current.id ? "current" : undefined}
                onClick={(event) => {
                  if (
                    event.metaKey ||
                    event.ctrlKey ||
                    event.shiftKey ||
                    event.altKey
                  )
                    return;
                  event.preventDefault();
                  reading.choose(text);
                }}
              >
                {languageName(text.language) ?? text.language ?? "Text"}
              </a>
            ))}
          </nav>
        ) : null}
      </div>
    );
  }
  const several = (text: ListedText) =>
    texts.filter((other) => other.language === text.language).length > 1;
  return (
    <nav className="doc-languages pub-languages" aria-label="Language versions">
      {texts.map((text) => (
        <a
          key={text.id}
          href={
            "?lang=" +
            encodeURIComponent(text.language ?? "") +
            (several(text) ? "&version=" + encodeURIComponent(text.id) : "")
          }
          lang={text.language ?? undefined}
          hrefLang={text.language ?? undefined}
          aria-current={text.id === current.id ? "true" : undefined}
          aria-busy={text.id === reading.pending ? "true" : undefined}
          className={text.id === current.id ? "current" : undefined}
          onClick={(event) => {
            if (
              event.metaKey ||
              event.ctrlKey ||
              event.shiftKey ||
              event.altKey
            )
              return;
            // The same page in another language: the reader stays where they are on it.
            event.preventDefault();
            reading.choose(text);
          }}
        >
          {languageName(text.language) ?? text.language ?? "Text"}
          {several(text) ? (
            <span className="doc-languages-note" lang="en">
              {text.effective_from
                ? "from " + text.effective_from
                : "read " + text.retrieved_at.slice(0, 10)}
            </span>
          ) : null}
        </a>
      ))}
      {reading.failed ? (
        <span className="pub-languages-failed" role="alert">
          That text could not be loaded. Please try again.
        </span>
      ) : null}
    </nav>
  );
}

// What the record states about its languages: which version prevails where they differ, and what
// each is worth as law. It is the record's statement, the same whichever text is open; a record that
// states nothing shows nothing. Under the switch, or in its place where there is one text and so none.
export function TextLanguageStatement({ reading }: { reading: Reading }) {
  if (!reading.stated.length) return null;
  return <p className="pub-language-statement">{reading.stated.join(" ")}</p>;
}

const CELL_STATES: Record<string, string> = {
  illegible: "Illegible in the original",
  unsupported: "Not text: not transcribed",
};

// The provisions a later law changed whose change this text may not include (legal-status plan, Phase 2B):
// block id -> the sentences saying so. The record page provides it; a block it names carries a marker
// linking to "Changes to this law".
export const ChangeMarks = createContext<Map<string, string[]>>(new Map());

// block id -> what later laws did, in another law, to the words that block had put there. The block itself
// did not change, so its marker never says that it did (amendment chains, 2027-01-01).
export const LaterMarks = createContext<Map<string, string[]>>(new Map());

function ChangeMark({ id }: { id: string | null }) {
  const marks = useContext(ChangeMarks);
  const later = useContext(LaterMarks);
  const said = id ? marks.get(id) : undefined;
  const elsewhere = id ? later.get(id) : undefined;
  if (elsewhere?.length)
    return (
      <>
        {said?.length ? <Mark said={said} /> : null}
        <a
          className="change-mark later"
          href="#later-changes"
          title={elsewhere.join("\n")}
          aria-label={"Later changed in the main law: " + elsewhere.join("; ")}
        />
      </>
    );
  return said?.length ? <Mark said={said} /> : null;
}

function Mark({ said }: { said: string[] }) {
  // No text of its own: the page's text stays exactly the law's (its label is drawn by the stylesheet).
  return (
    <a
      className="change-mark"
      href="#law-changes"
      title={said.join("\n")}
      aria-label={"Changed by a later law: " + said.join("; ")}
    />
  );
}

function Block({ piece }: { piece: Exclude<Piece, { type: "gap" }> }) {
  // What a link lands on takes focus, so a keyboard or screen reader carries on reading from it.
  const target = piece.id ? { id: piece.id, tabIndex: -1 } : {};
  const inner = piece.inner.map((id) => <span key={id} id={id} tabIndex={-1} />);
  if (piece.type === "heading") {
    const Tag = ("h" + piece.level) as "h3" | "h4" | "h5" | "h6";
    // A section's heading is its margin note, set as the workbench sets a titled section's.
    const look =
      piece.kind === "section"
        ? "pub-section-heading"
        : "doc-heading doc-rank-" + piece.rank;
    return (
      <Tag {...target} className={look}>
        {inner}
        {piece.text}
        <ChangeMark id={piece.id} />
      </Tag>
    );
  }
  if (piece.type === "table")
    return (
      <div
        {...target}
        className="reader-table"
        role="region"
        aria-label="Table"
        tabIndex={0}
      >
        {inner}
        <table>
          <tbody>
            {piece.rows.map((row, r) => (
              <tr key={r}>
                {row.map((cell, c) => {
                  const state = piece.states[`${r},${c}`];
                  return (
                    <td key={c} data-state={state}>
                      {state ? (
                        <span className="cell-state">
                          {CELL_STATES[state] ?? state}
                        </span>
                      ) : null}
                      {cell}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  return (
    <p
      {...target}
      className={
        `doc-p doc-lvl${piece.depth}` + (piece.lead ? " doc-hang" : "")
      }
    >
      {inner}
      {piece.lead ? (
        <span className="doc-num">{piece.text.slice(0, piece.lead)}</span>
      ) : null}
      {piece.lead ? piece.text.slice(piece.lead) : piece.text}
      <ChangeMark id={piece.id} />
    </p>
  );
}

// The text. Every character of it is in the page once, in order: the line feeds between two blocks
// are kept between their elements, where a browser shows nothing for them. A table's cells take the
// place of its tabs and line feeds.
//
// The law's own printed table of contents stays where it is printed, set apart. A long one that the
// Contents lists again is folded under its own heading until asked for: the Constitution's runs to
// some 230 lines before the first chapter.
export function PublishedText({ reading }: { reading: Reading }) {
  const { version, laid } = reading;
  const lang = version.language ?? undefined;
  useEffect(() => {
    // A printed copy has the whole text, whatever was folded on the screen.
    const unfold = () =>
      document
        .querySelectorAll<HTMLDetailsElement>("details.pub-printed-contents")
        .forEach((folded) => (folded.open = true));
    window.addEventListener("beforeprint", unfold);
    return () => window.removeEventListener("beforeprint", unfold);
  }, []);
  if (!laid)
    return (
      <pre className="legal-text" lang={lang}>
        {version.canonical_text}
      </pre>
    );
  const out: ReactNode[] = [];
  // The printed table of contents being gathered: its pieces, and how many of them are blocks.
  type Printed = { nodes: ReactNode[]; blocks: number; headed: boolean };
  let printed: Printed | null = null;
  const close = (key: number, run: Printed | null) => {
    printed = null;
    if (!run) return;
    const { nodes, blocks, headed } = run;
    if (headed && foldsAway(blocks, laid.contents.length)) {
      const [heading, ...rest] = nodes;
      out.push(
        <details
          key={"printed-" + key}
          className="pub-printed-contents"
          aria-label="Table of contents as printed"
        >
          <summary data-note={`as printed, ${blocks - 1} lines`}>
            {heading}
          </summary>
          {rest}
        </details>,
      );
      return;
    }
    out.push(
      <div
        key={"printed-" + key}
        className="pub-printed-contents"
        role="group"
        aria-label="Table of contents as printed"
      >
        {nodes}
      </div>,
    );
  };
  laid.pieces.forEach((piece, index) => {
    if (piece.type === "gap") {
      ((printed as Printed | null)?.nodes ?? out).push(piece.text);
      return;
    }
    if (!piece.printed) close(index, printed);
    else if (!printed)
      printed = { nodes: [], blocks: 0, headed: piece.type === "heading" };
    const block = <Block key={index} piece={piece} />;
    const run = printed as Printed | null;
    if (run) {
      run.nodes.push(block);
      run.blocks++;
    } else out.push(block);
  });
  close(laid.pieces.length, printed);
  return (
    <div
      className="doc-text pub-text"
      lang={lang}
      aria-busy={reading.pending ? "true" : undefined}
    >
      {out}
    </div>
  );
}

function useNarrow() {
  const query = "(max-width: 800px)";
  const [narrow, setNarrow] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const media = window.matchMedia(query);
    const change = () => setNarrow(media.matches);
    change();
    media.addEventListener("change", change);
    return () => media.removeEventListener("change", change);
  }, []);
  return narrow;
}

function goToHeading(id: string, address: string) {
  const target = document.getElementById(id);
  if (!target) return;
  // The address names the provision, so it can be copied. Back still leaves the record.
  history.replaceState(history.state, "", address + "#" + id);
  window.dispatchEvent(new Event("oa-provision-navigation"));
  target.scrollIntoView({ block: "start" });
  target.focus({ preventScroll: true });
}

// The address's part of the text, said when the text has no such part: the nearest one around it is
// opened in its place, and with none the text opens at its top.
export function MissingPart({ reading }: { reading: Reading }) {
  const [asked, setAsked] = useState(addressed);
  useEffect(() => {
    const moved = () => setAsked(addressed());
    const events = ["hashchange", "popstate", "oa-provision-navigation"];
    for (const name of events) window.addEventListener(name, moved);
    return () => events.forEach((name) => window.removeEventListener(name, moved));
  }, []);
  const missing = useMemo(
    () => (reading.pending ? null : missingPart(asked, reading.laid)),
    [asked, reading.laid, reading.pending],
  );
  const nearest = missing?.nearest;
  useEffect(() => {
    if (nearest) document.getElementById(nearest)?.scrollIntoView({ block: "start" });
  }, [nearest, asked]);
  if (!missing) return null;
  return (
    <p className="pub-missed" role="status">
      This text has no part called “{missing.asked}”.{" "}
      {nearest ? (
        <>
          The part around it is open:{" "}
          <a href={"#" + nearest}>{nearest}</a>.
        </>
      ) : (
        "It opens at its top."
      )}
    </p>
  );
}

function addressed(): string {
  try {
    return decodeURIComponent(location.hash.slice(1));
  } catch {
    return location.hash.slice(1);
  }
}

// The text's parts and provisions, each a link to its place in the text. Beside the text on a wide
// screen; above it and closed on a narrow one, where it would otherwise push the text off the screen.
export function TextContents({ reading }: { reading: Reading }) {
  const narrow = useNarrow();
  const [open, setOpen] = useState(false);
  const list = useId();
  const entries = reading.laid?.contents ?? [];
  if (!entries.length) return null;
  const shown = !narrow || open;
  // A pin belongs to one provision. The verified day belongs to the whole
  // reading, including Contents links copied or opened in another tab.
  const base = new URL(location.href);
  base.searchParams.delete("pin");
  if (!reading.datedNotice) base.searchParams.delete("on");
  const address = base.pathname + base.search;
  return (
    <nav className="info-panel doc-contents pub-contents" aria-label="Contents">
      <h2 className="panel-title">
        {narrow ? (
          <button
            type="button"
            aria-expanded={open}
            aria-controls={list}
            onClick={() => setOpen(!open)}
          >
            Contents <ChevronDown size={16} aria-hidden="true" />
          </button>
        ) : (
          "Contents"
        )}
      </h2>
      <ol
        id={list}
        hidden={!shown}
        lang={reading.version.language ?? undefined}
      >
        {entries.map((entry, index) => (
          <li
            key={index}
            className={entry.part ? "doc-contents-part" : undefined}
          >
            <a
              href={address + "#" + entry.id}
              onClick={(event) => {
                if (
                  event.metaKey ||
                  event.ctrlKey ||
                  event.shiftKey ||
                  event.altKey
                )
                  return;
                event.preventDefault();
                // Collapse the phone list before measuring the destination below it.
                if (narrow) flushSync(() => setOpen(false));
                goToHeading(entry.id, address);
              }}
            >
              {entry.label}
            </a>
          </li>
        ))}
      </ol>
    </nav>
  );
}
