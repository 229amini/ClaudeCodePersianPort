/* ============================================================================
   The two live CLI controls in the composer row: the model picker and the
   approval pill (plus the auto-approval audit counter).

   CAPABILITY MIRROR. Nothing here is hardcoded about the CLI. The model list,
   its display names, descriptions and effort support all arrive in the
   `initialize` reply and are account- and
   plan-specific — a hardcoded list would ship a wrong picker to every user on
   a different plan. If `initialize` says nothing, the chip stays hidden.

   A LEAF-ish module: imports api.js only. render.js drives it; keeping the
   arrow one-way avoids a third import cycle.
   ========================================================================= */
"use strict";

import { api } from "./api.js";
/* A leaf, like api.js: the numbered list every v2.4 dialog is made of. Sharing
   it with chrome.js costs no import edge in either direction. */
import { optionList, dialogHint } from "./choice.js";
/* Two more leaves: the composer bar's popovers and the
   screen-px -> CSS-px conversion they are placed with under app zoom. */
import { openMenu, fmtTokens } from "./bar.js";
import { cssPx } from "./prefs.js";
/* A leaf: the side panel beside the transcript, where the audit list opens. */
import { openAudit, auditOpen } from "./marks.js";

const FA = window.STRINGS;

/* The wrapper's three postures. The server maps each to a CLI permission mode
   plus its own auto-approve flag (server.py POSTURES) — the UI only names
   them, in plain Persian, so the user can tell what they are agreeing to. */
const POSTURES = [
  { key: "plan", title: FA.posturePlan, note: FA.posturePlanNote },
  { key: "ask", title: FA.postureAsk, note: FA.postureAskNote },
  { key: "acceptEdits", title: FA.postureAcceptEdits, note: FA.postureAcceptEditsNote },
  // The CLI's own auto mode (Claude Desktop's default): its classifier lets the
  // ordinary work through and asks about what it stops (server.py POSTURES).
  { key: "auto", title: FA.postureAuto, note: FA.postureAutoNote },
  { key: "autoApprove", title: FA.postureAutoApprove, note: FA.postureAutoApproveNote },
];

/* Levels the CLI advertised and then refused. Learned rather than hardcoded:
   "max" is in every model's supportedEffortLevels on 2.1.223 and is not in the
   settings schema, but that is the CLI's bug to fix, and a hardcoded exclusion
   here would still be excluding it long after it starts working. The user meets
   the dead end once. */
const refused = new Set();

/* Exported for the status line (v2.5): the chips are gone, so the one place
   that knows a level's Persian name has to hand it out rather than paint it.
   A level the CLI added and this file has not heard of falls back to its own
   name — the same rule the picker itself lives by. */
export function effortLabel(level) {
  return FA.effortLevels?.[level] ?? level;
}

/* [{id, title, description}] from the user's output-styles.fa.json, read by
   the server at every spawn (server.py load_style_labels). One file per
   machine, so module level: every cell's init_info carries the same list. Its
   order is the menu's. */
let styleLabels = [];

function styleInfo(name) {
  return styleLabels.find((s) => s.id === name) ?? null;
}

/* Same contract as effortLabel(): a machine can add its own style file, so a
   name with no Persian label is shown as itself rather than guessed at. */
export function styleLabel(name) {
  return styleInfo(name)?.title ?? (styleLabels.length ? name : FA.styleNames?.[name] ?? name);
}

/* --- one control set per cell ----------------------------------------------

   Every value below belongs to ONE conversation — the model it runs on, its
   effort, its output style, its posture and what that posture approved without
   asking. As module state that was already the project's oldest defect family
   («state that belongs to one session surviving into the next»), held off only
   by the snapshot/restore pair below. With a second cell on screen the pair
   cannot help: two conversations are visible at once. So each cell gets its own,
   looked up inside its own `root` (MA3 §1); snapshot/restore stay, because a
   BACKGROUND tab still has no cell to live in.

   spec-test.html passes `root = document`: the harness IS the cell. */
