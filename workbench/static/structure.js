"use strict";

// Section boundaries and contents (M4, Area 03): the corrections a reviewer makes to where provisions
// start and end and to what the contents entries open, without retyping a word of the law. The server's
// rules are in workbench/structure_edits.py and workbench/structure_followups.py.
// Uses app.js's helpers (el, api, toast, message, describeStructure, claimsMode, getClaimForDoc and the
// rest). No inline handlers or styles (strict CSP): looks are classes in app.css.

function boundaryCard(actId, data) {
  const claimed = data.structure_edit_enabled && claimsMode() === "enforce" && data.claim?.task === "review" && getClaimForDoc(actId) && app.me.roles.includes("reviewer");
  const reviewHolds = data.structure_holds_enabled && !app.me.agent &&
    (claimed || app.me.roles.includes("approver"));
  if (!claimed && !data.structure_revision && !reviewHolds) return null;
  const path = "/api/documents/" + encodeURIComponent(actId);
  const panel = el("div");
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
  const load = button(claimed ? "Review boundaries and links" : "Inspect saved structure", async () => {
    if (panel.childElementCount && app.dirty && !confirm("Reload the saved reading? Your draft will remain in this tab.")) return;
    load.disabled = true;
    let r;
    try { r = await api(path + (claimed ? "/structure" : "/canonical")); }
    catch (error) { status.textContent = error.message; return; }
    finally { load.disabled = false; }
    if (!r.ok) {status.textContent = message(r); return;}
    const current = claimed ? r.data.current : r.data;
    if (current.structure_sha256 !== data.text_check.structure_sha256) {
      status.textContent = "The structure has changed. Reload the document."; return;
    }
    const bytes = new TextEncoder().encode(current.text);
    const decode = new TextDecoder("utf-8", {fatal:true});
    let focusText;
    const render = state => {
      const list = el("div");
      for (const n of state.nodes.filter(n=>n.kind!=="document")) {
        const label = n.kind === "contents_entry" ? "Contents " + n.label + " → " + (n.target || "missing")
          : n.kind[0].toUpperCase()+n.kind.slice(1)+" "+(n.label || n.locator)+" · page "+n.page_start;
        list.append(el("details",{},el("summary",{text:label}),
          claimed && button("Show in reviewed words",()=>focusText(n.start_byte,n.end_byte)) ,
          n.page_start && el("a",{href:"#/doc/"+encodeURIComponent(actId)+"/page/"+n.page_start,text:"Review page "+n.page_start,target:"_blank",rel:"noopener"}),
          el("p",{dir:"auto",class:"structure-words",text:decode.decode(bytes.subarray(n.start_byte,n.end_byte))})));
      }
      return list;
    };
    const edit=current.correction;
    panel.replaceChildren();
    if(edit) panel.append(el("h4",{text:"Changes from the machine reading"}),
      el("p",{text:edit.author+" · "+edit.reason}),
      edit.stale ? el("p",{role:"alert",text:"Source changed. Recheck this correction before approval."}) : describeStructure(edit));
    panel.append(el("h4",{text:"Current structure"}),render(current));
    if (!claimed) return;
    const reason = el("textarea",{rows:2,maxlength:1000});
    const line = el("select",{"aria-label":"New section line",class:"structure-fit"});
    let start = 0;
    for (const words of current.text.split("\n")) {
      if (/^\d+[A-Z]?\.\s/.test(words)) line.append(el("option",{value:String(start),text:words.slice(0,100)}));
      start += new TextEncoder().encode(words+"\n").length;
    }
    const entries = el("select",{"aria-label":"Printed contents entry"});
    const targets = el("select",{"aria-label":"Target section"});
    const result = el("div");
    let operations = r.data.operations, past = [], future = [], comparison, generation = 0;
    const draftId="oa-structure:"+app.me.email+":"+actId;
    const workId=data.claim?.work_id || getClaimForDoc(actId)?.work_id || actId;
    const draftBox=el("div");
    const taskReason=el("textarea",{rows:2,maxlength:1000});
    const changedTree=()=>Boolean(reason.value || JSON.stringify(operations)!==JSON.stringify(r.data.operations));
    const remember=()=>{
      app.dirty=changedTree() || Boolean(taskReason.value);
      try {
        if (changedTree()) sessionStorage.setItem(draftId,JSON.stringify({
          base:r.data.base,scope:r.data.draft_scope,work:workId,document:actId,
          operations,reason:reason.value,at:new Date().toISOString()
        }));
        else sessionStorage.removeItem(draftId);
      } catch { /* The unsaved-work guard still applies. */ }
    };
    const change = next => {past.push(operations); operations = next; future = []; invalidate(); remember();};
    const reviewed=el("textarea",{readonly:true,rows:8,dir:"auto",value:current.text,
      class:"structure-fill","aria-label":"Reviewed source words"});
    reviewed.setSelectionRange(0,0);
    const levels=["section","subsection","paragraph","subparagraph"];
    const splitKind=choice("New provision level",levels.map(k=>[k,k]));
    const exception=el("input",{type:"checkbox"});
    const splitAt=button("Start section at cursor",()=>{
      const op={start_character:reviewed.selectionStart};
      if(splitKind.value!=="section") op.kind=splitKind.value;
      else if(exception.checked) op.numbering_exception=true;
      change([...operations,op]);
      exception.checked=false;
    });
    splitKind.addEventListener("change",()=>{
      exception.checked=false;
      exception.disabled=splitKind.value!=="section";
      splitAt.textContent="Start "+splitKind.value+" at cursor";
    });
    const original=el("div",{class:"structure-original",tabindex:"0",role:"region","aria-label":"Printed evidence"});
    const evidenceNote=el("p",{role:"status"});
    const locationNote=el("p",{"aria-live":"polite"});
    const openPage=el("a",{text:"Open page editor",target:"_blank",rel:"noopener"});
    const zoom=el("output",{"aria-label":"Source zoom"});
    let image=null, imagePage=0, magnification=100, shownNodes=current.nodes;
    const scale=n=>{
      magnification=Math.max(75,Math.min(400,n));
      zoom.textContent=magnification+"%";
      if(image)image.style.width=magnification+"%";
    };
    const showSource=()=>{
      if(!controls.open)return;
      const prefix=reviewed.value.slice(0,reviewed.selectionStart);
      if(/[\uD800-\uDBFF]$/.test(prefix)){
        locationNote.textContent="Place the cursor at a complete character.";
        openPage.hidden=true;
        image=null;imagePage=0;original.replaceChildren();evidenceNote.textContent="";
        return;
      }
      const at=new TextEncoder().encode(prefix).length;
      const region=r.data.units.find(u=>u.start<=at && at<u.end);
      if(!region){
        locationNote.textContent="Between source units. Place the cursor on a printed label.";
        openPage.hidden=true;
        image=null;imagePage=0;original.replaceChildren();evidenceNote.textContent="";
        return;
      }
      const lineNumber=decode.decode(bytes.subarray(region.start,at)).split("\n").length;
      const pages=region.page+(region.last_page!==region.page?"–"+region.last_page:"");
      locationNote.textContent="Page "+pages+" · reviewed unit "+(region.unit+1)+
        " · line "+lineNumber+" · byte "+at+" · "+region.role+
        (region.joined?" · joined across pages":"");
      const owner=shownNodes.findLast(n=>n.start_byte<=at && at<n.end_byte);
      if(owner)locationNote.textContent+=" · "+owner.locator;
      openPage.href="#/doc/"+encodeURIComponent(actId)+"/page/"+region.page;
      openPage.hidden=false;
      if(imagePage===region.page)return;
      imagePage=region.page;
      const scan=el("img",{alt:"Original page "+region.page});
      image=scan;
      scale(magnification);
      evidenceNote.textContent="Loading the original…";
      scan.onload=()=>{if(image===scan)evidenceNote.textContent="Line numbers refer to reviewed words. Check the printed location on the page.";};
      scan.onerror=()=>{if(image===scan){scan.hidden=true;evidenceNote.textContent="Original page unavailable. The printed location cannot be checked here."; }};
      original.replaceChildren(scan);
      scan.src=path+"/pages/"+region.page+"/image";
    };
    focusText=(start,end=start)=>{
      controls.open=true;
      reviewed.focus();
      const point=decode.decode(bytes.subarray(0,start)).length;
      reviewed.setSelectionRange(point,point+decode.decode(bytes.subarray(start,end)).length);
      showSource();
    };
    for(const name of ["select","click","keyup"])reviewed.addEventListener(name,showSource);
    line.addEventListener("change",()=>focusText(Number(line.value)));
    const sourcePair=el("div",{class:"structure-source-pair"},
      el("div",{},el("h5",{text:"Original page"}),
        el("div",{class:"structure-zoom"},button("Zoom out",()=>scale(magnification-25)),zoom,
          button("Zoom in",()=>scale(magnification+25)),button("Fit page",()=>scale(100))),
        original,evidenceNote),
      el("div",{},el("h5",{text:"Reviewed words"}),locationNote,reviewed,openPage,
        el("p",{},el("label",{},"New provision level ",splitKind)),
        el("label",{},exception," The printed numbering skips a section. Explain why below."),splitAt));

    function choice(name,opts) {
      return el("select",{"aria-label":name,class:"structure-fit"},
        opts.map(([value,text])=>el("option",{value,text})));
    }
    const markerSelect=choice("Printed marker",[]);
    const markerInfo=el("p",{role:"status"});
    let markers=r.data.markers;
    function goMarker(delta=0){
      if(!markers.length)return;
      const previous=markerSelect.selectedIndex;
      markerSelect.selectedIndex=Math.min(markers.length-1,Math.max(0,markerSelect.selectedIndex+delta));
      if(previous!==markerSelect.selectedIndex)resetTask();
      const m=markers[markerSelect.selectedIndex];
      markerInfo.textContent="Page "+m.page+" · unit "+(m.unit+1)+" · "+m.role+
        (Array.isArray(m.detail)?" · row "+(m.detail[0]+1)+" column "+(m.detail[1]+1):"")+
        " · "+m.status+" · "+(m.owner || "check the original");
      if(m.byte!==null)focusText(m.byte,m.byte+new TextEncoder().encode(m.label).length);
      else{
        markerInfo.append(" ",el("a",{href:"#/doc/"+encodeURIComponent(actId)+"/page/"+m.page,
          text:"Review this page separately",target:"_blank",rel:"noopener"}));
        markerInfo.focus();
      }
    }
    function listMarkers(next){
      const index=markerSelect.selectedIndex;
      markers=next;
      markerInfo.replaceChildren();
      markerSelect.replaceChildren(...markers.map((m,i)=>el("option",{value:String(i),
        text:"p. "+m.page+" · "+m.status+" · "+m.snippet})));
      if(index>=0 && index<markers.length)markerSelect.selectedIndex=index;
    }
    listMarkers(markers);
    markerInfo.tabIndex=-1;
    markerSelect.addEventListener("change",()=>goMarker());
    const navigator=el("div",{class:"structure-markers"},
      el("p",{text:"Check printed markers against the original. Suggestions can include quotations, lists and ordinary sentences."}),
      markerSelect,button("Previous marker",()=>goMarker(-1)),button("Show marker",()=>goMarker()),
      button("Next marker",()=>goMarker(1)),markerInfo);
    const options=current.nodes.map(n=>[n.locator,n.kind+" "+(n.label || n.locator)+" · page "+n.page_start+" · "+n.locator]);
    const first=choice("First part",options.slice(1));
    const last=choice("Last part",options.slice(1));
    const scope=choice("Mark as",["quotation","notice","schedule","opinion","list"].map(k=>[k,k]));
    const mark=button("Mark printed range",()=>change([...operations,{scope:scope.value,first:first.value,last:last.value}]));
    const moving=choice("Part to move",options.slice(1));
    const parent=choice("New parent",options);
    const kind=choice("Provision level",levels.map(k=>[k,k]));
    const move=button("Change level or parent",()=>change([...operations,{move:moving.value,parent:parent.value,kind:kind.value}]));
    const controls=el("details",{},el("summary",{text:"More boundary and scope corrections"}),
      markers.length>0 && navigator,
      el("p",{text:"Place the cursor before the printed number. The words here are read-only."}),sourcePair,
      el("p",{},el("label",{},"First part ",first)," ",el("label",{},"Last part ",last)," ",el("label",{},"Mark as ",scope)," ",mark),
      el("p",{text:"Marking a range removes its separate provision addresses. Inspect every affected link in the preview."}),
      el("p",{},el("label",{},"Part to move ",moving)," ",el("label",{},"New parent ",parent)," ",el("label",{},"Provision level ",kind)," ",move));
    controls.addEventListener("toggle",showSource);
    const split = button("Start section here",()=>change([...operations,{start_section:Number(line.value)}]));
    split.disabled=!line.options.length;
    const merge = button("Merge section with previous",()=>change([...operations,{merge_previous:targets.value}]));
    const mergePart=button("Merge with previous item",()=>change([...operations,{merge_previous:moving.value}]));
    controls.append(el("p",{},mergePart," Combines the selected part with its preceding peer. Preview before saving."));
    const unlink = button("Remove incorrect link",()=>change([...operations,{unlink_entry:entries.value}]));
    const link = button("Relink entry",()=>change([...operations,{entry:entries.value,target:targets.value}]));
    const undo = button("Undo",()=>{future.push(operations); operations=past.pop(); invalidate(); remember(); redo.focus();});
    const redo = button("Redo",()=>{past.push(operations); operations=future.pop(); invalidate(); remember(); undo.focus();});
    const compare = button("Preview changes",async()=>{
      const ticket=++generation;
      const body={base:r.data.base,operations,reason:reason.value};
      let answer;
      comparison=null;
      save.disabled=true;
      try { answer=await api(path+"/structure/preview",{method:"POST",body}); }
      catch (error) { if(ticket===generation)status.textContent=error.message; return; }
      if(ticket!==generation)return;
      if(!answer.ok){status.textContent=message(answer);return;}
      const {command,comparison:hash,proposed}=answer.data;
      comparison={...body,command,comparison:hash};
      populate(proposed.nodes);
      listMarkers(answer.data.markers);
      const evidence=answer.data.boundaries.map(span=>el("div",{},
        el("a",{href:"#/doc/"+encodeURIComponent(actId)+"/page/"+span.page,
          text:"Check page "+span.page+" at byte "+span.byte,target:"_blank",rel:"noopener"}),
        el("p",{class:"structure-words"},
          span.before,el("strong",{text:"⟦"+span.kind+" starts⟧"}),span.after)));
      result.replaceChildren(el("h4",{text:"Proposed structure"}),describeStructure(answer.data),
        ...answer.data.warnings.map(text=>el("p",{text})),...evidence,render(proposed));
      const hold=answer.data.denial_enabled && answer.data.structural_denials;
      status.textContent="No words changed. Check the proposed boundaries and links before saving. "+
        (hold ? "Saving will suppress matching old links or provision addresses immediately ("+hold+
          "). The new targets stay private until approval. Verify suppression even if the save fails. " :
          "Saving does not disable published links. If a link leads to the wrong provision, alert an approver now. ")+
        "Use Revoke approval for an unsafe reading and verify withdrawal separately.";
      save.disabled=false;
      save.focus();
    });
    const save=button("Save for independent approval",async()=>{
      if(!comparison)return;
      if(taskReason.value){status.textContent="Save the task separately or clear its reason first.";return;}
      const body=comparison;
      save.disabled=true;
      const controls=[...panel.querySelectorAll("button,select,textarea"), load];
      const enabled=controls.filter(control=>!control.disabled);
      for(const control of enabled)control.disabled=true;
      let answer;
      try { answer=await api(path+"/structure",{method:"POST",body}); }
      catch { answer=null; }
      if(!answer?.ok || !answer.data?.revision){
        for(const control of enabled)control.disabled=false;
        status.textContent=answer && !answer.ok ? message(answer) :
          "Save unconfirmed. Retry the same save to check whether it succeeded.";
        save.disabled=body!==comparison;
        return;
      }
      if (answer.data.replayed) {
        const latest=answer.data.current;
        toast("Previously saved at revision "+answer.data.revision+". "+(latest?
          "Revision "+latest.revision+" is "+(latest.approved?"approved.":"awaiting approval."):"Current state unconfirmed."));
      } else toast("Structure saved. Independent approval is required.");
      try {sessionStorage.removeItem(draftId);} catch { /* storage unavailable */ }
      if(panel.isConnected){
        app.dirty=false;
        try {await actView(actId);}
        catch {if(panel.isConnected)status.textContent="Saved. Reload the document to check its current state.";}
      }
    });
    function invalidate(){
      generation++; comparison=null; result.replaceChildren(); save.disabled=true;
      undo.disabled=!past.length; redo.disabled=!future.length;
      status.textContent=operations.length+" structural edits in the proposed revision.";
      populate(JSON.stringify(operations)===JSON.stringify(r.data.operations)?current.nodes:r.data.source.nodes);
    }
    function populate(nodes){
      shownNodes=nodes;
      listMarkers(r.data.markers);
      showSource();
      function refill(select,items) {
        const prior=select.value;
        select.replaceChildren(...items.map(n=>el("option",{value:n.locator,
          text:n.kind+" "+(n.label || n.locator)+" "+n.heading+" · page "+n.page_start+" · "+n.locator})));
        if(items.some(n=>n.locator===prior))select.value=prior;
      }
      refill(entries,nodes.filter(n=>n.kind==="contents_entry"));
      // No contents entry: say so in the list and switch it off, rather than show an empty box (WT-5).
      entries.disabled=!entries.options.length;
      if(entries.disabled)entries.replaceChildren(el("option",{value:"",text:"No contents entry in this text"}));
      refill(targets,nodes.filter(n=>n.kind==="section"));
      for(const select of [first,last,moving])refill(select,nodes.slice(1));
      refill(parent,nodes);
      merge.disabled=!targets.options.length;
      link.disabled=entries.disabled||!targets.options.length;
      unlink.disabled=entries.disabled;
    }
    reason.addEventListener("input",()=>{invalidate();remember();});
    invalidate();
    try {
      const draft=JSON.parse(sessionStorage.getItem(draftId));
      if(draft && (draftExpired(draft) || draft.scope!==r.data.draft_scope)){
        sessionStorage.removeItem(draftId);
      }else if(draft && Array.isArray(draft.operations)){
        if (draft.base===r.data.base) {
          draftBox.append(button("Restore unsaved structure draft",()=>{
            reason.value=draft.reason;change(draft.operations);draftBox.replaceChildren();compare.focus();
          }));
        } else {
          draftBox.append(el("details",{},el("summary",{text:"A draft for an earlier comparison needs manual review"}),
            el("p",{text:draft.reason}),el("pre",{class:"structure-words",text:JSON.stringify(draft.operations,null,2)})));
        }
        draftBox.append(button("Discard unsaved structure draft",()=>{
          sessionStorage.removeItem(draftId);draftBox.replaceChildren();app.dirty=false;
        }));
      }
    } catch { /* No valid draft in this session. */ }
    const actions=[["mixed_language","Prepare separate languages"],["mixed_instrument","Prepare separate instruments"]];
    if(markers.length)actions.push(["check_marker","Refer the selected marker"],["keep_marker","Record why the marker stays inside"]);
    for(const item of r.data.followups.filter(x=>x.open && x.author!==app.me.email)){
      actions.push(["close-"+item.revision,"Resolve task "+item.revision+" after checking"]);
    }
    const action=choice("Structure task",actions);
    const from=el("input",{type:"number",step:1,min:1,value:1});
    const to=el("input",{type:"number",step:1,min:1,value:1});
    const pages=el("p",{},el("label",{},"First page ",from)," ",el("label",{},"Last page ",to));
    const taskStatus=el("p",{role:"status"});
    let receipt=null,taskGeneration=0;
    function taskInput(){
      const kind=action.value;
      if(kind.startsWith("close-"))return {kind:"resolve",revision:Number(kind.slice(6))};
      if(kind.startsWith("mixed_"))return {kind,first:from.valueAsNumber,last:to.valueAsNumber};
      return {kind,index:markerSelect.selectedIndex};
    }
    function resetTask(){
      taskGeneration++;receipt=null;record.disabled=true;taskStatus.replaceChildren();
      pages.hidden=!action.value.startsWith("mixed_");
      remember();
    }
    const reviewTask=button("Preview task",async()=>{
      resetTask();
      if(changedTree()){taskStatus.textContent="Save or undo your boundary edits and clear the correction reason first.";return;}
      const ticket=taskGeneration;
      const body={base:r.data.base,reason:taskReason.value,followup:taskInput()};
      let answer;
      try {answer=await api(path+"/structure/preview",{method:"POST",body});}
      catch(error){if(ticket===taskGeneration)taskStatus.textContent=error.message;return;}
      if(ticket!==taskGeneration)return;
      if(!answer.ok){taskStatus.textContent=message(answer);return;}
      const {command,comparison,evidence}=answer.data;
      receipt={...body,command,comparison};
      taskStatus.textContent=action.selectedOptions[0].text+" · pages "+evidence.pages.join("–")+
        (evidence.marker?" · "+evidence.marker.snippet:"")+" · "+body.reason+
        ". This records a private review decision. It does not change the published text.";
      record.disabled=false;
    });
    const record=button("Record task decision",async()=>{
      if(!receipt || changedTree() || JSON.stringify(taskInput())!==JSON.stringify(receipt.followup)){
        resetTask();taskStatus.textContent="Check the selection and preview again.";return;
      }
      const enabled=[load,...panel.querySelectorAll("button,input,select,textarea")].filter(c=>!c.disabled);
      for(const c of enabled)c.disabled=true;
      let answer;
      try{answer=await api(path+"/structure",{method:"POST",body:receipt});}catch{answer=null;}
      for(const c of enabled)c.disabled=false;
      if(!answer?.ok || !answer.data?.followup_revision){
        taskStatus.textContent=answer && !answer.ok?message(answer):"Save unconfirmed. Retry this decision.";
        return;
      }
      toast("Decision recorded. Open structure tasks remaining "+answer.data.open_tasks+".");
      if(panel.isConnected){
        app.dirty=false;
        try {await actView(actId);}
        catch {if(panel.isConnected)status.textContent="Saved. Reload the document to check its current state.";}
      }
    });
    record.disabled=true;
    for(const control of [action,from,to,taskReason,markerSelect])control.addEventListener("input",resetTask);
    const followups=el("details",{class:"structure-followups"},
      el("summary",{text:"Preparation and marker checks ("+r.data.followups.filter(x=>x.open).length+" open)"}),
      el("p",{text:"Refer mixed texts or an uncertain marker to a second reviewer. An open task prevents a new approval. Use Revoke separately for a withdrawal."}),
      ...r.data.followups.map(t=>el("p",{dir:"auto",text:"#"+t.revision+" · "+t.kind.replaceAll("_"," ")+
        (t.resolves?" #"+t.resolves:"")+" · "+(t.open?"Open":"Recorded")+" · pages "+t.pages.join("–")+
        (t.marker?" · "+t.marker.snippet:"")+" · "+t.author+" · "+t.reason+
        (t.stale?" · Earlier reading. Recheck against the current pages.":"")})),
      action,pages,el("label",{},"Evidence for this task",taskReason),reviewTask,taskStatus,record);
    panel.append(draftBox,el("p",{},line," ",split),controls,followups,el("p",{},el("label",{},"Contents entry ",entries)," ",el("label",{},"Section ",targets)," ",link," ",unlink," ",merge),
      el("p",{},undo," ",redo," ",button("Restore machine structure",()=>change([]))),
      el("label",{},"Reason for correction",reason),compare,result,save);
    if (r.data.stale) status.textContent="The source or rules changed. Recheck the proposed boundaries against the new text, or restore the machine structure.";
    line.focus();
  });
  return el("section",{class:"card","data-structure-work":data.claim?.work_id || getClaimForDoc(actId)?.work_id || actId,
    "data-structure-doc":actId},el("h3",{text:"Section boundaries and contents"}),
    el("p",{text:"Structure revision "+data.structure_revision+". Correct wording and margin notes in the page editor."}),
    claimed ? el("p",{},el("a",{class:"link-button",href:"#/doc/"+encodeURIComponent(actId)+"/structure",
      text:"Open the structure review screen"})," The original page, the reviewed words and the structure side by side, one issue at a time.") : null,
    (claimed || data.structure_revision) ? load : null,
    reviewHolds ? listLinks : null, status,links,panel);
}
