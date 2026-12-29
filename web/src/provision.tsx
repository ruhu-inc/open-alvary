import { useEffect, useRef, useState } from "react";
import {
  anchorForLocator,
  type TextNode,
  type TextVersion,
} from "./published-text";
import { copyText } from "./tools";
import { languageName, longDate } from "./details";
import { jurisdictionName } from "./site";

/** A passage a reviewer joined to this one, to open on its own. */
export type Passage = { version: string; anchor: string; locator: string; citation: string; date: string };

type Pin = {
  version_id: string;
  anchor_id: string;
  locator: string;
  as_of: string | null;
  dated_context?: {
    version: string;
    anchor: string;
    locator: string;
    requested_day: string;
    reviewed_through: string;
    language: string;
    edition: "original" | "translation" | "consolidation";
    edition_day: string;
    source_only: boolean;
    warnings: string[];
    earlier?: Passage[];
    beside?: Passage[];
    later?: Passage[];
    translation?: {work: string; version: string; anchor: string; date: string; locator: string} | null;
  };
  jurisdiction: string;
  language: string;
  context_hash: string;
  effective_from: string | null;
  effective_until: string | null;
  content_hash: string;
  span_hash: string;
  start_byte: number;
  end_byte: number;
  text: string;
  citation: string;
  official_url: string;
  warnings: string[];
  attribution_required: boolean | null;
  attribution_text: string | null;
  unapplied_changes_total: number | null;
};

export type DatedReview = NonNullable<Pin["dated_context"]>;

function validDay(d: string) {
  return /^\d{4}-\d{2}-\d{2}$/.test(d) && Number.isFinite(Date.parse(d)) &&
    new Date(d).toISOString().slice(0, 10) === d;
}

export function validReview(
  review: DatedReview | undefined, day: string, version: string, language: string,
): review is DatedReview {
  return !!review && review.version === version && review.language === language &&
    review.requested_day === day && validDay(day) && validDay(review.reviewed_through) &&
    review.reviewed_through >= day && validDay(review.edition_day) &&
    ["original","consolidation","translation"].includes(review.edition) &&
    Array.isArray(review.warnings) && review.warnings.every(w => typeof w === "string" && w.trim()) &&
    typeof review.source_only === "boolean" &&
    (review.source_only ? review.warnings.length > 0 : review.edition_day <= day);
}

/** What a reader is told a joined passage is: its citation and its edition. */
export const passageLabel = (p: Passage) => `${p.citation}, edition of ${longDate(p.date)}`;

type Joined = { title: string; links: { href: string; label: string }[] };

export function passageHref(source: string, p: Passage, day: string, language: string) {
  return "/sources/" + encodeURIComponent(source) + "?" +
    new URLSearchParams({ version: p.version, pin: p.anchor, on: day, lang: language }) +
    "#" + anchorForLocator(p.locator);
}

/** The passages reviewers joined to this one, each group with what it is and every one of its links. */
function joinedPassages(source: string, review: DatedReview, day: string, version: string): Joined[] {
  const group = (title: string, found: Passage[] | undefined) => ({
    title,
    links: (found ?? []).filter((p) => validDay(p.date) && p.anchor !== review.anchor).map((p) => ({
      href: passageHref(source, p, day, review.language), label: passageLabel(p),
    })),
  });
  const earlier = (review.earlier ?? []).filter((p) => p.version !== version);
  return [
    group(earlier.length > 1 ? "This provision joins several earlier ones:" : "In the earlier edition:", earlier),
    group("The earlier provision was divided. Its other parts are:", review.beside),
    group((review.later?.length ?? 0) > 1 ? "Later divided into:" : "In the later edition:", review.later),
  ].filter((g) => g.links.length);
}

export function dateLines(review: DatedReview) {
  return [
    "Requested day: " + longDate(review.requested_day),
    "Reviewed through " + longDate(review.reviewed_through),
    "Printed " + review.edition + " dated " + longDate(review.edition_day),
    review.source_only ? "Source only." : "",
    review.later?.length
      ? (review.later.length > 1 ? "Later divided into " : "Later reviewed provision ") +
        review.later.map((p) => p.citation).join("; ") + "."
      : "",
  ].filter(Boolean);
}

export function provisions(nodes: TextNode[]) {
  return nodes.filter(
    (n) =>
      n.id &&
      n.locator &&
      ["article", "section", "regulation", "rule"].includes(n.kind),
  );
}

// Keep the printed wording in any language. Only bare numbers need the kind supplied.
export function provisionLabel(node: TextNode) {
  const label = node.label?.trim() || node.locator || "";
  return /^[\p{L}§]/u.test(label) ? label : `${node.kind} ${label}`;
}