export function makeControls(root, cell) {

  // Cell-local elements (T0): `id` -> `class` inside the cell's own root (and
  // in spec-test.html's stub, which keeps its ids too).
  const $ = (cls) => root.querySelector("." + cls);

  const ui = {
    /* v2.4: one inline dialog, in the flow above the prompt, for every picker —
       `/model`, `/effort`, `/output-style`, `/permissions` and the audit list.
       The composer chips it replaced are gone; the state below did
       not move, and v2.5's status line reads the same fields.

       The chip classes are still looked up because spec-test.html keeps a stub
       for them: three of its assertions prove a background tab's model never
       leaks into the visible one, and they read the label this module writes.
       Every paint below is element-optional, so index.html simply has nothing
       to paint. */
    picker: $("picker"),
    pickerTitle: $("picker-title"),
    pickerBody: $("picker-body"),
    modelChip: $("model-chip"),
    modelName: $("model-chip-name"),
    postureChip: $("posture-chip"),
    postureName: $("posture-chip-name"),
    // The effort level rides in the model chip («Opus · زیاد»), as the
    // extension draws it; it is SET inside the model and mode menus.
    modelEffort: $("model-chip-effort"),
    styleChip: $("style-chip"),
    styleName: $("style-chip-name"),
  };


  let models = [];
  let chosen = null;     // the value we asked for, until a turn confirms it
  let resolved = null;   // system/init.model — what the CLI actually ran
  /* null until the server's posture event names one, which is also what keeps the
     pill hidden on a conversation that has not answered yet. It used to default
     to "ask" and rely on the chip's `hidden` attribute for that, which no longer
     works: with concurrent tabs the chip is restored per conversation, and a
     default would show a posture that nothing had confirmed. */
  let posture = null;

  /* --- model chip ------------------------------------------------------------ */

  /* From `initialize`, on every spawn. */
  function applyInitInfo(info) {
    models = Array.isArray(info?.models) ? info.models : [];
    styles = Array.isArray(info?.available_output_styles) ? info.available_output_styles : [];
    if (Array.isArray(info?.output_style_labels)) styleLabels = info.output_style_labels;
    if (typeof info?.output_style === "string") style = info.output_style;
    paintModel();
    paintStyle();
  }

  /* system/init reports the model the turn actually ran on. That is the only
     real confirmation available: `set_model` answers "success" with an empty
     body and would ack a model it never applied. So a confirmed turn drops our
     optimistic choice and the label falls back to the measured truth. */
  function setModelResolved(id) {
    if (!id) return;
    resolved = id;
    if (models.some((m) => m.resolvedModel === id)) chosen = null;
    paintModel();
  }

  /* A new session inherits no picker state. `chosen` is an optimistic value
     waiting for a turn that will never come now, and `resolved` describes a
     process that no longer exists — both survived a restart and pinned the chips
     to the previous session's model. The worst shape of that: picking Haiku in
     one session hid the effort chip in every session after it, because Haiku is
     the one model that does not advertise supportsEffort. The new process
     re-announces both within a few hundred ms.

     `effort` is deliberately NOT cleared: it lives in the settings overlay, not
     in the session, and survives the restart in the CLI too. */
  function resetControls() {
    chosen = null;
    resolved = null;
    // A style picked here lives in the settings overlay `apply_flag_settings`
    // creates, and that overlay dies with the process — so the new session is
    // back to whatever the machine's own settings say, and the init_info landing
    // a moment from now names it. `effort` is deliberately NOT cleared for the
    // same reason read the other way: its chip reads the merged value, which the
    // CLI recomputes identically on the next spawn.
    style = null;
    paintModel();
    paintStyle();
  }

  function modelEntry() {
    return models.find((m) => m.value === chosen)
        ?? models.find((m) => m.resolvedModel === resolved)
        ?? models[0] ?? null;
  }

  /* The CLI's «Default (recommended)» is an alias, not a model: it resolves to
     one the list already names (default -> claude-opus-5-5, which is «Opus
     5.5»), and claude.ai shows that name. DISPLAY ONLY: `chosen` and set_model
     keep the CLI's own values. An alias with no twin in the list is itself. */
  function twinOf(entry) {
    if (entry?.value !== "default") return entry;
    return models.find((m) => m.value !== "default"
                              && m.resolvedModel === entry.resolvedModel) ?? entry;
  }

  function paintModel() {
    if (!ui.modelChip) return;
    ui.modelChip.hidden = !models.length;
    const entry = twinOf(modelEntry());
    ui.modelName.textContent = entry?.displayName ?? resolved ?? FA.modelDefault;
    ui.modelChip.title = entry?.description ?? "";
    // The effort chip belongs to the model: switching to Haiku must retire it.
    paintEffort();
  }

  async function pickModel(item) {
    const previous = chosen;
    chosen = item.key;
    paintModel();
    try {
      const res = await api("/api/control",
        { subtype: "set_model", params: { model: item.key }, tab: cell.tab });
      if (!res.ok) throw new Error(res.error || "set_model refused");
    } catch (err) {
      chosen = previous;
      paintModel();
      console.error("set_model failed", err);
      reportPicker("model", FA.modelTitle, FA.modelFailed);
    }
  }

  /* --- reasoning effort ------------------------------------------------------

     Mirrored like the model list: the levels come from the CURRENT model's
     `supportedEffortLevels`, and a model that does not advertise `supportsEffort`
     (Haiku) hides the chip entirely.

     The write path is the one that needed measuring. There is no set_effort
     control subtype; the only route is apply_flag_settings, and its ack is an
     empty object that reports success for a level the CLI then ignores. So the
     server applies and reads back, and this repaints from what came back rather
     than from what was asked for. The two lists genuinely disagree — models
     advertise "max", the settings schema does not accept it — so the refusal
     path here is a real path, not defensive padding. */

  let effort = null;
  /* «اولترا» (ultracode): the CLI's sixth stop, offered only where get_settings
     says this model can take it (server.py _effort_state; none on Haiku 4.5). */
  let ultracodeOk = false;
  /* system/init.per_turn_effort_active: true means the CLI sends the effort
     inside the conversation and a change keeps the prompt cache; false means
     it is the top-level parameter and a change rewrites the cached prefix.
     Null until a turn has said (measured true on 2.1.294, 2026-10-09). */
  let perTurnEffort = null;

  function setUltracodeAvailable(on) {
    ultracodeOk = !!on;
    paintEffort();
  }

  function setPerTurnEffort(on) {
    perTurnEffort = on;
  }


  function setEffortState(level) {
    if (level) effort = level;
    paintEffort();
  }

  function effortLevels() {
    const entry = modelEntry();
    const levels = entry?.supportsEffort && Array.isArray(entry.supportedEffortLevels)
      ? entry.supportedEffortLevels : [];
    const offered = ultracodeOk && levels.length ? [...levels, "ultracode"] : levels;
    return offered.filter((level) => !refused.has(level));
  }


  function paintEffort() {
    if (!ui.modelEffort) return;
    ui.modelEffort.hidden = !effortLevels().length || !effort;
    ui.modelEffort.textContent = ui.modelEffort.hidden ? "" : effortLabel(effort);
  }

  /* The effort track inside the model and mode menus, or nothing for a model
     that takes no effort level (Haiku). */
  function effortTrack() {
    const levels = effortLevels();
    return levels.length ? { title: FA.barEffort, levels, current: effort, label: effortLabel,
                             confirm: effortSwitchAsk, note: effortNote(),
                             onPick: (level) => pickEffort({ key: level }) } : null;
  }

  /* A level change asks first only when it really costs: mid-conversation,
     and only when the CLI says the change rewrites the cached prefix
     (perTurnEffort false). On 2.1.294 it does not — the effort rides inside
     the conversation — and a question about a cost that is not there would be
     a wrong one. Ultracode on or off is a level like the others. */
  function effortSwitchAsk(level) {
    if (!started() || level === effort || perTurnEffort !== false) return null;
    const size = root.querySelector?.(".bar-cache")?._cache?.size;
    return {
      text: size ? FA.effortSwitchAsk.replace("{n}", fmtTokens(size)) : FA.effortSwitchAskPlain,
      ok: FA.modelSwitchOk, cancel: FA.modelSwitchCancel,
    };
  }

  /* What a level change does to the cache, said under the track once there is a
     conversation to lose. Silence read as a missing warning (the user,
     2026-12-25). Nothing before the CLI has said which it is. */
  function effortNote() {
    if (!started() || perTurnEffort === null) return "";
    return perTurnEffort ? FA.effortKeepsCache : FA.effortDropsCache;
  }

  /* The model menu after the extension's (2026-10-09 reference): the CLI's
     aliases — opus, fable, sonnet, haiku, the current generation — on the
     list itself, every pinned id (claude-…) under «مدل‌های بیشتر». The
     description is the hover title, not a second line. The model in use is
     always on the first list, wherever it came from. */
  function modelGroups(current) {
    const list = models.filter((m) => twinOf(m) === m);
    const alias = (m) => !/^claude-/.test(m.value);
    let top = list.filter(alias);
    let rest = list.filter((m) => !alias(m));
    if (!top.length) { top = list; rest = []; }
    if (current && rest.includes(current)) {
      top = [...top, current];
      rest = rest.filter((m) => m !== current);
    }
    const row = (m) => ({ key: m.value, title: m.displayName || m.value,
                          tip: m.description || "", selected: m === current });
    return { rows: top.map(row),
             more: rest.length ? { title: FA.barMoreModels, rows: rest.map(row) } : null };
  }

  async function pickEffort(item) {
    try {
      const res = await api("/api/effort", { level: item.key, tab: cell.tab });
      // `effort` is what is really in force. A refused level comes back as the
      // PREVIOUS one with ok:false — repaint to the truth and say so, rather
      // than leaving a chip that claims a setting the CLI dropped.
      if (res.effort) setEffortState(res.effort);
      if (!res.ok) {
        refused.add(item.key);
        reportPicker("effort", FA.effortTitle, FA.effortRefused);
      }
    } catch (err) {
      console.error("set effort failed", err);
      reportPicker("effort", FA.effortTitle, FA.effortRefused);
    }
  }

  /* --- output style ----------------------------------------------------------

     Mirrored like everything else here: the set arrives as
     `initialize.available_output_styles` and the current one as `output_style`.
     A machine can add its own style file, so the list is never enumerated in
     strings.fa.js — a name with no Persian label falls back to itself.

     Unlike effort there is no refusal path, because there is nothing to refuse:
     apply_flag_settings has no schema behind `outputStyle` and echoes any string
     straight back through both read-backs (measured 2026-08-08). The server
     rejects a name the CLI never offered; this only ever sends one of those, so
     a failure here is a transport failure. */

  let styles = [];
  let style = null;

  /* With the labels file: exactly its styles, in its order, of those the CLI
     offers — a style it leaves out is left out on purpose (dotclaude v2). The
     one in force stays visible even when the file does not name it (an older
     machine's `frugal`), under its own id. No file: everything the CLI offers. */
  function styleRows() {
    const offered = styleLabels.length
      ? styleLabels.map((s) => s.id).filter((id) => styles.includes(id))
      : styles;
    const order = style && !offered.includes(style) ? [style, ...offered] : offered;
    return order.map((name) => ({ key: name, title: styleLabel(name),
                                  note: styleInfo(name)?.description ?? "", fullNote: true,
                                  selected: name === style }));
  }

  /* A message is already in this conversation. The style is fixed from then on
     (the user's rule, 2026-10-08; the server refuses too), and a model change
     re-reads all of it. */
  function started() {
    return !!cell?.log?.querySelector(".msg.user");
  }

  /* The mode menu's row for it: opens the list before the first message, says
     which one is in force after. */
  function styleFooter() {
    if (styles.length < 2 || !style) return null;
    const locked = started();
    return { icon: "style", title: FA.styleTitle, value: styleLabel(style),
             note: locked ? FA.styleLocked : "", chevron: !locked, disabled: locked,
             onClick: openStyleMenu };
  }

  function openStyleMenu() {
    // From its own chip on the bar, or from the mode menu's row under it.
    const anchor = ui.styleChip && !ui.styleChip.hidden ? ui.styleChip
      : ui.postureChip && !ui.postureChip.hidden ? ui.postureChip : null;
    if (!anchor) return openStylePicker();
    if (started()) {
      reportPicker("style", FA.styleTitle, FA.styleLockedNow.replace("{name}", styleLabel(style)));
      return true;
    }
    return openMenu(anchor, { title: FA.styleTitle, toCss: cssPx, rows: styleRows(),
                              note: FA.styleNote, onPick: pickStyle });
  }

  function setOutputStyle(name) {
    if (name) style = name;
    paintStyle();
  }


  function paintStyle() {
    if (!ui.styleChip) return;
    // One entry is not a choice — and every build has at least "default".
    ui.styleChip.hidden = styles.length < 2 || !style;
    if (ui.styleChip.hidden) return;
    ui.styleName.textContent = styleLabel(style);
    ui.styleChip.title = FA.styleTitle;
  }

  async function pickStyle(item) {
    try {
      const res = await api("/api/output-style", { style: item.key, tab: cell.tab });
      // What is in force, read back out of get_settings — never the ack, which
      // is an empty object for a style the CLI may have dropped.
      if (res.style) setOutputStyle(res.style);
      if (!res.ok) throw new Error(res.error || "output style refused");
    } catch (err) {
      console.error("set output style failed", err);
      reportPicker("style", FA.styleTitle, FA.styleFailed);
    }
  }

  /* --- model switch, mid-conversation ----------------------------------------

     The prompt cache belongs to the model: another one reads the whole
     conversation again, at full price. Asked once, in the menu itself, with the
     size of what will be re-read — the prefix the last reply used (bar.js
     noteCache, kept on the cache chip). */
  function modelSwitchAsk(row, current) {
    if (!started() || row.key === current?.value) return null;
    const size = root.querySelector?.(".bar-cache")?._cache?.size;
    return {
      text: size ? FA.modelSwitchAsk.replace("{n}", fmtTokens(size)) : FA.modelSwitchAskPlain,
      ok: FA.modelSwitchOk, cancel: FA.modelSwitchCancel,
    };
  }

  /* --- approval pill --------------------------------------------------------- */

  /* Driven ONLY by the server's `posture` event, which is published after the
     CLI acknowledged the permission mode. Never by our own click: a pill that
     moves on click while the engine refused the change is exactly the silent
     lie this project exists to avoid. */
  function setPostureState(name, count) {
    if (name) posture = name;
    paintPosture();
    setAutoCount(count);
  }

  /* The CLI's own permissionMode, for when the wrapper has not named a posture
     — and for the two modes the wrapper can receive but never sets
     (`bypassPermissions`, `auto`). The status line used to name those
     (`s.posture ?? s.mode`, §8.4); since it stopped repeating the bar
    the chip is the one place left to say them. */
  let cliMode = null;
  const CLI_MODES = {
    default: () => POSTURES.find((p) => p.key === "ask"),
    plan: () => POSTURES.find((p) => p.key === "plan"),
    acceptEdits: () => POSTURES.find((p) => p.key === "acceptEdits"),
    auto: () => POSTURES.find((p) => p.key === "auto"),
    bypassPermissions: () => ({ key: "bypassPermissions", title: FA.slPostureBypass, note: "" }),
  };

  function setCliMode(mode) {
    cliMode = mode || null;
    paintPosture();
  }

  function paintPosture() {
    if (!ui.postureChip) return;
    const entry = posture ? (POSTURES.find((p) => p.key === posture) ?? POSTURES[0])
      : CLI_MODES[cliMode]?.() ?? null;
    ui.postureChip.hidden = !entry;
    if (!entry) return;
    ui.postureName.textContent = entry.title;
    ui.postureChip.title = entry.note;
    ui.postureChip.dataset.posture = entry.key;
  }

  /* What was approved without asking, so the counter can be opened and read.
     Fed by permission_resolved events, which the SSE hub replays to a reloading
     window — so the list survives a refresh exactly as far as the count does. */
  const autoActions = [];   // [{tool, why, target, at}]
  let autoCount = 0;

  function noteAutoAction(toolName, why, target, at) {
    autoActions.push({ tool: toolName || "?", why, target: target || "", at });
    // An open list follows along, without taking the keyboard from the prompt.
    if (auditOpen(cell.log)) openAudit(cell.log, autoActions, { focus: false });
  }

  /* Persian digits: this is prose chrome, not a technical value (spec rule 5). */
  function setAutoCount(count) {
    autoCount = Number(count) || 0;
  }

  /* --- one window, N conversations -------------------------------------------

     Every value in this module belongs to ONE session: the model it runs on, the
     effort it was given, its output style, its permission posture and what that
     posture approved without asking. The chips are single elements, so switching
     tabs has to carry all of it across at once — a partial restore is the
     project's oldest defect family («state that belongs to one session surviving
     into the next»), and here it would mean approving in one conversation under a
     pill describing another.

     `refused` is deliberately NOT in the snapshot: an effort level the CLI's own
     settings schema rejects is a fact about the build, not about a session. */
  function snapshot() {
    return { models, chosen, resolved, styles, style, effort, ultracodeOk, perTurnEffort,
             posture, autoCount, cliMode, autoActions: autoActions.slice() };
  }

  /* A tab that has never been looked at has no snapshot — hence the defaults on
     every field rather than "keep what is there". */
  function restore(saved) {
    const s = saved ?? {};
    models = s.models ?? [];
    chosen = s.chosen ?? null;
    resolved = s.resolved ?? null;
    styles = s.styles ?? [];
    style = s.style ?? null;
    effort = s.effort ?? null;
    ultracodeOk = s.ultracodeOk ?? false;
    perTurnEffort = s.perTurnEffort ?? null;
    posture = s.posture ?? null;
    cliMode = s.cliMode ?? null;
    autoActions.length = 0;
    if (s.autoActions) autoActions.push(...s.autoActions);
    paintModel();   // paints the effort chip too
    paintStyle();
    paintPosture();
    setAutoCount(s.autoCount ?? 0);
  }

  /* Shift+Tab in the composer, the way the TUI cycles it (composer.js binds the
     key; this owns the order). Deliberately NOT a second implementation: it picks
     the next entry of the SAME list the pill's menu is built from and hands it to
     the SAME pickPosture(), so both of the pill's load-bearing properties are
     inherited by construction — the chip still moves only when the server's
     `wrapper/posture` event arrives, and `plan` still exits on its own when the
     engine leaves it.

     No posture confirmed yet means the conversation has not answered; there is
     nothing to cycle FROM, and starting at POSTURES[0] would be this window
     asserting a permission level nothing has agreed to. The boolean says whether
     the key did anything, so the caller can decide whether to swallow it. */
  function cyclePosture() {
    if (!posture) return false;
    const at = POSTURES.findIndex((p) => p.key === posture);
    pickPosture(POSTURES[(at + 1) % POSTURES.length]);
    return true;
  }

  async function pickPosture(item) {
    try {
      const res = await api("/api/posture", { posture: item.key, tab: cell.tab });
      if (!res.ok) throw new Error(res.error || "posture refused");
      // Deliberately no repaint here — see setPostureState().
    } catch (err) {
      console.error("posture change failed", err);
      reportPicker("posture", FA.postureTitle, FA.postureFailed);
    }
  }

  /* --- the inline picker ------------------------------------------------------

     V2-PLAN §3.3 renders every picker as the same numbered list the permission
     dialog uses, in the flow above the prompt rather than as a popup hanging off
     a chip. Three whole classes of defect leave with the popup: it had to be
     positioned by hand against a shrink-to-fit box (the 2026-08-23 "the picker
     menu was sizing itself" report), it opened upward into whatever room the
     home state left it, and it was reachable only by clicking a chip. A row in
     the flow is laid out by the browser and answered by a digit. */

  let pickerOwner = "";

  function pickerOpen() {
    return !!ui.picker?.open;
  }

  function closePicker() {
    if (ui.picker?.open) ui.picker.close();
    pickerOwner = "";
  }

  /* Returns false when there is nothing to pick -- the caller uses that to decide
     whether the key was ours at all, the way Alt+P and Shift+Tab both do. */
  function openPicker(owner, title, rows, onPick) {
    if (!ui.picker || !ui.pickerBody) return false;
    if (!rows.length) return false;
    if (pickerOwner === owner && ui.picker.open) {   // the same key shuts it again
      closePicker();
      return true;
    }
    const list = optionList(rows, {
      onPick: (key) => { closePicker(); onPick?.(rows.find((r) => r.key === key)); },
      onCancel: closePicker,
    });
    if (ui.pickerTitle) ui.pickerTitle.textContent = title;
    ui.pickerBody.replaceChildren(list.el, dialogHint(FA.pickerHint));
    pickerOwner = owner;
    if (!ui.picker.open) ui.picker.show();
    list.focus();
    return true;
  }

  /* A picker with nothing to say still has to say it -- a key that silently does
     nothing reads as a broken window. This is the same list with one dead row,
     which is what the popup did too. */
  function reportPicker(owner, title, text) {
    openPicker(owner + "-failed", title, [{ key: "", title: text }], null);
  }

  function openModelPicker() {
    const current = twinOf(modelEntry());
    return openPicker("model", FA.modelTitle, models.filter((m) => twinOf(m) === m).map((m) => ({
      key: m.value,
      title: m.displayName || m.value,
      note: m.description || "",
      selected: m === current,
    })), (item) => {
      // Mid-conversation a change has a price: asked in the same inline list,
      // the way the bar's menu asks in its popover.
      const q = item && modelSwitchAsk(item, current);
      if (!q) { pickModel(item); return; }
      openPicker("model-confirm", q.text, [{ key: "yes", title: q.ok }, { key: "no", title: q.cancel }],
                 (answer) => { if (answer?.key === "yes") pickModel(item); });
    });
  }

  function openEffortPicker() {
    const note = effortNote();
    return openPicker("effort", FA.effortTitle + (note ? " — " + note : ""), effortLevels().map((level) => ({
      key: level, title: effortLabel(level), selected: level === effort,
    })), (item) => {
      const q = item && effortSwitchAsk(item.key);
      if (!q) { pickEffort(item); return; }
      openPicker("effort-confirm", q.text, [{ key: "yes", title: q.ok }, { key: "no", title: q.cancel }],
                 (answer) => { if (answer?.key === "yes") pickEffort(item); });
    });
  }

  function openStylePicker() {
    if (started() && style) {
      reportPicker("style", FA.styleTitle, FA.styleLockedNow.replace("{name}", styleLabel(style)));
      return true;
    }
    return openPicker("style", FA.styleTitle, styleRows(), pickStyle);
  }

  /* The posture list. Shift+Tab still CYCLES -- that is the TUI's key and it does
     not open anything -- but `/permissions` needs a place to choose from, and
     until v2.5 gives the plan's open-the-real-file route a home this is the only
     surface that names the four levels and what each one allows. */
  function openPosturePicker() {
    return openPicker("posture", FA.postureTitle, POSTURES.map((p) => ({
      key: p.key, title: p.title, note: p.note, selected: p.key === posture,
    })), pickPosture);
  }

  /* The count alone is a number with nothing behind it. Opening it is the audit
     trail that makes the auto posture -- and a remembered tool -- defensible. No
     endpoint: the events that produced the count carry the tool, its path or
     command, and the time. A list to read beside the transcript (marks.js
     openAudit), not a picker: nothing in it is chosen, so no row is a button
     and no key walks it (the user, 2026-10-09). */
  function openAuditList() {
    closePicker();
    return !!openAudit(cell.log, autoActions);
  }

  /* --- init ------------------------------------------------------------------ */

  /* --- the composer bar -------------------------------------

     The chips open claude.ai-style popovers over the SAME state and the same
     write paths the numbered pickers use: nothing here is a second source of
     truth, and a failure still reports through the inline picker. */
  function openModelMenu() {
    const current = twinOf(modelEntry());
    // The «Default» alias is not a row when the list names its model (twinOf):
    // the ✓ sits on that model, which is what the alias means.
    const { rows, more } = modelGroups(current);
    return openMenu(ui.modelChip, {
      title: FA.barModel, toCss: cssPx, rows, more, digits: true, compact: true,
      effort: effortTrack(),
      confirm: (row) => modelSwitchAsk(row, current),
      onPick: pickModel,
    });
  }

  /* The count of what «خودکار» approved lives here now, under the mode that
     produced it, instead of as a second chip beside the mode: claude.ai's bar
     carries the mode and nothing else. The list behind it is still one click
     away — it is that posture's audit trail. */
  function openModeMenu() {
    return openMenu(ui.postureChip, {
      title: FA.barMode, hint: FA.slPostureHint, toCss: cssPx,
      rows: POSTURES.map((p) => ({ key: p.key, icon: p.key, title: p.title, note: p.note,
                                   selected: p.key === posture })),
      footer: [
        styleFooter(),
        autoCount ? { title: FA.barAutoCount.replace("{n}", autoCount.toLocaleString("fa-IR")),
                      onClick: openAuditList } : null,
      ],
      effort: effortTrack(),
      onPick: pickPosture,
    });
  }

  function initControls() {
    ui.modelChip?.addEventListener("click", openModelMenu);
    ui.postureChip?.addEventListener("click", openModeMenu);
    ui.styleChip?.addEventListener("click", () => openStyleMenu());
    if (!ui.picker) return;   // spec-test.html carries no composer chrome

    /* Escape inside the dialog closes it. Bound here rather than on the document
       so it cannot reach the composer's interrupt handler, which checks
       defaultPrevented -- the picker is dismissible and owns Esc first. The list
       itself already claims Esc; this is the belt for focus sitting on the
       dialog rather than in it. */
    ui.picker.addEventListener("keydown", (e) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      e.preventDefault();
      closePicker();
    });
  }

  initControls();

  /* The verbs the rest of the window used to import by name. `pickerOpen` and
     `closePicker` are here because the key gates ask this cell whether ITS
     picker is open — with two cells there is no longer a single answer. */
  return {
    applyInitInfo, setModelResolved, resetControls,
    setPostureState, setEffortState, setOutputStyle, setCliMode,
    setUltracodeAvailable, setPerTurnEffort,
    setAutoCount, noteAutoAction,
    snapshot, restore, cyclePosture,
    openPicker, pickerOpen, closePicker,
    openModelPicker, openEffortPicker, openStylePicker, openStyleMenu, openPosturePicker,
    openAuditList,
  };
}
