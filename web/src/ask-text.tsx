// The assistant's answer, from the Markdown it is told to write, as React elements: paragraphs, headings,
// lists, bold and italics. Nothing in it is ever read as HTML. [2] becomes a link to source 2, and a
// quotation that is not in the published words is marked where it stands.
import React from "react";

type Marks = { sources: number; wrong: string[]; onCite: (n: number) => void };
type Block =
  | { kind: "p" | "h"; text: string }
  | { kind: "ul" | "ol"; start: number; items: { text: string; sub: string[] }[] };

export function blocks(markdown: string): Block[] {
  const out: Block[] = [];
  let open = false; // whether the next plain line continues the last paragraph
  for (const line of markdown.split("\n")) {
    const text = line.trim();
    if (!text || /^([-*_]\s*){3,}$/.test(text)) {
      open = false;
      continue;
    }
    const head = /^#{1,6}\s+(.*)$/.exec(text);
    const item = /^(?:([-*•])|(\d{1,3})[.)])\s+(.*)$/.exec(text);
    const last = out[out.length - 1];
    if (head) {
      out.push({ kind: "h", text: head[1] });
      open = false;
    } else if (item) {
      const kind = item[2] ? "ol" : "ul";
      const list = last && (last.kind === "ul" || last.kind === "ol") ? last : null;
      if (list && /^\s{2,}/.test(line)) list.items[list.items.length - 1].sub.push(item[3]);
      else if (list && list.kind === kind) list.items.push({ text: item[3], sub: [] });
      else out.push({ kind, start: Number(item[2] ?? 1), items: [{ text: item[3], sub: [] }] });
      open = false;
    } else if (open && last?.kind === "p") last.text += " " + text;
    else if (last && (last.kind === "ul" || last.kind === "ol") && /^\s{2,}/.test(line)) {
      last.items[last.items.length - 1].text += " " + text;
    } else {
      out.push({ kind: "p", text });
      open = true;
    }
  }
  return out;
}

function inline(text: string, marks: Marks, key = ""): React.ReactNode[] {
  const out: React.ReactNode[] = [];
  const wrong = marks.wrong.filter(Boolean).sort((a, b) => b.length - a.length);
  let rest = text;
  let i = 0;
  while (rest) {
    const at = wrong.map((q) => [rest.indexOf(q), q] as const).filter(([n]) => n >= 0);
    const quote = at.sort((a, b) => a[0] - b[0])[0];
    const m = /\*\*(.+?)\*\*|(?<![*\w])\*([^*\s][^*]*?)\*(?!\w)|\[(\d{1,2})\]/.exec(rest);
    const k = key + i++;
    if (quote && (!m || quote[0] <= m.index)) {
      out.push(
        rest.slice(0, quote[0]),
        <mark key={k} className="ask-wrong" title="These words were not found in the sources cited">
          {quote[1]}
          <span className="visually-hidden"> (not found in the sources cited)</span>
        </mark>,
      );
      rest = rest.slice(quote[0] + quote[1].length);
      continue;
    }
    if (!m) {
      out.push(rest);
      break;
    }
    out.push(rest.slice(0, m.index));
    if (m[1]) out.push(<strong key={k}>{inline(m[1], marks, k + ".")}</strong>);
    else if (m[2]) out.push(<em key={k}>{inline(m[2], marks, k + ".")}</em>);
    else {
      const n = Number(m[3]);
      out.push(
        n >= 1 && n <= marks.sources ? (
          <button key={k} type="button" className="ask-cite" aria-label={`Source ${n}`} onClick={() => marks.onCite(n)}>
            {n}
          </button>
        ) : (
          m[0]
        ),
      );
    }
    rest = rest.slice(m.index + m[0].length);
  }
  return out;
}

/** While words are still arriving: bold not yet closed is closed, and half a mark at the very end waits. */
function sofar(text: string): string {
  const shown = text.replace(/(\n\s*#{1,6}\s*|\[\d{0,2}|(?<!\*)\*)$/, "");
  const last = shown.slice(shown.lastIndexOf("\n") + 1);
  if ((last.match(/\*\*/g) ?? []).length % 2 === 0) return shown;
  return shown.endsWith("**") ? shown.slice(0, -2) : shown.trimEnd() + "**";
}

export function AnswerText({ text, writing, ...marks }: { text: string; writing: boolean } & Marks) {
  if (writing) text = sofar(text);
  return (
    <>
      {blocks(text).map((b, i) => {
        if (b.kind === "p") return <p key={i}>{inline(b.text, marks)}</p>;
        if (b.kind === "h") return <h3 key={i}>{inline(b.text, marks)}</h3>;
        const items = (b as Extract<Block, { items: unknown }>).items.map((x, j) => (
          <li key={j}>
            {inline(x.text, marks)}
            {x.sub.length ? (
              <ul>
                {x.sub.map((s, l) => (
                  <li key={l}>{inline(s, marks)}</li>
                ))}
              </ul>
            ) : null}
          </li>
        ));
        return b.kind === "ol" ? (
          <ol key={i} start={(b as { start: number }).start}>
            {items}
          </ol>
        ) : (
          <ul key={i}>{items}</ul>
        );
      })}
    </>
  );
}
