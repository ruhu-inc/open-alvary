// One provision on two dates, side by side (Q04-T8). Each side is the reviewed wording of its own day, with
// its own edition, dates, warnings and link. Nothing is worked out here: the site says whether a reviewer
// joined the two passages, and without that they are two separate sources. Shown only while dated wording is
// switched on; a side with no reviewed wording is left empty, never filled with another edition.
import { useEffect, useRef, useState } from "react";
import { dateLines, passageHref, passageLabel, provisionLabel, validReview, type DatedReview, type Passage } from "./provision";
import { anchorForLocator, type TextNode } from "./published-text";
import { copyText } from "./tools";
import { longDate } from "./details";

type Side = {
  requested_day: string;
  dated_context: DatedReview;
  version_id: string;
  anchor_id: string;
  locator: string;
  citation: string;
  text: string;
  content_hash: string;
  span_hash: string;
  official_url: string;
};
type Pair = {
  language: string;
  sides: [Side | null, Side | null];
  questions: [string | null, string | null];
  choices: [Passage[], Passage[]];
  verified: boolean;
  relation: "same_passage" | "mapped" | "divided" | "joined" | null;
  notice: string | null;
  wording_differs?: boolean;
  label_differs?: boolean;
};

const NONE = "No reviewed wording can be shown for this day.";

async function hash(words: string) {
  const bytes = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(words)));
  return Array.from(bytes, (n) => n.toString(16).padStart(2, "0")).join("");
}

/** What the comparison found, in one sentence; for an unverified pair, only that it is not one. */
function finding(pair: Pair) {
  if (!pair.verified) return pair.notice ?? "The two passages are shown as two sources.";
  if (pair.relation === "same_passage") return "The same passage of the same edition answers for both days.";
  if (pair.relation === "divided")
    return "A reviewer confirmed that the earlier provision was divided, and that the later one is one of its parts. The other parts are not shown here.";
  if (pair.relation === "joined")
    return "A reviewer confirmed that the later provision joins several earlier ones. Only one of them is shown here.";
  const words = pair.wording_differs ? "The words differ" : "The words are the same";
  return `A reviewer confirmed that these are the same provision. ${words}${pair.label_differs ? ", and its number or place changed" : ""}.`;
}

function linkOf(source: string, side: Side) {
  const url = new URL("/sources/" + encodeURIComponent(source), location.origin);
  url.search = new URLSearchParams({
    version: side.version_id, pin: side.anchor_id, on: side.requested_day, lang: side.dated_context.language,
  }).toString();
  url.hash = anchorForLocator(side.locator);
  return url.href;
}

