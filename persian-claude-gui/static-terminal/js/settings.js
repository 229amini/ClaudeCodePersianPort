/* ============================================================================
   The window's settings, kept on the server (ui-settings.json) because the
   page's own storage dies with the window: the port, and so the origin,
   changes every run (prefs.js PREFS_STORE).

   A LEAF apart from api.js: imports nothing in the render/chrome cycle, and
   its body does no work at evaluation time. app.js calls loadSettings() once;
   until the answer arrives every read gets its default, and every listener
   hears the real value when it lands - so nothing waits on the network to
   draw the first frame.

   The keys and the values each may take are server.py UI_SETTINGS; a value
   outside them is refused there (400), and the cache here keeps the last value
   the server accepted.
   ========================================================================= */
"use strict";

import { api } from "./api.js";

export const DEFAULTS = {
  "sidebar.group": "folder",
  "sidebar.sort": "recent",
  "view.mode": "normal",
  "view.width": "medium",
  "view.look": "desktop",
  "keys.enterNewline": false,
  "notify.done": true,
  "notify.needs": true,
  "notify.failed": true,
  "notify.flash": true,
  "stop.background": true,
  "wall.autoContinue": true,
  "telemetry.heartbeat": true,
  "update.check": true,
  "composer.suggest": true,
  "privacy.broadcast": false,
};

const values = {};
const listeners = new Map();   // key -> [fn(value)]

export function getSetting(key) {
  return key in values ? values[key] : DEFAULTS[key];
}

function emit(key) {
  for (const fn of listeners.get(key) ?? []) {
    try {
      fn(getSetting(key));
    } catch (err) {
      // One listener's failure is its own; the rest still hear the value.
    }
  }
}

/* Called now with the value in force, and again on every change. */
export function onSetting(key, fn) {
  if (!listeners.has(key)) listeners.set(key, []);
  listeners.get(key).push(fn);
  fn(getSetting(key));
}

export async function setSetting(key, value) {
  const was = getSetting(key);
  values[key] = value;
  emit(key);
  try {
    const data = await api("/api/uisettings", { key, value });
    Object.assign(values, data.settings ?? {});
  } catch (err) {
    values[key] = was;      // refused or unreachable: the old value is the truth
    emit(key);
  }
}

export async function loadSettings() {
  let data;
  try {
    data = await api("/api/uisettings");
  } catch (err) {
    return;                 // defaults stand; the next change still saves
  }
  for (const [key, value] of Object.entries(data.settings ?? {})) {
    if (values[key] === value) continue;
    values[key] = value;
    emit(key);
  }
}