export function Provision({
  jurisdiction,
  dated = false,
  source,
  version,
  nodes,
}: {
  jurisdiction: string;
  dated?: boolean;
  source: string;
  version: TextVersion;
  nodes: TextNode[];
}) {
  const link = new URLSearchParams(location.search);
  const [part, setPart] = useState(link.get("pin") ?? "");
  // Only the site can enable dated checks. Ignore an incoming date while disabled.
  const [selectedDay, setDay] = useState(dated ? (link.get("on") ?? "") : "");
  const day = dated ? selectedDay : "";
  const [message, say] = useState("");
  const [checked, show] = useState<{ body: string; url: string; context: string; wording: string; heading: string; footer: string; translation?: string; joined: Joined[] } | null>(null);
  const wording = useRef<HTMLSpanElement>(null);
  const current = useRef<AbortController | null>(null);
  const clear = () => {
    current.current?.abort();
    show(null);
    say("");
  };
  useEffect(() => {
    const moved = () => {
      current.current?.abort();
      show(null);
      say("");
      setPart("");
      setDay("");
    };
    window.addEventListener("oa-provision-navigation", moved);
    window.addEventListener("hashchange", moved);
    return () => {
      current.current?.abort();
      window.removeEventListener("oa-provision-navigation", moved);
      window.removeEventListener("hashchange", moved);
    };
  }, []);
  if (!nodes.length) return null;

  async function check(action: "show" | "copy" | "share" | "print" | "excerpt") {
    let excerpt = "";
    if (action === "excerpt") {
      const selection = window.getSelection();
      const range = selection?.rangeCount === 1 ? selection.getRangeAt(0) : null;
      const node = wording.current?.firstChild;
      if (!checked || !node || !range || range.startContainer !== node || range.endContainer !== node)
        return say("Select words within the quoted provision below.");
      excerpt = checked.wording.slice(range.startOffset,range.endOffset);
      if (!excerpt.trim() || range.toString() !== excerpt ||
          new TextDecoder("utf-8",{ignoreBOM:true}).decode(new TextEncoder().encode(excerpt)) !== excerpt)
        return say("Select complete characters from the quoted provision.");
    }
    clear();
    const controller = new AbortController();
    current.current = controller;
    const node = nodes.find((n) => n.id === part);
    if (!node?.locator) return say("Choose a provision.");
    const query = new URLSearchParams({ version: version.id, anchor: part });
    if (day) query.set("as_of", day);
    say("Checking this edition…");
    try {
      const response = await fetch(
        "/site/v1/sources/" + encodeURIComponent(source) + "/passage?" + query,
        { cache: "no-store", signal: controller.signal },
      );
      if (!response.ok) {
        // Why no reviewed wording answers for the day, where the site says so (Q04.4); else only that.
        const told = day ? await response.json().catch(() => null) : null;
        if (controller.signal.aborted) return;
        if (response.status === 404 && typeof told?.reason_code === "string" && typeof told.detail === "string")
          return say(told.detail);
        throw new Error();
      }
      const pin: Pin = await response.json();
      const review = pin.dated_context;
      if (day) {
        if (!validReview(review, day, version.id, pin.language) ||
            review.anchor !== part || review.locator !== node.locator ||
            !review.warnings.every(w => pin.warnings.includes(w))) throw new Error();
      } else if (review != null) throw new Error();
      const bytes = new TextEncoder()
        .encode(version.canonical_text)
        .slice(node.start_byte, node.end_byte);
      const digest = Array.from(
        new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)),
        (n) => n.toString(16).padStart(2, "0"),
      ).join("");
      if (controller.signal.aborted) return;
      if (
        !/^[a-f0-9]{64}$/.test(pin.context_hash) ||
        pin.jurisdiction !== jurisdiction || !pin.language || (version.language && pin.language !== version.language) ||
        pin.content_hash !== version.content_hash ||
        pin.span_hash !== digest ||
        pin.version_id !== version.id ||
        pin.anchor_id !== part ||
        pin.locator !== node.locator ||
        pin.start_byte !== node.start_byte ||
        pin.end_byte !== node.end_byte ||
        pin.text !==
          new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(
            bytes,
          ) ||
        pin.as_of !== (day || null) ||
        !pin.citation || !pin.official_url ||
        !Array.isArray(pin.warnings) ||
        !pin.warnings.every(warning => typeof warning === "string" && warning.trim()) ||
        ((pin.unapplied_changes_total ?? 0) > 0 && !pin.warnings.length) ||
        (pin.attribution_required && !pin.attribution_text)
      )
        throw new Error();
      const url = new URL(location.pathname, location.origin);
      url.searchParams.set("version", version.id);
      url.searchParams.set("pin", part);
      if (day) {
        url.searchParams.set("on", day);
        url.searchParams.set("lang", pin.language);
      }
      url.hash = anchorForLocator(node.locator);
      const heading = [
        pin.citation,
        "Jurisdiction: " + jurisdictionName(pin.jurisdiction),
        "Language: " + languageName(pin.language),
        "Source edition: " + version.id,
        ...(review ? dateLines(review) : []),
        pin.effective_from ? "Edition start: " + longDate(pin.effective_from) : "Edition start unconfirmed.",
        pin.effective_until ? "Edition end: " + longDate(pin.effective_until) : "",
        day
          ? "Changes checked for " +
            longDate(day) +
            ". These words may differ from the law on that date."
          : "Source wording. Check for later changes.",
        ...pin.warnings,
        (pin.unapplied_changes_total ?? 0) > 5
          ? "Only the first five changes are listed. See the full record."
          : "",
      ].filter(Boolean).join("\n");
      const footer = [pin.attribution_text,pin.official_url].filter(Boolean).join("\n");
      const body = [heading,pin.text,footer].join("\n");
      const tr = review?.translation;
      const translation = tr && validDay(tr.date) && tr.date <= day && tr.work !== source
        ? "/sources/" + encodeURIComponent(tr.work) + "?" + new URLSearchParams({
            version: tr.version, pin: tr.anchor, on: day, lang: pin.language,
          }) + "#" + anchorForLocator(tr.locator) : undefined;
      // A reviewer's mapping, never a guess from the number: each passage opens as its own source.
      const joined = review ? joinedPassages(source, review, day, version.id) : [];
      show({ url: url.href, joined, body, context: pin.context_hash, wording:pin.text, heading, footer, translation });
      if (action !== "show" && !checked) {
        say("Review the checked source below, then choose the action again.");
        return;
      }
      if (action !== "show" && checked &&
          (checked.context !== pin.context_hash || checked.body !== body || checked.url !== url.href)) {
        say("Source information changed. Nothing was sent. Review the new preview and try again.");
        return;
      }
      say("Verified against this published edition.");
      if (action === "copy" || action === "excerpt") {
        const copied = action === "excerpt"
          ? [heading,"Excerpt. The link opens the whole provision.",excerpt,footer].join("\n")
          : body;
        const ok = await copyText(copied + "\n" + url.href);
        if (!controller.signal.aborted)
          say(
            ok
              ? (action === "excerpt" ? "Excerpt and source copied." : "Provision and source copied.")
              : "Copy failed. Select the checked text below.",
          );
      } else if (action === "share") {
        await navigator.share({ text: body, url: url.href }).catch(() => {
          if (!controller.signal.aborted)
            say("Sharing cancelled or unavailable.");
        });
      } else if (action === "print") {
        requestAnimationFrame(() => {
          if (controller.signal.aborted) return;
          const copy = document.createElement("div");
          copy.className = "print-provision";
          copy.textContent = body + "\n" + url.href;
          document.body.appendChild(copy);
          const done = () => {
            copy.remove();
            window.removeEventListener("afterprint", done);
            controller.signal.removeEventListener("abort", done);
          };
          window.addEventListener("afterprint", done);
          controller.signal.addEventListener("abort", done);
          try {
            window.print();
          } catch {
            done();
            say("Printing unavailable. Copy the checked provision instead.");
          }
        });
      }
    } catch {
      if (!controller.signal.aborted)
        say("Unable to verify this provision. Nothing was copied or shared.");
    }
  }
  return (
    <details
      className="provision-tools"
      open={link.has("pin")}
      onToggle={(e) => {
        if (!e.currentTarget.open) clear();
      }}
    >
      <summary>Quote a provision</summary>
      {!dated && link.has("pin") && link.has("on") && (
        <p>The date in this link could not be checked. This is the source edition only.</p>
      )}
      <div className="provision-controls">
        <label>
          Provision{" "}
          <select
            value={part}
            onChange={(e) => {
              clear();
              setPart(e.target.value);
            }}
          >
            <option value="">Choose a provision</option>
            {nodes.map((n) => (
              <option key={n.id} value={n.id}>
                {provisionLabel(n)} {n.heading}
              </option>
            ))}
          </select>
        </label>
        {dated && (
          <label>
            Check recorded changes on{" "}
            <input
              type="date"
              value={day}
              onChange={(e) => {
                clear();
                setDay(e.target.value);
              }}
            />
            <small className="muted"> Days are counted in UTC.</small>
          </label>
        )}
        <button
          type="button"
          className="main-action"
          disabled={!part}
          onClick={() => void check("show")}
        >
          Check source
        </button>
        <button
          type="button"
          disabled={!part}
          onClick={() => void check("copy")}
        >
          Copy provision
        </button>
        {typeof navigator.share === "function" && (
          <button
            type="button"
            disabled={!part}
            onClick={() => void check("share")}
          >
            Share provision
          </button>
        )}
        <button
          type="button"
          disabled={!part}
          onClick={() => void check("print")}
        >
          Print with source
        </button>
      </div>
      {checked && <button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void check("excerpt")}>Copy selected excerpt with source</button>}
      <p role="status">{message}</p>
      {checked && (
        <div className="checked-provision">
          {checked.heading}{"\n"}<span ref={wording} className="provision-wording">{checked.wording}</span>{"\n"}{checked.footer}
          {"\n"}
          <a href={checked.url}>{checked.url}</a>
          {checked.joined.map((group) => (
            <div key={group.title}>
              <p>{group.title}</p>
              <ul>{group.links.map((l) => <li key={l.href}><a href={l.href}>{l.label}</a></li>)}</ul>
            </div>
          ))}
          {checked.translation && <p><a href={checked.translation}>Read the separate amendment translation</a></p>}
        </div>
      )}
    </details>
  );
}
