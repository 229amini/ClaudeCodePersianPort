/* =========================================================================
   The sidebar foot's account row (wiki/codex-blend-redesign.md, phase 2).

   Claude Desktop and Codex both end the sidebar in ONE row: who is signed in.
   Everything that used to stand in a column under the conversations here -
   «حساب‌ها», «سرورها», «قفل», «تنظیمات», «راهنما», the version - now sits in
   the menu that row opens (#side-menu, a popover in index.html). The entries
   keep their ids and their own modules' listeners and `hidden` rules
   (login.js, servers.js, lock.js, app.js); this file only draws the row,
   opens the menu above it and closes it after a pick.

   The email is LTR data inside a Persian sidebar: an isolated <bdi>, never
   reordered (spec rule 2).
   ========================================================================= */

import { api, token } from "./api.js";
import { cssPx } from "./prefs.js";

const FA = window.STRINGS;

let row = null;
let menu = null;

function plainPlan(plan) {
  const p = String(plan ?? "").trim();
  return p ? p.charAt(0).toUpperCase() + p.slice(1) : "";
}

/* Who is signed in, from /api/accounts (server.py Accounts.listing). Nothing
   known - no login yet, a locked window, a server that refuses - leaves the
   row saying what it opens instead of naming nobody. */
export async function paintAccount() {
  if (!row) return;
  const name = row.querySelector(".acct-name");
  const plan = row.querySelector(".acct-plan");
  const avatar = row.querySelector(".acct-avatar");
  let active = null;
  if (token) {
    const data = await api("/api/accounts").catch(() => null);
    active = data?.accounts?.find((a) => a.active) ?? null;
  }
  if (active?.email) {
    const mail = document.createElement("bdi");
    mail.dir = "ltr";
    mail.textContent = active.email;
    name.replaceChildren(mail);
    avatar.textContent = active.email.charAt(0).toUpperCase();
    avatar.hidden = false;
    const p = plainPlan(active.plan);
    if (p) {
      const word = document.createElement("bdi");
      word.dir = "ltr";
      word.textContent = p;
      const [before, after] = FA.accountPlan.split("{p}");
      plan.replaceChildren(before, word, after ?? "");
    } else {
      plan.replaceChildren();
    }
    plan.hidden = !p;
    row.title = active.email;
  } else {
    name.textContent = FA.accountMenu;
    avatar.textContent = "";
    avatar.hidden = true;
    plan.replaceChildren();
    plan.hidden = true;
    row.title = FA.accountMenu;
  }
  row.setAttribute("aria-label", FA.accountMenu + (active?.email ? " — " + active.email : ""));
}

/* Above the row, its inline edges on the row's: the foot is the bottom of the
   window, so the menu can only open upward. CSS px (prefs.js cssPx) - at app
   zoom a rect is not. */
function place() {
  const r = row.getBoundingClientRect();
  const gap = 4;
  menu.style.top = "auto";
  menu.style.left = cssPx(r.left) + "px";
  menu.style.right = "auto";
  menu.style.inlineSize = cssPx(r.width) + "px";
  menu.style.bottom = Math.max(gap, cssPx(innerHeight - r.top) + gap) + "px";
}

function items() {
  return [...menu.querySelectorAll(".side-item")].filter((el) => !el.hidden);
}

export function initAccountRow() {
  row = document.getElementById("side-account");
  menu = document.getElementById("side-menu");
  if (!row || !menu) return;   // spec-test.html has no sidebar
  menu.setAttribute("aria-label", FA.accountMenu);
  for (const el of menu.querySelectorAll(".side-item")) el.setAttribute("role", "menuitem");

  row.addEventListener("click", () => {
    if (menu.matches(":popover-open")) { menu.hidePopover(); return; }
    paintAccount();
    menu.showPopover();
    place();
    items()[0]?.focus();
  });
  menu.addEventListener("toggle", (e) => {
    row.setAttribute("aria-expanded", String(e.newState === "open"));
  });
  // A pick closes the menu; the entry's own listener has already run.
  menu.addEventListener("click", (e) => {
    if (e.target instanceof Element && e.target.closest(".side-item")) menu.hidePopover();
  });
  // Up/Down walk the entries, Home/End jump; Escape is the popover's own.
  menu.addEventListener("keydown", (e) => {
    const list = items();
    const at = list.indexOf(document.activeElement);
    const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: list.length - 1 }[e.key];
    if (to === undefined || !list.length) return;
    e.preventDefault();
    list[(to + list.length) % list.length].focus();
  });
  addEventListener("resize", () => { if (menu.matches(":popover-open")) place(); });
  paintAccount();
}
