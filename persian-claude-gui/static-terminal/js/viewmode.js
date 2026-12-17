/* ============================================================================
   The transcript's default view and width (CLAUDE-2-REFERENCE.md §0 and §3
   item 4: the Desktop app's Settings → Code «Default transcript view» and
   Appearance «transcript width»). Both are settings (settings.js), so they
   survive a relaunch.

     normal    every card arrives shut, as it always has
     focus     focus.js's Focus view: each turn's steps folded behind one row
     thinking  «در حال فکر» cards arrive OPEN
     verbose   every card arrives open: tool results, thinking, to-do lists

   A DEFAULT, not a lock: Ctrl+O, Alt+T and Ctrl+Alt+F still open and shut
   things in the column the way they always did. A card the person closed by
   hand stays closed; only cards that ARRIVE after the observer sees them are
   opened, and the switch itself opens what is already there.

   Imported by app.js only; its body does no work at evaluation time.
   ========================================================================= */
"use strict";

import { onSetting, getSetting } from "./settings.js";
import { setFocus, focusOn } from "./focus.js";

const OPEN_FOR = {
  thinking: "details.card.thinking",
  verbose: "details.card",
};

/* Each card is opened by the default ONCE, the first time it is seen: a tab
   switch moves a conversation's rows back into a pane, and re-opening there
   every card the person had shut would undo them. */
const seen = new WeakSet();

function openIn(root, selector, force = false) {
  const cards = [...(root.matches?.(selector) ? [root] : []),
                 ...(root.querySelectorAll?.(selector) ?? [])];
  for (const card of cards) {
    if (!force && seen.has(card)) continue;
    seen.add(card);
    card.open = true;
  }
}

/* Focus is turned on by the setting, and off only when the setting LEAVES
   focus: a Focus view switched on by Ctrl+Alt+F or `/focus` under another
   default is the person's own, and a settings load must not undo it. */
let lastMode = null;

function applyMode(mode) {
  document.body.dataset.view = mode;
  if (mode === "focus" && !focusOn()) setFocus(true);
  else if (lastMode === "focus" && mode !== "focus" && focusOn()) setFocus(false);
  lastMode = mode;
  const selector = OPEN_FOR[mode];
  if (selector) for (const log of document.querySelectorAll(".log")) openIn(log, selector, true);
}

export function initViewMode() {
  onSetting("view.mode", applyMode);
  onSetting("view.width", (width) => { document.body.dataset.width = width; });
  const grid = document.getElementById("grid");
  if (!grid) return;            // spec-test.html: no grid, no default to keep
  // Cards as they land. Only element additions are looked at, and only while
  // a mode that opens anything is on, so a streaming answer costs a check of
  // `addedNodes` per mutation and nothing more.
  new MutationObserver((records) => {
    const selector = OPEN_FOR[getSetting("view.mode")];
    if (!selector) return;
    for (const record of records) {
      for (const node of record.addedNodes) {
        if (node.nodeType === 1) openIn(node, selector);
      }
    }
  }).observe(grid, { childList: true, subtree: true });
}
