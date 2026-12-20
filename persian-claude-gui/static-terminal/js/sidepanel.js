/* ============================================================================
   THE SIDE PANEL (CLAUDE-2-REFERENCE.md §0 and §3 items 1 and 3): Claude
   Desktop's second right-hand column, tabbed. Here at the window's inline END
   (the LEFT edge under dir=rtl) beside the Activity panel, and like it ONE per
   window, about the FOCUSED pane's conversation.

   Three tabs, each a re-home of something the window already had:
     تغییرات            git's listing for the pane's folder (changes.js
                        changesView, the same code the pane's own panel draws)
     خروجی‌ها           the files this conversation's edit tools wrote
                        (server.py written_files), each previewed here: an
                        image, a PDF, text or markdown (codex-blend phase 4)
     گفتگوهای فرعی      `/btw` kept: every side question and its answer saved
                        per conversation (server.py side-chats.json), reopened,
                        continued, deleted, and an answer sent on to the main
                        conversation's message box
     کارهای پس‌زمینه    the background tasks list (agents.js dockTasks)

   Imported by app.js only. Nothing in the render/chrome/composer cycle imports
   it back, and its body does no work at evaluation time beyond reading
   window.STRINGS (wiki/frontend-modules.md).
   ========================================================================= */

import { api, token } from "./api.js";
import { renderMarkdown, pathEl } from "./bidi.js";
import { label } from "./render.js";
import { changesView } from "./changes.js";
import { dockTasks } from "./agents.js";
import { readPref, writePref } from "./prefs.js";

const FA = window.STRINGS;
const PREF = "pcg.sidepanel";
const TABS = ["changes", "outputs", "side", "tasks"];
const faNum = (n) => Number(n ?? 0).toLocaleString("fa-IR");

/* What a follow-up in a side chat carries of the chat so far. side_question
   itself keeps nothing between calls (it reads the MAIN conversation only), so
   the chat's own earlier exchanges ride in the question, cut short: the last
   few, each answer clipped. In English, like every other instruction the
   wrapper writes to the model. */
const CONTEXT_ITEMS = 4;
const CONTEXT_CHARS = 1500;

function withHistory(chat, question) {
  const prior = (chat?.items ?? []).slice(-CONTEXT_ITEMS);
  if (!prior.length) return question;
  const clip = (t) => (t.length > CONTEXT_CHARS ? t.slice(0, CONTEXT_CHARS) + " …" : t);
  return "Earlier in this side conversation:\n\n"
    + prior.map((i) => `Q: ${clip(i.q)}\nA: ${clip(i.a)}`).join("\n\n")
    + "\n\nThe new side question:\n" + question;
}

/* `current()` answers, at call time, what the focused pane holds:
   { cell, tab, session, touched }. Read every time, never kept. */