export function Comparison({ source, language, nodes }: { source: string; language: string; nodes: TextNode[] }) {
  const [part, setPart] = useState("");
  const [days, setDays] = useState<[string, string]>(["", ""]);
  const [pair, setPair] = useState<Pair | null>(null);
  const [message, say] = useState("");
  const current = useRef<AbortController | null>(null);
  useEffect(() => () => current.current?.abort(), []);
  if (!nodes.length) return null;

  const change = (next: () => void) => {
    current.current?.abort();
    setPair(null);
    say("");
    next();
  };

  async function read(signal: AbortSignal): Promise<Pair | string> {
    const query = new URLSearchParams({ language, from: days[0], to: days[1], anchor: part });
    const response = await fetch("/site/v1/sources/" + encodeURIComponent(source) + "/comparison?" + query, {
      cache: "no-store", signal,
    });
    if (!response.ok) {
      const why = await response.json().catch(() => ({}));
      return why?.reason_code && typeof why.detail === "string"
        ? why.detail
        : "The two days could not be compared. Nothing was shown in their place.";
    }
    const found: Pair = await response.json();
    for (const [i, side] of found.sides.entries())
      if (side && (
        side.requested_day !== days[i] || side.span_hash !== (await hash(side.text)) ||
        !validReview(side.dated_context, days[i], side.version_id, language)
      )) throw new Error();
    if (found.verified && found.sides.includes(null)) throw new Error();
    return found;
  }

  async function run(action: "show" | "copy") {
    current.current?.abort();
    const controller = new AbortController();
    current.current = controller;
    if (!part) return say("Choose a provision.");
    if (!days[0] || !days[1] || days[0] === days[1]) return say("Choose two different dates.");
    say(action === "show" ? "Reading both days…" : "Checking both days again…");
    try {
      const found = await read(controller.signal);
      if (controller.signal.aborted) return;
      if (typeof found === "string") {
        setPair(null);
        return say(found);
      }
      const changed = action === "copy" && JSON.stringify(found) !== JSON.stringify(pair);
      setPair(found);
      if (action === "show") return say(finding(found));
      if (changed) return say("Source information changed. Nothing was copied. Check the two days below and try again.");
      const words = [
        finding(found),
        ...found.sides.map((side, i) =>
          side
            ? [side.citation, ...dateLines(side.dated_context), ...side.dated_context.warnings, side.text, side.official_url, linkOf(source, side)].join("\n")
            : [`${longDate(days[i])}: ${found.questions[i] ?? NONE}`,
               ...found.choices[i].map((p) => `${passageLabel(p)}: ${new URL(passageHref(source, p, days[i], language), location.origin).href}`)].join("\n"),
        ),
      ].join("\n\n");
      const ok = await copyText(words);
      if (!controller.signal.aborted) say(ok ? "Both days copied, with their sources." : "Copy failed. Select the words below.");
    } catch {
      if (controller.signal.aborted) return;
      setPair(null);
      say("The two days could not be checked. Nothing was shown in their place.");
    }
  }

  return (
    <details className="provision-tools comparison">
      <summary>Compare a provision on two dates</summary>
      <form
        className="provision-controls"
        onSubmit={(event) => {
          event.preventDefault();
          void run("show");
        }}
      >
        <label>
          Provision{" "}
          <select value={part} onChange={(e) => { const value = e.target.value; change(() => setPart(value)); }}>
            <option value="">Choose a provision</option>
            {nodes.map((n) => (
              <option key={n.id} value={n.id}>
                {provisionLabel(n)} {n.heading}
              </option>
            ))}
          </select>
        </label>
        {(["First date", "Second date"] as const).map((name, i) => (
          <label key={name}>
            {name}{" "}
            <input
              type="date"
              value={days[i]}
              onChange={(e) => {
                const value = e.target.value;
                change(() => setDays((d) => (i ? [d[0], value] : [value, d[1]])));
              }}
            />
          </label>
        ))}
        <small className="muted">Days are counted in UTC.</small>
        <button type="submit">Compare</button>
        {pair && <button type="button" onClick={() => void run("copy")}>Copy both with sources</button>}
      </form>
      <p role="status">{message}</p>
      {pair && (
        <div className="comparison-sides">
          {pair.sides.map((side, i) => (
            <section key={i} aria-label={"Wording on " + longDate(days[i])}>
              <h3>{longDate(days[i])}</h3>
              {side ? (
                <>
                  <p className="comparison-about">{[side.citation, ...dateLines(side.dated_context).slice(1)].join(" · ")}</p>
                  {side.dated_context.warnings.map((w) => <p key={w} className="comparison-warning">{w}</p>)}
                  <blockquote className="provision-wording">{side.text}</blockquote>
                  <p>
                    <a href={linkOf(source, side)}>Open this wording</a> · <a href={side.official_url}>Official source</a>
                  </p>
                </>
              ) : (
                <>
                  <p className="comparison-warning">{pair.questions[i] ?? NONE}</p>
                  {pair.choices[i].length > 0 && (
                    <ul>
                      {pair.choices[i].map((p) => (
                        <li key={p.anchor}>
                          <a href={passageHref(source, p, days[i], language)}>{passageLabel(p)}</a>
                        </li>
                      ))}
                    </ul>
                  )}
                </>
              )}
            </section>
          ))}
        </div>
      )}
    </details>
  );
}
