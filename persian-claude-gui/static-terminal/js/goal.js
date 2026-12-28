/* ============================================================================
   The goal card: what `/goal` is holding this conversation to.

   `/goal <condition>` makes the CLI go on by itself, turn after turn, until a
   check says the condition holds. The stream never says a goal was reached, so
   the card reads the CLI's own record of it (server.py read_goal, GET
   /api/goal): the goal, what the last check said is still missing, and a
   button that ends it.

   One per pane, built by app.js makeCell(), above the prompt. A goal that was
   reached is announced only where this window saw it running: an old
   conversation opened again must not congratulate anybody.
   ========================================================================= */
"use strict";

import { api, token } from "./api.js";
import { autoDir } from "./bidi.js";
import { runQueueNow } from "./render.js";

const FA = window.STRINGS;
const faNum = (n) => Number(n).toLocaleString("fa-IR");
const RUNNING_EVERY = 5000;      // while a goal's turn runs
const EXPECT_EVERY = 1500;       // `/goal` was just sent: its record is seconds away
const EXPECT_FOR = 20000;

const seen = new Map();          // tab -> the condition this window saw running

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

export function makeGoal(cell) {
  let box = null;
  let timer = 0;
  let expectUntil = 0;
  let active = false;
  let shown = "";

  function strip() {
    if (box) return box;
    box = el("section", "goal-strip");
    box.hidden = true;
    box.setAttribute("aria-label", FA.goalTitle);
    cell.root.querySelector(".composer")?.before(box);
    return box;
  }

  function hide() {
    active = false;
    shown = "";
    if (box) box.hidden = true;
  }

  function button(text, cls, run) {
    const b = el("button", "ctx-btn " + cls, text);
    b.type = "button";
    b.addEventListener("click", () => run(b));
    return b;
  }

  /* `/goal clear` is text like any command. Mid-turn it waits in the queue, so
     the running turn is stopped and the queue runs at once. */
  async function stop(b) {
    b.disabled = true;
    const tab = cell.tab;
    try {
      await api("/api/message", { tab, text: "/goal clear" });
      if (cell.composer.isBusy()) await runQueueNow(tab);
      expectUntil = Date.now() + EXPECT_FOR;
      refresh(EXPECT_EVERY);
    } catch (err) {
      b.disabled = false;
    }
  }

  function paint(goal) {
    const met = goal?.state === "met" && seen.get(cell.tab) === goal.condition;
    active = goal?.state === "active";
    if (active) seen.set(cell.tab, goal.condition);
    if (!active && !met) return hide();
    const key = JSON.stringify([cell.tab, goal]);
    if (key === shown && !box.hidden) return;      // a poll must not take a pressed button away
    shown = key;
    const host = strip();
    host.classList.toggle("is-met", met);
    const main = el("div", "goal-main");
    const head = el("p", "goal-head");
    const what = el("bdi", "goal-what", goal.condition);
    what.title = goal.condition;
    autoDir(what);
    head.append(el("span", "goal-tag", met ? FA.goalMet : FA.goalTitle), what);
    main.append(head);
    const note = el("p", "goal-note");
    if (met) {
      note.textContent = goal.checks ? FA.goalMetNote.replace("{n}", faNum(goal.checks)) : "";
    } else if (goal.checks) {
      const why = el("bdi", "goal-why", goal.reason);
      why.title = goal.reason;
      autoDir(why);
      note.append(FA.goalChecks.replace("{n}", faNum(goal.checks)) + " ", why);
    } else {
      note.textContent = FA.goalFirst;
    }
    if (note.textContent) main.append(note);
    host.replaceChildren(main, met
      ? button(FA.goalOk, "ghost", () => { seen.delete(cell.tab); hide(); })
      : button(FA.goalStop, "", stop));
    host.hidden = false;
  }

  async function load() {
    const tab = cell.tab;
    if (!token || !tab) return hide();
    let data;
    try {
      data = await api("/api/goal?tab=" + encodeURIComponent(tab));
    } catch (err) {
      data = null;                 // a server too old for it, or one going away
    }
    if (cell.tab !== tab) return;
    paint(data?.goal);
    if (active && cell.composer.isBusy()) refresh(RUNNING_EVERY);
    else if (Date.now() < expectUntil) refresh(EXPECT_EVERY);
  }

  function refresh(delay = 0) {
    clearTimeout(timer);
    timer = setTimeout(load, delay);
  }

  return {
    refresh,
    /* The pane shows another conversation: nothing of the last one stays. */
    show() { hide(); expectUntil = 0; refresh(); },
    /* `/goal …` was sent from this pane. */
    expect() { expectUntil = Date.now() + EXPECT_FOR; refresh(EXPECT_EVERY); },
    /* A turn began or ended (app.js onBusy). The record is written just after
       the result, hence the wait. A conversation with no goal is not re-read. */
    turn() { if (active || Date.now() < expectUntil) refresh(700); },
  };
}
