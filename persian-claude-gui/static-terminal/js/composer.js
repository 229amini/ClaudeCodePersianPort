/* ============================================================================
   The composer: text input, ZWNJ, send/stop, attachments, slash autocomplete.

   A FACTORY since MA3-T1: one per cell. What is left at module level is what
   belongs to the WINDOW rather than to a conversation — the away clock (there
   is one person, and one of them is either here or not), the key sheet, and the
   two verb tables, which are data plus a `cell` parameter.

   The pickers are no longer imported: they live on the cell now
   (`cell.controls`), which also retires composer.js -> controls.js.
   ========================================================================= */
"use strict";

import { pathEl } from "./bidi.js";
import { api, token, remote } from "./api.js";
import { openLogin } from "./login.js";
import { bubble, label, paintQueued, toggleThinking, state, runQueueNow } from "./render.js";
import { openPlus, openUsage, openPalette, paletteGroups } from "./bar.js";
import { runWindowCommand } from "./commands.js";
import { newChatHere } from "./chrome.js";
import { cssPx } from "./prefs.js";
import { getSetting, onSetting } from "./settings.js";

const FA = window.STRINGS;

/* --- away -------------------------------------------------------------------

   The CLI writes its own «※ recap: ...» only when the person has been away
   for five minutes, because generating one costs an API call. Same rule here,
   and the same definition of away: the window is not on screen, or nothing has
   been typed or clicked in it for five minutes. Turn traffic deliberately does
   NOT count -- `lastActivity` above is the conversation being used, and a long
   answer arriving is exactly the case where the person walked off. */
const AWAY_AT = 5 * 60 * 1000;
let lastInput = Date.now();

for (const name of ["pointerdown", "keydown", "wheel"]) {
  addEventListener(name, () => { lastInput = Date.now(); },
                   { capture: true, passive: true });
}
// Coming back to the window is input; leaving it is not (a hidden window is
// already away by the first clause).
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) lastInput = Date.now();
});

/* `now` is a parameter for the same reason checkIdle()'s is: so the five
   minutes are testable without waiting them out. */
export function isAway(now = Date.now()) {
  return document.hidden || now - lastInput >= AWAY_AT;
}

/* `!` and `/bash`, one call. Module level so ARG_VERBS below can reach it; the
   only thing it needs from the cell is which conversation the command runs in,
   and `tab` is explicit because a tab-less POST routes by the server's active
   tab — which is not necessarily the cell the user typed into (MA3 §2). */
async function runBash(cell, command) {
  try {
    await api("/api/shell", { command, tab: cell.tab });
  } catch (err) {
    bubble("error", FA.shellFailed);
  }
}

/* --- the `?` sheet ---------------------------------------------------------

   The TUI's shortcuts table, translated, built from the same list the
   dispatcher reads. `?` opens it only on an EMPTY prompt: in a sentence it is
   a question mark and nothing else. */
const KEY_SHEET = [
  ["Enter", "keySend"],
  ["Shift+Enter · Ctrl+J · \\+Enter", "keyNewline"],
  ["Esc", "keyStop"],
  ["↑ / ↓", "keyHistory"],
  ["Ctrl+R", "keySearch"],
  ["/", "keySlash"],
  ["@", "keyFiles"],
  ["!", "keyBash"],
  ["Ctrl+G", "keyEditor"],
  ["Ctrl+L", "keyClear"],
  ["Ctrl+O", "keyExpand"],
  ["Ctrl+T", "keyTodos"],
  ["Alt+T", "keyThinking"],
  ["Alt+P", "keyModel"],
  ["Shift+Tab", "keyPosture"],
  ["Shift+Space", "keyZwnj"],
  ["Ctrl+V", "keyPaste"],
  ["Ctrl+X Enter", "keyQueue"],
  // The confirmation's own keys. They belong on this sheet because the dialog
  // is where a non-technical user meets a keyboard-only decision for the first
  // time (V2-PLAN §3.3, wiki/tui-keys.md «Confirmation»).
  ["۱ ۲ ۳", "keyDialogPick"],
  ["?", "keySheet"],
];

/* --- lifecycle verbs ------------------------------------------------------- */

/* Commands that change the WRAPPER's state, not the conversation's. Sent to the
   CLI as text they would move the CLI and leave this window's own picture of
   the model, the posture and the log describing something that is no longer
   true.

   v2.4 is where these stopped being "click the chip that already does it": the
   chips are gone and the pickers ARE the commands now (§3.3,
   "pickers behind commands"). Each entry answers with false when there is
   nothing to offer — no model list yet, a model with no effort levels — and a
   verb that answers false falls through to the CLI as ordinary text, exactly
   as a hidden chip used to.

   `/compact` is deliberately NOT here: it is not a control subtype on this
   build (measured — wiki/control-protocol.md), so it passes through to the CLI
   as text like every other slash command. */
const LIFECYCLE_VERBS = {
  model: (cell) => cell.controls.openModelPicker(),
  effort: (cell) => cell.controls.openEffortPicker(),
  "output-style": (cell) => cell.controls.openStylePicker(),
  permissions: (cell) => cell.controls.openPosturePicker(),
  // A fresh conversation in this folder, as the TUI's /clear gives - not the
  // new-session page «+ گفتگوی تازه» opens.
  clear: () => newChatHere(),
};

/* The window-local verbs the «/» palette offers whether or not the CLI's own
   list carries them (bar.js paletteGroups gives them their Persian names). */
const WINDOW_VERBS = ["clear", "model", "effort", "output-style", "permissions", "export",
                      "rewind", "branch", "resume", "memory", "hooks", "status", "help",
                      "login", "logout", "btw"];
/* The ones of those that wait for an argument rather than run at once. */
const WINDOW_ARG_VERBS = new Set(["btw"]);
const windowVerbs = () => WINDOW_VERBS.map((name) => ({
  name, description: FA.cmdHelp?.[name] ?? "",
  argumentHint: WINDOW_ARG_VERBS.has(name) ? "…" : "",
}));

/* The window-local commands that TAKE an argument, and are this module's own:
   `!` is a composer mode, so `/bash ls` is the same call the `!` line makes
   rather than a second implementation of it (V2-PLAN §3.5, «/bash (same as
   `!`)»). Everything else window-local lives in js/commands.js. */
const ARG_VERBS = {
  bash: (cell, arg) => {
    if (!arg) return false;      // `/bash` alone is not a command to run
    runBash(cell, arg);
    return true;
  },
};

/* --- one composer per cell -------------------------------------------------

   Everything below used to be module state, which is exactly the shape that
   cannot survive a second conversation on screen: one `busy`, one draft, one
   slash list, one context notice. The factory gives each cell its own, looked
   up inside its own `root` (MA3 §1). `cell` is read at CALL time, never
   cached — `cell.tab` changes under this closure every time the view is
   switched, and every session-scoped POST below has to carry the CURRENT one.

   spec-test.html passes `root = document`: the harness IS the cell. */
