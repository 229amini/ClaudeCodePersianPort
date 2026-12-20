/* ============================================================================
   The usage heartbeat's one-time notice (server.py heartbeat_loop, bead
   pcg-hcr, wiki/heartbeat.md).

   The server counts users by sending a random id and the version once a day.
   The first window after an update that ships it says so, once, with «باشه»
   and «نفرست». Shown only where the loop really runs (a window or --serve),
   never in a --no-window gate. The terminal edition's settings page carries
   the same switch («حریم خصوصی»).

   ONE FILE, BOTH EDITIONS: static/js/heartbeat.js and static-terminal/js/
   heartbeat.js are byte-identical. It imports only api.js.
   ========================================================================= */
"use strict";

import { api, token } from "./api.js";

const FA = window.STRINGS;

async function save(key, value) {
  try {
    await api("/api/uisettings", { key, value });
  } catch (e) {
    // unreachable: the notice comes back next launch, which is the safe side
  }
}

export async function initHeartbeatNotice() {
  if (!token) return;
  let state;
  try {
    state = await api("/api/heartbeat");
  } catch (e) {
    return;
  }
  if (!state.active || state.noticeSeen) return;

  const box = document.createElement("section");
  box.className = "hb-notice";
  box.dir = "rtl";                       // window words, Persian (spec rule 1)
  box.setAttribute("role", "status");
  const text = document.createElement("p");
  text.textContent = FA.hbNotice;
  const row = document.createElement("div");
  row.className = "hb-actions";
  const ok = document.createElement("button");
  ok.type = "button";
  ok.textContent = FA.hbOk;
  const off = document.createElement("button");
  off.type = "button";
  off.className = "ghost";
  off.textContent = FA.hbOff;
  row.append(ok, off);
  box.append(text, row);

  const close = async (sendIt) => {
    box.remove();
    if (!sendIt) await save("telemetry.heartbeat", false);
    await save("telemetry.noticeSeen", true);
  };
  ok.addEventListener("click", () => close(true));
  off.addEventListener("click", () => close(false));
  document.body.append(box);
}