export function makeSidePanel(root, { current }) {
  if (!root) {
    return { toggle() {}, open() {}, paint() {}, ask: () => false, isOpen: () => false };
  }
  let active = TABS.includes(readPref(PREF + ".tab")) ? readPref(PREF + ".tab") : "changes";
  const chats = new Map();       // session id -> [chat] as the server last said
  let openChat = "";             // the side chat on screen, "" = the list
  const pending = new Map();     // session id -> {chat, question} while one is out
  let paintedFor = "";           // the tab the body was last painted for
  let previewing = null;         // the output on screen, null = the list

  root.setAttribute("aria-label", FA.spTitle);

  // --- the head: three tabs and a close ------------------------------------
  const head = document.createElement("div");
  head.className = "sp-head";
  const list = document.createElement("div");
  list.className = "sp-tabs";
  list.setAttribute("role", "tablist");
  const buttons = {};
  const bodies = {};
  for (const name of TABS) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "sp-tab";
    btn.setAttribute("role", "tab");
    btn.id = "sp-tab-" + name;
    btn.append(label(FA.spTabs[name], ""));
    btn.addEventListener("click", () => show(name));
    buttons[name] = btn;
    list.append(btn);
    const body = document.createElement("div");
    body.className = "sp-body";
    body.setAttribute("role", "tabpanel");
    body.setAttribute("aria-labelledby", btn.id);
    bodies[name] = body;
  }
  // Arrows walk the tabs, the tablist pattern: one stop, the arrows move it.
  // Physical arrows, mirrored for RTL: → is "previous" in a right-to-left row.
  list.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    const step = e.key === "ArrowLeft" ? 1 : -1;
    const next = TABS[(TABS.indexOf(active) + step + TABS.length) % TABS.length];
    show(next);
    buttons[next].focus();
  });
  const close = document.createElement("button");
  close.type = "button";
  close.className = "act-close";
  close.title = FA.spClose;
  close.setAttribute("aria-label", FA.spClose);
  close.textContent = "✕";
  close.addEventListener("click", () => setOpen(false));
  head.append(list, close);
  root.append(head, ...TABS.map((n) => bodies[n]));
  root.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || e.defaultPrevented) return;
    e.preventDefault();
    e.stopPropagation();
    setOpen(false);
    current().cell?.composer?.focus?.();
  });

  // --- the changes tab -------------------------------------------------------
  const changes = changesView({
    tab: () => current().tab ?? "",
    touched: () => current().touched ?? [],
  });
  const chHead = document.createElement("div");
  chHead.className = "sp-tools";
  const chRefresh = document.createElement("button");
  chRefresh.type = "button";
  chRefresh.className = "ch-refresh";
  chRefresh.textContent = FA.chRefresh;
  chRefresh.addEventListener("click", () => changes.load());
  chHead.append(chRefresh);
  bodies.changes.append(chHead, changes.el);

  // --- open / close / tabs ---------------------------------------------------
  function isOpen() {
    return !root.hidden;
  }

  function setOpen(on) {
    root.hidden = !on;
    document.body.classList.toggle("sidepanel-open", on);
    writePref(PREF, on);
    dockTasks(on && active === "tasks" ? bodies.tasks : null);
    if (on) paint(true);
  }

  function toggle() {
    setOpen(!isOpen());
    if (isOpen()) buttons[active].focus();
  }

  function show(name) {
    if (!TABS.includes(name)) return;
    active = name;
    writePref(PREF + ".tab", name);
    if (!isOpen()) setOpen(true);
    else {
      dockTasks(name === "tasks" ? bodies.tasks : null);
      paint(true);
    }
  }

  function open(name) {
    show(name ?? active);
  }

  /* `force`: repaint even when the focused tab has not changed (a tab picked,
     the panel opened). Otherwise a focus move to the same conversation, which
     happens on every click in it, repaints nothing. */
  function paint(force = false) {
    if (!isOpen()) return;
    const { tab, session } = current();
    const key = (tab ?? "") + "|" + (session ?? "");
    for (const name of TABS) {
      const on = name === active;
      buttons[name].setAttribute("aria-selected", String(on));
      buttons[name].tabIndex = on ? 0 : -1;
      bodies[name].hidden = !on;
    }
    // Keyed on the session too: a fresh conversation's id arrives with its
    // first system/init, after the panel may already have drawn «not started».
    if (!force && key === paintedFor) return;
    if (!paintedFor.startsWith((tab ?? "") + "|")) { openChat = ""; previewing = null; }
    paintedFor = key;
    if (active === "changes") changes.load();
    else if (active === "outputs") paintOutputs();
    else if (active === "side") paintSide();
    // tasks: agents.js paints the lent body itself, from its own registry.
  }

  // --- the outputs tab -------------------------------------------------------
  const outputUrl = (tab, path) => "/api/output?tab=" + encodeURIComponent(tab)
    + "&path=" + encodeURIComponent(path) + "&t=" + encodeURIComponent(token);
  const sizeText = (n) => (n >= 1048576 ? faNum((n / 1048576).toFixed(1)) + " MB"
    : n >= 1024 ? faNum(Math.round(n / 1024)) + " KB" : faNum(n) + " B");

  /* A file's name in the UI font, isolated LTR so its extension stays at the
     end («گزارش.md», not «md.گزارش»). Not a .path chip: a name is a label
     here, its folder under it is the path. */
  function fileName(value) {
    const bdi = document.createElement("bdi");
    bdi.className = "out-name";
    bdi.dir = "ltr";
    bdi.textContent = value ?? "";
    return bdi;
  }

  async function paintOutputs() {
    const body = bodies.outputs;
    const { tab } = current();
    if (previewing) { paintPreview(previewing); return; }
    if (!tab) { body.replaceChildren(muted(FA.spNoChat)); return; }
    let files = [];
    try {
      files = (await api("/api/outputs?tab=" + encodeURIComponent(tab))).files ?? [];
    } catch (err) {
      files = [];
    }
    if (active !== "outputs" || current().tab !== tab || previewing) return;
    const tools = document.createElement("div");
    tools.className = "sp-tools";
    const refresh = document.createElement("button");
    refresh.type = "button";
    refresh.className = "ch-refresh";
    refresh.textContent = FA.chRefresh;
    refresh.addEventListener("click", () => paintOutputs());
    tools.append(refresh);
    if (!files.length) { body.replaceChildren(tools, muted(FA.outEmpty)); return; }
    const list = document.createElement("ul");
    list.className = "out-list";
    for (const f of files) {
      const li = document.createElement("li");
      const row = document.createElement("button");
      row.type = "button";
      row.className = "out-row";
      row.dataset.kind = f.kind;
      const name = fileName(f.name);
      const where = pathEl(f.dir);
      where.classList.add("out-dir");
      const meta = label(f.exists ? sizeText(f.size) : FA.outGone, "out-meta");
      meta.dir = f.exists ? "ltr" : "auto";
      row.append(name, meta, where);
      row.disabled = !f.exists;
      row.title = f.path;
      row.addEventListener("click", () => { previewing = f; paintPreview(f); });
      li.append(row);
      list.append(li);
    }
    body.replaceChildren(tools, list);
  }

  /* One output, previewed: an image, a PDF in the browser's own viewer, text
     as text (markdown rendered, under the spec's rules like any answer). The
     server sends each only if this conversation wrote it, sandboxed. */
  async function paintPreview(f) {
    const body = bodies.outputs;
    const { tab } = current();
    const tools = document.createElement("div");
    tools.className = "sp-tools out-tools";
    const back = document.createElement("button");
    back.type = "button";
    back.className = "ch-refresh";
    back.textContent = FA.outBack;
    back.addEventListener("click", () => { previewing = null; paintOutputs(); });
    const name = fileName(f.name);
    name.title = f.path;
    tools.append(back, name);
    const view = document.createElement("div");
    view.className = "out-view";
    body.replaceChildren(tools, view);
    const url = outputUrl(tab ?? "", f.path);
    if (f.kind === "image") {
      const img = document.createElement("img");
      img.className = "out-img";
      img.alt = f.name;
      img.src = url;
      img.addEventListener("error", () => view.replaceChildren(muted(FA.outFailed)));
      view.append(img);
    } else if (f.kind === "pdf") {
      const frame = document.createElement("iframe");
      frame.className = "out-pdf";
      frame.title = f.name;
      frame.src = url;
      view.append(frame);
    } else if (f.kind === "text") {
      try {
        const res = await fetch(url);
        if (!res.ok) throw new Error(String(res.status));
        const text = await res.text();
        if (previewing !== f) return;
        if (/\.(md|markdown)$/i.test(f.name)) {
          const md = document.createElement("div");
          md.className = "out-md";
          md.append(...renderMarkdown(text).childNodes);
          view.append(md);
        } else {
          const pre = document.createElement("pre");
          pre.className = "out-text";
          pre.dir = "auto";
          pre.textContent = text;
          view.append(pre);
        }
      } catch (err) {
        view.replaceChildren(muted(FA.outFailed));
      }
    } else {
      view.append(muted(FA.outNoPreview));
    }
  }

  // --- the side chats tab ----------------------------------------------------
  function muted(text) {
    const p = label(text, "act-muted");
    p.setAttribute("dir", "auto");
    return p;
  }

  async function loadChats(session) {
    try {
      const data = await api("/api/sidechats?session=" + encodeURIComponent(session));
      chats.set(session, Array.isArray(data.chats) ? data.chats : []);
    } catch (err) {
      chats.set(session, chats.get(session) ?? []);
    }
    if (current().session === session) paintSide();
  }

  /* The box a side question is typed into: Enter asks, Shift+Enter breaks the
     line (the composer's own rule, so the hand does not have to switch). */
  function askBox(chatId) {
    const form = document.createElement("div");
    form.className = "sp-ask";
    const input = document.createElement("textarea");
    input.className = "sp-input";
    input.rows = 2;
    input.setAttribute("dir", "auto");
    input.placeholder = chatId ? FA.spFollowUp : FA.spAskPlaceholder;
    input.setAttribute("aria-label", input.placeholder);
    const send = document.createElement("button");
    send.type = "button";
    send.className = "sp-send";
    send.textContent = FA.spAsk;
    const go = () => {
      const text = input.value.trim();
      if (!text) return;
      if (ask(text, chatId)) input.value = "";
    };
    send.addEventListener("click", go);
    input.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" || e.shiftKey || e.isComposing) return;
      e.preventDefault();
      go();
    });
    form.append(input, send);
    return form;
  }

  function paintSide() {
    const body = bodies.side;
    if (!isOpen() || active !== "side") return;
    const { tab, session } = current();
    const focusedInput = body.contains(document.activeElement)
      && document.activeElement.matches(".sp-input");
    body.replaceChildren();
    if (!tab || !session) {
      body.append(muted(tab ? FA.spNoSessionYet : FA.actNoConversation));
      return;
    }
    if (!chats.has(session)) {
      body.append(muted(FA.chLoading));
      loadChats(session);
      return;
    }
    const list = chats.get(session);
    const chat = openChat ? list.find((c) => c.id === openChat) : null;
    const waiting = pending.get(session);
    if (openChat && !chat && waiting?.chat !== openChat) openChat = "";

    if (!openChat) {
      // The list: a new side question on top, the saved ones under it.
      body.append(muted(FA.cmdBtwCost), askBox(""));
      if (waiting && !waiting.chat) body.append(exchange(waiting.question, null));
      const title = document.createElement("h3");
      title.className = "act-sec-name";
      title.append(label(FA.spSaved, ""), label(faNum(list.length), "count-pill"));
      body.append(title);
      if (!list.length) body.append(muted(FA.spNone));
      for (const one of list) body.append(chatRow(session, one));
    } else {
      const back = document.createElement("button");
      back.type = "button";
      back.className = "sp-back";
      back.textContent = FA.spBack;
      back.addEventListener("click", () => { openChat = ""; paintSide(); });
      body.append(back);
      for (const item of chat?.items ?? []) body.append(exchange(item.q, item.a));
      if (waiting?.chat === openChat) body.append(exchange(waiting.question, null));
      body.append(askBox(openChat));
      body.lastElementChild.scrollIntoView({ block: "nearest" });
    }
    if (focusedInput) body.querySelector(".sp-input")?.focus();
  }

  function chatRow(session, chat) {
    const row = document.createElement("div");
    row.className = "sp-chat";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "act-file sp-chat-open";
    const name = document.createElement("bdi");
    name.className = "sp-chat-title";
    name.setAttribute("dir", "auto");
    name.textContent = chat.title || FA.spUntitled;
    btn.append(name, label(faNum(chat.items?.length ?? 0), "count-pill"));
    btn.addEventListener("click", () => { openChat = chat.id; paintSide(); });
    const del = document.createElement("button");
    del.type = "button";
    del.className = "sess-act sp-chat-del";
    del.title = FA.spDelete;
    del.setAttribute("aria-label", FA.spDelete);
    del.textContent = "✕";
    // Two clicks, the sidebar's rule for anything that deletes.
    del.addEventListener("click", async () => {
      if (del.dataset.armed !== "true") {
        del.dataset.armed = "true";
        del.textContent = FA.confirmDelete;
        return;
      }
      try {
        const data = await api("/api/sidechat/delete", { session, chat: chat.id });
        chats.set(session, data.chats ?? []);
      } catch (err) {
        return;
      }
      paintSide();
    });
    row.append(btn, del);
    return row;
  }

  /* One question and its answer. `answer === null` is the one still out. */
  function exchange(question, answer) {
    const box = document.createElement("div");
    box.className = "sp-ex";
    const q = label(question, "sp-q");
    q.setAttribute("dir", "auto");
    box.append(q);
    if (answer === null) {
      box.append(muted(FA.spThinking));
      return box;
    }
    const a = document.createElement("div");
    a.className = "sp-a msg";
    a.append(...renderMarkdown(answer).childNodes);
    box.append(a);
    const tools = document.createElement("div");
    tools.className = "sp-ex-tools";
    const toMain = document.createElement("button");
    toMain.type = "button";
    toMain.className = "sp-link";
    toMain.textContent = FA.spToMain;
    toMain.title = FA.spToMainHint;
    // Into the main conversation's message box, not sent: the person reads it
    // there, edits it, and sends it with their own Enter.
    toMain.addEventListener("click", () => {
      const composer = current().cell?.composer;
      if (!composer?.restoreDraft) return;
      composer.restoreDraft(answer);
      composer.focus?.();
      toMain.textContent = FA.spSentToMain;
    });
    const copy = document.createElement("button");
    copy.type = "button";
    copy.className = "sp-link";
    copy.textContent = FA.spCopy;
    copy.addEventListener("click", () => {
      navigator.clipboard?.writeText(answer)
        .then(() => { copy.textContent = FA.spCopied; })
        .catch(() => {});
    });
    tools.append(toMain, copy);
    box.append(tools);
    return box;
  }

  /* Ask a side question of the FOCUSED conversation: in a new side chat
     (`chatId` empty) or as a follow-up in one. Answers false when there is
     no conversation to ask about, so `/btw` can say so. */
  function ask(question, chatId = "") {
    const { tab, session } = current();
    if (!tab || !session) return false;
    if (pending.has(session)) return false;   // one at a time per conversation
    const chat = chatId ? (chats.get(session) ?? []).find((c) => c.id === chatId) : null;
    pending.set(session, { chat: chatId, question });
    if (!isOpen() || active !== "side") show("side");
    openChat = chatId;
    paintSide();
    api("/api/control", { subtype: "side_question",
                          params: { question: withHistory(chat, question) }, tab })
      .then(async (data) => {
        // `response` is null when the model refused and a fallback model
        // answered instead (wiki §5.4): that answer is in refusal_fallback.
        const reply = data.response ?? {};
        const answer = data.ok && (reply.response ?? reply.refusal_fallback?.content ?? "");
        if (!answer) throw new Error("no answer");
        const saved = await api("/api/sidechat/save",
          { session, chat: chatId, question, answer: String(answer) });
        const rows = (chats.get(session) ?? []).filter((c) => c.id !== saved.chat.id);
        chats.set(session, [saved.chat, ...rows]);
        if (current().session === session) openChat = saved.chat.id;
      })
      .catch(() => {
        const was = pending.get(session);
        pending.delete(session);
        if (current().session === session) {
          paintSide();
          bodies.side.prepend(muted(FA.cmdBtwFailed));
          // The question goes back into the box it came from.
          const box = bodies.side.querySelector(".sp-input");
          if (box && was) box.value = was.question;
        }
      })
      .finally(() => {
        if (!pending.has(session)) return;
        pending.delete(session);
        paintSide();
      });
    return true;
  }

  if (readPref(PREF)) setOpen(true);
  return { toggle, open, paint, ask, isOpen };
}
