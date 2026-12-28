/* Persian UI labels. Flat key -> string, no i18n framework (plan §B-8).
   Digits stay Latin wherever they abut a technical value (spec rule 5).

   The modules read window.STRINGS, aliased at the bottom of this file. That
   alias IS the i18n seam: a second language is one more strings.<lang>.js and
   one swapped <script> tag in index.html — no module changes. No English file
   ships until someone asks for one. */
window.FA = {
  /* Product name. «کلاد» is the transliteration used everywhere in the UI —
     never «کلود», and never Anthropic's mark: this is an independent front-end
     (REWORK-PLAN.md "Two judgment calls", option b). */
  appName: "کلاد فارسی",

  stopped: "متوقف شد",
  // The five-hour usage wall (render.js resumeRow, server.py AUTO_RESUME_*).
  usageWall: "به سقف مصرف رسیدید.",
  autoResumeArmed: "ساعت {t} سقف آزاد می‌شود و کار خودش ادامه پیدا می‌کند.",
  autoResumeCancel: "ادامه نده",
  autoResumeFired: "سقف مصرف آزاد شد؛ کار ادامه پیدا کرد.",
  autoResumeCancelled: "ادامهٔ خودکار لغو شد. بعد از آزاد شدن سقف، خودتان پیامی بفرستید.",
  autoResumeStale: "سقف مصرف آزاد شده، ولی رایانه در این مدت خواب بود و کار خودش ادامه پیدا نکرد.",
  autoResumeNow: "ادامه بده",
  hbNotice: "برای این‌که بدانیم چند نفر از برنامه استفاده می‌کنند، برنامه روزی یک بار یک شمارهٔ تصادفی و شمارهٔ نسخه را می‌فرستد. نه نام، نه حساب، نه گفتگو و نه فایلی فرستاده می‌شود.",
  hbOk: "باشه",
  hbOff: "نفرست",
  // The app's own update (js/update.js).
  upTitle: "نسخهٔ {v} آمادهٔ نصب است",
  upHint: "با زدن «نصب کن»، برنامه خودش دانلود می‌کند، یک بار بسته و باز می‌شود و گفتگوهایتان برمی‌گردند.",
  upNeedsSetup: "این نسخه را باید مثل بار اول، با فایل نصب، نصب کنید. راهنمایش در صفحهٔ دانلود است.",
  upInstall: "نصب کن",
  upLater: "بعداً",
  upNotes: "تازه‌ها",
  upOpenPage: "صفحهٔ دانلود",
  upDownloading: "نسخهٔ تازه دانلود می‌شود ({n}٪)",
  upWaiting: "نسخهٔ تازه آماده است",
  upWaitingHint: "کلاد هنوز در یکی از گفتگوها کار می‌کند. وقتی کارش تمام شد، نصب خودش شروع می‌شود.",
  upCancel: "فعلاً نصب نکن",
  upRestarting: "نسخهٔ تازه نصب می‌شود",
  upRestartingHint: "این پنجره را نبندید. چند ثانیهٔ دیگر خودش تازه می‌شود.",
  upDone: "برنامه به نسخهٔ {v} به‌روز شد",
  upOk: "باشه",
  upRetry: "دوباره امتحان کن",
  upFailedTitle: "نسخهٔ تازه نصب نشد",
  upRolledBack: "برنامهٔ تازه باز نشد و نسخهٔ {v} سر جایش برگشت. گفتگوها و تنظیمات دست‌نخورده‌اند.",
  upErrors: {
    download: "دانلود کامل نشد. اینترنت را بررسی کنید. نسخهٔ فعلی دست‌نخورده است.",
    package: "فایل دانلودشده سالم نبود. نسخهٔ فعلی دست‌نخورده است.",
    start: "نصب شروع نشد. نسخهٔ فعلی دست‌نخورده است.",
  },
  upLost: "برنامه دوباره باز نشد",
  upLostHint: "این پنجره را ببندید و «کلاد فارسی» را از دسکتاپ باز کنید.",
  setUpdate: "به‌روزرسانی",
  setUpdateWhat: "نسخهٔ تازه",
  updateSwitch: "نسخهٔ تازه را خودش پیدا کند و خبر بدهد. نصب همیشه با اجازهٔ شماست",
  upCheckNow: "الان بررسی کن",
  upChecking: "در حال بررسی…",
  upCheckFailed: "بررسی نشد. اینترنت را بررسی کنید و دوباره بزنید.",
  upFound: "نسخهٔ {v} آماده است",
  upNewest: "نسخهٔ {v} تازه‌ترین نسخه است",
  upCurrent: "نسخهٔ فعلی: {v}",
  // The goal card (js/goal.js) and its row in the «+» menu.
  goalTitle: "هدف",
  goalFirst: "کلاد تا رسیدن به این هدف خودش ادامه می‌دهد.",
  goalChecks: "{n} بار بررسی شد. آنچه مانده:",
  goalStop: "توقف هدف",
  goalMet: "به هدف رسید",
  goalMetNote: "بعد از {n} بار بررسی",
  goalOk: "باشه",
  barGoal: "تعیین هدف: تا رسیدن به آن ادامه بدهد",
  // The guess at the next message (js/composer.js).
  suggestTake: "نوشتن این پیشنهاد در کادر",
  setSuggest: "پیشنهاد پیام بعدی",
  suggestSwitch: "بعد از پاسخ، پیام بعدی را کم‌رنگ در کادر پیشنهاد بدهد (Tab آن را می‌نویسد)",
  setSuggestHint: "هر پیشنهاد کمی از سهم مصرف شما کم می‌کند. تغییر این گزینه از گفتگوی بعدی کامل اثر می‌کند.",
  // «مرور»: a turn's edits one at a time (js/marks.js openReview).
  reviewStart: "مرور",
  reviewStartTitle: "مرور تغییرها، یکی‌یکی",
  reviewPrev: "قبلی",
  reviewNext: "بعدی",
  reviewCount: "{i} از {n}",
  // A changed picture, before and after (js/changes.js).
  cmpBefore: "قبل",
  cmpAfter: "بعد",
  cmpNew: "تصویر تازه",
  cmpDeleted: "این تصویر پاک شده است",
  cmpSlider: "مقایسهٔ قبل و بعد",
  cmpValue: "{n} درصد از تصویر قبلی پیداست",
  cmpFailed: "این تصویر باز نشد",
  // Recording mode (js/broadcast.js).
  setBroadcast: "حالت ضبط",
  broadcastSwitch: "ایمیل، کلید، رمز، آی‌پی، شمارهٔ موبایل و نام کاربری ویندوز روی صفحه پوشانده شود",
  setBroadcastHint: "برای ضبط یا اشتراک صفحه. متن گفتگو عوض نمی‌شود. نام آدم‌ها و چیزهایی را که الگوی مشخصی ندارند نمی‌شناسد؛ قبل از انتشار، ویدئو را خودتان هم نگاه کنید.",
  setPrivacy: "حریم خصوصی",
  setPrivacyWhat: "آمار استفاده",
  hbSwitch: "روزی یک بار یک شمارهٔ تصادفی و شمارهٔ نسخه فرستاده شود تا معلوم شود چند نفر از برنامه استفاده می‌کنند",
  autoResumeOff: "به سقف مصرف رسیدید؛ ساعت {t} آزاد می‌شود. ادامهٔ خودکار در تنظیمات خاموش است، پس کار خودش ادامه پیدا نمی‌کند.",
  autoResumeArm: "بعد از آزاد شدن ادامه بده",
  autoResumeSwitched: "کار با حساب {a} ادامه پیدا کرد.",
  removeAttachment: "حذف",

  thinking: "فکر",

  /* The working line, after claude.ai/code's
     «3m 51s · 117.6k tokens · 1 running task · Almost done thinking…»: what
     it is doing, and the chip for the background helpers still going. */
  pulseStart: "در حال کار…",
  pulseTasks: "{n} کار در حال اجرا",
  pulsePhases: {
    thinking: "در حال فکر کردن…",
    writing: "در حال نوشتن…",
    tools: "در حال اجرای ابزار…",
    waiting: "منتظر اجازهٔ شما…",
  },
  /* The working line while ONE tool runs: present tense, and the call's own
     target follows it (js/render.js toolLine). A tool with no entry falls back
     to pulsePhases.tools; `mcp` is every `mcp__server__tool`. */
  pulseTools: {
    Bash: "در حال اجرای فرمان",
    BashOutput: "در حال خواندن خروجی فرمان",
    Read: "در حال خواندن",
    Write: "در حال نوشتن فایل",
    Edit: "در حال ویرایش",
    MultiEdit: "در حال ویرایش",
    NotebookEdit: "در حال ویرایش",
    Glob: "در حال جست‌وجوی فایل",
    Grep: "در حال جست‌وجو در متن",
    WebFetch: "در حال دریافت از وب",
    WebSearch: "در حال جست‌وجوی وب",
    Task: "در حال اجرای عامل",
    Agent: "در حال اجرای عامل",
    Skill: "در حال استفاده از مهارت",
    mcp: "در حال استفاده از MCP",
  },
  pulseTokens: "↓ {n} توکن",
  thousands: "{n} هزار",
  elapsedMinSec: "{m} دقیقه و {s} ثانیه",
  /* A settled turn's steps, folded under one line above its answer
     (js/render.js foldTurn). {t} is fmtDuration's text; with no timestamps the
     line counts the rows instead. */
  foldWorked: "{t} کار کرد",
  foldSteps: "{n} مرحلهٔ کار",
  foldTitle: "نمایش مراحل کار",
  /* The TUI's own «esc to interrupt». The working
     line's tooltip since CLAUDE-AI-PARITY.md P2: the site prints no such
     suffix, and 2.1.284's normal spinner does not either. */
  spinnerInterrupt: "Esc برای توقف",

  tool: "ابزار",
  todos: "کارها",
  rawEvent: "رویداد ناشناخته",
  diffTruncated: "{n} خط دیگر نشان داده نشد",

  /* The `⎿` branch under a tool row. The TUI writes «+N lines (ctrl+o to
     expand)» there because it shows the first few lines and hides the rest;
     v2 shows none of them until ctrl+o, so the count is the whole output and
     the «+» would be a lie about what is already on screen
    */
  toolResultLines: "{n} سطر",
  expandHint: "(ctrl+o برای باز کردن)",

  /* The CLI compacted the conversation to make room. Its own banner string is
     «Conversation compacted»; the numbers come from compact_metadata
    */
  compacted: "گفتگو فشرده شد",
  compactedTokens: "{before} ← {after} توکن",

  /* A long paste is parked as one chip instead of filling the box, exactly as
     the TUI does it. `{n}` is the paste's number, `{lines}` the newline count
     the CLI's own `cue()` writes (measured: 800 characters or more than two
     newlines is what triggers it). */
  pastePlaceholder: "[متن چسبانده‌شده #{n} +{lines} سطر]",
  pastePlaceholderShort: "[متن چسبانده‌شده #{n}]",
  pasteDrop: "حذف متن چسبانده‌شده",

  /* `!` bash mode. The command runs in the project folder and
     its output goes into the conversation with the next message — the same
     thing the TUI does with it, so the row says what ran and what came back
     and nothing else. */
  shellExit: "کد خروج {n}",
  shellNoOutput: "بدون خروجی",
  shellFailed: "اجرای دستور ناموفق بود",

  /* Ctrl+R, the history search. The box holds what is being searched for; this
     row shows the match that would land in it. */
  searchLabel: "جست‌وجو در تاریخچه",
  searchNone: "چیزی پیدا نشد",
  searchHint: "Ctrl+R بعدی · Tab گذاشتن در جعبه · Enter فرستادن",

  /* Ctrl+G. The draft goes to a file, Windows opens it with whatever the user
     has chosen for .md, and the window waits for the save. */
  editorWaiting: "در ویرایشگر بیرونی باز است؛ ذخیره کنید تا برگردد",
  editorFailed: "باز کردن ویرایشگر ناموفق بود",

  /* No file matched the `@` query. The CLI's index warms up on demand, so the
     first ask right after a session opens can legitimately answer nothing. */
  fileNone: "فایلی پیدا نشد",

  /* The `?` sheet: every key the window binds, in the TUI's own order of
     importance. One list, two readers — js/composer.js dispatches from it. */
  keysTitle: "کلیدها",
  keysClose: "بستن",
  /* The TUI's own footer under the same table is «esc to close · esc again
     quits». Only the first half survives here: a window is closed from its
     close button, so «خروج دوباره» would name a key that does nothing
    */
  keysEscHint: "Esc برای بستن",
  keySend: "فرستادن پیام",
  keyNewline: "سطر تازه",
  keyStop: "توقف نوبت در حال اجرا",
  keyHistory: "پیام‌های پیشین همین پروژه",
  keySearch: "جست‌وجو در تاریخچه",
  keySlash: "فهرست دستورها",
  keyFiles: "نام بردن از یک فایل",
  keyBash: "اجرای دستور در پوشهٔ پروژه",
  keyEditor: "ویرایش پیش‌نویس در ویرایشگر بیرونی",
  keyClear: "خالی کردن جعبهٔ نوشتن",
  keyExpand: "باز کردن نتیجه‌های ابزار",
  keyTodos: "باز و بستهٔ فهرست کارها",
  keyThinking: "نمایش «در حال فکر کردن»",
  keyModel: "انتخاب مدل",
  keyPosture: "چرخش سطح اجازه",
  keyZwnj: "نیم‌فاصله",
  keyPaste: "چسباندن تصویر",
  keyQueue: "فرستادن به صف",
  keySheet: "همین فهرست",
  keyDialogPick: "انتخاب گزینه در گفت‌وگوی اجازه",

  /* What each CLI tool is called in the transcript. The audience is
     non-technical: «Edit» means nothing to them, «ویرایش شد» does. A tool that
     is not listed falls back to its own name rather than to a wrong guess —
     the CLI's tool set changes between versions. */
  toolVerbs: {
    Read: "خوانده شد",
    Write: "نوشته شد",
    Edit: "ویرایش شد",
    MultiEdit: "ویرایش شد",
    NotebookEdit: "ویرایش شد",
    Bash: "اجرا شد",
    BashOutput: "خروجی فرمان",
    KillShell: "توقف فرمان",
    Glob: "جست‌وجوی فایل",
    Grep: "جست‌وجو در متن",
    WebFetch: "دریافت از وب",
    WebSearch: "جست‌وجوی وب",
    Task: "کار فرعی",
    Skill: "مهارت",
    AskUserQuestion: "پرسش",
    ExitPlanMode: "طرح کار",
    // `Agent` dispatches a helper that keeps working in the background. The row
    // is normally named by the model's own description of the work; this is the
    // fallback for a launch that arrived without one.
    Agent: "عامل پس‌زمینه",
  },

  /* A run of steps is ONE line, in the site's own
     vocabulary (wiki/claude-ai-code-reference.md §"Tool line vocabulary"):
     one part per kind in order of first use, past tense, one file named and
     several counted, «(N failed)» when a step failed. */
  actShellOne: "یک فرمان اجرا شد",
  actShellMany: "{n} فرمان اجرا شد",
  actReadOne: "{name} خوانده شد",
  actReadMany: "{n} فایل خوانده شد",
  actEditOne: "{name} ویرایش شد",
  actEditMany: "{n} فایل ویرایش شد",
  actWriteOne: "{name} ساخته شد",
  actWriteMany: "{n} فایل ساخته شد",
  actSearchOne: "یک جست‌وجو انجام شد",
  actSearchMany: "{n} جست‌وجو انجام شد",
  actFetchOne: "یک صفحهٔ وب خوانده شد",
  actFetchMany: "{n} صفحهٔ وب خوانده شد",
  actWebSearchOne: "در وب جست‌وجو شد",
  actWebSearchMany: "{n} جست‌وجو در وب انجام شد",
  actAgentOne: "یک عامل اجرا شد",
  actAgentMany: "{n} عامل اجرا شد",
  actBgDoneOne: "یک کار پس‌زمینه تمام شد",
  actBgDoneMany: "{n} کار پس‌زمینه تمام شد",
  actOtherOne: "از یک ابزار استفاده شد",
  actOtherMany: "از {n} ابزار استفاده شد",
  actThought: "فکر کرد",
  actJoin: "، ",
  actFailed: "({n} ناموفق)",

  /* A polling loop wrote the same sentence and made the same call eight times;
     the transcript keeps one of them and says how many there were. Persian
     digits — this is prose chrome, not a technical value (spec rule 5). */
  cycleRepeat: "{n} بار",
  /* §D11 / pcg-lw0: a long message of yours folds to ~15 lines (marks.js foldLong). */
  foldMore: "بیشتر",
  foldLess: "کمتر",
  /* §D11.3: a long history draws its last part; this brings back the rest. */
  historyEarlier: "نمایش پیام‌های قبلی ({n})",
  /* §D13: the app zoom readout, only when the window zooms itself. */
  sideZoom: "بزرگ‌نمایی {n}٪",
  /* The Changes panel: what git sees different in
     this pane's folder. */
  paneChanges: "تغییرات این پوشه",
  slChanges: "{n} فایل تغییر کرد",
  chBack: "→ گفتگو",
  chTitle: "تغییرات",
  chTitleCount: "تغییرات · {n} فایل",
  chRefresh: "تازه‌سازی",
  chLoading: "در حال خواندن…",
  chNone: "تغییری نیست",
  chNoRepo: "این پوشه مخزن گیت نیست",
  chNoGit: "گیت روی این رایانه نصب نیست",
  chTooLarge: "برای نمایش بزرگ است ({n} خط)",
  chFailed: "خوانده نشد",
  chMine: "تغییرات این گفتگو",
  chOther: "تغییرات دیگر در این پوشه",
  chAll: "تغییرات این پوشه",
  /* The Activity panel (js/activity.js): the window's column about the
     focused pane. */
  actTitle: "فعالیت",
  actClose: "بستن پنل فعالیت",
  actEnv: "محیط کار",
  actNoConversation: "گفتگویی در این قاب باز نیست.",
  actFolder: "پوشه",
  actNoFolder: "هنوز پوشه‌ای ندارد",
  actBranch: "شاخه",
  actOutputs: "فایل‌هایی که این گفتگو نوشت",
  actNoOutputs: "این گفتگو هنوز فایلی ننوشته است.",
  actOpenChanges: "نمایش در پنل تغییرات",
  actChanges: "تغییرات پوشه",
  actChangedFiles: "{n} فایل تغییر کرده",
  /* The sidebar as a session manager (js/chrome.js, CLAUDE-2-REFERENCE.md §3
     item 2): pinned conversations, the person's own sections, the view menu. */
  menuBack: "بازگشت",
  pinnedSessions: "گفتگوهای سنجاق‌شده",
  allSessions: "همهٔ گفتگوها",
  sectionEmpty: "گفتگویی را اینجا بکشید، یا از منوی آن «انتقال به بخش» را بزنید.",
  renameSection: "تغییر نام بخش",
  sectionNamePlaceholder: "نام بخش، سپس Enter",
  sectionUp: "بالاتر",
  sectionDown: "پایین‌تر",
  removeSection: "حذف بخش (گفتگوها می‌مانند)",
  sidebarView: "چیدمان فهرست",
  groupByTitle: "گروه‌بندی",
  groupByFolder: "بر اساس پوشه",
  groupByNone: "بدون گروه",
  sortByTitle: "ترتیب",
  sortRecent: "آخرین فعالیت",
  sortName: "نام",
  newSection: "بخش تازه",
  sidebarReset: "برگشت به حالت پیش‌فرض",
  sessionUnread: "خوانده‌نشده",
  pinSession: "سنجاق کردن",
  unpinSession: "برداشتن سنجاق",
  markSessionUnread: "علامت خوانده‌نشده",
  markSessionRead: "علامت خوانده‌شده",
  moveToSection: "انتقال به بخش",
  removeFromSection: "بیرون آوردن از بخش",
  newSectionFor: "یا یک بخش تازه:",
  /* Undo clear (js/chrome.js newChatHere). */
  clearDone: "گفتگوی تازه باز شد؛ گفتگوی قبلی هنوز باز است.",
  undoClear: "برگرداندن",
  /* The side panel (js/sidepanel.js). */
  spTitle: "پنل کناری",
  spClose: "بستن پنل کناری",
  spTabs: {
    changes: "تغییرات",
    outputs: "خروجی‌ها",
    side: "فرعی",
    tasks: "پس‌زمینه",
  },
  spAskPlaceholder: "پرسش فرعی دربارهٔ این گفتگو؛ گفتگوی اصلی دست نمی‌خورد",
  spFollowUp: "پرسش بعدی در همین گفتگوی فرعی",
  spAsk: "بپرس",
  /* «خروجی‌ها»: the files this conversation wrote, previewed (sidepanel.js). */
  spNoChat: "گفتگویی روی صفحه نیست.",
  outEmpty: "این گفتگو هنوز فایلی ننوشته است.",
  outGone: "دیگر وجود ندارد",
  outBack: "همهٔ خروجی‌ها",
  outFailed: "این فایل باز نشد.",
  outNoPreview: "برای این نوع فایل پیش‌نمایشی نیست.",
  spNoSessionYet: "این گفتگو هنوز شروع نشده است؛ پس از اولین پیام می‌شود دربارهٔ آن پرسید.",
  spSaved: "گفتگوهای فرعی ذخیره‌شده",
  spNone: "هنوز گفتگوی فرعی‌ای ندارد.",
  spBack: "همهٔ گفتگوهای فرعی",
  spUntitled: "گفتگوی فرعی",
  spDelete: "حذف این گفتگوی فرعی",
  spThinking: "در حال پاسخ…",
  spToMain: "به گفتگوی اصلی",
  spToMainHint: "پاسخ در جعبهٔ پیام گفتگوی اصلی گذاشته می‌شود تا خودتان بفرستید",
  spSentToMain: "در جعبهٔ پیام گذاشته شد",
  spCopy: "رونوشت",
  spCopied: "رونوشت شد",
  /* Ctrl+K (js/quickopen.js). */
  qoTitle: "جست‌وجو یا شروع",
  qoPlaceholder: "نام گفتگو، پروژه یا کار را بنویسید",
  qoNone: "چیزی پیدا نشد.",
  qoNew: "گفتگوی تازه",
  qoNextWaiting: "رفتن به گفتگوی منتظر شما",
  qoSettings: "تنظیمات",
  qoShortcuts: "میان‌برهای صفحه‌کلید",
  qoActivity: "پنل فعالیت",
  qoSidePanel: "پنل کناری",
  /* The settings page (js/settingspage.js). */
  settingsTitle: "تنظیمات",
  /* The Claude Desktop look (desktop.css, js/look.js). */
  setLook: "ظاهر",
  looks: {
    desktop: "مثل Claude Desktop",
    classic: "ظاهر قبلی",
  },
  setLookHint: "ظاهر قبلی همان چیدمان کارتی نسخه‌های پیش است؛ کارها و کلیدها در هر دو یکی است.",
  homeGreet: "امروز روی چه کار کنیم؟",
  homeAsk: "کاری بخواهید یا سؤالی بپرسید",
  homeSend: "شروع گفتگو",
  homeMore: "گزینه‌های بیشتر…",
  homeFolderPick: "انتخاب پوشه",
  homeFolderTitle: "پوشه‌ای که گفتگوی تازه در آن کار می‌کند؛ برای عوض کردن کلیک کنید.",
  settingsClose: "بستن (Esc)",
  setView: "نمایش گفتگو",
  setViewMode: "حالت پیش‌فرض",
  setViewModeHint: "کارت‌ها در این حالت باز یا بسته می‌رسند؛ Ctrl+O و Alt+T هنوز هر وقت بخواهید بازشان می‌کنند.",
  viewModes: {
    normal: "معمولی",
    focus: "متمرکز",
    thinking: "با فکر",
    verbose: "همه‌چیز باز",
  },
  setWidth: "پهنای ستون",
  widths: {
    narrow: "باریک",
    medium: "متوسط",
    wide: "پهن",
    full: "تمام عرض",
  },
  setSidebar: "فهرست گفتگوها",
  setKeyboard: "صفحه‌کلید",
  setEnter: "کلید Enter",
  enterSends: "پیام را می‌فرستد",
  enterNewline: "خط تازه می‌سازد",
  setEnterHint: "در حالت «خط تازه»، پیام با Ctrl+Enter فرستاده می‌شود و با Ctrl+Shift+Enter برای بعد نگه داشته می‌شود.",
  setNotify: "اعلان‌ها",
  setNotifyWhat: "خبر بده وقتی",
  notifyDone: "کار یک گفتگو تمام شد",
  notifyNeeds: "گفتگویی اجازه یا پاسخ شما را می‌خواهد",
  notifyFailed: "کار یک گفتگو با خطا تمام شد",
  notifyFlash: "دکمهٔ برنامه در نوار وظیفه چشمک بزند",
  setStop: "توقف",
  setStopWhat: "دکمهٔ توقف",
  stopBackground: "کارهای پس‌زمینهٔ همان گفتگو را هم متوقف کند",
  setWall: "سقف مصرف",
  setWallWhat: "وقتی به سقف پنج‌ساعته می‌رسد",
  wallAutoContinue: "بعد از آزاد شدن سقف، کار را خودش ادامه دهد",
  setShortcuts: "میان‌برهای صفحه‌کلید",
  /* The settings page's categories (settingspage.js CATS), and the rows of
     «حساب و دسترسی» that open the accounts, servers and lock sheets. */
  setCats: {
    general: "عمومی",
    look: "ظاهر",
    notify: "اعلان‌ها",
    keys: "میان‌برها",
    access: "حساب و دسترسی",
  },
  setOpenAccounts: "حساب‌ها",
  setOpenAccountsHint: "حساب کلادی که با آن کار می‌کنید، ورود با حساب دیگر یا خروج",
  setOpenServers: "سرورها",
  setOpenServersHint: "کار کردن کلاد روی یک سرور لینوکسی، در حالی که پنجره روی همین رایانه است",
  setOpenLock: "قفل",
  setOpenLockHint: "رمز روی گفتگوهای این رایانه، وقتی از پشت آن بلند می‌شوید",
  keysSearch: "جست‌وجو در میان‌برها",
  keysNoMatch: "میان‌بری با این عبارت نیست.",
  keysList: {
    general: "عمومی",
    panes: "قاب‌ها",
    composer: "جعبهٔ پیام",
    conversation: "گفتگو",
    approval: "تأیید و پرسش",
    menus: "منوها",
    palette: "جست‌وجو یا شروع گفتگو",
    shortcuts: "همین فهرست میان‌برها",
    settings: "تنظیمات",
    newSession: "صفحهٔ گفتگوی تازه",
    nextWaiting: "رفتن به گفتگوی بعدی که منتظر شماست",
    jumpN: "رفتن به گفتگوی بازِ شمارهٔ ۱ تا ۹",
    reopen: "باز کردن دوبارهٔ آخرین گفتگوی بسته‌شده",
    bell: "نمای اولویت در نوار کناری",
    activity: "پنل فعالیت",
    sidePanel: "پنل کناری: تغییرات، گفتگوهای فرعی، کارهای پس‌زمینه",
    zoom: "بزرگ‌تر، کوچک‌تر، اندازهٔ اصلی",
    focusN: "رفتن به قاب شمارهٔ ۱ تا ۴",
    nearest: "نزدیک‌ترین قاب در آن جهت",
    nextPane: "قاب بعدی و قبلی",
    zoomPane: "تمام‌صفحه کردن قاب و برگرداندن",
    equalize: "هم‌اندازه کردن قاب‌ها",
    send: "فرستادن پیام (یا خط تازه، اگر در تنظیمات عوض شده باشد)",
    newline: "خط تازه",
    sendLater: "وسط کار: نگه داشتن پیام تا پایان نوبت",
    zwnj: "نیم‌فاصله",
    history: "پیام‌های قبلی",
    historySearch: "جست‌وجو در پیام‌های قبلی",
    clearInput: "پاک کردن جعبهٔ پیام",
    editor: "نوشتن پیام در ویرایشگر بیرونی",
    slash: "فرمان‌ها",
    mention: "نام بردن از یک فایل",
    shell: "اجرای یک فرمان در پوشه",
    help: "راهنمای کلیدها",
    stop: "توقف کار",
    mode: "عوض کردن حالت اجازه",
    model: "انتخاب مدل",
    expand: "باز و بسته کردن همهٔ نتیجه‌ها",
    thinking: "باز و بسته کردن «در حال فکر»",
    todos: "باز و بسته کردن فهرست کارها",
    focus: "نمای متمرکز",
    pickN: "انتخاب گزینه با شماره",
    pickRow: "انتخاب گزینهٔ برجسته",
    deny: "رد کردن",
    approveNote: "تأیید و نگه داشتن یادداشت",
    rowKeys: "در منوی یک گفتگو: سنجاق، خوانده‌نشده، تغییر نام، رونوشت شناسه، انتقال به بخش",
    menuWalk: "حرکت بین ردیف‌های منو",
  },
  chStatus: {
    M: "تغییر کرده",
    A: "افزوده شده",
    D: "حذف شده",
    R: "نامش عوض شده",
    C: "رونوشت",
    U: "ناسازگاری ادغام",
    "?": "تازه، هنوز در گیت نیست",
  },

  /* Background agents. The CLI dispatches helpers that keep working after the
     turn ends; the strip above the composer is where they live. Nothing here
     names a specific agent — the set is per-machine, exactly like the MCP
     servers and the subagent list. */
  agentRow: "عامل پس‌زمینه",
  agentLaunched: "عامل در پس‌زمینه اجرا شد",
  agentDone: "عامل پس‌زمینه تمام شد",
  agentEnded: "عامل پس‌زمینه پایان یافت",
  agentRunning: "در حال اجرا",
  agentClose: "بستن",
  agentEmpty: "هنوز چیزی از این عامل ثبت نشده است",
  // The strip's lines (agents.js stripLine): a command's sign of life, and
  // the running tasks past the third.
  agLastOutput: "آخرین خروجی {t} پیش",
  agNoOutput: "هنوز خروجی نداده",
  agMore: "+{n} کار دیگر",
  elapsedHourMin: "{h} ساعت و {m} دقیقه",
  /* The Background tasks panel, after claude.ai/code's. */
  tasksTitle: "کارهای پس‌زمینه",
  tasksRunning: "در حال اجرا",
  tasksNone: "کاری در حال اجرا نیست",
  tasksFinished: "پایان‌یافته {n}",
  tasksClear: "پاک کردن فهرست پایان‌یافته‌ها",
  tasksView: "دیدن گزارش",
  tasksStop: "توقف این کار",
  tasksKindAgent: "عامل",
  tasksKindCommand: "فرمان",
  tasksTokens: "{n} توکن",
  tasksToolUses: "{n} بار ابزار",
  tasksNow: {
    Bash: "در حال اجرای فرمان",
    PowerShell: "در حال اجرای فرمان",
    Read: "در حال خواندن فایل",
    Edit: "در حال ویرایش فایل",
    Write: "در حال نوشتن فایل",
    Grep: "در حال جست‌وجو",
    Glob: "در حال جست‌وجو",
    WebFetch: "در حال خواندن وب",
    WebSearch: "در حال جست‌وجوی وب",
    other: "در حال استفاده از ابزار",
  },

  /* The queue. A message sent while Claude is still answering is not delivered
     — it waits in the CLI's own command queue — so the window says «در صف»
     instead of drawing it as a message that has arrived. */
  queuedTag: "در صف",
  queuedCancel: "حذف از صف",
  queuedCopy: "رونوشت متن پیام",
  queuedCopied: "رونوشت شد",
  queuedEdit: "برگرداندن به کادر نوشتن برای ویرایش",
  queuedSendNow: "الان بفرست",
  queuedSendNowTitle: "کار فعلی متوقف می‌شود و پیام‌های صف همین حالا به نوبت اجرا می‌شوند",

  disconnected: "اتصال قطع شد",
  sendFailed: "ارسال ناموفق بود",
  sendFailedRestored: "ارسال نشد — متن به جعبهٔ پیام برگشت",
  // A1: this sentence is the whole refusal. Every reason the file could be
  // turned down — too big, not text, unreadable — is one silent null on the
  // CLI's side, so the rule itself has to be in the message.
  pasteFailed: "این فایل ضمیمه نشد — حجمش باید تا ۵ مگابایت باشد",
  moreActions: "کارهای بیشتر",
  copyCode: "کپی کد",
  copied: "کپی شد",
  elapsedSeconds: "{n} ثانیه",
  elapsedMinutes: "{n} دقیقه",
  cliExited: "پردازش کلاد بسته شد",

  help: "راهنما",
  sessionsEmpty: "هنوز گفتگویی در این پوشه نیست",
  continueSession: "ادامه",
  viewSession: "فقط دیدن، بدون ادامه",
  deleteSession: "حذف",
  renameSession: "تغییر نام",
  copySessionId: "کپی شناسهٔ گفتگو",
  sessionIdCopied: "شناسهٔ گفتگو کپی شد. برای ادامهٔ همین گفتگو در ترمینال:",
  sessionIdCopyFailed: "کپی ممکن نشد. برای ادامهٔ همین گفتگو در ترمینال:",
  searchSessions: "جستجوی گفتگوها",
  searchResults: "نتیجه‌ها",
  searchEmpty: "گفتگویی پیدا نشد",
  searchProjects: "پروژه‌ها",
  searchInText: "در متن گفتگوها",
  confirmDelete: "مطمئنید؟",
  replaying: "نمایش تاریخچه — برای ادامه دکمه «ادامه» را بزنید",
  resumed: "گفتگو از سر گرفته شد",

  newChat: "گفتگوی جدید",
  /* A conversation in a git worktree of its own: the same repository, checked
     out a second time under .claude/worktrees/, so two conversations can edit
     it at once without overwriting each other. «شاخه» is the word for a git
     branch, which is what the CLI actually makes; the audience never has to
     name one, and never sees the path. */
  newChatWorktree: "گفتگوی جدید در شاخهٔ جدا",
  worktreeOf: "این گفتگو در شاخهٔ جدای «{name}» کار می‌کند",
  notGitRepo: "این پوشه مخزن گیت نیست، پس شاخهٔ جدا ندارد",
  projects: "پروژه‌ها",

  /* Concurrent conversations. Each open session is a separate running Claude —
     «نشست» is the same word the statusline already uses for it. `tabFresh` is
     what a conversation is called before it has said anything: it has no title
     yet because the title is made from the first message. */
  openSessions: "گفتگوهای باز",
  // The open row's state in words. Idle has none:
  // silence is the idle state.
  rowState: { running: "در حال کار", waiting: "منتظر شما", error: "خطا" },
  projSessionCount: "{n} گفتگو",
  justNow: "همین حالا",
  tabFresh: "گفتگوی تازه",
  closeSession: "بستن این نشست",
  sessionLive: "این گفتگو باز است",
  /* Per-conversation status, painted on the dot in the tab strip and on the
     matching session row. Four words, one per state: the CLI is answering, a
     dialog is sitting on the person, the last turn failed, or nothing is
     happening. «آماده» rather than «بی‌کار» — the conversation is waiting for
     the user, not idle in the sense of neglected. */
  tabStatus: {
    running: "در حال کار",
    waiting: "منتظر تأیید",
    error: "خطا در آخرین پاسخ",
    idle: "آماده",
  },
  /* The one chip over the open-conversations list. Waiting wins over working:
     it is the one that needs a person. */
  tabsRunning: "{n} در حال کار",
  tabsWaiting: "{n} منتظر تأیید",
  // The count next to a parked conversation's dot: turns that finished while
  // you were reading another one.
  tabUnread: "{n} پاسخ تازه",
  maxTabs: "بیشتر از ۶ گفتگو هم‌زمان باز نمی‌شود؛ اول یکی را ببندید",
  permOtherSession: "این درخواست از گفتگوی دیگری است:",
  // The composer's placeholder while no conversation is open at all: there is
  // nothing to send to, so the box says what to do instead of failing a send.
  composerBlank: "برای شروع، گفتگویی باز کنید",
  // The prompt's placeholder by state: the only key
  // hint left under the prompt is the one a Persian writer needs every line.
  phIdle: "پیام خود را بنویسید — نیم‌فاصله: Shift+Space",
  phBusy: "در حال کار — Esc برای توقف",
  /* The button at the end of the box, after claude.ai/code's
     «Send» / «Queue for later»: mid-turn a message either goes now, into the
     running turn, or waits here until that turn is over. */
  sendNow: "بفرست",
  sendLater: "بعداً بفرست",
  stopTurn: "توقف (Esc)",
  laterTag: "بعد از این نوبت",
  laterBack: "برگرداندن به کادر نوشتن",
  // The pane header and its menu (§D5).
  paneMenu: "کارهای این قاب",
  paneZoom: "تمام‌صفحه",
  paneUnzoom: "خروج از تمام‌صفحه",
  paneZoomV: "تمام‌قد",
  paneUnzoomV: "خروج از تمام‌قد",
  paneClose: "بستن گفتگو",
  paneModel: "مدل: {name}",
  paneEffort: "میزان تفکر…",
  paneStyle: "لحن پاسخ…",
  panePosture: "سطح اجازه…",
  paneCost: "هزینهٔ این گفتگو: {cost}",
  paneBranch: "شاخهٔ تازه از این گفتگو",
  paneCloseChat: "بستن گفتگو",
  paneActivity: "پنل فعالیت (Alt+A)",
  paneActivityHide: "بستن پنل فعالیت",
  paneSide: "پنل کناری (Alt+.)",
  paneSideHide: "بستن پنل کناری",
  paneSideChat: "گفتگوی فرعی",
  // Empty states (§D5): a pane with nothing in it, and a window with nothing open.
  paneEmpty: "این قاب خالی است.",
  paneEmptyBtn: "باز کردن گفتگو اینجا",
  homeLine: "یک گفتگو را از فهرست کنار باز کنید، یا گفتگویی تازه بسازید.",
  homeBtn: "گفتگوی تازه",

  removeProject: "حذف پروژه و گفتگوهایش",
  projectOpenNote: "این پروژه باز است؛ برای حذفش اول پروژه‌ی دیگری را باز کنید",
  archiveProject: "بایگانی",
  unarchiveProject: "خروج از بایگانی",
  // Renames the LABEL, never the folder on disk — «نمایشی» would be noise for
  // this audience, so the tooltip keeps showing the real path instead.
  renameProject: "تغییر نام",
  pinProject: "سنجاق به بالای فهرست",
  unpinProject: "برداشتن سنجاق",
  pinnedProject: "سنجاق‌شده",
  // «پوشه», not «فایل‌اکسپلورر»: the audience knows what a folder is and the
  // server opens it through the shell, so the file manager is whatever theirs is.
  openInExplorer: "باز کردن پوشه پروژه",
  archiveSection: "بایگانی",
  chooseProject: "انتخاب پروژه",
  /* The empty state is the TUI's welcome box now: the greeting,
     its four action cards and their strings are gone. What the terminal
     prints is its own name, its version, the folder, and the three hints it
     keeps under an empty prompt. */
  welcomeTitle: "خوش آمدید به کلاد فارسی",
  welcomeCwd: "پوشه:",
  welcomeNoProject: "هنوز پروژه‌ای باز نیست",
  welTipCommands: "برای فرمان‌ها",
  welTipMention: "برای اشاره به یک فایل",
  welTipKeys: "برای دیدن کلیدها",

  previewEmpty: "متنی برای پیش‌نمایش نیست",

  permTitle: "درخواست اجازه",
  permBody: "کلاد می‌خواهد این ابزار را اجرا کند:",
  permAllow: "اجازه بده",
  permDeny: "رد کن",
  permRemember: "تا پایان این نشست برای این ابزار دوباره نپرس",
  permAllowed: "اجازه داده شد",
  permDenied: "رد شد",

  /* v2.4: the three numbered options, translated from the TUI's own labels
    NONE of them carries its number — the digit is
     drawn by js/choice.js, because in RTL a digit glued to the front of a
     Persian run is reordered by the bidi algorithm, and because «۲» only
     exists when a remember scope applies. The `(esc)` on the
     third one is drawn the same way, for the same reason.

     «{tool}» and no directory: the remember scope here is THIS PROJECT, THIS
     SESSION, and naming a path would describe a scope the window does not
     implement (§8.1). */
  permProceed: "اجازه می‌دهید ادامه دهد؟",
  permYes: "بله",
  permYesRemember: "بله، و دیگر برای {tool} نپرس",
  permNoFeedback: "نه، و بگو طور دیگری انجام دهد",
  /* Option 4, the window's own: refuse AND stop the
     turn, for when the answer is "not this, and not anything else either".
     The TUI has three options; wiki/tui-keys.md lists this as a deviation. */
  permNoStop: "نه، و کار را متوقف کن",
  /* The eyebrow over the permission card: what kind of action is asking,
     before the English tool name (js/perm.js permKind). */
  permKind: {
    edit: "تغییر فایل",
    shell: "اجرای فرمان",
    outside: "دسترسی بیرونی",
    read: "خواندن",
    plan: "طرح",
    tool: "ابزار",
  },
  /* The one plain question over the answers (js/perm.js paintQuestion), by
     permKind; `…File` when the call names a file, {x} = that file's name, or
     the tool's name where there is none. */
  permAsk: {
    edit: "اجازه می‌دهید کلاد این تغییر را بدهد؟",
    editFile: "اجازه می‌دهید کلاد فایل {x} را تغییر دهد؟",
    shell: "اجازه می‌دهید کلاد این فرمان را اجرا کند؟",
    outside: "اجازه می‌دهید کلاد از ابزار بیرونی {x} استفاده کند؟",
    read: "اجازه می‌دهید کلاد این‌ها را بخواند؟",
    readFile: "اجازه می‌دهید کلاد {x} را بخواند؟",
    tool: "اجازه می‌دهید کلاد از ابزار {x} استفاده کند؟",
  },
  permMore: "نمایش جزئیات",
  permLess: "پنهان کردن جزئیات",
  permNote: "نوشتن توضیح",
  permFeedbackPlaceholder: "بنویسید به‌جای این چه کند…",
  permHint: "۱ تا ۴ یا ↑↓ و Enter · Tab برای نوشتن توضیح · shift+tab: تأیید همراه با همین توضیح",
  /* shift+tab approved the tool; the note had nowhere to ride along on that
     reply, so it is waiting in the message box. Said out loud, because text
     that moves without a word is text the person thinks they lost. */
  permFeedbackMoved: "توضیح شما در جعبهٔ پیام گذاشته شد؛ با Enter بفرستید",

  /* Plan approval. Same pipe, same numbered options, different act: what is on
     screen is a plan to read, not a tool call to allow. */
  planTitle: "طرح کار",
  planBody: "کلاد این طرح را نوشته است:",
  /* What the tool card says once the plan is accepted. «اجازه داده شد» is the
     answer to a request to run something; a plan that was accepted is not run,
     it is kept — which is why the TUI writes «Plan saved!» here and not its
     own approval word. */
  planSaved: "طرح ذخیره شد",

  /* AskUserQuestion. Not an approval — the model is asking something and waits
     for the answer, so the wording never says «اجازه». «رد کردن» skips the
     question, which is what the CLI's own Skip button does. */
  askTitle: "کلاد یک پرسش دارد",
  askBody: "برای ادامه، پاسخ خود را انتخاب کنید.",
  askTabN: "پرسش {n}",
  askOther: "پاسخ دیگر",
  askOtherPlaceholder: "پاسخ خودتان را بنویسید…",
  askSubmit: "ارسال پاسخ",
  // The same button while another question is still unanswered (perm.js askPending).
  askNext: "بعدی",
  askSkip: "رد کردن",
  askMulti: "می‌توانید چند مورد را انتخاب کنید",
  askAnswered: "پاسخ داده شد",
  askSkipped: "بدون پاسخ رد شد",
  askNoAnswer: "—",
  questionsRow: "پرسش‌ها",
  markFork: "گفتگوی تازه از اینجا",
  markForkBefore: "گفتگوی تازه از پیش از این پیام، با همین متن در جای نوشتن",
  forkDone: "گفتگوی تازه از همان نقطه — گفتگوی قبلی دست نخورده ماند",
  forkFailed: "ساختن گفتگوی تازه از اینجا نشد",
  // /rewind (commands.js, chrome.js rewindTo).
  rewindTitle: "برگشتن به پیش از کدام پیام؟",
  rewindEmpty: "هنوز پیامی در این گفتگو نیست که بشود به پیش از آن برگشت.",
  rewindBusy: "تا این نوبت تمام نشده نمی‌شود برگشت. صبر کنید یا اول آن را متوقف کنید.",
  rewindDone: "گفتگو به پیش از آن پیام برگشت و متنش در جای نوشتن است. فایل‌های تغییرکرده همان‌طور ماندند.",
  rewindFailed: "برگشتن به آن پیام نشد.",
  rewindImageOnly: "(فقط تصویر)",
  focusSteps: "{n} مرحله",
  focusOn: "نمای متمرکز روشن شد: مراحل کار هر نوبت پشت یک سطر رفت. همین دستور یا Ctrl+Alt+F برش می‌گرداند.",
  focusOff: "نمای متمرکز خاموش شد: همهٔ مراحل کار دوباره دیده می‌شوند.",
  // Signing in (js/login.js, wiki/cli-login.md).
  loginTitle: "ورود به حساب Claude",
  loginTitleIn: "حساب Claude",
  loginDone: "وارد شدید",
  loginStarting: "در حال آماده کردن صفحهٔ ورود…",
  loginStep1: "مرورگر باز می‌شود. در آن وارد حساب Claude شوید و «Authorize» را بزنید؛ این پنجره خودش متوجه می‌شود.",
  loginWaiting: "در انتظار ورود در مرورگر…",
  loginStep2: "اگر مرورگر باز نشد:",
  loginStepRemote: "این پنجره به سرور وصل است، پس صفحهٔ ورود را خودتان باز کنید و وارد حساب Claude شوید:",
  loginOpenPage: "باز کردن صفحهٔ ورود",
  loginStep3: "آن صفحه پس از ورود یک کد نشان می‌دهد. کد را کپی کنید و اینجا بچسبانید:",
  loginFailed: "ورود کامل نشد. دوباره امتحان کنید.",
  loginCodeHint: "کد ورود",
  loginSubmit: "تأیید",
  loginChecking: "در حال بررسی…",
  loginBadCode: "این کد پذیرفته نشد. صفحهٔ ورود را دوباره باز کنید و کد تازه را بچسبانید.",
  loginNoLink: "صفحهٔ ورود آماده نشد. پنجره را ببندید و دوباره امتحان کنید.",
  loginCancel: "انصراف",
  loginClose: "بستن",
  loginAs: "وارد شده با",
  loginPlan: "اشتراک: {p}",
  loginPlans: { max: "Max", pro: "Pro", team: "Team", enterprise: "Enterprise" },
  loginSwitch: "افزودن حساب دیگر",
  logoutButton: "خروج از حساب",
  logoutFailed: "خروج از حساب انجام نشد",
  // Several accounts (login.js accountList / wallAccounts, wiki/accounts.md).
  accountOthers: "حساب‌های دیگر روی این رایانه:",
  accountSwitch: "رفتن به این حساب",
  accountRemove: "حذف",
  accountExpired: "ورودش منقضی شده",
  accountRelogin: "ورود دوباره",
  accountSwitched: "حساب عوض شد. گفتگوهای باز با همین حساب ادامه می‌دهند.",
  accountDeferred: "گفتگوهایی که وسط کار بودند، بعد از تمام شدن جوابشان به این حساب می‌روند.",
  accountSwitchFailed: "عوض کردن حساب انجام نشد.",
  accountSignedOut: "با هیچ حسابی وارد نشده‌اید. یکی از حساب‌های قبلی را انتخاب کنید یا با حساب دیگری وارد شوید.",
  accountContinueOn: "ادامه با {a}",
  accountAddAtWall: "ورود با حساب دیگر",
  // Claude Code too old for the model (cliupdate.js, server.py CliUpdate).
  cliOld: "نسخهٔ Claude Code روی این رایانه ({v}) برای این مدل قدیمی است؛ دست‌کم نسخهٔ {need} لازم است.",
  cliUpdateBtn: "به‌روزرسانی Claude Code",
  cliUpdating: "در حال به‌روزرسانی… چند دقیقه طول می‌کشد.",
  cliUpdated: "Claude Code به نسخهٔ {v} رسید. پیامتان را دوباره بفرستید.",
  cliUpdateSame: "نسخهٔ تازه‌تری پیدا نشد ({v}).",
  cliUpdateFailed: "به‌روزرسانی انجام نشد.",
  // Servers as tabs along the top of the window (hosts.js).
  hostsLabel: "زبانه‌های سرور",
  hostsLocal: "این رایانه",
  hostsClose: "بستن زبانهٔ {n}",
  hostsPopOut: "باز کردن {n} در پنجرهٔ جدا",
  hostsConnecting: "در حال وصل شدن به {n}…",
  hostsOffline: "اتصال به {n} قطع شد. دوباره وصل می‌شود…",
  hostsOfflineDot: "اتصال قطع است",
  hostsFailed: "وصل شدن به {n} انجام نشد. {why}",
  hostsBusy: "در حال کار",
  hostsNews: "خبر تازه",
  srvOpenWindow: "پنجرهٔ جدا",
  // Linux servers over SSH (servers.js, servers.py, wiki/linux-ssh.md).
  sideAccounts: "حساب‌ها",
  sideServers: "سرورها",
  /* The foot's account row (js/account.js): its name when nobody is known,
     and the plan under the email, {p} = the plan's own name, LTR. */
  accountMenu: "حساب و تنظیمات",
  accountPlan: "اشتراک {p}",
  srvTitle: "سرورها",
  srvIntro: "کلاد روی یک سرور لینوکسی کار می‌کند و این رایانه از راه SSH به آن وصل می‌شود. اگر اتصال قطع شود، کار روی سرور ادامه پیدا می‌کند.",
  srvEmpty: "هنوز سروری اضافه نکرده‌اید.",
  srvNoSsh: "کلاینت OpenSSH ویندوز نصب نیست. آن را از تنظیمات ویندوز، بخش ویژگی‌های اختیاری، نصب کنید.",
  srvAdd: "افزودن سرور",
  srvOpen: "وصل",
  srvClosed: "قطع",
  srvChecking: "در حال بررسی سرور…",
  srvOpenBtn: "باز کردن",
  srvOpening: "در حال وصل شدن…",
  srvCloseBtn: "قطع اتصال",
  srvEdit: "ویرایش",
  srvRemove: "حذف",
  srvRemoveSure: "حذف شود؟",
  srvFixKey: "وارد کردن رمز",
  srvHostKey: "پذیرفتن کلید تازهٔ سرور",
  srvNotInstalled: "برنامه روی این سرور نصب نیست.",
  srvInstall: "نصب روی سرور",
  srvVersion: "نسخهٔ {v}",
  srvUpdate: "به‌روزرسانی به {v}",
  srvAddTitle: "افزودن سرور",
  srvEditTitle: "ویرایش سرور",
  srvAddIntro: "نشانی سرور و نام کاربری‌تان روی آن را بنویسید. رمز را در قدم بعد فقط یک بار می‌پرسیم.",
  srvHost: "نشانی سرور (IP یا نام)",
  srvUser: "نام کاربری",
  srvPort: "درگاه SSH",
  srvName: "نام نمایشی (اختیاری)",
  srvNameHint: "مثلاً سرور شرکت",
  srvNeedAddr: "نشانی سرور و نام کاربری لازم است.",
  srvBadAddr: "این نشانی یا نام کاربری درست نیست.",
  srvSave: "ذخیره و بررسی",
  srvSetupTitle: "راه‌اندازی {n}",
  srvRetry: "دوباره امتحان کنید",
  srvPassword: "رمز ورود سرور",
  srvContinue: "ادامه",
  srvPasswordWhy: "رمز ورود کاربر {u} روی سرور را بنویسید. با آن یک کلید امن روی سرور گذاشته می‌شود و از این به بعد رمز پرسیده نمی‌شود.",
  srvPasswordKept: "رمز جایی ذخیره نمی‌شود.",
  srvNeedPython: "روی سرور پایتون ۳.۱۰ یا جدیدتر لازم است. اول آن را روی سرور نصب کنید و بعد دوباره امتحان کنید.",
  srvClaudeToo: "Claude Code هم روی سرور نصب نیست؛ نصب‌کننده آن را هم نصب می‌کند.",
  srvInstallWhy: "برنامه روی این سرور نصب نیست. نصب حدود یک دقیقه طول می‌کشد و بعد از آن، سرور همیشه آماده است.",
  srvUpdateWhy: "نسخهٔ برنامه روی سرور با این رایانه یکی نیست. با به‌روزرسانی، گفتگوهای باز روی سرور بسته می‌شوند؛ از نوار کناری دوباره باز می‌شوند.",
  srvUpdateBtn: "به‌روزرسانی",
  srvInstalling: "نصب روی {n}",
  srvInstallWait: "این صفحه را باز نگه دارید؛ خروجی نصب‌کننده همین‌جا می‌آید.",
  srvInstallFailed: "نصب کامل نشد. آخرین خط‌های خروجی پایین آمده‌اند.",
  srvReadyTitle: "{n} آماده است",
  srvReady: "برنامه (نسخهٔ {v}) روی سرور نصب و روشن است.",
  srvReadyLogin: "اگر روی سرور هنوز وارد حساب Claude نشده‌اید، پنجرهٔ سرور خودش صفحهٔ ورود را باز می‌کند.",
  srvBack: "بازگشت به فهرست",
  srvErrors: {
    auth: "ورود با کلید پذیرفته نشد. رمز را دوباره بنویسید.",
    hostkey: "کلید شناسایی سرور عوض شده است. اگر سرور را دوباره نصب کرده‌اید، کلید تازه را بپذیرید.",
    resolve: "این نشانی پیدا نشد. نشانی سرور را بررسی کنید.",
    penalty: "سرور چند لحظه اتصال تازه نمی‌پذیرد. نیم دقیقه بعد دوباره امتحان کنید.",
    unreachable: "به سرور وصل نشد. روشن بودن سرور و نشانی آن را بررسی کنید.",
    tunnel: "اتصال به برنامهٔ روی سرور برقرار نشد.",
    notinstalled: "برنامه روی این سرور نصب نیست.",
    keygen: "ساختن کلید SSH روی این رایانه انجام نشد.",
    unknown: "این سرور در فهرست نیست.",
    remote: "این پنجره خودش به یک سرور وصل است.",
    locked: "این سرور قفل است؛ آن را در تب خودش با رمز باز کنید.",
    other: "کار انجام نشد.",
  },
  // The app lock (lock.js, wiki/app-lock.md).
  sideLock: "قفل",
  hostsLockNow: "قفل کردن {n}",
  hostsLockedDot: "قفل است",
  srvLock: "قفل",
  srvLockOn: "قفل (روشن)",
  lockTitleLocal: "این رایانه قفل است",
  lockTitleServer: "این سرور قفل است",
  lockTitleTab: "{n} قفل است",
  lockAsk: "برای ادامه، رمز قفل را وارد کنید.",
  lockPassword: "رمز",
  lockOpen: "باز کردن",
  lockChecking: "در حال بررسی…",
  lockForgot: "رمز را فراموش کرده‌ام",
  lockRecoverTitle: "بازیابی با کد",
  lockRecoverWhy: "کد بازیابی‌ای را که موقع گذاشتن قفل نوشتید وارد کنید و یک رمز تازه بگذارید.",
  lockCode: "کد بازیابی",
  lockNew: "رمز تازه",
  lockAgain: "تکرار رمز",
  lockOld: "رمز فعلی",
  lockRecoverGo: "گذاشتن رمز تازه",
  lockBack: "بازگشت",
  lockCodeTitle: "کد بازیابی",
  lockCodeWhy: "اگر رمز را فراموش کنید، فقط با این کد دوباره وارد می‌شوید. آن را روی کاغذ بنویسید و جای امنی نگه دارید.",
  lockCodeOnce: "این کد فقط همین یک بار نشان داده می‌شود و هر بار که از آن استفاده کنید، کد تازه‌ای می‌گیرید.",
  lockCodeDone: "نوشتم",
  lockRemoteForgot: "اگر رمز را فراموش کرده‌اید، این سرور را در رایانهٔ خودتان از «سرورها» حذف کنید و با رمز SSH دوباره اضافه کنید.",
  lockServerForgot: "رمز را فراموش کرده‌اید؟ این سرور را از «سرورها» حذف کنید و با رمز SSH آن دوباره اضافه کنید؛ قفل پاک می‌شود.",
  lockSheetLocal: "قفل این رایانه",
  lockSheetServer: "قفل {n}",
  lockIntroLocal: "با گذاشتن رمز، تب «این رایانه» وقتی از آن دور شوید قفل می‌شود و تا رمز را وارد نکنید هیچ گفتگو یا تاریخچه‌ای نشان نمی‌دهد. تب‌های دیگر مثل قبل کار می‌کنند.",
  lockIntroServer: "با گذاشتن رمز، تب این سرور وقتی از آن دور شوید قفل می‌شود. برای این سرور کلید SSH جدایی ساخته و با همین رمز رمزگذاری می‌شود، و کلید معمولی این رایانه از روی سرور برداشته می‌شود؛ پس بدون رمز، از این رایانه هیچ راهی به سرور نیست.",
  lockLimitLocal: "توجه: فایل‌های گفتگو را خود Claude به‌صورت متن ساده روی همین رایانه می‌نویسد. این قفل جلوی کسی را می‌گیرد که از داخل برنامه سراغشان برود، نه کسی را که با پوشه‌های ویندوز کار کند. برای آن، ویندوز را هم قفل کنید.",
  lockLimitServer: "اگر رمز را فراموش کنید، سرور را حذف و با رمز SSH آن دوباره اضافه کنید؛ کلید تازه‌ای ساخته می‌شود و قفل روی سرور پاک می‌شود.",
  lockMin: "دست‌کم {n} حرف.",
  lockFocus: "قفل پس از دور بودن از پنجره (ثانیه)",
  lockIdle: "قفل پس از بی‌کاری (دقیقه؛ ۰ یعنی خاموش)",
  lockSetGo: "گذاشتن قفل",
  lockWorking: "چند لحظه…",
  lockIsOn: "قفل روشن است. دور بودن از پنجره: {f} ثانیه. بی‌کاری: {i}.",
  lockIdleMin: "{n} دقیقه",
  lockNever: "خاموش",
  lockRemove: "برداشتن قفل",
  lockRemoveWhy: "برای برداشتن قفل، رمز فعلی را وارد کنید.",
  lockTimes: "تغییر زمان‌ها",
  lockChange: "تغییر رمز",
  lockNow: "همین حالا قفل کن",
  lockErr: {
    badpass: "رمز درست نیست.",
    badcode: "این کد بازیابی درست نیست.",
    wait: "چند بار اشتباه وارد شد. {n} ثانیه دیگر دوباره امتحان کنید.",
    short: "رمز باید دست‌کم {n} حرف باشد.",
    mismatch: "دو رمز یکی نیستند.",
    numbers: "زمان‌ها درست نیستند: دور بودن از ۵ تا ۳۶۰۰ ثانیه و بی‌کاری از ۰ تا ۱۴۴۰ دقیقه.",
    remotepass: "این رمز با قفل خود سرور جور نیست؛ شاید از رایانهٔ دیگری عوض شده است.",
    oldserver: "نسخهٔ برنامه روی این سرور قدیمی است. اول آن را از «سرورها» به‌روزرسانی کنید.",
    locked: "این قفل الان بسته است؛ برای تغییر زمان یا رمز، اول تب را باز کنید.",
    exists: "این قفل از قبل گذاشته شده است.",
    nolock: "قفلی گذاشته نشده است.",
    norecovery: "برای این قفل کد بازیابی ساخته نشده است.",
    prune: "کلید معمولی این رایانه از روی سرور برداشته نشد؛ قفل گذاشته نشد و همه‌چیز به حالت قبل برگشت.",
    otherkey: "این رایانه هنوز بدون رمز به سرور راه دارد، مثلاً با کلید دیگری در پوشهٔ ‎.ssh یا در ssh-agent. آن کلید را از فایل authorized_keys سرور بردارید و دوباره امتحان کنید. قفل گذاشته نشد.",
    verify: "بررسی پایانی انجام نشد؛ قفل گذاشته نشد و همه‌چیز به حالت قبل برگشت.",
    other: "کار انجام نشد.",
  },
  barAccount: "حساب:",
  barAccountSwitch: "حساب‌ها",
  barAccountAdd: "افزودن حساب",
  permCount: "{i} از {n}",
  askHint: "با شماره یا ↑↓ انتخاب کنید · Space برای چندگزینه · Enter برای فرستادن",

  /* The conversation is filling up. Two actions, because the CLI's own advice
     is «/compact or /clear» and they mean different things: compact keeps the
     thread, clear starts over. The percentage is prose, so Persian digits. */
  ctxTitle: "گفتگو دارد پر می‌شود",
  ctxBody: "{n} درصد از حافظهٔ گفتگو پر شده است.",
  ctxTitleFull: "حافظه گفتگو پر شد",
  ctxBodyFull: "برای ادامه، گفتگو را فشرده کنید یا یکی تازه شروع کنید.",
  ctxCompact: "فشرده کردن گفتگو",
  ctxCompactNote: "خلاصه می‌شود و همین گفتگو ادامه پیدا می‌کند",
  ctxClear: "گفتگوی تازه",
  ctxClearNote: "از نو شروع می‌شود",
  ctxDismiss: "بعداً",
  idleTitle: "مدتی از این گفتگو گذشته",
  idleBody: "اگر سراغ کار تازه‌ای می‌روید، گفتگوی تازه شروع کنید — پاسخ‌ها سریع‌تر و دقیق‌تر می‌مانند.",

  slModel: "مدل",
  slFolder: "پوشه",
  slCost: "هزینه",
  slMode: "حالت",
  slSession: "نشست",
  slContext: "متن",
  slQuota: "سهمیه ۵ ساعته",
  /* The TUI prints this under the prompt when the five-hour window is nearly
     spent, and it is the one status number the person cannot do anything about
     — so it says what happens next instead of asking for an action. The
     threshold is the binary's own default (0.95); gated in test_tui_vocab.py
     so a change upstream shows up as a failure rather than as a window that
     warns at the wrong moment. */
  slQuotaWarn: "نزدیک سقف ۵‌ساعته — کلاد کار را جمع می‌کند",
  slEffort: "تفکر",
  slStyle: "لحن",

  /* The `⏵⏵` posture row, which replaces the pill the composer
     row used to carry. These are the TUI's OWN status-line sentences
     (wiki/tui-strings.md §4 `posture.*`), not the picker's short titles: the
     picker names a choice you are making, this line reports a mode you are
     already in. «محتاط» has no TUI counterpart — the terminal prints nothing
     at all in its default mode — so its sentence is written to the same shape
     as the four that were lifted. */
  slPostureAsk: "حالت محتاط روشن",
  slPosturePlan: "حالت طرح روشن",
  slPostureAcceptEdits: "پذیرش خودکار ویرایش‌ها روشن",
  slPostureAuto: "حالت خودکار روشن",
  slPostureAutoApprove: "تأیید همه روشن",
  slPostureBypass: "دور زدن اجازه‌ها",
  slPostureHint: "shift+tab برای تغییر",

  /* The window-local commands of V2-PLAN §3.5 (js/commands.js). Each one
     answers in the column as a `meta` row: what happened, in one line. None of
     them reached the model, so none of them may look like an answer. */
  cmdCopied: "آخرین پاسخ کپی شد",
  cmdCopyEmpty: "هنوز پاسخی برای کپی نیست",
  cmdCopyFailed: "کپی کردن ممکن نشد",
  // The two speakers, in the exported text file. Not in the window: this is
  // the only place the conversation is read without its own layout.
  exportYou: "شما:",
  exportClaude: "کلاد:",
  cmdExported: "گفتگو در این فایل ذخیره شد:",
  cmdExportEmpty: "هنوز گفتگویی برای ذخیره نیست",
  cmdExportFailed: "ذخیرهٔ گفتگو ممکن نشد",
  statusTitle: "وضعیت این گفتگو",
  statusVersion: "نسخه",
  cmdResumeHint: "با ↑↓ نشست را انتخاب کنید · Enter برای باز کردن · Esc برای بازگشت",
  cmdBranchDone: "شاخه‌ای تازه از این گفتگو باز شد؛ گفتگوی اصلی سر جای خودش است",
  cmdBranchFailed: "شاخه‌زدن از این گفتگو ممکن نشد",
  addDirDone: "این گفتگو حالا به این پوشه هم دسترسی دارد:",
  addDirAlready: "این گفتگو همین حالا هم به این پوشه دسترسی دارد:",
  addDirBusy: "صبر کنید پاسخ فعلی تمام شود، بعد دوباره پوشه را اضافه کنید",
  addDirBad: "این مسیر پوشه نیست یا پیدا نشد",
  addDirFailed: "افزودن پوشه ممکن نشد",
  /* `/btw` is a real request to the model (measured — V2-PLAN §5.4), so the
     window says so before it sends. A side answer that looked free would be
     the one place this window lied about what costs money. */
  cmdBtwCost: "پرسش جانبی مانند یک نوبت معمولی هزینه دارد",
  cmdBtwFailed: "پاسخ به پرسش جانبی گرفته نشد",
  cmdBtwUsage: "پرسش را در همان سطر، پس از نام دستور بنویسید",
  cmdOpened: "این فایل باز شد:",
  cmdOpenFailed: "باز کردن فایل ممکن نشد",
  /* A window on another machine (server.py --serve, wiki/linux-ssh.md): nothing
     opens on the server's screen, so the window says where things went. */
  cmdOpenRemote: "این فایل روی سرور است و از این پنجره باز نمی‌شود:",
  cmdExportedDownload: "گفتگو روی همین کامپیوتر دانلود شد:",
  editorRemote: "ویرایشگر بیرونی روی سرور باز می‌شود، نه اینجا؛ از راه دور در دسترس نیست",
  folderTitle: "انتخاب پوشه روی سرور",
  folderPathLabel: "مسیر پوشه",
  folderGo: "برو",
  folderUp: "پوشهٔ بالاتر",
  folderChoose: "انتخاب همین پوشه",
  folderCancel: "انصراف",
  folderEmpty: "این پوشه زیرپوشه‌ای ندارد.",
  folderMore: "فقط ۲۰۰۰ پوشهٔ اول آمده است؛ برای بقیه، مسیر را بنویسید.",
  folderBad: "این مسیر پوشه نیست یا خوانده نمی‌شود.",
  memoryTitle: "کدام حافظه؟",
  memoryUser: "حافظهٔ شخصی",
  memoryUserNote: "برای همهٔ پروژه‌ها",
  memoryProject: "حافظهٔ این پروژه",
  memoryProjectNote: "فقط برای پوشهٔ همین گفتگو",
  cmdTasksEmpty: "کار پس‌زمینه‌ای در جریان نیست",

  /* `/split` (MA3): how many conversations are on screen at once. The numbers
     are the whole vocabulary — «۱ / ۲ / ۴» — so the refusal names them rather
     than describing them. Each column carries the same digit in its topbar, and
     the badge's tooltip is what says what that digit is for. */
  /* ...and the sidebar's three-segment control, which is the way in for a
     reader who will never type `/split`. Same two
     strings as the web edition's window bar, deliberately: it is the same
     control saying the same thing about the same window. */
  // The grid that fits N.
  dividerLabel: "جداکنندهٔ قاب‌ها — بکشید، یا با پیکان جابه‌جا کنید؛ دوبار کلیک: هم‌اندازه",
  paneEqualize: "هم‌اندازه کردن قاب‌ها",
  openInNewPane: "باز کردن کنار این گفتگو",
  noRoomForPane: "کنار هم حداکثر چهار گفتگو جا می‌شود (یا پنجره کوچک است)؛ گفتگو در همین قاب باز شد و قبلی در فهرست است.",

  /* The new-session page. One action for "N at once":
     which folder, how many, shared or a worktree each, an optional task.
     «جفت» is a builder and a reviewer in the same folder; the reviewer is put
     in plan posture, so the CLI itself refuses its edits, and its task opens
     with `presetReviewerBrief`. */
  nsTitle: "گفتگوی تازه",
  nsPreset: "پیش‌تنظیم",
  nsPresetSolo: "تنها",
  nsPresetPair: "جفت",
  nsPresetGroup: "گروه",
  nsPresetCustom: "دلخواه",
  nsFolder: "پوشه",
  nsPickOther: "انتخاب پوشهٔ دیگر…",
  nsCount: "چند گفتگو",
  nsIsolation: "جداسازی",
  nsIsoShared: "همه در یک پوشه",
  nsIsoWorktree: "هر کدام در شاخهٔ جدای خودش",
  nsNotGit: "این پوشه مخزن گیت نیست، پس شاخهٔ جدا ندارد",
  nsPairShared: "در «جفت» بازبین باید فایل‌های سازنده را ببیند، پس هر دو در یک پوشه‌اند",
  nsTask: "کار مشترک (اختیاری)",
  nsTaskPlaceholder: "اگر بنویسید، برای همهٔ گفتگوها فرستاده می‌شود",
  nsPreviewTitle: "راه‌اندازی می‌شود",
  /* Split view (wiki/codex-blend-redesign.md): a row dragged over the stage. */
  dropBeside: "رها کنید تا کنار این گفتگو باز شود",
  nsPreviewHint: "هر گفتگو را می‌شود جدا به پوشه یا شاخهٔ خودش داد",
  nsSlotFolder: "پوشهٔ گفتگوی {n}",
  nsSlotBranch: "شاخهٔ جدا",
  nsTreeSomeOnly: "فقط گفتگوهایی که پوشه‌شان مخزن گیت است شاخهٔ جدا می‌گیرند",
  nsSlotWorktree: "شاخهٔ خودکار",
  nsSlotShared: "همان پوشه",
  nsRoleBuilder: "سازنده",
  nsRoleReviewer: "بازبین (فقط می‌خواند)",
  nsSlotTask: "و کار مشترک برای هر کدام فرستاده می‌شود",
  nsCancel: "انصراف (Esc)",
  nsLaunch: "شروع (Ctrl+Enter)",
  nsLaunching: "در حال راه‌اندازی…",
  nsTooMany: "با گفتگوهای باز فعلی، از شش گفتگو بیشتر می‌شود",
  nsNoRoom: "این پنجره برای این تعداد قاب جا ندارد",
  nsFailed: "راه‌اندازی نشد؛ هیچ گفتگویی باز نماند",
  nsStepFailed: "گفتگو باز شد، ولی کار مشترک یا سطح اجازه‌اش فرستاده نشد",
  presetReviewerBrief: "تو بازبین هستی: هیچ فایلی را تغییر نده. کار گفتگوی دیگر را در همین پوشه بخوان و گزارش بده.",

  /* The notification centre: what happened in a
     conversation you were not looking at. */
  bellTitle: "اعلان‌ها",
  bellUnread: "اعلان‌ها — {n} خوانده‌نشده",
  /* A pane title's menu (chrome.js titleMenuItems): its tooltip, and the one
     line it shows before the conversation has a session to rename or pin. */
  titleMenu: "گزینه‌های این گفتگو",
  titleMenuFresh: "گفتگو هنوز شروع نشده است",
  /* The bell's sidebar view, after Codex's Activity view (notices.js,
     wiki/codex-blend-redesign.md) but NOT named «فعالیت»: that word is the
     Alt+A panel's (activity.js). One list, most urgent first; the group and
     filter names say the state from the person's side. */
  activityTitle: "اولویت",
  activityBack: "بازگشت به فهرست گفتگوها",
  activityFilterTitle: "کدام‌ها نشان داده شوند",
  activityFilter: {
    all: "همه",
    waiting: "منتظر شما",
    error: "خطا داد",
    ready: "پاسخ تازه",
    running: "در حال کار",
  },
  activityEmpty: "چیزی منتظر شما نیست",
  activityEmptyWhy: "گفتگویی که تأیید بخواهد، کارش تمام شود یا خطا بدهد، اینجا می‌آید.",
  activityFilterEmpty: "در این دسته چیزی نیست.",
  activityShowAll: "نمایش همه",
  activityNext: "گفتگوی منتظر بعدی",
  activityNextKey: "Alt+J",
  noticesAllRead: "همه خوانده شد",
  noticeClosed: "این گفتگو بسته شده است",
  /* The rail. One button, two words, and which one it
     says is the ACTION it will take — not the state it is in: a control named
     after its own state is read as a label and pressed by accident. It follows
     the split on its own, so most readers never press it. */
  sidebarCollapse: "جمع کردن نوار کناری",
  sidebarExpand: "باز کردن نوار کناری",
  cmdSplitUsage: "این دستور عددی از ۱ تا ۴ می‌پذیرد",
  cmdSplitDone: "چیدمان به {n} قاب تغییر کرد",
  /* ۴ is NOT four columns — it is a 2×2 grid, and the notice used to say
     «۴ ستون» over a layout with two of them (MA3-T4 defect 4). */
  cellBadgeTitle: "ستون {n} — با Alt+{n} به اینجا بیایید",

  /* `/help` (V2-PLAN §3.3 «the TUI's help text, translated», §8.11A). The
     terminal's own help screen is a page ABOUT a terminal program — how to
     start it, which flags it takes, where its docs live — and none of that is
     true of a window that is already open. What translates is its job: what
     can I ask this window to do, and with which key.

     So the list is generated from the command table in js/commands.js rather
     than written out here, and `cmdHelp` holds one line per verb. A verb with
     no line is a gate failure, and a line with no verb behind it is the same
     failure from the other side (test_strings.py) — the same binary → wiki →
     page discipline the key sheet already lives by. */
  helpTitle: "دستورهای این پنجره",
  cmdHelp: {
    help: "همین فهرست",
    resume: "رفتن به فهرست گفتگوهای این پوشه",
    status: "مدل، پوشه، نشست و سطح اجازهٔ همین گفتگو",
    copy: "کپی آخرین پاسخ",
    export: "ذخیرهٔ متن این گفتگو در یک فایل",
    cd: "باز کردن پوشه‌ای دیگر",
    "add-dir": "اجازهٔ کار با پوشه‌ای دیگر در همین گفتگو",
    rewind: "برگشتن همین گفتگو به پیش از یکی از پیام‌هایتان؛ فایل‌ها برنمی‌گردند",
    branch: "باز کردن شاخه‌ای تازه از همین گفتگو، بدون دست زدن به اصلش",
    btw: "پرسش کوتاه بیرون از رشتهٔ گفتگو — به اندازهٔ یک نوبت هزینه دارد",
    config: "باز کردن فایل تنظیم‌ها",
    hooks: "همان فایل تنظیم‌ها؛ قلاب‌ها آنجا نوشته می‌شوند",
    keybindings: "باز کردن فایل کلیدها",
    memory: "باز کردن فایل حافظه — شخصی یا این پروژه",
    tasks: "نشان دادن کارهای پس‌زمینه",
    focus: "فقط پیام‌ها و پاسخ‌ها؛ مراحل کار هر نوبت پشت یک سطر — Ctrl+Alt+F",
    split: "چند گفتگو کنار هم: ۱ تا ۴",
    login: "ورود به حساب Claude یا دیدن حساب فعلی",
    logout: "خروج از حساب Claude",
    bash: "اجرای یک دستور در پوشهٔ پروژه؛ با «!» هم می‌شود",
    model: "انتخاب مدل",
    effort: "میزان تفکر",
    "output-style": "لحن پاسخ",
    permissions: "سطح اجازه",
    clear: "شروع یک گفتگوی تازه",
  },
  /* Three rows that are not commands: the two keys that open the other two
     lists, and the guide written for someone who has never used this window. */
  helpSlash: "فهرست دستورهای خود کلاد روی این کامپیوتر",
  helpKeys: "برگهٔ همهٔ کلیدها",
  helpGuide: "راهنمای کامل",
  helpGuideNote: "در یک برگهٔ تازه باز می‌شود",

  /* model picker + approval posture — every label the CLI itself supplies
     (model names, descriptions) is rendered as it arrives, never translated:
     they are product names, and a wrong Persian guess would be worse. */
  modelTitle: "مدل",
  modelDefault: "مدل پیش‌فرض",
  modelFailed: "تغییر مدل ممکن نشد",
  /* Reasoning effort. The CLI names the levels; these are their Persian
     labels. A level not listed here falls back to its own name — the CLI's set
     changes between versions and a wrong guess is worse than English. */
  effortTitle: "میزان تفکر",
  effortLevels: {
    low: "کم",
    medium: "متوسط",
    high: "زیاد",
    xhigh: "خیلی زیاد",
    max: "بیشینه",
    // ultracode: xhigh plus standing multi-agent workflows (the CLI's
    // sixth /effort stop). Offered only where the CLI says it can run.
    ultracode: "اولترا",
  },
  effortRefused: "این میزان روی این نسخه اعمال نمی‌شود",
  /* Output styles. The CLI advertises the set — «default» plus whatever style
     files the machine has — so a name not listed here falls back to itself,
     exactly like the effort levels and the MCP server names. */
  styleTitle: "لحن پاسخ",
  styleNames: {
    default: "پیش‌فرض",
    Proactive: "پیش‌دستانه",
    Explanatory: "توضیحی",
    Learning: "آموزشی",
  },
  styleFailed: "تغییر لحن پاسخ ممکن نشد",
  /* The style is chosen before the first message and then fixed (user rule,
     2026-10-08): it is part of the system prompt, so a change mid-conversation
     re-reads the whole conversation without the cache. */
  styleLocked: "پس از اولین پیام ثابت می‌ماند",
  styleNote: "لحن فقط پیش از اولین پیام گفتگو انتخاب می‌شود.",
  styleLockedNow: "لحن این گفتگو «{name}» است و پس از اولین پیام عوض نمی‌شود. برای لحن دیگر، گفتگوی تازه‌ای شروع کنید.",
  /* Picking another model mid-conversation: the cache belongs to the model,
     so the new one reads the whole conversation again. {n} is a token count. */
  modelSwitchAsk: "با عوض‌کردن مدل، کل این گفتگو (حدود {n} توکن) دوباره خوانده می‌شود، چون حافظهٔ موقت (کش) مدل فعلی به مدل تازه نمی‌رسد. مدل عوض شود؟",
  modelSwitchAskPlain: "با عوض‌کردن مدل، کل این گفتگو دوباره خوانده می‌شود، چون حافظهٔ موقت (کش) مدل فعلی به مدل تازه نمی‌رسد. مدل عوض شود؟",
  modelSwitchOk: "عوض کن",
  modelSwitchCancel: "انصراف",

  postureTitle: "سطح اجازه",
  posturePlan: "طرح‌ریزی",
  posturePlanNote: "پیش از هر تغییر، طرح کار را می‌نویسد",
  postureAsk: "محتاط",
  postureAskNote: "پیش از هر تغییری از شما می‌پرسد",
  postureAcceptEdits: "ویرایش آزاد",
  postureAcceptEditsNote: "ویرایش فایل‌ها را بی‌پرسش می‌پذیرد",
  postureAuto: "خودکار",
  postureAutoNote: "کارهای عادی را بی‌پرسش انجام می‌دهد؛ کار پرخطر را نگه می‌دارد و از شما می‌پرسد",
  postureAutoApprove: "تأیید همه",
  postureAutoApproveNote: "هر درخواست را بی‌پرسش تأیید می‌کند و می‌شمارد",
  /* One line under every picker, because a list nobody told you how to answer
     is a list you answer with the mouse. */
  pickerHint: "با شماره یا ↑↓ و Enter انتخاب کنید · Esc برای بستن",
  postureFailed: "تغییر سطح اجازه ممکن نشد",
  autoActionsTitle: "کارهایی که بدون پرسش انجام شدند",
  autoActionsEmpty: "هنوز چیزی بدون پرسش انجام نشده",
  autoWhyRemembered: "چون گفتید دوباره نپرس",
  autoWhyGuard: "نگهبان حالت خودکار اجازه داد",
  autoWhyUnchecked: "نگهبان نتوانست بررسی کند؛ اجرا نشد",
  permGuard: "نگهبان حالت خودکار این کار را نگه داشت:",
  /* Message marks (js/marks.js, pcg-8ip — the same keys in both editions). */
  markJustNow: "همین حالا",
  markMinutesAgo: "{n} دقیقهٔ پیش",
  markHoursAgo: "{n} ساعت پیش",
  markYesterday: "دیروز",
  markCopy: "رونوشت متن",
  markCopied: "رونوشت شد",
  markPin: "سنجاق کردن این پیام",
  markUnpin: "برداشتن سنجاق",
  markPinsTitle: "پیام‌های سنجاق‌شده",
  markSessionStart: "شروع گفتگو",
  markPinned: "پیام سنجاق‌شده",
  markEdited: "{n} فایل ویرایش شد",
  undoFiles: "برگرداندن تغییرها",
  undoAsk: "این فایل‌ها به حالت پیش از این پیام برمی‌گردند (تغییرهای بعدی‌شان هم برمی‌گردد). گفتگو همان‌طور می‌ماند:",
  undoConfirm: "برگردان",
  undoCancel: "انصراف",
  undoDone: "{n} فایل به حالت پیش از این پیام برگشت. گفتگو همان‌طور ماند.",
  undoNothing: "از این پیام به بعد فایلی تغییر نکرده است.",
  undoCannot: "نسخهٔ قبلی این فایل‌ها نگه داشته نشده است؛ فقط تغییرهایی که از این به بعد انجام شوند برمی‌گردند.",
  undoBusy: "تا این نوبت تمام نشده نمی‌شود برگرداند. صبر کنید یا اول آن را متوقف کنید.",
  undoFailed: "برگرداندن فایل‌ها انجام نشد.",
  // pcg-lw0: a user turn's image (alt text) and the diff side panel's close.
  markImage: "تصویر پیوست",
  diffClose: "بستن",
  /* The composer bar (COMPOSER-BAR.md, js/bar.js — the same keys in both
     editions). */
  barMode: "حالت",
  barModel: "مدل",
  // The model menu's «More models ›»: every pinned (older) model.
  barMoreModels: "مدل‌های بیشتر",
  // Asked before an effort change only when the CLI says it rewrites the
  // cached prefix (system/init.per_turn_effort_active false).
  effortSwitchAsk: "با عوض‌کردن میزان تفکر، حافظهٔ موقت (کش) این گفتگو از نو ساخته می‌شود و کل آن (حدود {n} توکن) دوباره خوانده می‌شود. عوض شود؟",
  effortSwitchAskPlain: "با عوض‌کردن میزان تفکر، حافظهٔ موقت (کش) این گفتگو از نو ساخته می‌شود و کل آن دوباره خوانده می‌شود. عوض شود؟",
  // Under the effort track, mid-conversation: which of the two it is.
  effortKeepsCache: "عوض‌کردن این سطح، کش گفتگو را از بین نمی‌برد.",
  effortDropsCache: "عوض‌کردن این سطح، کش گفتگو را از نو می‌سازد.",
  barAutoCount: "{n} کار بی‌پرسش انجام شد",
  barEffort: "تلاش",
  barUsage: "زمینه و مصرف",
  barUsageTitle: "زمینه و مصرف — {n}٪ از پنجرهٔ زمینه پر است",
  barContext: "پنجرهٔ زمینه",
  barBaseline: "هنوز پیامی فرستاده نشده. این عدد پایهٔ هر گفتگوی تازه است (دستورها، ابزارها و حافظه) و چیزی از سهمیه مصرف نشده.",
  barOf: "{used} از {max}",
  barThousand: "{n} هزار",
  barMillion: "{n} میلیون",
  barUntilCompact: "{n} مانده تا فشرده‌سازی خودکار",
  barCompact: "فشرده کردن گفتگو",
  barDetails: "جزئیات",
  barLimits: "سقف مصرف",
  barLimit5h: "سهمیهٔ ۵ ساعته",
  barLimitWeek: "هفتگی · همهٔ مدل‌ها",
  barLimitWeekModel: "هفتگی · {name}",
  barResetsIn: "بازنشانی تا {t}",
  barResetsAt: "بازنشانی {t}",
  barInHoursMinutes: "{h} ساعت و {m} دقیقهٔ دیگر",
  barInMinutes: "{m} دقیقهٔ دیگر",
  barNoLimits: "این ورود سقف مصرفی گزارش نمی‌کند",
  barLoading: "در حال خواندن…",
  barPlus: "افزودن",
  barFiles: "پیوست فایل یا عکس",
  barConnectors: "اتصال‌ها (سرورهای MCP)",
  barConnectorsNote: "روشن یا خاموش کردن یک سرور برای همین پوشه ذخیره می‌شود.",
  barNoServers: "هیچ سرور MCP‌ای تعریف نشده است.",
  barMention: "اشاره به فایلی از پروژه",
  barPalette: "فرمان‌ها",
  barPaletteFilter: "جستجوی فرمان…",
  barPaletteEmpty: "فرمانی با این نام نیست.",
  barCache: "کش گفتگو",
  barCacheMinutes: "{n} دقیقه",
  barCacheWarm: "کش گفتگو گرم است؛ حدود {n} دقیقهٔ دیگر. پیامی که تا آن موقع بفرستید سریع‌تر و ارزان‌تر است.",
  barCacheCold: "کش گفتگو احتمالاً سرد شده است (بی‌کار {t}).",
  barCacheRecache: "پیام بعدی حدود {n} توکن را دوباره در کش می‌نویسد.",
  barCacheCompacted: "گفتگو فشرده شد؛ پیام بعدی آن را دوباره در کش می‌نویسد.",
  barIdleMinutes: "{m} دقیقه",
  barIdleHours: "{h} ساعت و {m} دقیقه",
  barIdleDays: "{d} روز",
  // The «/» palette: its groups, and a Persian name for the commands a person
  // reaches for. A command not named here shows its own name and the CLI's
  // description, in the last group.
  paletteGroups: {
    chat: "گفتگو",
    model: "مدل و حالت",
    project: "پروژه",
    other: "فرمان‌ها و مهارت‌های دیگر",
  },
  paletteNames: {
    clear: "پاک کردن گفتگو",
    compact: "فشرده کردن گفتگو",
    export: "خروجی گرفتن از گفتگو",
    resume: "ادامهٔ یک گفتگوی قبلی",
    rewind: "برگشتن به نقطه‌ای قبل‌تر",
    branch: "شاخهٔ تازه از همین گفتگو",
    btw: "پرسش جانبی",
    goal: "تعیین هدف",
    rename: "تغییر نام گفتگو",
    context: "پنجرهٔ زمینه",
    cost: "هزینهٔ این گفتگو",
    usage: "مصرف و سقف‌ها",
    model: "انتخاب مدل",
    effort: "میزان تلاش",
    "output-style": "سبک پاسخ",
    permissions: "اجازه‌ها",
    fast: "حالت سریع",
    init: "ساختن فایل راهنمای پروژه",
    memory: "ویرایش حافظه",
    "add-dir": "افزودن پوشهٔ دیگر",
    agents: "عامل‌ها",
    hooks: "هوک‌ها",
    mcp: "سرورهای MCP",
    review: "بازبینی کد",
    "security-review": "بازبینی امنیتی",
    status: "وضعیت",
    help: "راهنما",
    login: "ورود به حساب",
    logout: "خروج از حساب",
  },
  barServerStatus: {
    connected: "وصل",
    pending: "در حال اتصال",
    failed: "وصل نشد",
    disabled: "خاموش",
    "needs-auth": "نیاز به ورود",
  },
  contextCategories: {
    "System prompt": "دستور سیستم",
    "System tools": "ابزارهای سیستم",
    "System tools (deferred)": "ابزارهای سیستم (بعداً)",
    "MCP tools": "ابزارهای MCP",
    "Custom agents": "دستیارهای سفارشی",
    "Memory files": "فایل‌های حافظه",
    "Skills": "مهارت‌ها",
    "Messages": "پیام‌ها",
    "Autocompact buffer": "ذخیرهٔ فشرده‌سازی",
    "Free space": "جای خالی",
  },

};

window.STRINGS = window.FA;
