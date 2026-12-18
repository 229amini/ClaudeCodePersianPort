/* THE CLAUDE DESKTOP LOOK (desktop.css, wiki/desktop-look.md).

   CSS does nearly all of it. What CSS cannot do lives here:
     - `<html data-look="desktop">` from the settings page's «ظاهر» choice;
     - «+» moves INTO the message box, at its start, as Desktop draws it, and
       back to the bar for the earlier look;
     - the send glyph becomes Desktop's up arrow (↵ for the earlier look);
     - the start page: Desktop's greeting over a message box that starts a
       conversation in this window's folder with what was typed
       (chrome.js startConversation). «گزینه‌های بیشتر» opens the
       new-session page (presets, folder, branch), so nothing was lost.
   Every cell is cloned from #cell-tpl, so the template is arranged too and a
   pane made later is born in the right shape. */

const FA = window.STRINGS;
import { getSetting, onSetting } from "./settings.js";
import { startConversation } from "./chrome.js";

const ARROW_UP = '<path d="M12 19V5M5.5 11.5L12 5l6.5 6.5"/>';
let sendGlyph = null;      // the template's own ↵, kept to put back
let openNewSession = null; // app.js's, handed in (it owns the page)

function arrange(root, desktop) {
  const line = root.querySelector(".comp-line");
  const row = root.querySelector(".comp-row");
  const plus = root.querySelector(".bar-plus-btn");
  if (line && row && plus) {
    if (desktop && plus.parentElement !== line) line.prepend(plus);
    if (!desktop && plus.parentElement !== row) row.prepend(plus);
  }
  const svg = root.querySelector(".comp-act.send svg");
  if (svg) {
    sendGlyph ??= svg.innerHTML;
    svg.innerHTML = desktop ? ARROW_UP : sendGlyph;
  }
}

function homeBox(pane) {
  if (pane.querySelector(".d-home")) return;
  const greet = document.createElement("p");
  greet.className = "d-greet";
  greet.dir = "auto";
  greet.textContent = FA.homeGreet;

  const form = document.createElement("form");
  form.className = "d-home";
  const line = document.createElement("div");
  line.className = "d-home-line";
  const input = document.createElement("textarea");
  input.className = "d-home-input";
  input.rows = 1;
  input.dir = "auto";
  input.placeholder = FA.homeAsk;
  input.setAttribute("aria-label", FA.homeAsk);
  const send = document.createElement("button");
  send.type = "submit";
  send.className = "comp-act d-home-send";
  send.disabled = true;
  send.setAttribute("aria-label", FA.homeSend);
  send.title = FA.homeSend;
  send.innerHTML = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor"'
    + ' stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    + ARROW_UP + "</svg>";
  line.append(input, send);

  const more = document.createElement("button");
  more.type = "button";
  more.className = "bar-chip d-home-more";
  more.textContent = FA.homeMore;
  more.addEventListener("click", () => openNewSession?.());
  const chin = document.createElement("div");
  chin.className = "d-home-chin";
  chin.append(more);
  form.append(line, chin);

  const fit = () => {
    send.disabled = !input.value.trim();
    input.style.blockSize = "auto";
    input.style.blockSize = Math.min(input.scrollHeight, 200) + "px";
  };
  input.addEventListener("input", fit);
  input.addEventListener("keydown", (e) => {
    // Enter sends, Shift+Enter is a new line - the composer's own rule.
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      form.requestSubmit();
    }
  });
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    // No folder chosen yet: the new-session page asks for one first.
    if (!startConversation(text)) { openNewSession?.(); return; }
    input.value = "";
    fit();
  });
  pane.prepend(greet, form);
}

function apply(look) {
  const desktop = look !== "classic";
  if (desktop) document.documentElement.dataset.look = "desktop";
  else delete document.documentElement.dataset.look;
  const tpl = document.getElementById("cell-tpl");
  if (tpl) arrange(tpl.content, desktop);
  for (const cell of document.querySelectorAll("#grid .cell")) arrange(cell, desktop);
  for (const pane of document.querySelectorAll("#grid .empty-pane")) homeBox(pane);
}

export function initLook(openPage) {
  openNewSession = openPage;
  apply(getSetting("view.look"));
  onSetting("view.look", apply);
  // A pane made after load is cloned from the arranged template; its start
  // page box is added here.
  const grid = document.getElementById("grid");
  if (grid) {
    // Only a NEW CELL is looked at: the transcripts stream into this subtree,
    // and a query per token would be paid on every turn.
    new MutationObserver((muts) => {
      for (const m of muts) {
        for (const n of m.addedNodes) {
          if (n.nodeType !== 1 || !n.classList.contains("cell")) continue;
          const pane = n.querySelector(".empty-pane");
          if (pane) homeBox(pane);
        }
      }
    }).observe(grid, { childList: true, subtree: true });
  }
}
