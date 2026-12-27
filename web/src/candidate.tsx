// A document's text before it is published, drawn by the public page's own reader (E4). It is the saved
// text, or the correction in hand on the structure review screen in another tab, which sends each change
// here as it is made. Nothing is stored: when that screen closes, this goes back to the saved text.

import { useCallback, useEffect, useMemo, useState } from "react";
import { FileText } from "lucide-react";
import {
  previewReading,
  PublishedText,
  TextContents,
  TextProblem,
  type ReaderAnswer,
  type TextState,
} from "./published";

type Shown = {
  title: string;
  official: string;
  state: "ready" | "none" | "too-large";
  errors: number;
  unopened: string[];
  answer: ReaderAnswer | null;
};
// What the review screen says of the correction in hand.
type Told = { unsaved: boolean; reading?: Shown; problem?: string };

// How long the review screen has to answer before the saved text is fetched.
const ANSWER_WITHIN = 400;

export function CandidateReading({ documentId }: { documentId: string }) {
  const [shown, setShown] = useState<Shown | null>(null);
  const [unsaved, setUnsaved] = useState(false);
  const [state, setState] = useState<TextState>("loading");
  const [problem, setProblem] = useState<string | null>(null);
  const [missing, setMissing] = useState(false);

  const saved = useCallback(async () => {
    setProblem(null);
    try {
      const response = await fetch(
        "/api/documents/" + encodeURIComponent(documentId) + "/reading",
        { cache: "no-store" },
      );
      if (response.status === 401)
        return setProblem("Sign in to the review workbench to see the preview.");
      if (response.status === 404)
        return setProblem("This document could not be found.");
      if (!response.ok) return setState("failed");
      setShown(await response.json());
      setUnsaved(false);
      setState("ready");
    } catch {
      setState("failed");
    }
  }, [documentId]);

  useEffect(() => {
    const channel = new BroadcastChannel("oa-reading:" + documentId);
    const wait = window.setTimeout(saved, ANSWER_WITHIN);
    channel.onmessage = ({ data }: MessageEvent<Told>) => {
      if (typeof data?.unsaved !== "boolean") return;
      window.clearTimeout(wait);
      if (!data.unsaved) return void saved();
      if (data.problem) return setProblem(data.problem);
      if (!data.reading) return;
      setProblem(null);
      setShown(data.reading);
      setUnsaved(true);
      setState("ready");
    };
    channel.postMessage({ ask: true });
    return () => {
      window.clearTimeout(wait);
      channel.close();
    };
  }, [documentId, saved]);

  const reading = useMemo(
    () => (shown?.answer ? previewReading(shown.answer) : null),
    [shown],
  );
  // The part the address names, as a copied link does.
  useEffect(() => {
    const id = decodeURIComponent(location.hash.slice(1));
    const target = id ? document.getElementById(id) : null;
    setMissing(Boolean(reading && id && !target));
    target?.scrollIntoView({ block: "start" });
  }, [reading]);
  useEffect(() => {
    if (shown) document.title = `Reader preview: ${shown.title} · Open Alvary`;
  }, [shown]);

  const review = "/#/doc/" + encodeURIComponent(documentId);
  const refused = shown && shown.state === "too-large" ? "too-large" : state;
  return (
    <>
      <div className="preview-bar" role="note">
        <strong>Reader preview</strong>
        <span role="status">
          {state !== "ready"
            ? "Not published."
            : unsaved
              ? "Not published. Shows the correction you have not saved yet."
              : "Not published. Shows the text as last saved."}
        </span>
        <a href={review}>Back to review</a>
      </div>
      <main id="main-content" className="page source-page" tabIndex={-1}>
        {problem ? (
          <div className="notice" role="alert">
            <p>{problem}</p>
          </div>
        ) : null}
        {shown ? <h1 className="candidate-title">{shown.title}</h1> : null}
        {shown?.errors ? (
          <div className="notice">
            <p>
              Publishing would refuse this text:{" "}
              {shown.errors === 1
                ? "one error is still open."
                : `${shown.errors} errors are still open.`}
            </p>
          </div>
        ) : null}
        {missing ? (
          <div className="notice" role="status">
            <p>
              This text has no part called “{decodeURIComponent(location.hash.slice(1))}”. A
              published link to it would open the top of the text.
            </p>
          </div>
        ) : null}
        {shown?.unopened.length ? (
          <details className="notice">
            <summary>
              {shown.unopened.length === 1
                ? "One line of the printed contents opens nothing"
                : `${shown.unopened.length} lines of the printed contents open nothing`}
            </summary>
            <ul>
              {shown.unopened.map((line, index) => (
                <li key={index}>{line}</li>
              ))}
            </ul>
          </details>
        ) : null}
        {reading ? (
          <div
            className={
              "reader-grid record-body" +
              (reading.laid?.contents.length ? " has-contents" : "")
            }
          >
            <TextContents reading={reading} />
            <div className="record-main">
              <article className="reader pub-reader" aria-labelledby="source-text">
                <div className="reader-bar">
                  <FileText size={18} aria-hidden="true" />{" "}
                  <h2 id="source-text">Source text</h2>
                </div>
                <PublishedText reading={reading} />
              </article>
            </div>
          </div>
        ) : shown?.state === "none" ? (
          <div className="notice">
            <p>There is no text to show yet. No page has words.</p>
          </div>
        ) : problem ? null : (
          <TextProblem
            state={refused}
            official={shown?.official ?? ""}
            retry={() => {
              setState("loading");
              void saved();
            }}
          />
        )}
      </main>
    </>
  );
}
