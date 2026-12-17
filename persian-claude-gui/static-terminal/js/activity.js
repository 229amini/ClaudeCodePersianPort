/* ============================================================================
   THE ACTIVITY PANEL (CLAUDE-2-REFERENCE.md §0, bead pcg-x9d): Claude
   Desktop's right-hand "Activity" column, at the window's inline END - the
   LEFT edge under dir=rtl (user decision 2026-12-17), mirroring the sidebar.

   ONE per window, and it describes the FOCUSED pane's conversation: where it
   works (folder, branch), the files its own edit tools wrote, and what git sees
   changed in that folder. Every part of it already existed somewhere else (the
   status line's «پوشه», `state.touched`, the Changes panel's listing); this is
   the place a person looks without opening anything.

   Imported by app.js only. It imports render.js (for `label`) but nothing in
   the render/chrome/composer cycle imports it back, and its body does no work
   at evaluation time beyond reading window.STRINGS (wiki/frontend-modules.md).
   ========================================================================= */

import { api } from "./api.js";
import { pathEl } from "./bidi.js";
import { label } from "./render.js";
import { readPref, writePref } from "./prefs.js";

const FA = window.STRINGS;
const PREF = "pcg.activity";
const faNum = (n) => Number(n ?? 0).toLocaleString("fa-IR");

/* `current()` answers, at call time, what the focused pane holds:
   { cell, tab, cwd, touched: [absolute paths] }. Read every time, never kept -
   focus and the tab behind a pane both move. */
