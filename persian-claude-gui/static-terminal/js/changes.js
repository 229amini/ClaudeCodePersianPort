/* ============================================================================
   The Changes panel: what is different in this
   pane's folder, from git itself, one click from the conversation.

   One per pane, built by app.js makeCell() into the pane's own `.changes`
   section. While it is open the transcript is hidden (never removed). The
   folder is the server's to know - the request names the TAB, and a file is
   asked for by a name the listing itself returned.

   The files this conversation's own edit tools touched (`state.touched`,
   filled by the renderer, so a replay fills it too) come first; everything
   else git sees in the folder is below, folded.
   ========================================================================= */

import { api } from "./api.js";
import { pathEl } from "./bidi.js";
import { label, renderUnifiedDiff } from "./render.js";

const FA = window.STRINGS;
// git's own letters; an untracked file is «N», new.
const STATUS = { M: "M", A: "A", D: "D", R: "R", C: "C", U: "U", "?": "N" };

export function makeChanges(cell, { touched }) {
  const root = cell.root.querySelector(".changes");
  if (!root) return { open() {}, close() {}, isOpen: () => false };

  const head = document.createElement("div");
  head.className = "ch-head";
  const back = document.createElement("button");
  back.type = "button";
  back.className = "ch-back";
  back.textContent = FA.chBack;
  back.addEventListener("click", close);
  const title = label("", "ch-title");
  title.setAttribute("dir", "auto");
  const view = changesView({
    tab: () => cell.tab ?? "",
    touched,
    onTitle: (text) => { title.textContent = text; },
  });
  const refresh = document.createElement("button");
  refresh.type = "button";
  refresh.className = "ch-refresh";
  refresh.textContent = FA.chRefresh;
  refresh.addEventListener("click", view.load);
  head.append(back, title, refresh);
  root.append(head, view.el);
  root.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      close();
    }
  });

  function isOpen() {
    return !root.hidden;
  }

  function open() {
    root.hidden = false;
    cell.root.classList.add("changes-open");
    view.load();
    back.focus();
  }

  function close() {
    if (root.hidden) return;
    root.hidden = true;
    cell.root.classList.remove("changes-open");
    cell.composer?.focus?.();
  }

  return { open, close, isOpen, refresh: view.load };
}

/* A changed picture, before and after, under one slider. «قبل» is the last
   commit's and sits at the right, where an RTL reader starts; the handle's
   place is how much of it shows. A new file has no before and a deleted one no
   after: the one picture there is, is drawn alone. */
const PICTURE = /\.(png|jpe?g|gif|webp|svg|bmp)$/i;

export function imageCompare(tab, file) {
  const url = (which) => "/api/image-version?tab=" + encodeURIComponent(tab)
    + "&which=" + which + "&file=" + encodeURIComponent(file.path) + "&v=" + Date.now();
  const picture = (which, alt) => {
    const img = document.createElement("img");
    img.className = "cmp-img is-" + which;
    img.alt = alt;
    img.src = url(which);
    return img;
  };
  const box = document.createElement("figure");
  box.className = "cmp";
  const alone = (which, text) => {
    const img = picture(which, text);
    img.addEventListener("error", () => box.replaceChildren(label(FA.cmpFailed, "ch-state")));
    box.replaceChildren(img, label(text, "cmp-alone"));
  };
  if (file.status === "?" || file.status === "A") {
    alone("after", FA.cmpNew);
    return box;
  }
  if (file.status === "D") {
    alone("before", FA.cmpDeleted);
    return box;
  }
  const frame = document.createElement("div");
  frame.className = "cmp-frame";
  const after = picture("after", FA.cmpAfter);
  const before = picture("before", FA.cmpBefore);
  // One of the two is not there (a rename, too large): the other alone.
  before.addEventListener("error", () => alone("after", FA.cmpAfter));
  after.addEventListener("error", () => alone("before", FA.cmpBefore));
  const line = document.createElement("span");
  line.className = "cmp-line";
  frame.append(after, before, line);
  const range = document.createElement("input");
  range.type = "range";
  range.className = "cmp-range";
  range.min = "0";
  range.max = "100";
  range.value = "50";
  range.setAttribute("aria-label", FA.cmpSlider);
  const paint = () => {
    frame.style.setProperty("--at", range.value + "%");
    range.setAttribute("aria-valuetext", FA.cmpValue.replace("{n}",
      Number(range.value).toLocaleString("fa-IR")));
  };
  range.addEventListener("input", paint);
  // The picture itself is a handle too.
  const drag = (e) => {
    const r = frame.getBoundingClientRect();
    range.value = String(Math.round((r.right - e.clientX) / r.width * 100));
    paint();
  };
  frame.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    frame.setPointerCapture(e.pointerId);
    drag(e);
  });
  frame.addEventListener("pointermove", (e) => {
    if (frame.hasPointerCapture(e.pointerId)) drag(e);
  });
  paint();
  const row = document.createElement("div");
  row.className = "cmp-row";
  row.append(label(FA.cmpBefore, "cmp-name"), range, label(FA.cmpAfter, "cmp-name"));
  box.append(frame, row);
  return box;
}