export function makeComposer(root, cell) {

  // Cell-local elements (T0): `id` -> `class` inside #stage. Window-level ids
  // (keys dialog, new-chat button) stay `getElementById`.
  const $ = (cls) => root.querySelector("." + cls);

  const input = $("input");
  const composer = $("composer");
  const sendBtn = $("send");
  const stopBtn = $("stop");
  /* The invitation to type, by state: idle it
     carries the one key a Persian writer needs every line (Shift+Space), and
     while a turn runs it says what a send will do now - queue - and how to
     stop. The rest of the old hint row lives behind `?`. */
  let blankNow = false;
  const placeholderNow = () =>
    blankNow ? FA.composerBlank : busy ? FA.phBusy : FA.phIdle;

  /* The CLI's guess at the next message (render.js prompt_suggestion), drawn
     where the invitation to type is: Tab, or its button, puts it in the box to
     edit or send; typing anything else, or a turn starting, drops it. It is a
     placeholder and never the box's value, so an Enter by habit sends nothing. */
  let suggestion = "";
  let sugBtn = null;
  function suggesting() {
    return !!suggestion && !busy && !blankNow && !searchOn && !input?.value
      && !attachments.length && getSetting("composer.suggest");
  }
  function paintPrompt() {
    if (!input) return;
    const on = suggesting();
    if (!input.disabled || blankNow) input.placeholder = on ? suggestion : placeholderNow();
    // The guess has a direction of its own; the invitation is the window's.
    input.classList.toggle("is-suggested", on);
    input.classList.toggle("is-ltr", on && !/[\u0590-\u08ff]/.test(suggestion));
    if (!sugBtn && on) {
      sugBtn = document.createElement("button");
      sugBtn.type = "button";
      sugBtn.className = "sug-take";
      const key = document.createElement("kbd");
      key.dir = "ltr";
      key.textContent = "Tab";
      sugBtn.append(key);
      sugBtn.addEventListener("click", takeSuggestion);
      input.after(sugBtn);
    }
    if (!sugBtn) return;
    sugBtn.hidden = !on;
    sugBtn.title = FA.suggestTake + "\n" + suggestion;
    sugBtn.setAttribute("aria-label", FA.suggestTake + ": " + suggestion);
  }
  function setSuggestion(text) {
    suggestion = busy ? "" : text.trim();
    paintPrompt();
  }
  function takeSuggestion() {
    if (!suggesting()) return false;
    input.value = suggestion;
    suggestion = "";
    input.focus();
    input.setSelectionRange(input.value.length, input.value.length);
    input.dispatchEvent(new Event("input", { bubbles: true }));
    return true;
  }
  const attachRow = $("attachments");
  const slashPopup = $("slash-popup");

  const base64Of = (blob) => new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",", 2)[1]);
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(blob);
  });

  /* A running turn ADDS a stop button; it no longer hides send. Hiding it was a
     lie: Enter has always sent mid-turn and the CLI queues the message fine, so
     the only thing the swap achieved was Enter and the button doing different
     things depending on invisible state — the exact trap the submit handler
     below already had to be fixed for once. Stop stays prominent because a
     non-technical user needs an obvious way out; the interrupt leaves the
     process (and the session) alive. */
  /* Whether the VISIBLE conversation has a turn in flight. A background tab's
     busy flag lives in its own scope (render.js) until the user switches to it —
     there is one stop button and it must always mean "stop what you are
     reading". */
  let busy = false;

  function setBusy(running) {
    // A turn starting or ending is the conversation being USED — that is what
    // re-arms the idle hint. Boot's own setBusy(false) is a no-op transition
    // (busy is already false), so an untouched window never earns the hint.
    if (running || busy) lastActivity = Date.now();
    const ended = busy && !running;
    busy = !!running;
    if (busy) suggestion = "";
    paintAction();
    // «بعداً بفرست»: the first held message goes the moment the turn is over.
    if (ended && later.length) setTimeout(sendLater, 0);
    // The CELL is busy, not the window (MA3-T2): four columns can be answering
    // at once and each one owns its own stop button. `body.busy` is still
    // written — agents.js and the idle hint read it — but it now mirrors the
    // FOCUSED column only, and app.js is what decides which that is.
    cell.root.classList?.toggle("busy", busy);
    if (input && !input.disabled) paintPrompt();
    cell.onBusy?.();
  }


  /* THE ACTION BUTTON, after claude.ai/code: one button at the end
     of the box. Stop ⊙ only while a turn runs AND there is nothing to send —
     the one moment «send» has nothing to do; otherwise send ↵, dim while the
     box is empty. The site's split, measured off the user's screenshots. */
  function isEmpty() {
    return !input?.value.trim() && !attachments.length;
  }

  function paintAction() {
    const empty = isEmpty();
    if (input && !input.disabled) paintPrompt();
    if (stopBtn) stopBtn.hidden = !(busy && empty);
    if (sendBtn) {
      sendBtn.hidden = busy && empty;
      sendBtn.disabled = empty || blankNow;
    }
    if (!busy || empty) closeSendMenu();
  }

  /* Mid-turn, send offers two things (the site's hover menu): «بفرست» — now,
     into the running turn, which is what the CLI does with a mid-turn message
     — and «بعداً بفرست», held here until the turn is over. Ctrl+Enter is the
     second one from the keyboard. */
  let sendMenu = null;
  function openSendMenu() {
    if (sendMenu || !busy || isEmpty() || !sendBtn) return;
    sendMenu = document.createElement("div");
    sendMenu.className = "send-menu";
    sendMenu.setAttribute("role", "menu");
    const row = (text, keys, act) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "send-menu-row";
      b.setAttribute("role", "menuitem");
      const k = document.createElement("kbd");
      k.dir = "ltr";
      k.textContent = keys;
      const t = document.createElement("span");
      t.textContent = text;
      b.append(t, k);
      b.addEventListener("click", () => { closeSendMenu(); act(); });
      return b;
    };
    sendMenu.append(row(FA.sendNow, "Enter", () => composer.requestSubmit()),
                    row(FA.sendLater, "Ctrl+Enter", holdForLater));
    sendBtn.parentElement.append(sendMenu);
    sendMenu.addEventListener("mouseleave", closeSendMenu);
  }
  function closeSendMenu() {
    sendMenu?.remove();
    sendMenu = null;
  }

  /* Held messages: sent one per finished turn, first in, first out. What the
     person typed is never lost — a row's ✕ puts it back in the box. */
  const later = [];
  function holdForLater() {
    const text = input?.value.trim() ?? "";
    if (!text && !attachments.length) return;
    // `!` commands and the window's own verbs are not messages to hold.
    if (bashCommand(text) !== null || /^\/\S/.test(text)) {
      composer.requestSubmit();
      return;
    }
    later.push({ text: expandPastes(text), raw: input.value,
                 attachments: attachments.slice() });
    input.value = "";
    input.style.height = "auto";
    dropPastes();
    setAttachments([]);
    paintLater();
    paintAction();
    if (!busy) setTimeout(sendLater, 0);
  }
  async function sendLater() {
    if (busy || !later.length) return;
    const item = later.shift();
    paintLater();
    setBusy(true);
    try {
      const res = await fetch("/api/message?t=" + encodeURIComponent(token), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: item.text, attachments: item.attachments, tab: cell.tab }),
      });
      if (!res.ok) throw new Error(await res.text());
    } catch (err) {
      later.unshift(item);
      paintLater();
      bubble("error", FA.sendFailedRestored);
      setBusy(false);
    }
  }
  let laterStrip = null;
  function paintLater() {
    const box = root.querySelector(".comp-box");
    if (!box) return;
    if (!laterStrip) {
      laterStrip = document.createElement("div");
      laterStrip.className = "later-strip";
      box.prepend(laterStrip);
    }
    laterStrip.replaceChildren();
    laterStrip.hidden = !later.length;
    later.forEach((item, i) => {
      const row = document.createElement("div");
      row.className = "later-row";
      const text = document.createElement("span");
      text.className = "later-text";
      text.dir = "auto";
      text.textContent = item.text;
      const tag = document.createElement("span");
      tag.className = "later-tag";
      tag.textContent = FA.laterTag;
      const back = document.createElement("button");
      back.type = "button";
      back.className = "later-back";
      back.textContent = "×";
      back.title = FA.laterBack;
      back.setAttribute("aria-label", FA.laterBack);
      back.addEventListener("click", () => {
        const [held] = later.splice(i, 1);
        // Expanded: its paste chips were dropped when it was held.
        restoreDraft(held.text, held.attachments);
        paintLater();
        paintAction();
      });
      row.append(tag, text, back);
      laterStrip.append(row);
    });
  }

  /* The box grows with what is in it, up to 35% of its PANE (§D10) - of the
     window, a 4-up pane's box could eat the whole transcript. Shared, because
     text also arrives here without a keystroke (restoreDraft below) and a box
     that does not grow for it hides the message it was just handed. */
  function autoGrow() {
    if (!input) return;
    const room = cell.root?.clientHeight || window.innerHeight;
    input.style.height = "auto";
    input.style.height = Math.min(input.scrollHeight, room * 0.35) + "px";
  }

  /* A message the CLI queued and then never ran comes back to the person who
     typed it. Two rules, and each one is a way of losing text:

     - APPENDED, never assigned: whatever is half-typed in the box right now
       outranks a message from a minute ago.
     - on its own line, so two returned messages are two messages.

     There is deliberately no "already in the box" check. It used to be
     `input.value.includes(text)`, to stop a reload from re-delivering an
     hour-old cancellation off the SSE backlog — but that is the transport's
     problem and it is solved there now (the server marks a fresh window's replay,
     render.js suppresses the give-back for it). As a dedupe it was also wrong in
     the direction that loses text: a returned message that happens to be a
     SUBSTRING of what is being typed was swallowed silently. */
  function restoreDraft(text, files = []) {
    if (!input) return;
    // A message's images and files come back with its words: the text alone
    // read as the whole message, and was sent again without them (2026-10-18).
    const fresh = files.filter((one) => !attachments.includes(one));
    if (fresh.length) setAttachments([...attachments, ...fresh]);
    if (!text) return;
    input.value = input.value ? input.value + "\n" + text : text;
    autoGrow();
    paintAction();
  }

  /* A failed send puts the box back as it was: the text with its paste chips,
     and the attachments. If something was typed since, that stays and the
     lost message is APPENDED in full instead (restoreDraft's rule) - its
     placeholders could collide with the new ones, so it goes back expanded. */
  function giveBack(snapshot, expanded) {
    if (!input) return;
    if (!input.value.trim() && !pastes.size) {
      input.value = snapshot.raw;
      pastes = snapshot.pastes;
      paintPastes();
      autoGrow();
    } else {
      restoreDraft(expanded);
    }
    setAttachments([...attachments, ...snapshot.attachments.filter(
      (one) => !attachments.includes(one))]);
    refreshBashMode();
  }

  /* No conversation is open at all (app.js blankView): every tab-less endpoint
     routes by the server's active tab, so a send lands on a 404 and the user gets
     the generic «ارسال ناموفق بود» — which reads as "your message failed" when
     the truth is that there is nowhere to send it yet. The box is closed and says
     so instead; applySwitch() opens it again the moment a tab is on screen. */
  function setBlank(blank) {
    if (!input) return;
    blankNow = !!blank;
    input.disabled = blankNow;
    paintPrompt();
    // An empty pane shows one line and one button instead of a prompt that
    // can send nowhere (§D5); style.css keys that on this class.
    cell.root.classList?.toggle("blank", blankNow);
    paintAction();
  }

  /* --- the context notice ----------------------------------------------------

     The conversation fills up and the CLI starts telling the user — in English,
     in a TUI they never see — to run /compact or /clear. This surfaces the same
     decision in Persian, as the two buttons that actually do it.

     The trigger is the context percentage the CLI itself measures
     (get_context_usage, published as wrapper/usage every turn), not a string
     scraped out of an event: that number already drives the statusline meter, so
     there is nothing new to keep in sync and nothing to re-measure per CLI
     version. `contextFull()` is the second door, for the hard limit, where the
     turn fails outright and a percentage never arrives.

     Both buttons press something that already exists — /compact reaches the CLI
     as ordinary message text (it is NOT a control subtype, measured), and /clear
     is the "new chat" button. No third implementation to keep in sync. */

  const WARN_AT = 85;      // % of the window used
  const NAG_STEP = 5;      // how much worse it must get before asking again
  const IDLE_AT = 60 * 60 * 1000;   // an hour of silence → suggest a fresh chat

  const notice = $("context-notice");
  let dismissedAt = null;
  let lastContext = 0;
  /* What the notice is currently saying, or null when it is away. The warning is
     derivable from lastContext, the exhausted one is not (no percentage ever
     arrives with it) — so the shape is kept rather than recomputed when a tab is
     switched back to. */
  let noticeState = null;
  /* When this conversation last did anything (a turn started or ended). null
     until the first turn, so a window left open on the home screen stays quiet. */
  let lastActivity = null;

  /* The CLI's own idle nudge, surfaced here: come back after an hour away and
     the same notice suggests a fresh chat — /clear as a button, like everything
     else. Fires once per quiet stretch; the next turn re-arms it via setBusy.
     `now` is a parameter purely so the hour is testable (spec-test.html). */
  function checkIdle(now = Date.now()) {
    if (!notice || busy || noticeState) return;   // never talk over the context warning
    // Background agents are still out (agents.js paint()). The turn that
    // dispatched them ended, so `busy` is false and the conversation LOOKS
    // abandoned — but suggesting a fresh chat over work that is still running is
    // how the hint got read as an error in the first place.
    // `body`, not this cell: the class describes whichever conversation
    // agents.js last painted for, and that is always the focused one. Which is
    // why app.js tickIdle() asks the focused column and no other.
    if (document.body.classList.contains("agents-running")) return;
    if (lastActivity === null || now - lastActivity < IDLE_AT) return;
    lastActivity = null;
    paintNotice(FA.idleTitle, FA.idleBody, false, false);
  }

  function noteContext(pct) {
    if (!notice || typeof pct !== "number") return;
    lastContext = pct;
    if (pct < WARN_AT) {
      // A compact or a clear landed — re-arm so the next approach warns again.
      dismissedAt = null;
      noticeState = null;
      notice.hidden = true;
      return;
    }
    if (dismissedAt !== null && pct < dismissedAt + NAG_STEP) return;
    paintNotice(FA.ctxTitle, FA.ctxBody.replace("{n}", Math.round(pct).toLocaleString("fa-IR")));
  }

  /* The context window is actually exhausted: the turn came back as an error and
     there is nothing to do but compact or clear. Not dismissible-into-silence the
     way the warning is — it re-shows on every failed turn, because it is the only
     thing standing between the user and a conversation that answers nothing. */
  function contextFull() {
    if (!notice) return;
    dismissedAt = null;
    paintNotice(FA.ctxTitleFull, FA.ctxBodyFull, true);
  }

  /* `compact` is false only for the idle hint: an hour-old conversation is not
     over the limit, so «فشرده کردن» would be answering a question nobody asked —
     the fresh chat IS the suggestion, and it takes the primary style. */
  function paintNotice(title, body, urgent = false, compact = true) {
    noticeState = { title, body, urgent, compact };
    notice.replaceChildren();
    notice.classList.toggle("urgent", urgent);

    const head = document.createElement("div");
    head.className = "ctx-head";
    head.setAttribute("dir", "auto");
    head.append(label(title, "ctx-title"), label(body, "ctx-body"));
    const main = document.createElement("div");
    main.className = "ctx-main";
    main.append(ctxIcon(compact ? (urgent ? 100 : lastContext) : null), head);
    notice.append(main);

    const row = document.createElement("div");
    row.className = "ctx-actions";
    if (compact) {
      row.append(ctxButton(FA.ctxCompact, FA.ctxCompactNote, "primary", () => {
        // Through the composer's own submit path, so the user sees the command
        // echoed like anything else they send. interceptLifecycle deliberately
        // does not claim /compact.
        input.value = "/compact";
        composer.requestSubmit();
        notice.hidden = true;
      }));
    }
    row.append(ctxButton(FA.ctxClear, FA.ctxClearNote, compact ? "" : "primary", () =>
      newChatHere()));
    if (!urgent) {
      row.append(ctxButton(FA.ctxDismiss, "", "ghost", () => {
        dismissedAt = lastContext;
        noticeState = null;
        notice.hidden = true;
      }));
    }
    notice.append(row);
    notice.hidden = false;
  }

  /* --- one composer, N conversations -----------------------------------------

     The draft is the conversation's too (2026-10-18, the user's call): text,
     parked pastes, attachments and the «بعداً بفرست» rows. It used to stay in
     the box across a switch, and the text arrived in the next conversation while
     its images did not — the same message was sent twice, the second time
     without them. A new conversation starts empty; going back to one gives its
     draft back. Everything else here is what the box says ABOUT the
     conversation — whether it is working, which slash commands that CLI has,
     and how full its context is. */
  function draftNow() {
    // Mid Ctrl+R the box holds the QUERY; the draft is stashed.
    return { raw: searchOn ? searchDraft : input?.value ?? "", pastes: new Map(pastes),
             attachments: attachments.slice(), later: later.slice() };
  }

  function snapshot() {
    return { busy, suggestion, slashCommands, dismissedAt, lastContext, lastActivity, notice: noticeState,
             draft: draftNow() };
  }

  function restoreDraftState(draft) {
    if (input) input.value = draft?.raw ?? "";
    pastes = new Map(draft?.pastes ?? []);
    paintPastes();
    later.splice(0, later.length, ...(draft?.later ?? []));
    if (later.length || laterStrip) paintLater();
    setAttachments(draft?.attachments ?? []);
    autoGrow();
    refreshBashMode();
  }

  function restore(saved) {
    const s = saved ?? {};
    restoreDraftState(s.draft);
    // History is per PROJECT and the menus describe the conversation that was on
    // screen a moment ago. Dropped rather than snapshotted: the list is one GET
    // away, and a stale one would offer another project's prompts under Up.
    historyList = null;
    historyIndex = null;
    historyDraft = "";
    searchOn = false;
    paintSearch();
    closeFiles();
    slashCommands = s.slashCommands ?? [];
    dismissedAt = s.dismissedAt ?? null;
    lastContext = s.lastContext ?? 0;
    noticeState = s.notice ?? null;
    if (notice) {
      if (noticeState) {
        paintNotice(noticeState.title, noticeState.body, noticeState.urgent,
                    noticeState.compact ?? true);
      } else notice.hidden = true;
    }
    setBusy(!!s.busy);
    setSuggestion(s.suggestion ?? "");
    // After setBusy, which stamps «now» on a busy→idle edge — the restored
    // conversation's own clock wins, or a tab switch would reset its idle hour.
    lastActivity = s.lastActivity ?? null;
    // The queued-message strip is this conversation's too, but its model lives in
    // the RENDER scope (render.js state.queued) rather than in the snapshot
    // above: it is built from stream events, which are routed per tab by the
    // renderer. app.js swaps that scope in before calling this, so by now `state`
    // is already the right conversation's — all that is left is to paint it.
    paintQueued();
  }

  /* A ring filled to the context used, the bar's ◔ in small; a clock for the
     idle hint (`pct` null), which is about time, not room. */
  function ctxIcon(pct) {
    const span = document.createElement("span");
    span.className = "ctx-icon";
    span.setAttribute("aria-hidden", "true");
    const fill = Math.max(0, Math.min(100, Math.round(Number(pct) || 0)));
    span.innerHTML = pct === null
      ? '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" '
        + 'stroke-width="1.5" stroke-linecap="round"><circle cx="8" cy="8" r="6.25"/>'
        + '<path d="M8 4.5V8l2.5 1.5"/></svg>'
      : '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" '
        + 'stroke-width="2"><circle cx="8" cy="8" r="6" stroke-opacity=".3"/>'
        + `<circle cx="8" cy="8" r="6" pathLength="100" stroke-dasharray="${fill} 100" `
        + 'transform="rotate(-90 8 8)"/></svg>';
    return span;
  }

  function ctxButton(text, note, cls, onClick) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "ctx-btn " + cls;
    button.setAttribute("dir", "auto");
    button.append(label(text, "ctx-btn-text"));
    // The per-action explanation is the hover: the node stays (the spec
    // harness reads it), the title is where it is shown.
    if (note) {
      button.append(label(note, "ctx-btn-note"));
      button.title = note;
    }
    button.addEventListener("click", onClick);
    return button;
  }

  /* --- attachments ---------------------------------------------------------- */

  let attachments = [];

  function setAttachments(list) {
    attachments = list;
    paintAction();
    if (!attachRow) return;   // spec-test.html has no attachment row
    attachRow.replaceChildren();
    attachRow.hidden = !list.length;
    list.forEach((filePath, index) => {
      const chip = document.createElement("span");
      chip.className = "chip";
      chip.append(pathEl(filePath.split(/[\\/]/).pop() || filePath));
      const remove = document.createElement("button");
      remove.type = "button";
      remove.setAttribute("aria-label", FA.removeAttachment);
      remove.textContent = "×";
      remove.addEventListener("click", () =>
        setAttachments(attachments.filter((_, i) => i !== index)));
      chip.append(remove);
      attachRow.append(chip);
    });
  }

  /* --- long pastes, parked as chips ----------------------------

     Forty lines of log pasted into the box buries the sentence around them and
     pushes the composer over half the window. The TUI's answer is to keep the
     text and put a placeholder in the input — «[Pasted text #1 +39 lines]» — and
     to expand it again on send. This is that, with the numbers lifted from the
     binary rather than chosen. Read out of 2.1.261 at the
     construction site, chunk `.../input`:

       var o9 = 800;                                   // the character threshold
       function BY(e){ return (e.match(/\r\n|\r|\n/g) || []).length }
       function cue(e,t){ if (t===0) return `[Pasted text #${e}]`;
                          return `[Pasted text #${e} +${t} lines]` }
       ... if (w && (S.length > o9 || T > 2)) { ...mintTextPaste... }

     So: more than 800 characters OR more than two newlines, and the count in the
     placeholder is the NEWLINE count, not the line count — which is why a paste
     with none of them gets the short form instead of «+0 سطر».

     The map is keyed by the placeholder's number and holds the real text. It is
     part of the conversation's draft, with `attachments` above (snapshot()). */
  const PASTE_MAX_CHARS = 800;
  const PASTE_MAX_NEWLINES = 2;
  /* What the hover tooltip is allowed to carry. A `title` is the native
     expand-on-hover and costs no code; the cap is because a browser tooltip
     silently truncates somewhere around here anyway, and a megabyte of text in
     an attribute is a megabyte re-serialised on every repaint.
     ponytail: upgrade to a real hover panel if anyone asks to SEE the paste
     rather than to check which one it is. */
  const PASTE_PEEK = 2000;

  const pasteRow = $("pastes");
  let pastes = new Map();   // number -> { text, placeholder }
  let pasteSeq = 0;

  function pasteChipEl(id, entry) {
    const chip = document.createElement("span");
    chip.className = "chip paste-chip";
    // The placeholder is the TUI's, in Persian, and it is bracketed Latin-digit
    // chrome inside an RTL row: isolate it or the «#1» and the «+39» reorder
    // against the Persian around them (spec rule 2).
    const text = document.createElement("bdi");
    text.textContent = entry.placeholder;
    chip.append(text);
    chip.title = entry.text.slice(0, PASTE_PEEK);
    const remove = document.createElement("button");
    remove.type = "button";
    remove.setAttribute("aria-label", FA.pasteDrop);
    remove.textContent = "×";
    remove.addEventListener("click", () => {
      // The chip and the placeholder are one thing: dropping either without the
      // other leaves the box saying there is a paste that is not there, or
      // sending forty lines the user thought they had removed.
      input.value = input.value.split(entry.placeholder).join("");
      pastes.delete(id);
      paintPastes();
      autoGrow();
      input.focus();
    });
    chip.append(remove);
    return chip;
  }

  function paintPastes() {
    if (!pasteRow) return;   // spec-test.html carries no composer chrome
    pasteRow.replaceChildren();
    for (const [id, entry] of pastes) pasteRow.append(pasteChipEl(id, entry));
    pasteRow.hidden = !pastes.size;
  }

  /* Whatever the user did to the box, the chips describe what is actually in it.
     The TUI has the same rule and a changelog entry for the release where it did
     not: ctrl+w through half a placeholder used to leave a broken one behind. */
  function prunePastes() {
    let changed = false;
    for (const [id, entry] of pastes) {
      if (!input.value.includes(entry.placeholder)) {
        pastes.delete(id);
        changed = true;
      }
    }
    if (changed) paintPastes();
  }

  /* Send what was pasted, not the placeholder standing in for it. Substitution
     is on the exact bracketed string, which the user cannot type by accident in
     any way that matters: a hand-typed «[متن چسبانده‌شده #1 +39 سطر]» with no
     paste behind it has no entry here and is sent as itself. */
  function expandPastes(text) {
    let out = text;
    for (const entry of pastes.values()) {
      if (out.includes(entry.placeholder)) out = out.split(entry.placeholder).join(entry.text);
    }
    return out;
  }

  /* The box is empty, so nothing is standing in for anything. Numbering is NOT
     reset: two pastes in one session should never share a number, or a stale
     chip and a fresh one describe the same placeholder. */
  function dropPastes() {
    if (!pastes.size) return;
    pastes.clear();
    paintPastes();
  }

  /* Returns false when the paste is short enough to belong in the box as it is,
     which is the common case and must stay untouched — the caller has not
     called preventDefault() yet when it asks. */
  function parkPaste(text) {
    const newlines = (text.match(/\r\n|\r|\n/g) || []).length;
    if (text.length <= PASTE_MAX_CHARS && newlines <= PASTE_MAX_NEWLINES) return false;
    const id = ++pasteSeq;
    const placeholder = (newlines === 0 ? FA.pastePlaceholderShort : FA.pastePlaceholder)
      .replace("{n}", String(id)).replace("{lines}", String(newlines));
    pastes.set(id, { text, placeholder });
    // setRangeText, not `value +=`: it honours the caret and the selection the
    // paste was replacing, and it keeps native undo — the same reason the ZWNJ
    // handler uses it (spec rule 6).
    input.setRangeText(placeholder, input.selectionStart, input.selectionEnd, "end");
    paintPastes();
    autoGrow();
    return true;
  }

  /* --- slash-command autocomplete (plan §B-6) -------------------------------- */

  let slashCommands = [];   // [{name, description, argumentHint}] — from the CLI
  let slashMatches = [];
  let slashIndex = 0;

  /* The CLI is authoritative about what commands exist on this machine (custom
     skills, plugins). TWO sources feed this, and they are not equal: the
     `initialize` reply arrives at spawn with {name, description, argumentHint},
     while system/init only arrives after turn one and carries bare names. Taking
     the later, poorer list would silently strip every description off the popup —
     hence the downgrade guard. */
  function setSlashCommands(list) {
    const next = (list ?? [])
      .map((item) => (typeof item === "string" ? { name: item } : item))
      .filter((item) => item && item.name);
    if (!next.length) return;
    const rich = next.some((item) => item.description);
    if (!rich && slashCommands.some((item) => item.description)) return;
    slashCommands = next;
  }

  function slashOpen() {
    return !!slashPopup && !slashPopup.hidden;
  }

  /* The composer is multi-line, so "the text before the cursor on the current
     line" — not the whole box — decides whether a slash command is being typed.
     Matching the whole value made the popup vanish the moment a second line
     existed, and reappear over unrelated text. */
  function activeSegment() {
    const caret = input.selectionStart ?? input.value.length;
    const upto = input.value.slice(0, caret);
    return { start: upto.lastIndexOf("\n") + 1, caret, text: upto.slice(upto.lastIndexOf("\n") + 1) };
  }

  /* The popup geometry, the same three numbers `js/controls.js` positionMenu()
     reads: the gap a popup hangs above the prompt with, the breathing room it
     keeps at the column's edge, and the shortest list still worth opening. */
  const POP_GAP = 8;
  const POP_EDGE = 8;
  const POP_MIN = 140;

  /* Both lists that open UPWARD out of the prompt - «/» commands and `@` files -
     shared this one line: `max-height: max(140, box.top - 16)`. Two defects in
     it, and this is the one place to fix them both.

     It measured against the WINDOW, so with four columns a bottom-row list was
     capped by everything above the window's own top rather than by its own
     column (MA4-T1's mistake, one module over).

     And the 140px FLOOR is more room than a short column HAS above its prompt: a
     quarter of a ~1050x710 window leaves ~90px, so the list drew ~50px through
     the top of its own column onto the one above it. A floor is still right - a
     40px list is not a list - so what gives is the ANCHOR: whatever the cap
     cannot buy above the prompt, the popup takes back by sliding down OVER the
     prompt, which is positionMenu()'s own answer, on the one property the CSS
     anchors these two with. */
  function capPopup(el) {
    /* UNHIDDEN FIRST, and it is a third defect in the line this replaces:
       `[hidden]` is `display: none`, and a box that is not drawn has NO
       offsetParent - so `offsetParent?.getBoundingClientRect()` was `undefined`,
       the `if (box)` guard skipped the write every single time, and the only cap
       either list has ever had is the 40cqh in style.css. Measure at the CSS
       anchor too: whatever the last open left behind is part of what is read
       below. */
    el.style.insetBlockEnd = "";
    el.hidden = false;
    const box = el.offsetParent?.getBoundingClientRect();
    if (!box) return;
    const bounds = (root instanceof Element ? root : document.body)
      .getBoundingClientRect();
    // The rects are SCREEN px and the constants and writes CSS px: the
    // arithmetic runs in CSS px (prefs.js cssPx; 1 unless the app is zoomed).
    const roomAbove = cssPx(box.top - bounds.top) - POP_GAP - POP_EDGE;
    el.style.maxHeight = Math.max(0, Math.min(
      cssPx(bounds.height) - 2 * POP_EDGE, Math.max(POP_MIN, roomAbove))) + "px";
    const over = Math.round(el.offsetHeight - roomAbove);
    if (over > 0) el.style.insetBlockEnd = `calc(100% + ${POP_GAP - over}px)`;
  }

  function currentSlashQuery() {
    const match = /^\/(\S*)$/.exec(activeSegment().text);
    return match ? match[1] : null;
  }

  function refreshSlash() {
    if (!slashPopup) return;
    const query = currentSlashQuery();
    if (query === null || !slashCommands.length) {
      slashPopup.hidden = true;
      return;
    }
    // The CLI's list in -p mode leaves out verbs only the window answers
    // (/btw among them): those are offered too, after the CLI's own.
    const known = new Set(slashCommands.map((cmd) => cmd.name));
    slashMatches = [...slashCommands, ...windowVerbs().filter((cmd) => !known.has(cmd.name))]
      .filter((cmd) => cmd.name.toLowerCase().startsWith(query.toLowerCase()))
      .slice(0, 50);
    if (!slashMatches.length) {
      slashPopup.hidden = true;
      return;
    }
    slashIndex = 0;
    renderSlash();
    capPopup(slashPopup);
  }

  function renderSlash() {
    slashPopup.replaceChildren();
    slashMatches.forEach((cmd, index) => {
      const li = document.createElement("li");
      li.setAttribute("role", "option");
      li.setAttribute("aria-selected", String(index === slashIndex));

      // The command itself is an ASCII token: LTR and monospace, isolated from
      // the Persian description beside it (spec rule 2).
      const name = document.createElement("span");
      name.className = "slash-name";
      name.setAttribute("dir", "ltr");
      name.textContent = "/" + cmd.name;
      li.append(name);
      if (cmd.argumentHint) {
        const hint = document.createElement("span");
        hint.className = "slash-arg";
        hint.setAttribute("dir", "ltr");
        hint.textContent = cmd.argumentHint;
        li.append(hint);
      }
      if (cmd.description) {
        const desc = document.createElement("span");
        desc.className = "slash-desc";
        desc.setAttribute("dir", "auto");   // English from the CLI, Persian from skills
        desc.textContent = cmd.description;
        li.append(desc);
      }

      li.addEventListener("mousedown", (e) => {
        e.preventDefault();       // keep focus in the textarea
        slashIndex = index;
        acceptSlash();
      });
      slashPopup.append(li);
    });
    slashPopup.children[slashIndex]?.scrollIntoView({ block: "nearest" });
  }

  /* Completes the active line only, through setRangeText so native undo still
     works — the old version replaced the whole composer. */
  function acceptSlash() {
    const cmd = slashMatches[slashIndex];
    if (!cmd) return;
    const { start, caret } = activeSegment();
    input.setRangeText("/" + cmd.name + " ", start, caret, "end");
    slashPopup.hidden = true;
    input.focus();
  }

  /* --- the prompt's own keys (V2-PLAN §3.2, wiki/tui-keys.md «Chat») ----------

     Everything below is one context of the TUI's binding table, lifted from the
     binary rather than from memory. The table is the spec and `test_keys.py`
     reads it: a row there with no behaviour here is a failing gate, which is the
     only way a key table and a key handler stay in agreement.

     ONE list, two consumers — the dispatcher below and the `?` sheet — so the
     window cannot advertise a chord it does not have. */

  /* Does this event match a chord written the way wiki/tui-keys.md writes them?
     `ctrl+x ctrl+e` is a SEQUENCE (press, release, press) and is handled by the
     prefix state below, not here. */
  function chordOf(e) {
    const parts = [];
    if (e.ctrlKey) parts.push("ctrl");
    if (e.altKey) parts.push("alt");
    if (e.shiftKey) parts.push("shift");
    const key = e.key === " " ? "space" : e.key.length === 1 ? e.key.toLowerCase() : e.key;
    parts.push(key);
    return parts.join("+");
  }

  /* The two-stroke prefix. `ctrl+x` alone is CUT in a browser, and a textarea
     with a selection is exactly where someone means cut — so the prefix only
     arms on an empty selection, where cut would have done nothing anyway. */
  let prefixArmed = false;
  let prefixTimer = 0;
  // Set by ctrl+x ctrl+s for the ONE submit it triggers; the submit reads and clears it.
  let sendNowArmed = false;
  const PREFIX_WINDOW = 3000;

  function armPrefix() {
    prefixArmed = true;
    clearTimeout(prefixTimer);
    // The TUI waits forever for the second stroke; a window that did would eat
    // the next ctrl+e the user meant for the browser.
    prefixTimer = setTimeout(() => { prefixArmed = false; }, PREFIX_WINDOW);
  }

  function dropPrefix() {
    prefixArmed = false;
    clearTimeout(prefixTimer);
  }

  /* --- history: the same file the terminal walks ------------------------------

     ~/.claude/history.jsonl, filtered to this project, oldest first. Loaded once
     per conversation and appended to locally on send, so Up after a send walks
     what was just typed without a round-trip. The unsent draft is kept and comes
     back when the walk runs off the newest end — V2-PLAN §3.2 asks for exactly
     that, and it is the difference between a history walk and losing a message. */
  let historyList = null;     // null = never loaded for this conversation
  let historyIndex = null;    // null = not walking
  let historyDraft = "";

  async function loadHistory() {
    if (historyList) return historyList;
    try {
      const data = await api("/api/history?tab=" + encodeURIComponent(cell.tab));
      historyList = Array.isArray(data.prompts) ? data.prompts : [];
    } catch (err) {
      historyList = [];
    }
    return historyList;
  }

  /* Which line the caret is on decides whether the arrows belong to history or
     to the box: the TUI's rule, and the only one that keeps a multi-line message
     editable. */
  function onFirstLine() {
    const caret = input.selectionStart ?? 0;
    return !input.value.slice(0, caret).includes("\n");
  }

  function onLastLine() {
    const caret = input.selectionEnd ?? 0;
    return !input.value.slice(caret).includes("\n");
  }

  function putInBox(text) {
    input.value = text;
    input.setSelectionRange(text.length, text.length);
    prunePastes();
    autoGrow();
    refreshBashMode();
  }

  async function walkHistory(step) {
    const list = await loadHistory();
    if (!list.length) return;
    if (historyIndex === null) {
      if (step > 0) return;             // Down with no walk in progress: nothing
      historyDraft = input.value;
      historyIndex = list.length;
    }
    const next = historyIndex + step;
    if (next >= list.length) {
      // Past the newest entry: back to whatever was being written.
      historyIndex = null;
      putInBox(historyDraft);
      return;
    }
    historyIndex = Math.max(0, next);
    putInBox(list[historyIndex]);
  }

  /* Typing ends the walk: from here the box is the person's again, and a stray
     Down should not overwrite it with a five-day-old prompt. */
  function endHistoryWalk() {
    historyIndex = null;
  }

  /* --- Ctrl+R, the reverse search --------------------------------------------

     The box holds the QUERY while it is open and the row above shows the match,
     which is how the TUI does it with one line of input. Esc and Tab put the
     match in the box, Enter puts it there and sends — the actions the binary
     binds to `historySearch:accept` and `historySearch:execute`. */
  const hsRow = $("history-search");
  const hsMatch = $("hs-match");
  let searchOn = false;
  let searchDraft = "";
  let searchMatches = [];
  let searchIndex = 0;

  function paintSearch() {
    if (!hsRow) return;
    hsRow.hidden = !searchOn;
    if (!searchOn || !hsMatch) return;
    hsMatch.textContent = searchMatches.length
      ? searchMatches[searchIndex] : FA.searchNone;
    hsMatch.classList.toggle("empty", !searchMatches.length);
  }

  function refreshSearch() {
    const query = input.value.trim().toLowerCase();
    const list = historyList ?? [];
    // Newest first: the answer to "what did I type last week" is almost always
    // the most recent one, and ctrl+r walks back from there.
    searchMatches = query
      ? list.filter((line) => line.toLowerCase().includes(query)).reverse()
      : [...list].reverse();
    searchIndex = 0;
    paintSearch();
  }

  async function openSearch() {
    await loadHistory();
    searchOn = true;
    searchDraft = input.value;
    endHistoryWalk();
    input.value = "";
    autoGrow();
    refreshSearch();
    input.focus();
  }

  /* `accept` false is the way out that changes nothing — nothing binds it today
     (the TUI's own cancel is ctrl+c, which belongs to the browser), but the two
     exits are different acts and collapsing them would make Esc destructive. */
  function closeSearch(accept) {
    if (!searchOn) return;
    searchOn = false;
    const chosen = accept && searchMatches.length ? searchMatches[searchIndex]
                                                  : searchDraft;
    paintSearch();
    putInBox(chosen);
    input.focus();
  }

  /* --- `@` file completion ----------------------------------------------------

     The list is the CLI's own index (server: /api/files → `file_suggestions`),
     so the window offers the files the terminal offers. Two measured quirks live
     here: the first query after a spawn comes back empty because the index warms
     on demand, so the menu asks again; and what is inserted is `@path` as TEXT —
     the CLI expands it itself. */
  const filePopup = $("file-popup");
  let fileMatches = [];
  let fileIndex = 0;
  let fileTimer = 0;
  let fileQuery = null;
  let fileRetried = false;
  const FILE_DEBOUNCE = 120;
  const FILE_RETRY = 400;

  function fileOpen() {
    return !!filePopup && !filePopup.hidden;
  }

  function closeFiles() {
    if (filePopup) filePopup.hidden = true;
    fileQuery = null;
    clearTimeout(fileTimer);
  }

  /* The `@…` run the caret is sitting in, or null. Mirrors currentSlashQuery():
     the active LINE, not the whole box, and the mention must start a word — an
     e-mail address in the middle of a sentence is not a file mention. */
  function currentFileQuery() {
    const { text } = activeSegment();
    const match = /(?:^|\s)@([^\s@]*)$/.exec(text);
    return match ? match[1] : null;
  }

  function renderFiles() {
    filePopup.replaceChildren();
    fileMatches.forEach((path, index) => {
      const li = document.createElement("li");
      li.setAttribute("role", "option");
      li.setAttribute("aria-selected", String(index === fileIndex));
      // A path is a technical token: LTR and monospace, whatever the row's
      // direction (spec rule 2, the same treatment .slash-name gets).
      const name = document.createElement("span");
      name.className = "slash-name";
      name.setAttribute("dir", "ltr");
      name.textContent = path;
      li.append(name);
      li.addEventListener("mousedown", (e) => {
        e.preventDefault();
        fileIndex = index;
        acceptFile();
      });
      filePopup.append(li);
    });
    filePopup.children[fileIndex]?.scrollIntoView({ block: "nearest" });
  }

  async function askFiles(query, retry) {
    let files = [];
    try {
      const data = await api("/api/files?q=" + encodeURIComponent(query)
                             + "&tab=" + encodeURIComponent(cell.tab));
      files = Array.isArray(data.files) ? data.files : [];
    } catch (err) {
      files = [];
    }
    // The query moved on while the answer was out.
    if (fileQuery !== query || !filePopup) return;
    if (!files.length) {
      // Measured: the CLI's index answers the FIRST query after a spawn with
      // nothing at all, so one empty answer is not evidence of no files.
      if (!retry && !fileRetried) {
        fileRetried = true;
        fileTimer = setTimeout(() => askFiles(query, true), FILE_RETRY);
        return;
      }
      // Say so rather than vanishing: a menu that disappears on the second
      // keystroke reads as a broken window, not as an empty answer.
      fileMatches = [];
      filePopup.replaceChildren();
      const empty = document.createElement("li");
      empty.className = "is-empty";
      empty.append(label(FA.fileNone, "slash-desc"));
      filePopup.append(empty);
      capPopup(filePopup);
      return;
    }
    fileRetried = false;
    fileMatches = files;
    fileIndex = 0;
    renderFiles();
    capPopup(filePopup);
  }

  function refreshFiles() {
    if (!filePopup) return;
    const query = currentFileQuery();
    if (query === null) {
      closeFiles();
      return;
    }
    fileQuery = query;
    clearTimeout(fileTimer);
    // An empty `@` is a legitimate query for the index; it is also the moment
    // the user has typed one character, so the debounce covers both.
    fileTimer = setTimeout(() => askFiles(query, false), FILE_DEBOUNCE);
  }

  function acceptFile() {
    const path = fileMatches[fileIndex];
    if (!path) return;
    const { start, caret, text } = activeSegment();
    const at = text.lastIndexOf("@");
    if (at < 0) return;
    input.setRangeText("@" + path + " ", start + at, caret, "end");
    closeFiles();
    autoGrow();
    input.focus();
  }

  /* --- `!` bash mode ----------------------------------------------------------

     The TUI turns the prompt bar a different colour while the line starts with
     `!` and runs the line itself. So does this: the CLI cannot run it (§5.1) and
     would read it as a sentence, so the wrapper runs it and parks the tagged
     output for the next message — which is where the terminal puts it too. */
  function bashCommand(text) {
    return text.startsWith("!") ? text.slice(1).trim() : null;
  }

  function refreshBashMode() {
    const box = document.querySelector(".comp-box");
    if (box) box.classList.toggle("bash", input.value.startsWith("!"));
  }


  /* --- Ctrl+G, the external editor ------------------------------------------- */

  let editing = false;

  async function editExternally() {
    if (editing) return;
    // The editor would open on the server's screen (api.js `remote`).
    if (remote) { bubble("error", FA.editorRemote); return; }
    editing = true;
    const wasPlaceholder = input.placeholder;
    input.disabled = true;
    input.placeholder = FA.editorWaiting;
    try {
      const data = await api("/api/editor", { text: input.value });
      if (data.changed && typeof data.text === "string") putInBox(data.text);
    } catch (err) {
      bubble("error", FA.editorFailed);
    } finally {
      editing = false;
      input.disabled = false;
      input.placeholder = wasPlaceholder;
      input.focus();
    }
  }


  const keysDialog = document.getElementById("keys");

  function paintKeySheet() {
    const body = document.getElementById("keys-body");
    if (!body || body.childElementCount) return;
    for (const [chord, key] of KEY_SHEET) {
      const row = document.createElement("div");
      row.className = "key-row";
      // The chord is Latin chrome in an RTL row: isolated, or `Shift+Enter`
      // reorders against the Persian beside it (spec rule 2).
      const kbd = document.createElement("kbd");
      kbd.setAttribute("dir", "ltr");
      kbd.textContent = chord;
      row.append(kbd, label(FA[key] ?? key, "key-what"));
      body.append(row);
    }
  }

  function showKeySheet() {
    if (!keysDialog) return false;
    paintKeySheet();
    if (!keysDialog.open) keysDialog.showModal();
    return true;
  }


  /* --- the dispatcher ---------------------------------------------------------

     Capture phase on the textarea, and registered FIRST, so it sees Enter before
     the submit handler and Tab before the slash popup — the two keys whose
     meaning depends on what else is open. Anything it does not claim falls
     through to the browser, which is the rule the whole table is built on: a key
     the window does not bind is a key the textarea still has. */
  function clearComposer() {
    input.value = "";
    dropPastes();
    endHistoryWalk();
    input.style.height = "auto";
    refreshBashMode();
    input.focus();
  }

  function insertNewline() {
    input.setRangeText("\n", input.selectionStart, input.selectionEnd, "end");
    autoGrow();
  }

  function promptKeys(e) {
    if (e.defaultPrevented || editing) return;
    // A modifier on its own is not a chord; it is the first half of one.
    if (["Control", "Alt", "Shift", "Meta"].includes(e.key)) return;
    const chord = chordOf(e);

    // The search owns every key while it is open: the box is its query field.
    if (searchOn) {
      if (chord === "ctrl+r") {
        e.preventDefault();
        if (searchMatches.length) {
          searchIndex = (searchIndex + 1) % searchMatches.length;
          paintSearch();
        }
        return;
      }
      if (chord === "Escape" || chord === "Tab") {
        e.preventDefault();
        closeSearch(true);
        return;
      }
      if (chord === "Enter") {
        e.preventDefault();
        closeSearch(true);
        composer.requestSubmit();
        return;
      }
      return;
    }

    if (prefixArmed) {
      dropPrefix();
      if (chord === "ctrl+e") {           // ctrl+x ctrl+e, the TUI's editor chord
        e.preventDefault();
        editExternally();
        return;
      }
      if (chord === "Enter") {            // ctrl+x Enter: send it to the queue
        e.preventDefault();
        composer.requestSubmit();
        return;
      }
      if (chord === "ctrl+s") {           // ctrl+x ctrl+s: chat:sendNow
        // Mid-turn: queue it, then the queue row's «الان بفرست» (stop the turn;
        // the queue it keeps runs at once). Idle: an ordinary send — there is
        // no turn to stop, and stopping would cut off the one just started.
        e.preventDefault();
        sendNowArmed = busy;
        composer.requestSubmit();
        return;
      }
      // Any other second stroke: the prefix is spent and the key means itself.
    }
    // Cut is what ctrl+x means with a selection, and that has to keep working;
    // with none it does nothing, which is where the prefix fits.
    if (chord === "ctrl+x" && input.selectionStart === input.selectionEnd) {
      e.preventDefault();
      armPrefix();
      return;
    }

    // The `?` sheet, on an empty prompt only — inside a sentence it is
    // punctuation, and Persian uses «؟» for its own.
    if ((e.key === "?" || e.key === "؟") && !e.ctrlKey && !e.altKey
        && !input.value.trim()) {
      e.preventDefault();
      showKeySheet();
      return;
    }

    switch (chord) {
      case "ctrl+l":                      // chat:clearInput — NOT clear screen
        e.preventDefault();
        clearComposer();
        return;
      case "ctrl+j":                      // chat:newline, beside shift+Enter
        e.preventDefault();
        insertNewline();
        return;
      case "ctrl+g":
        e.preventDefault();
        editExternally();
        return;
      case "ctrl+r":
        e.preventDefault();
        openSearch();
        return;
      case "alt+t":
        e.preventDefault();
        toggleThinking(cell.log);
        return;
      case "alt+p":
        // Nothing to pick from yet — `initialize` has not answered — so the key
        // is not ours, the way shift+Tab is not ours before a posture is
        // confirmed. openModelPicker() says so with a boolean.
        if (!cell.controls.openModelPicker()) return;
        e.preventDefault();
        return;
      default:
        break;
    }

    // A line ending in `\` continues on the next one — the shell habit the TUI
    // keeps, and the only newline chord that needs no modifier at all.
    if (chord === "Enter" && input.selectionStart === input.selectionEnd) {
      const caret = input.selectionStart ?? 0;
      if (input.value.slice(0, caret).endsWith("\\")) {
        e.preventDefault();
        input.setRangeText("\n", caret - 1, caret, "end");
        autoGrow();
        return;
      }
    }

    if (fileOpen()) {
      if (chord === "ArrowDown" || chord === "ArrowUp") {
        e.preventDefault();
        const step = chord === "ArrowDown" ? 1 : -1;
        fileIndex = (fileIndex + step + fileMatches.length) % fileMatches.length;
        renderFiles();
        return;
      }
      if (chord === "Tab") {
        e.preventDefault();
        acceptFile();
        return;
      }
      if (chord === "Escape") {
        e.preventDefault();
        closeFiles();
        return;
      }
      return;
    }

    if (chord === "Tab" && !slashOpen() && takeSuggestion()) {
      e.preventDefault();
      return;
    }

    // History, but only where the arrows are not already doing something: an
    // open menu owns them, and so does a multi-line message the caret is inside.
    if (slashOpen()) return;
    if (chord === "ArrowUp" && onFirstLine()) {
      e.preventDefault();
      walkHistory(-1);
    } else if (chord === "ArrowDown" && onLastLine() && historyIndex !== null) {
      e.preventDefault();
      walkHistory(1);
    }
  }


  /* One line, one verb, and everything after it. A verb the window does not own
     -- or one that had nothing to do -- answers false, and the line goes to the
     CLI as ordinary text exactly as it always did.

     The no-argument verbs stay no-argument: `/model sonnet` is the CLI's own
     command with its own argument, and swallowing it would open a picker where
     the user asked for a model. */
  function interceptLifecycle(text) {
    const parts = /^\/([a-z-]+)(?:\s+([\s\S]*))?$/.exec(text.trim());
    if (!parts) return false;
    const [, verb, rest] = parts;
    const arg = (rest ?? "").trim();
    const open = LIFECYCLE_VERBS[verb];
    if (open) return arg ? false : open(cell) !== false;
    if (ARG_VERBS[verb]) return ARG_VERBS[verb](cell, arg) !== false;
    return runWindowCommand(verb, arg, cell);
  }

  /* --- init ------------------------------------------------------------------ */

  /* Every side effect this module used to run at load time. app.js calls it once,
     in the same order the single-file version ran in. */
  function initComposer() {
    /* FIRST, and in the capture phase: the chords below decide what Enter, Tab
       and the arrows mean, and every handler after this one assumes that
       decision has already been taken (wiki/tui-keys.md «Chat»). */
    input.addEventListener("keydown", promptKeys, true);

    /* ZWNJ (نیم‌فاصله, U+200C) has no key on a standard layout but Persian needs
       it for correct word forms — می‌رود vs میرود. Spec rule 6 maps it to
       Shift+Space. setRangeText keeps native undo; the spec's execCommand is
       deprecated. */
    input.addEventListener("keydown", (e) => {
      // The dispatcher above ran first and may already have spent this key --
      // `\`+Enter inserts a newline, and without this check Enter went on to
      // submit the line it had just broken.
      if (e.defaultPrevented) return;
      if (e.key === " " && e.shiftKey) {
        e.preventDefault();
        const { selectionStart, selectionEnd } = input;
        input.setRangeText("\u200C", selectionStart, selectionEnd, "end");
        return;
      }
      // «Enter خط تازه» (the settings page, keys.enterNewline; the Desktop
      // app's "Enter starts a new line"): plain Enter is the textarea's own
      // newline, Ctrl+Enter sends, Ctrl+Shift+Enter holds it for later.
      if (e.key === "Enter" && getSetting("keys.enterNewline") && !e.altKey) {
        if (!e.ctrlKey) return;                     // the browser breaks the line
        e.preventDefault();
        if (e.shiftKey && busy) holdForLater();
        else composer.requestSubmit();
        return;
      }
      // Ctrl+Enter mid-turn: the site's «Queue for later» — hold it until the
      // turn is over rather than folding it into the one that is running.
      if (e.key === "Enter" && e.ctrlKey && !e.shiftKey && busy) {
        e.preventDefault();
        holdForLater();
        return;
      }
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        composer.requestSubmit();
      }
    });

    input.addEventListener("input", autoGrow);
    input.addEventListener("input", paintAction);
    // A placeholder the user deleted takes its parked text with it.
    input.addEventListener("input", prunePastes);

    input.addEventListener("input", () => {
      // While the search is open the box is its query field and nothing else.
      if (searchOn) {
        refreshSearch();
        return;
      }
      // Typing ends a history walk: from here the box is the person's again.
      endHistoryWalk();
      refreshBashMode();
      refreshFiles();
    });

    document.getElementById("keys-close")?.addEventListener("click",
      () => keysDialog?.close());

    composer.addEventListener("submit", async (e) => {
      e.preventDefault();
      const sendNow = sendNowArmed;
      sendNowArmed = false;
      // Enter ALWAYS sends. The popup used to swallow it to accept a completion,
      // which meant Enter did different things depending on invisible state —
      // Tab, click and the arrow keys accept instead.
      slashPopup && (slashPopup.hidden = true);
      closeFiles();
      const text = input.value.trim();
      if (!text && !attachments.length) return;
      /* `!` is a MODE, not a prefix the CLI understands: measured (§5.1), the
         model would just read the line. The wrapper runs it instead, and its
         output reaches the conversation with the next message. */
      const command = bashCommand(text);
      if (command !== null) {
        input.value = "";
        input.style.height = "auto";
        dropPastes();
        refreshBashMode();
        endHistoryWalk();
        if (command) runBash(cell, command);
        return;
      }
      if (interceptLifecycle(text)) {
        input.value = "";
        input.style.height = "auto";
        dropPastes();
        return;
      }
      // The placeholders go back to being what was pasted. This is the last
      // moment they exist: the CLI, the transcript and history.jsonl all get the
      // real text, exactly as the TUI sends it.
      const payload = { text: expandPastes(text), attachments: attachments.slice() };
      if (/^\/goal\s/.test(payload.text)) cell.goal?.expect();
      // Everything the box held, for the catch below: a send that fails must
      // not cost the person what they typed (§D10).
      const snapshot = { raw: input.value, pastes: new Map(pastes),
                         attachments: attachments.slice() };
      input.value = "";
      input.style.height = "auto";
      dropPastes();
      // Up after a send walks what was just typed, without a round-trip: the
      // server appends the same text to history.jsonl at the same moment.
      if (historyList && payload.text
          && historyList[historyList.length - 1] !== payload.text) {
        historyList.push(payload.text);
      }
      endHistoryWalk();
      historyDraft = "";
      refreshBashMode();
      setAttachments([]);
      setBusy(true);
      try {
        const res = await fetch("/api/message?t=" + encodeURIComponent(token), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ...payload, tab: cell.tab }),
        });
        if (!res.ok) throw new Error(await res.text());
        // Queued behind the running turn; now stop that turn so it runs.
        if (sendNow) await runQueueNow(cell.tab);
      } catch (err) {
        giveBack(snapshot, payload.text);
        bubble("error", FA.sendFailedRestored);
        setBusy(false);
      }
    });

    if (sendBtn) {
      sendBtn.title = FA.sendNow;
      sendBtn.setAttribute("aria-label", FA.sendNow);
      sendBtn.addEventListener("click", () => composer.requestSubmit());
      sendBtn.addEventListener("mouseenter", openSendMenu);
      sendBtn.addEventListener("focus", openSendMenu);
    }
    if (stopBtn) {
      stopBtn.title = FA.stopTurn;
      stopBtn.setAttribute("aria-label", FA.stopTurn);
    }
    if (stopBtn) stopBtn.addEventListener("click", async () => {
      stopBtn.disabled = true;
      try {
        await fetch("/api/interrupt?t=" + encodeURIComponent(token), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ tab: cell.tab }),
        });
      } catch (err) {
        console.error("interrupt failed", err);
      } finally {
        stopBtn.disabled = false;
      }
      // Heard by app.js, which owns the setting and the background-task list
      // (agents.js stopAllTasks): an event, so no new import edge in the cycle.
      window.dispatchEvent(new CustomEvent("pcg:stopped", { detail: { tab: cell.tab } }));
    });

    /* The two DOCUMENT-level chords this file used to bind — Esc (stop the
       running turn) and Shift+Tab (cycle the approval posture) — moved to
       app.js at MA3-T2 and are registered ONCE for the window, then dispatched
       to the focused cell. Bound here they would have been registered N times,
       once per column, and every one of them would have acted on its own
       conversation: one Esc would have stopped four turns. The reasoning that
       chose those keys, and what they back off from, moved with them. */

    /* Bytes with no path — a pasted or dropped file. The server spills them to a
       temp file and we attach that; from here on it is an ordinary attachment.

       Since A1 that is any file, not only an image: an image becomes a real
       image block, small text an `@path` mention, and anything else (past the
       CLI's 256 KiB at-mention cap, or not text) a plain path the model opens
       with Read (server.py build_message_blocks, 2026-12-01). The SERVER
       decides; the one refusal left is past 5 MB (MAX_SPILL_BYTES), checked
       here too only so a 4 GB video is never base64-encoded inside the tab. */
    const ATTACH_LIMIT = 5 * 1024 * 1024;
    async function attachBytes(files) {
      for (const file of files) {
        try {
          if (file.size > ATTACH_LIMIT) throw new Error("too large: " + file.size);
          const { path } = await api("/api/attach/paste", {
            media_type: file.type,
            name: file.name,
            data: await base64Of(file),
          });
          if (path) setAttachments([...attachments, path]);
        } catch (err) {
          bubble("error", FA.pasteFailed);
        }
      }
    }

    // Ctrl+V with a file on the clipboard. The clipboard hands over bytes with
    // no path, so the server spills them to a temp file and we attach that —
    // from here on it is an ordinary attachment. A text paste falls through
    // untouched, which is why the guard runs before preventDefault().
    input.addEventListener("paste", async (e) => {
      const dropped = [...(e.clipboardData?.files ?? [])];
      if (!dropped.length) {
        // A long text paste is parked as a chip instead of filling the box.
        // Read BEFORE preventDefault, and only prevented when it is actually
        // parked — a short paste has to reach the box the browser's own way,
        // with the browser's own undo entry.
        if (parkPaste(e.clipboardData?.getData("text/plain") ?? "")) e.preventDefault();
        return;
      }
      e.preventDefault();
      await attachBytes(dropped);
    });

    /* Drag-and-drop. TP1 took the paperclip off the prompt (a terminal prompt
       has no buttons), so this and Ctrl+V are the two ways in that V2-PLAN
       §3.2 lists — and only one of them was built. A dropped File and a pasted
       one are the same object, so this is the SAME route, not a second one.

       `dragover` must preventDefault or the browser refuses the drop, and
       `drop` must preventDefault whenever files are on it or Chromium
       NAVIGATES the window to the dropped file, taking the conversation with
       it. */
    const hasFiles = (dt) => [...(dt?.items ?? [])].some((i) => i.kind === "file");
    composer.addEventListener("dragover", (e) => {
      if (!hasFiles(e.dataTransfer)) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "copy";
    });
    composer.addEventListener("drop", async (e) => {
      if (!hasFiles(e.dataTransfer)) return;
      e.preventDefault();
      await attachBytes([...(e.dataTransfer?.files ?? [])]);
    });

    /* --- the composer bar's «+», «/» and ◔ -------------------

       «+»: the native file dialog (/api/attach/pick, the web edition's
       paperclip route: real paths, no base64 through the page), `@` for a
       file in the project, and this machine's MCP servers with a switch each.
       Ctrl+U opens the dialog, as it does in claude.ai/code. «/»: every
       command, grouped and filterable (bar.js paletteGroups). */
    const plusBtn = $("bar-plus-btn");
    const slashBtn = $("bar-slash-btn");
    const ringBtn = $("bar-ring");
    /* One dialog at a time. The first one of a session can take seconds to
       appear (a cold tkinter child, server.py pick_files), and a second press
       meanwhile opened a second dialog: the same image picked twice was attached
       twice and sent twice (2026-10-09). The same file twice is dropped too. */
    let picking = false;
    /* A remote window (api.js `remote`): the files are on THIS machine and
       the server's dialog would open on its own screen, so the browser's
       picker reads them and they go up the way a drop does. */
    const uploadPicker = Object.assign(document.createElement("input"),
                                       { type: "file", multiple: true, hidden: true });
    uploadPicker.addEventListener("change", async () => {
      const files = [...(uploadPicker.files ?? [])];
      uploadPicker.value = "";
      if (files.length) await attachBytes(files);
    });
    const pickFiles = async () => {
      if (remote) { uploadPicker.click(); return; }
      if (picking) return;
      picking = true;
      try {
        const { paths } = await api("/api/attach/pick", {});
        const fresh = (paths ?? []).filter((p) => !attachments.includes(p));
        if (fresh.length) setAttachments([...attachments, ...fresh]);
      } catch (err) {
        bubble("error", FA.pasteFailed);
      } finally {
        picking = false;
      }
    };
    // `@` at the caret, as if typed: the file list opens off the input event.
    const mention = () => {
      input.focus();
      const at = input.selectionStart ?? input.value.length;
      const before = input.value.slice(0, at);
      input.setRangeText(before && !/\s$/.test(before) ? " @" : "@", at, input.selectionEnd ?? at, "end");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    };
    // A command that takes nothing runs at once, the way the extension's
    // palette does; one that takes an argument waits in the prompt for it.
    // Either way it goes through the same submit a typed `/name` does, so a
    // window-local verb (/model, /export…) still opens the window's own UI.
    const runCommand = (item) => {
      const draft = input.value.trim();
      input.value = "/" + item.key + (item.arg || draft ? " " : "");
      if (draft) input.value += draft;
      input.dispatchEvent(new Event("input", { bubbles: true }));
      slashPopup && (slashPopup.hidden = true);
      if (!item.arg && !draft) composer.requestSubmit();
      else input.focus();
    };
    // «هدف»: `/goal ` in the prompt, waiting for the condition. What was typed
    // already is the condition.
    const goal = () => {
      input.value = "/goal " + input.value.replace(/^\/goal\s*/, "");
      input.dispatchEvent(new Event("input", { bubbles: true }));
      slashPopup && (slashPopup.hidden = true);
      input.focus();
    };
    const mcpServers = async () => {
      const res = await api("/api/control", { subtype: "mcp_status", tab: cell.tab });
      return res?.response?.mcpServers ?? [];
    };
    if (plusBtn) {
      plusBtn.title = FA.barPlus;
      plusBtn.setAttribute("aria-label", FA.barPlus);
      plusBtn.addEventListener("click", () => openPlus(plusBtn, {
        toCss: cssPx, onFiles: pickFiles, onMention: mention, onGoal: goal, loadServers: mcpServers,
        onToggle: async (name, enabled) => {
          await api("/api/control", { subtype: "mcp_toggle", tab: cell.tab,
                                      params: { serverName: name, enabled } });
          return mcpServers();
        },
      }));
    }
    if (slashBtn) {
      slashBtn.title = FA.barPalette;
      slashBtn.setAttribute("aria-label", FA.barPalette);
      slashBtn.addEventListener("click", () => openPalette(slashBtn, {
        toCss: cssPx, title: FA.barPalette, placeholder: FA.barPaletteFilter,
        // The verbs the window answers itself first: the CLI's list in -p
        // mode leaves most of them out, and the window's is the one that runs.
        groups: paletteGroups([...windowVerbs(), ...slashCommands]),
        onPick: runCommand,
      }));
    }
    input.addEventListener("keydown", (e) => {
      if (e.ctrlKey && !e.altKey && !e.shiftKey && e.code === "KeyU") {
        e.preventDefault();
        pickFiles();
      }
    });

    /* ◔: the context window by category and the plan's limits. What the last
       usage event said paints at once; the panel then asks the CLI again and
       repaints (the context half can take seconds after a turn —
       control-protocol.md §9). «فشرده کردن» is `/compact` as text: it is not
       a control subtype. */
    if (ringBtn) ringBtn.addEventListener("click", () => {
      const s = state.status ?? {};
      openUsage(ringBtn, {
        toCss: cssPx,
        data: { detail: s.contextDetail, context: s.context, limits: s.limits,
                // usage is only published after a turn, and an empty log is a
                // conversation nobody has written in yet
                fresh: typeof s.context !== "number" && !cell.log.childElementCount },
        onCompact: () => api("/api/message", { tab: cell.tab, text: "/compact" }).catch(() => {}),
        onAccounts: () => openLogin(),
        refresh: async (paint) => {
          // Whose limits these are (pcg-6ml); cheap, the vault is a file.
          const accounts = await api("/api/accounts").catch(() => null);
          const mine = accounts?.accounts?.find((a) => a.active);
          if (mine) paint({ account: { email: mine.email, others: accounts.accounts.length - 1 } });
          const tab = cell.tab;
          const usage = await api("/api/control",
            { subtype: "get_usage", params: { skip_behaviors: true }, tab }).catch(() => null);
          if (usage?.ok && usage.response && "rate_limits" in usage.response) {
            paint({ limits: usage.response.rate_limits });
          }
          const ctx = await api("/api/control", { subtype: "get_context_usage", tab }).catch(() => null);
          const r = ctx?.ok ? ctx.response : null;
          if (r && typeof r.percentage === "number") {
            paint({ context: r.percentage, detail: {
              total: r.totalTokens, max: r.maxTokens, raw_max: r.rawMaxTokens, model: r.model,
              threshold: r.isAutoCompactEnabled ? r.autoCompactThreshold : null,
              categories: r.categories ?? [] } });
          }
        },
      });
    });

    input.addEventListener("input", refreshSlash);

    input.addEventListener("keydown", (e) => {
      if (!slashOpen()) return;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const step = e.key === "ArrowDown" ? 1 : -1;
        slashIndex = (slashIndex + step + slashMatches.length) % slashMatches.length;
        renderSlash();
      } else if (e.key === "Tab" && !e.shiftKey) {
        // Bare Tab accepts the completion; Shift+Tab is the posture cycle above
        // and must not also pick a command out of an open popup.
        e.preventDefault();
        acceptSlash();
      } else if (e.key === "Escape") {
        e.preventDefault();
        slashPopup.hidden = true;
      }
    }, true);   // capture: must beat the Enter-submits handler above

    /* The idle tick (a minute-long interval plus a visibilitychange listener)
       is app.js's now, for the same reason the two chords above are: it is one
       clock per window, not one per column, and an interval bound here would
       outlive a cell `/split 1` removed and go on poking a detached column. */

    setAttachments([]);
    setBusy(false);
    // Chrome the modules own rather than index.html: every one of these labels
    // belongs to a surface built here, and index.html keeps only the ids.
    for (const [cls, key] of [["hs-label", "searchLabel"], ["hs-hint", "searchHint"]]) {
      const el = $(cls);
      if (el) el.textContent = FA[key];
    }
    for (const [id, key] of [["keys-title", "keysTitle"], ["keys-close", "keysClose"],
                             ["keys-esc", "keysEscHint"]]) {
      const el = document.getElementById(id);
      if (el) el.textContent = FA[key];
    }
    onSetting("composer.suggest", paintPrompt);
    paintPrompt();
    /* NOT input.focus(): with a grid every cell runs this, and the last one
       built would steal the keyboard from the one the user is in. app.js
       focuses the focused column — once, and again on every focus change. */
  }

  initComposer();

  /* What the rest of the window is allowed to reach. `input` is the element the
     key gates elsewhere test focus against; everything else is a verb app.js and
     render.js used to import by name. */
  return {
    input,
    setBusy, snapshot, restore, setSlashCommands, noteContext, contextFull,
    restoreDraft, setBlank, checkIdle, setSuggestion,
    focus: () => input?.focus(),
    // Read by the two window-level chords app.js binds for every column.
    isBusy: () => busy,
    stop: () => stopBtn?.click(),
  };
}