export function makeActivity(root, { current }) {
  if (!root) {
    return { toggle() {}, paint() {}, summary() {}, refresh() {}, isOpen: () => false };
  }
  const summaries = new Map();     // tab -> the last /api/changes?summary answer
  let asked = "";                  // the tab whose summary is in flight

  root.setAttribute("aria-label", FA.actTitle);
  const head = document.createElement("div");
  head.className = "act-head";
  const title = label(FA.actTitle, "act-title");
  const close = document.createElement("button");
  close.type = "button";
  close.className = "act-close";
  close.title = FA.actClose;
  close.setAttribute("aria-label", FA.actClose);
  close.textContent = "✕";
  close.addEventListener("click", () => setOpen(false));
  head.append(title, close);
  const body = document.createElement("div");
  body.className = "act-body";
  root.append(head, body);
  root.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    e.preventDefault();
    e.stopPropagation();
    setOpen(false);
    current().cell?.composer?.focus?.();
  });

  function isOpen() {
    return !root.hidden;
  }

  function setOpen(on) {
    root.hidden = !on;
    document.body.classList.toggle("activity-open", on);
    writePref(PREF, on);
    if (on) {
      paint();
      refresh();
    }
  }

  function toggle() {
    setOpen(!isOpen());
    if (isOpen()) close.focus();
  }

  /* A titled block: a heading row (name, optional count) and its rows. */
  function section(name, count) {
    const box = document.createElement("section");
    box.className = "act-sec";
    const h = document.createElement("h3");
    h.className = "act-sec-name";
    h.append(label(name, ""));
    if (count !== undefined) h.append(label(faNum(count), "count-pill"));
    box.append(h);
    return box;
  }

  /* One fact: a Persian key, then its value. The value carries its own
     direction (a path is LTR by pathEl, a branch by `dir=ltr`). */
  function fact(key, value) {
    const row = document.createElement("div");
    row.className = "act-fact";
    row.append(label(key, "act-key"), value);
    return row;
  }

  function muted(text) {
    const p = label(text, "act-muted");
    p.setAttribute("dir", "auto");
    return p;
  }

  /* A path as the pane shows it: relative to the conversation's folder when it
     is inside it, whole otherwise. Slash and case as the model wrote them. */
  function shown(path, cwd) {
    const norm = (p) => String(p).replace(/\\/g, "/").replace(/\/+$/, "");
    const base = norm(cwd ?? "");
    const p = norm(path);
    return base && p.toLowerCase().startsWith(base.toLowerCase() + "/")
      ? p.slice(base.length + 1) : p;
  }

  function openChanges() {
    const cell = current().cell;
    if (!cell?.changes) return;
    cell.changes.open();
  }

  function paint() {
    if (!isOpen()) return;
    const { tab, cwd, touched } = current();
    body.replaceChildren();

    // Where this conversation works.
    const env = section(FA.actEnv);
    if (!tab) {
      env.append(muted(FA.actNoConversation));
      body.append(env);
      return;
    }
    // The folder's NAME, whole path on hover: a long path cut at its end
    // loses exactly the part that says which folder it is.
    let folder = muted(FA.actNoFolder);
    if (cwd) {
      folder = pathEl(String(cwd).split(/[\\/]+/).filter(Boolean).pop() ?? cwd);
      folder.title = cwd;
    }
    env.append(fact(FA.actFolder, folder));
    const sum = summaries.get(tab);
    // First sight of this tab: ask once. After that the after-turn count
    // (app.js countChanges) keeps it current, so a repaint costs no git call.
    if (!sum) refresh();
    if (sum?.branch) {
      const branch = label(sum.branch, "act-branch");
      branch.setAttribute("dir", "ltr");
      env.append(fact(FA.actBranch, branch));
    }
    body.append(env);

    // What this conversation's own edit tools wrote (the renderer fills
    // `touched` from tool_use, so a replayed conversation has it too).
    const files = [...new Set(touched)];
    const out = section(FA.actOutputs, files.length);
    if (!files.length) out.append(muted(FA.actNoOutputs));
    for (const file of files) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "act-file";
      btn.title = FA.actOpenChanges;
      btn.append(pathEl(shown(file, cwd)));
      btn.addEventListener("click", openChanges);
      out.append(btn);
    }
    body.append(out);

    // What git sees in the folder, from the same listing as the Changes panel.
    const ch = section(FA.actChanges, sum?.state === "ok" ? sum.count : undefined);
    if (!sum) {
      ch.append(muted(FA.chLoading));
    } else if (sum.state === "no-git") {
      ch.append(muted(FA.chNoGit));
    } else if (sum.state === "no-repo") {
      ch.append(muted(FA.chNoRepo));
    } else if (sum.state !== "ok") {
      ch.append(muted(FA.chFailed));
    } else if (!sum.count) {
      ch.append(muted(FA.chNone));
    } else {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "act-file act-changes";
      // The tool card's own shape (render.js): two coloured runs in one
      // LTR-isolated box, so «+12 −3» never reorders (spec rule 2).
      const stat = label("", "diff-stat");
      stat.setAttribute("dir", "ltr");
      stat.append(label(`+${sum.add ?? 0}`, "d-add"), label(`−${sum.del ?? 0}`, "d-del"));
      btn.append(label(FA.actChangedFiles.replace("{n}", faNum(sum.count)), ""), stat);
      btn.addEventListener("click", openChanges);
      ch.append(btn);
    }
    body.append(ch);
  }

  /* Ask the server for the focused tab's summary. Quiet on failure: the
     section says so, and the next turn asks again. */
  function refresh() {
    if (!isOpen()) return;
    const { tab } = current();
    if (!tab || asked === tab) return;
    asked = tab;
    api("/api/changes?summary=1&tab=" + encodeURIComponent(tab))
      .then((data) => summary(tab, data))
      .catch(() => summary(tab, { state: "failed" }))
      .finally(() => { if (asked === tab) asked = ""; });
  }

  /* An answer for `tab`, from refresh() or from app.js's after-turn count. */
  function summary(tab, data) {
    if (!tab || !data) return;
    summaries.set(tab, data);
    if (current().tab === tab) paint();
  }

  if (readPref(PREF)) setOpen(true);
  return { toggle, paint, summary, refresh, isOpen };
}