/* The listing itself, without the pane's header: the pane's panel above and
   the side panel's «تغییرات» tab (js/sidepanel.js) both draw this. `tab()` and
   `touched()` are asked at load time - the side panel follows whichever pane
   has the keyboard. */
export function changesView({ tab, touched, onTitle = () => {} }) {
  const body = document.createElement("div");
  body.className = "ch-body";

  function say(text) {
    const p = label(text, "ch-state");
    p.setAttribute("dir", "auto");
    body.replaceChildren(p);
  }

  async function load() {
    onTitle(FA.chTitle);
    if (!tab()) return say(FA.actNoConversation);
    say(FA.chLoading);
    let data;
    try {
      data = await api("/api/changes?tab=" + encodeURIComponent(tab()));
    } catch (err) {
      say(FA.chFailed);
      return;
    }
    if (data.state === "no-git") return say(FA.chNoGit);
    if (data.state === "no-repo") return say(FA.chNoRepo);
    const files = data.files ?? [];
    onTitle(FA.chTitleCount.replace("{n}", files.length.toLocaleString("fa-IR")));
    if (!files.length) return say(FA.chNone);
    const mine = mineOf(files, data.root, touched());
    const group = (name, list, openNow) => {
      const box = document.createElement("details");
      box.className = "ch-group";
      box.open = openNow;
      const sum = document.createElement("summary");
      sum.append(label(name, "ch-group-name"),
                 label(list.length.toLocaleString("fa-IR"), "count-pill"));
      box.append(sum, ...list.map(row));
      return box;
    };
    const rest = files.filter((f) => !mine.has(f.path));
    const mineList = files.filter((f) => mine.has(f.path));
    body.replaceChildren();
    if (mineList.length) body.append(group(FA.chMine, mineList, true));
    if (rest.length) body.append(group(mineList.length ? FA.chOther : FA.chAll, rest,
                                       !mineList.length));
  }

  /* A row: status, path, +N −M. The path and the counts are LTR-isolated
     technical tokens (spec rule 2; the "+2 −1" lesson). Opening it fetches
     that one file's diff, once. */
  function row(file) {
    const box = document.createElement("details");
    box.className = "ch-file";
    const sum = document.createElement("summary");
    const chip = label(STATUS[file.status] ?? "M", "ch-status");
    chip.dataset.status = file.status;
    chip.title = FA.chStatus[file.status] ?? "";
    // The tool card's own shape (render.js): two coloured runs in one
    // LTR-isolated box.
    const stat = label("", "diff-stat");
    stat.setAttribute("dir", "ltr");
    stat.append(label(`+${file.add}`, "d-add"), label(`−${file.del}`, "d-del"));
    sum.append(chip, pathEl(file.path));
    if (!PICTURE.test(file.path)) sum.append(stat);      // «+0 −0» says nothing of a picture
    box.append(sum);
    const asked = tab();
    let loaded = false;
    box.addEventListener("toggle", async () => {
      if (!box.open || loaded) return;
      loaded = true;
      if (PICTURE.test(file.path)) {
        box.append(imageCompare(asked, file));
        return;
      }
      const wait = label(FA.chLoading, "ch-state");
      box.append(wait);
      let data;
      try {
        data = await api("/api/changes?tab=" + encodeURIComponent(asked)
                         + "&file=" + encodeURIComponent(file.path));
      } catch (err) {
        wait.textContent = FA.chFailed;
        loaded = false;
        return;
      }
      if (data.state === "too-large") {
        wait.textContent = FA.chTooLarge.replace("{n}", (data.lines ?? 0).toLocaleString("fa-IR"));
        return;
      }
      wait.replaceWith(data.diff ? renderUnifiedDiff(data.diff) : label(FA.chNone, "ch-state"));
    });
    return box;
  }

  return { el: body, load };
}

/* Which listed paths this conversation touched. `touched` holds the paths the
   tools were given - absolute, in whichever slash and case the model wrote -
   and git lists paths relative to the repository root. */
function mineOf(files, root, touched) {
  const norm = (p) => String(p).replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
  const base = norm(root ?? "");
  const want = new Set();
  for (const t of touched) {
    const n = norm(t);
    want.add(base && n.startsWith(base + "/") ? n.slice(base.length + 1) : n);
  }
  return new Set(files.filter((f) => want.has(norm(f.path))).map((f) => f.path));
}
