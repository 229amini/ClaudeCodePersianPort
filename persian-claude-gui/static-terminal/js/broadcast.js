/* ============================================================================
   Recording mode («حالت ضبط»): what looks private is covered on screen.

   For a screen recording or a shared screen. Emails, keys and tokens, the
   value after «password=», IP addresses, Iranian mobile numbers and the
   Windows user name inside a path are painted over with the CSS Custom
   Highlight API: the page's own text is NOT changed, so copying, sending and
   every other module work exactly as before, and switching it off is instant.

   The observer's callback runs before the browser paints, so new text is
   covered in the frame it appears in. A highlight does not reach inside a text
   field or a tooltip: a field holding something private is blurred whole, and
   such a tooltip is taken off while the mode is on.

   It knows shapes, not meanings: a customer's name stays visible. The settings
   page says so.

   A LEAF: imports settings.js only.
   ========================================================================= */
"use strict";

import { onSetting } from "./settings.js";

/* One pattern per shape; a group named `v` is the part to cover, without one
   the whole match is. */
const SHAPES = [
  /[\w.+-]+@[\w-]+(?:\.[\w-]+)+/g,
  /\b(?:sk|pk|rk)[-_][\w-]{16,}/g,
  /\b(?:gh[pousr]_|github_pat_|glpat-|xox[abeprs]-|npm_|hf_)[\w-]{10,}/g,
  /\bA(?:KIA|SIA)[A-Z0-9]{12,}\b/g,
  /\bAIza[\w-]{20,}/g,
  /\beyJ[\w-]{8,}\.[\w-]{8,}(?:\.[\w-]*)?/g,
  /\bBearer\s+(?<v>[\w.~+/=-]{8,})/gi,
  /(?:password|passwd|pwd|secret|token|api[-_ ]?key|رمز عبور|رمز|گذرواژه)["']?\s*[:=]\s*["']?(?<v>[^\s"',;]{4,})/gi,
  /\b(?!127\.0\.0\.1\b|0\.0\.0\.0\b)(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b(?!\.\d)/g,
  /(?:\+98|0098|\b0)9\d{2}[\s-]?\d{3}[\s-]?\d{4}\b/g,
  /[\\/]Users[\\/]+(?<v>[^\\/\s"'<>|:]+)/gi,
  /\/home\/(?<v>[^/\s"'<>|:]+)/g,
];

export function findPrivate(text) {
  const spans = [];
  for (const shape of SHAPES) {
    for (const m of text.matchAll(shape)) {
      const part = m.groups?.v ?? m[0];
      const from = m.index + m[0].length - part.length;
      // `v` always ends its match, so its start is counted from the end.
      spans.push([from, from + part.length]);
    }
  }
  return spans;
}

let on = false;
let observer = null;
let mark = null;                     // the Highlight
const ranges = new Map();            // text node -> its ranges
const titles = new Map();            // element -> the title taken off it

function forget(node) {
  for (const r of ranges.get(node) ?? []) mark.delete(r);
  ranges.delete(node);
}

function cover(node) {
  forget(node);
  const found = findPrivate(node.data);
  if (!found.length) return;
  ranges.set(node, found.map(([from, to]) => {
    const r = document.createRange();
    r.setStart(node, from);
    r.setEnd(node, to);
    mark.add(r);
    return r;
  }));
}

function eachText(root, fn) {
  if (root.nodeType === Node.TEXT_NODE) return fn(root);
  if (root.nodeType !== Node.ELEMENT_NODE) return;
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    if (!/^(SCRIPT|STYLE)$/.test(walk.currentNode.parentNode.nodeName)) fn(walk.currentNode);
  }
}

function checkTitle(node) {
  const text = node.getAttribute("title");
  if (!text || !findPrivate(text).length) return;
  titles.set(node, text);
  node.removeAttribute("title");
}

function scan(root) {
  eachText(root, cover);
  if (root.nodeType !== Node.ELEMENT_NODE) return;
  if (root.hasAttribute("title")) checkTitle(root);
  for (const node of root.querySelectorAll("[title]")) checkTitle(node);
  if (root.matches("textarea, input")) checkField(root);
  for (const field of root.querySelectorAll("textarea, input")) checkField(field);
}

function checkField(field) {
  field.classList.toggle("is-private", on && findPrivate(field.value ?? "").length > 0);
}

function onMutations(list) {
  for (const m of list) {
    if (m.type === "characterData") cover(m.target);
    else if (m.type === "attributes") checkTitle(m.target);
    else {
      for (const n of m.removedNodes) if (!n.isConnected) eachText(n, forget);
      for (const n of m.addedNodes) if (n.isConnected) scan(n);
    }
  }
}

const onInput = (e) => {
  if (e.target?.matches?.("textarea, input")) checkField(e.target);
};
// A value set by code fires nothing: the prompt's own box is looked at again
// whenever the keyboard arrives in a field.
const sweepFields = () => document.querySelectorAll("textarea, input").forEach(checkField);

function start() {
  if (on || typeof Highlight !== "function" || !CSS.highlights) return;
  on = true;
  mark = new Highlight();
  CSS.highlights.set("private", mark);
  observer = new MutationObserver(onMutations);
  observer.observe(document.body, { subtree: true, childList: true, characterData: true,
                                    attributes: true, attributeFilter: ["title"] });
  scan(document.body);
  document.addEventListener("input", onInput, true);
  document.addEventListener("focusin", sweepFields, true);
  document.documentElement.dataset.broadcast = "1";
}

function stop() {
  if (!on) {
    document.documentElement.dataset.broadcast = "0";
    return;
  }
  on = false;
  observer.disconnect();
  CSS.highlights.delete("private");
  ranges.clear();
  mark = null;
  for (const [node, text] of titles) if (!node.hasAttribute("title")) node.setAttribute("title", text);
  titles.clear();
  sweepFields();
  document.removeEventListener("input", onInput, true);
  document.removeEventListener("focusin", sweepFields, true);
  document.documentElement.dataset.broadcast = "0";
}

/* `data-broadcast` is written into the page by the server, so a window opened
   with the mode on covers its first frame too: settings.js only answers later,
   and until it does its default («خاموش») must not switch the mode off. */
export function initBroadcast() {
  let first = document.documentElement.dataset.broadcast === "1";
  if (first) start();
  onSetting("privacy.broadcast", (now) => {
    if (first && !now) { first = false; return; }
    first = false;
    if (now) start();
    else stop();
  });
}
