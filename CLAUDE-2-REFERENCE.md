# "Claude 2.0" — the reference for the next stage

User request, 2026-12-17: review the new Anthropic app the YouTube videos call "Claude 2.0" and make
it the reference for the next development stage. Videos sent: `yMnFHFf43Qg` ("Anthropic Just
Shipped Claude 2.0 (Master it in 17 minutes)", Jay E / RoboNuggets), `tM0dwXhOv2o` ("Claude 2.0 Is
Here. EVERYTHING in 15 Minutes"), a third id (`J5EbL1UaqG`) is truncated and did not load.

**What "Claude 2.0" is.** Not an Anthropic product name. It is the community's label for the
Claude **desktop app** after the Sept–Dec 2026 run of releases that Anthropic calls "Unified
Claude" / "the new Claude experience": Chat and Cowork merged into one conversation, a Code tab
beside it, a session rail, nested sessions, side chats, split view, Mods. Not the 2023 model, not
Claude Code 2.0 (Sept 2025).

**How this was gathered — read before trusting a row.** §0 is **measured**: Claude Desktop
19.9903.1 (winget `Anthropic.Claude`, 2026-12-17) installed on this PC, signed in, walked by
screenshot (menus, panels, Settings, the whole shortcuts page). Nothing was sent, so a live turn
(tool rows, the permission card, the working line) is **not yet observed**. §1 is from text. Its
confidence column: **A** = Anthropic's own changelog
(`claude.com/changelog`, `claude.com/docs/cowork/changelog`), verbatim; **a** = the same Desktop
notes, but from a model summary of a 400k-char page; **V** = video 1's transcript summary
(moderncreator.app); **B** = third-party blog. Sept 1 – Nov 9 of the changelog is unread. Before
building anything from a V/B row, see it in the real app (install Claude Desktop) — the
`wiki/claude-ai-code-reference.md` lesson: measure, do not recall.

## 0. Measured in the app (Desktop 19.9903.1, 2026-12-17)

The first screen looks plain — a chat column and a sidebar. The depth is in panels, menus,
Settings and ~100 rebindable shortcuts. What changed is the **workbench around the conversation**,
not the transcript.

**Window.** Top-left: menu, sidebar toggle, back/forward, a two-way **Chat ⇄ Code** switch.
Three regions in Code: sidebar | transcript (a narrow centred column; width is a setting) | right
panels. Two separate right panels:
- **Activity panel** (Ctrl+Shift+A): *Environment* (Default env · status · ⚙, repo, branch),
  *Outputs* (files the session wrote, "Show earlier files"), *Changes* (the PR, "#21").
- **Side panel** (Ctrl+.): a tabbed pane with "+"; its empty state lists *Changes* (with `+212
  −110`, Ctrl+Shift+D), *Browser* (Ctrl+Shift+B), *Files* (Ctrl+Shift+F), *Terminal* (Ctrl+\`),
  *Side chat* (Ctrl+;), *Background tasks*. The Changes tab: base ← branch bar, a "Claude's edits
  only" filter chip, per-file collapsible unified diff with line numbers. **It breaks Persian
  lines** (bidi not isolated in diff rows) — ours does not (spec rule 8).

**Sidebar.** New (Ctrl+N), Search, Projects (Beta), Your library, Plugins, More (→ Scheduled,
Edit sidebar…). Sessions grouped under a folder/repo header; the header's filter menu: *Group by*
(Folder), *Sort by* (Last updated), *Last activity* (All), *Show*, *New section*, *Reset to
defaults*, *View all*. A session's "…" menu, every row with a one-letter key: Open PR `G`, Open in ›
(New window `1`, Terminal (copy command) `2`), Pin `P`, Mark as unread `U`, Rename `R`, Copy link
`C`, Move › (to section / to project), Share, More › (Copy session ID, **Nest under ›**, Edit
environment), Archive `A`, Delete `Backspace`. The title-bar "…" adds **Permission mode ›**.

**Composer.** One rounded box: `+`, "Type / for commands", mic, send. Under it one row: folder
chip, Local/Cloud chip, branch icon … model + effort as text ("Opus 5.5 Extra"), and a small
**context pill** (tooltip "Context window"; popover "Context — Send a message to see context
usage"). `+` menu: Add files or photos (Ctrl+U), Add folder, Slash commands, Plugins ›, Permission
mode › (Auto). Model menu: four models with ✓ and digit 1–4, *Effort ›*, *More models ›*, a *Fast
mode* section ("Requires usage credits"). New Code session page: "What's up next, ⟨name⟩?",
the box, then *Start from scratch ⌄*, *Local ⌄* (environment), model + effort. Chat home: greeting,
box with mic + voice mode, *Project or folder ⌄*, model, *Auto*, Recent artifacts.

**Shortcuts page** (Ctrl+/, inside Settings → Desktop app): search, a "Changed" filter, a pencil to
rebind each row, "Recommended" block first (Enter starts a new line — Ctrl+Enter sends, Ctrl+Alt+
Shift+Enter queues). Groups: General, Sessions, Split view, Changes and files, Browser, Terminal,
Panes, Artifacts, Composer, In projects, Chat. The ones that matter for us:
| Action | Keys |
|---|---|
| Search or start a session (palette) | Ctrl+K |
| Next session waiting on you | Ctrl+Shift+J |
| Jump to session 1–9 / next / previous | Ctrl+1…9 / Ctrl+Shift+] / [ |
| Reopen closed session | Ctrl+Shift+T |
| Fork session / send in a forked session | Ctrl+Alt+O / Ctrl+Alt+Enter |
| Transcript view (cycle) | Ctrl+O |
| Move running tasks to the background | Ctrl+B |
| Stop / deny permission / rewind | Esc / Esc / Esc Esc |
| Reuse an earlier message / last message | Ctrl+↑ / ↑ in an empty box |
| Open in split view / new window | Alt+Click / Ctrl+Click |
| New session right / below; focus split | Ctrl+Alt+\ / Ctrl+Alt+- ; Ctrl+] [ , Ctrl+Alt+arrows |
| Mode / model / effort menus | Ctrl+Shift+M / Ctrl+Shift+I / Ctrl+Shift+E |
| Menu item | 1…9 |
| Quick Entry (global) | Ctrl+Alt+Space |

**Settings → Code.** Personal instructions, Auto memory, Output style (reads the user's own
`frugal-concise`), `settings.json` Edit — all "Local only". *Label sessions by status*. *Default
transcript view*: **Normal / Focus / Thinking / Verbose**. *Dynamic workflows* (several agents at
once). Browser tool (auto-open files Claude writes, cookies, allowed sites). Bypass-permissions off
by default with a risk sentence. Archive inactive sessions; worktree location; a per-folder
environment list (pin, Remove, "Used less, so not listed right now"); keep computer awake while
working; cloud environments.

**Settings → Appearance.** Theme (system/light/dark), interface font, response font, **transcript
width**, zoom. Accessibility: motion, contrast, popups auto-dismiss, virtualization (with an
outline via Ctrl+K), scroll to bottom on send, single-key shortcuts.

**Settings → Notifications.** Separate push switches: finished responses, questions and permission
requests, scheduled tasks, Code session updates, Code permission requests, project activity; email
switches; "On this computer → Permission requests: Banners".

**Projects (Code).** "A project is now a conversation with Claude": one coordinator chat that
branches into threads, each knowing the repos and history; threads run in the cloud or a local
folder. Keys: Ctrl+Alt+J coordinator ⇄ threads, Alt+↑/↓ thread.

**A live turn (2026-12-17, "Start from scratch", Manual, Haiku 5.5).** The turn hit the account's
five-hour wall, so no tool row or permission card was drawn — still unobserved. What was seen:
- *Permission modes* (+ › Permission mode, two lines each): **Auto** (Default) "Runs what it judges
  lower-risk, blocks the rest, rarely asks"; **Manual** "Asks before edits and most commands";
  **Accept edits**; **Plan**; then "Allow bypass permissions in Settings". A non-default mode
  shows as an orange `Manual ×` chip beside the model, plus a "Turn on auto mode" hint.
- *Effort submenu*: one explanatory sentence, Low / Medium (Recommended) / High / Extra / Max
  (⚠ "3.5× or more usage"), and an **Ultracode** switch ("Big coding tasks. Claude plans and runs
  the workflow"). Picking Haiku dropped effort to Medium by itself.
- *While running*: the user message is a right-aligned grey bubble; a single coral dot is the
  working indicator; the box placeholder becomes "Ctrl+Enter to queue"; send turns into a square
  stop.
- *The wall*: a card in the transcript — "5-hour limit reached", "Auto-resuming at 9:01 PM", a
  cause line ("Most usage on this machine in the last 24 hours ran above 150K context. See
  breakdown"), a checkbox **Auto-continue when limits reset** (on by default), *Try again*, *Open
  usage settings*. Plus a banner above the box: "5-hour limit reached · Resets at 9:00 PM · Get
  more usage". Ours (`wiki/usage-limit-wall.md`, pcg-k02) already continues by itself; it lacks the
  opt-out checkbox and the cause line.
- A failing hook is one muted line, "A SessionStart hook failed ›", not a card.
- *No-folder session*: grouped under "No folder" in the sidebar; Activity panel shows Environment
  (Local, *Save*), *Choose folder…*, *Memory*, *Remote Control* switch, *Connectors* (4 connected);
  under the turn "Keep these files? Save as environment".
- Under each turn: share/fork and pin icons and a relative time ("Just now").

**Persian.** The chat transcript now sets direction per paragraph and reads correctly; the shell,
menus and Settings are English-only LTR; the Changes diff breaks Persian. Our reason to exist —
a Persian, RTL window over the CLI for someone who never sees English chrome — still stands.

### Video 2 (`tM0dwXhOv2o`, Futurepedia, ~2026-11-04), from two AI summaries — no transcript

Chapters: Home and Code tabs (Cowork folded into Home) · artifacts (Docs, Slides → PowerPoint,
Design, live Dashboards, Motion) · session panel (where it runs, folder, changes, remote control,
context usage with a "compress" action) · sidebar sections · side chat (`/btw`, not kept) ·
forked chat · split view · remote control + keep awake · cloud sessions · `/goal` (keep working
toward a checkable condition) · nested sessions and **task cards** (a suggested side job) · master
session (a user pattern, not a mode) · Projects · Mods: *cache-warm* (keeps the prompt cache hot),
*Blast Radius* (warns before destructive actions, offers undo), *Recording Mode* (masks keys and
emails on screen). Everything except `/goal`, task cards and the three Mods was confirmed in §0.
Worth noting for us: Blast Radius and Recording Mode are exactly the kind of guard a
non-technical colleague benefits from.

Video 3 (`J5EbL1UaqG8`, Ben AI, "Claude 2.0 is Insane (All Updates Explained)", 13:40): full
English transcript read through YouTube's transcript panel (2026-12-17). Its pitch: the Code tab
is now friendlier than Cowork and gets features first. What it adds over §0 and video 2:
- **Plan to-do list inside the chat**, ticking off live (we have this: `renderTodos`).
- **Session cards beside the chat:** Environment (folder, local vs cloud, a *Remote control*
  switch to continue a local chat from the phone), Context (how full, what fills it, a Compact
  button), Connectors, Outputs (every file the chat made *or used*).
- **Sections:** "…" → *Move to new section*, then drag chats in. Called the biggest
  findability win.
- **Projects (Pro/Max) vs nested sessions (Team):** one coordinator chat spins up threads, each
  iterable on its own, listed in a dropdown under the main chat. Projects keep a shared memory
  and can run in the cloud; nested sessions get a brief from the parent and run locally only.
  A plain chat also *offers* to start a thread when you ask for something unrelated.
- **Side chats:** "…" (top right) → *Side chat*; as many as you like; each reads the main chat
  up to that point, never writes into its context, is **saved**, and **can send a message to the
  main chat** (e.g. a reviewer of the main chat's output). The grown-up `/btw`.
- **Split view:** drag a chat from the sidebar onto the current one, or "…" → *Open in* →
  *Split view*.
- **Artifacts family** (Docs, Slides, Design, Dashboards with live connector data, Motion):
  claude.ai products, out of scope for us.
- **Slash commands it recommends:** `/output-style` (we have it), a config doctor (`/d…`,
  garbled in the auto-transcript) that audits CLAUDE.md + skills for stale instructions,
  `/skill-doctor` (token cost and use count per skill, suggests removals), `/advisor` (a cheap
  model consults Opus at key moments).
- **Mods:** example "brain dump" mod that rewrites a long voice dictation into a structured
  prompt before Claude sees it.

Nothing in it contradicts what was measured in §0; the new items for us are side chats that
can message the main chat, the offer-a-thread habit, and the two doctor commands.

## 1. What the reference app has now (from text)

### Layout and navigation
| Feature | What it is | Src |
|---|---|---|
| Unified Claude | Chat + Cowork in one conversation; replaced the separate Chat/Cowork/Advanced-file-analysis switches (`desktopHome`). Default-on Team (Nov 12), Enterprise (Nov 16), 3P (Nov 10) | A |
| Code tab | Claude Code sessions inside the desktop app; SSH sessions GA Dec 15; saved environments (`sshConfigs`) in the environment menu | A / a |
| Session rail | right-hand panel, "show session rail" at top right. Cards: **Environment** (folder, local vs cloud, remote-control toggle), **Context** (fill + what fills it: messages, memory files, skills, MCP), **Connectors & Outputs** (files the chat produced). Terminal / Browser / iOS-simulator panes minimise into it as live thumbnails | a (Nov 5) / V |
| Sidebar sections | folder-like groups of chats; "…" → "move to new section", drag chats in; Claude can sort the sidebar on request | V |
| Split view | Alt-click a chat, or right-click → "open in split view"; ~10 panes when zoomed out | V / a |
| Minimisable panes | Terminal, Browser and side-chat panes have a minimise button (Nov 12) | a |
| Session in its own window | Terminal / Changes / Files / Rewind shortcuts work there (Nov 19) | a |
| Settings | regrouped to the claude.ai layout, pages renamed (System → Desktop app), Cowork page folded in (Dec 4, Dec 10); one Plugins page for plugins + connectors + skills (Nov 20, Dec 8) | A |

### Sessions and agents
| Feature | What it is | Src |
|---|---|---|
| Nested sessions | a session starts child sessions shown under it in the sidebar; children report back and can be opened and steered | V / B |
| Auto-mode fan-out | in Auto mode a session may start up to 10 more sessions per message (5 at once) | a (Nov 12) |
| Master session | pin one session as the coordinator: lists chats waiting on you, starts sessions, organises the sidebar; sees the 20 most recent sessions. Closest official entry: `projectCoordinatorEnabled` (Dec 9) | V / A |
| Side chats | "…" or `/btw`; read the main session; now saved, deletable, rewind only themselves (Nov 24) | V / a |
| Subagents | one-way helpers, progress visible, not steerable | V |
| Projects | cloud-run, shared memory, overview of done / working / waiting; move chats into projects (Dec 14, beta) | A / V |
| Scheduled tasks | cards show "Last run failed", "Needs input", "Didn't run" | a (Nov 10) |
| Status words | Chat/Cowork status line reads "Needs your input" | a (Nov 5) |

### Composer and approvals
| Feature | What it is | Src |
|---|---|---|
| Picker row under the box | model picker moved to a row **under** the message box; in a Cowork task the folder and permission pickers sit in that row too | A (Dec 4) |
| Default model on new session | `alwaysStartWithDefaultModel`: new sessions start on the default model + effort | a (Nov 10) |
| Model router "Auto" | picks model and effort per new chat (Enterprise beta) | A (Dec 14) |
| Approval cards | **Ctrl+Enter = allow once, Esc = decline**; plain Enter and digit keys are no longer shortcuts; a second press needed when focus is outside the card | A (Dec 4) / a |
| Accept edits | now asks before `mv` (Dec 9); sandboxed shell commands ask first in Manual and Accept edits (Nov 13) | A / a |
| Stop | also ends background agents' use of your apps; a visible Stop button (Dec 10) | A |
| Undo clear / Redo clear | in Code sessions (Dec 10) | A |
| Start while typing | a new local Code session starts while the person is still typing (Dec 15) | A |
| Prompt recall | ↑ in an empty box focuses the last message; Ctrl+↑ recalls the last prompt (Nov 19) | a |
| Voice | dictation Ctrl+D (V); voice conversations in Claude Code, beta (Dec 15) | V / A |

### Shortcuts, settings, look
| Feature | What it is | Src |
|---|---|---|
| Keyboard shortcuts page | Settings page opened with **Ctrl+/**; change or turn off any shortcut; option "Enter starts a new line" in Code | A (Dec 4) |
| Global summon | Ctrl+Alt+Space opens Claude anywhere with a new chat | V |
| Esc Esc | `/rewind` | V |
| Theming via Mods | Code tab colours + a backdrop behind the conversation (Nov 13); Mods = small add-ons described to Claude (e.g. "Ribbon": usage + prompt-cache bar over the composer) | A / V |
| Restart notice | notification one minute before a self-update restart (Dec 8) | A |
| Commands | `/doctor`, `/advisor`, `/insights`, `/recap`, `/rewind`, `/skill-doctor`, `/output-style` | V |
| Artifacts as apps | install an artifact as a Mac/Windows app (beta, Nov 24/Dec 1) | A |
| VS Code "New Look" | redesigned chat panel + sessions list, `claudeCode.newLook`, ext ≥ 2.1.333, default for new installs ≥ 2.1.339 (Dec 7). **This PC has 2.1.314** — our redesign (`pcg-rf8`) was modeled on the old look | A |

Out of scope for us (cloud/org/product lines, not a CLI front-end): Design/Slides/Sheets/
Whiteboards/Claude Data, Explore, interactive connectors, Meetings, Science, CMEK, tags with cost
codes, Dispatch, computer use, org settings, model router admin.

## 2. Against our app (web 1.16.0 / terminal 0.16.0)

Ours "has" means shipped and gated (see `CLAUDE.md` Verification). "Partial" names what is missing.

| Reference | Ours | Gap |
|---|---|---|
| Split view | terminal: 1–6 pane grid, dividers, pane keys (`test_split.py`) | none of substance; Alt-click-to-split is a nicety |
| Context card | ◔ ring + context/usage panel in `bar.js` | partial: not a standing card; no "what fills it" breakdown by memory/skills/MCP beyond our categories — check |
| Outputs card | changes panel (P8), turn-end change card | partial: files only from edits; no "outputs" list per conversation |
| Environment card | folder chip / servers (SSH) as tabs, accounts | partial: scattered across sidebar, bar and «سرورها»; no single card |
| Session rail as a whole | none | **gap** — the reference's organising idea |
| Side chats `/btw` | `/btw` side answer in a panel (`commands.js`) | partial: not saved, not reopenable |
| Background tasks | tasks panel with Running / Finished (CLAUDE-AI-PARITY P3) | close; no "minimise into rail" |
| Nested / master session | none | **gap**; feasible only on top of our multi-tab server (one CLI per tab) |
| Sidebar sections | project list + full-text search, rename | **gap** (sections, drag, sort) |
| Picker row under the box | bar under the box already (model, mode, effort, ◔) | done — ours already matches the Dec 4 shape |
| Approval Ctrl+Enter / Esc | `test_keys.py` Confirmation context: Esc semantics, digits | **check**: we still bind digits/Enter like the CLI; decide CLI parity vs desktop parity |
| Undo clear | `/clear` = fresh conversation | gap (cheap: keep the old session id for one undo) |
| Prompt recall ↑ / Ctrl+↑ | history search, ↑ in composer (keys v2) | check against the desktop semantics |
| Shortcuts page Ctrl+/ | `/keybindings`, `?` help | partial: list exists, no rebinding UI, no Enter-newline option |
| Restart / needs-input notices | bell + panel, taskbar flash (P5, probe_flash) | close; status word «منتظر شما» — check wording |
| Stop ends background work | interrupt control request | check: does our stop also stop running subagents/background tasks? |
| Theme via Mods | design scale, two editions | out of scope unless the colleague asks |
| Voice dictation | none | gap; Persian dictation quality unknown — measure before promising |
| Global summon hotkey | none | gap; needs a Windows-side hook outside the Edge window |
| Remote control from phone | Linux/SSH mode, app lock | different shape; out of scope for now |

## 3. Proposed next stage (ordered; each needs the user's yes before a spec)

Done 2026-12-17: Claude Desktop 19.9903.1 installed and walked (§0); VS Code extension updated
2.1.314 → 2.1.351 with `claudeCode.newLook: true` (not yet looked at).

0. **One live turn in the Desktop Code tab** — tried 2026-12-17, stopped by the five-hour wall
   (§0). Re-run after the reset: open the "No folder" session "Create a file named hello.txt…"
   and press *Try again* (auto-continue was switched off so it does not run unattended). Still to
   see: tool rows, the permission card, the working line, Background tasks.
1. **The two right panels** (terminal edition first). *Activity* = Environment (folder, server,
   account) · Outputs (files the conversation wrote) · Changes; *side panel* = tabs for Changes,
   Files, Side chat, Background tasks. Mostly a re-home of what we already have (changes panel,
   tasks panel, `/btw`, ◔), one toggle key each.
2. **Sidebar as the session manager**: sections (new / move / drag), group-by and sort-by, pin,
   mark unread, a "…" menu with one-letter keys, "Next waiting" (Ctrl+Shift+J) — a non-technical
   user with several conversations needs "which one is waiting for me" more than anything else.
3. **Saved side chats**: `/btw` kept per conversation, reopenable, deletable.
4. **Transcript view setting**: Normal / Focus / Thinking / Verbose (we have Focus via `focus.js`
   and Ctrl+O; make it one setting with a default), and transcript width.
5. **Shortcuts page**: searchable list with Persian labels, "changed" filter, rebinding later;
   Enter-starts-a-new-line toggle. Our key table (`wiki/tui-keys.md`) is the CLI's — decide per
   chord whether the colleague's window follows the CLI or the Desktop app (approval: digits vs
   Ctrl+Enter / Esc).
6. **Small parity**: Ctrl+K palette, Ctrl+Shift+T reopen closed, Ctrl+1…9 jump, Undo clear,
   granular notification switches, Stop ends background work.
7. **Projects / coordinator + threads, nested sessions**: research spike only — what the CLI
   exposes before any UI.

Not to copy: English-only chrome, the diff view's broken Persian, cloud-only parts (Projects in the
cloud, Scheduled in the cloud, artifacts, Design).

## Sources

- https://claude.com/changelog (pages 1–6, Nov 10 – Dec 16 2026)
- https://claude.com/docs/cowork/changelog (Desktop release notes, v4.23118 – v19.28495)
- https://claude.com/changelog/vs-code-new-look
- https://moderncreator.app/2026-10-28-jay-e-robonuggets-anthropic-just-shipped-claude-2-0-11-desktop-app-updates
- https://iblnews.org/story/anthropic-released-claude-2-0-as-a-completely-restructured-desktop-app
- https://go9x.com/blog/what-is-claude-2-0
- https://pumpun.com/claude-2-0-cowork-nube/
