"use strict";

// A document's card for its section boundaries: the way to the structure review screen
// (structure-review.js), where they are corrected, and the links a correction suppressed.
// Uses app.js's helpers. No inline handlers or styles (strict CSP).

function boundaryCard(actId, data) {
  const claimed = mayCorrectStructure(actId, data);
  const reviewHolds = data.structure_holds_enabled && !app.me.agent &&
    (claimed || app.me.roles.includes("approver"));
  const offered = !claimed && seesStructure(data);
  if (!claimed && !offered && !data.structure_revision && !reviewHolds) return null;
  const path = "/api/documents/" + encodeURIComponent(actId);
  const status = el("p", {role:"status", "aria-live":"polite"});
  const button = (text, click) => el("button", {type:"button", text, on:{click}});
  const links = el("div");
  const listLinks = button("Review suppressed links", async () => {
    const url = path + "/structure/holds";
    links.replaceChildren();
    listLinks.disabled = true;
    try {
      const r = await api(url);
      if (!r.ok) { status.textContent = message(r); return; }
      status.textContent = r.data.items.length ?
        "Check each link against the published edition. A different approver must confirm reinstatement." :
        "No suppressed links for this document.";
      for (const item of r.data.items) {
        const confirmLink = item.action === "request";
        const label = item.locator + " · " + item.version;
        links.append(el("p", {text:label + (confirmLink ? " · awaiting confirmation" : " · suppressed")}));
        if (confirmLink ? !app.me.roles.includes("approver") : !claimed) continue;
        const reason = el("textarea", {maxLength:1000});
        const submit = button(confirmLink ? "Confirm reinstatement" : "Request reinstatement", async () => {
          if (!reason.value.trim()) { reason.focus(); return; }
          if (!confirm((confirmLink ? "Reinstate " : "Request reinstatement of ") + label + "?")) return;
          submit.disabled = true;
          try {
            const answer = await api(url, {method:"POST", body:{action:confirmLink ? "reinstate" : "request",
              event:item.id, reason:reason.value}});
            if (!answer.ok) { status.textContent = message(answer); return; }
            listLinks.click();
          } catch (error) { status.textContent = error.message; }
          finally { submit.disabled = false; }
        });
        links.append(el("label", {}, "Evidence for " + label, reason), submit);
      }
    } catch (error) { status.textContent = error.message; }
    finally { listLinks.disabled = false; }
  });
  return el("section", { class: "card" },
    el("h3", { text: "Section boundaries and contents" }),
    el("p", { text: data.structure_revision ? "Structure revision " + data.structure_revision + "." : "The machine's structure, not corrected." }),
    el("p", {},
      claimed ? el("a", { class: "link-button", href: "#/doc/" + encodeURIComponent(actId) + "/structure", text: "Open the structure review screen" })
        : offered ? el("a", { class: "link-button", href: "#/doc/" + encodeURIComponent(actId) + "/structure", text: "Claim this work to correct its structure" }) : null, " ",
      data.structure_revision ? el("a", { class: "link-button", href: "/preview/" + encodeURIComponent(actId) + "/reading", target: "_blank", rel: "noopener", text: "Read it with this structure ↗" }) : null, " ",
      reviewHolds ? listLinks : null),
    status, links);
}
