// Claude Agent Tabs v2 — background service worker.
//
// The `tab` CLI talks to this worker through Chrome native messaging
// (com.claude.tab, see ../native/tab_host.py): no remote debugging port, so
// Chrome never shows "Allow remote debugging?". The open native port also keeps
// this worker alive, and it reconnects on its own after sleep or a restart.
// Pages are driven with chrome.debugger, only in tabs this extension opened
// (and tabs those tabs open: popups and target=_blank links are adopted), plus
// the user's own tabs a session attached to with `tab attach`. Those are marked
// `borrowed`: they are handed back when the session ends and never closed.
//
// Lifecycle (the CLI launches Chrome itself when it isn't running):
//   open:  no window in this profile -> new background window with the tab
//          otherwise                -> new background tab in the last-used window
//   close: the reverse — the tab, then the window if this extension created it
//          and nothing else is in it. Tab groups only on request (/tab-group): agent
//          tabs are ungrouped before closing, so Chrome never keeps a saved group.
// A tab lives as long as the agent process (claude/codex) that opened it.

// Bump SCRIPT on every change to this file. Chrome can keep running a cached
// copy of this script even after a restart, and the manifest version alone
// doesn't reveal that; `tab` compares SCRIPT with this file on disk.
const SCRIPT = '2.7.1';
const VERSION = SCRIPT;
const KEY = 'agentTabs';
const ORPHAN_IDLE_MS = 12 * 60 * 60 * 1000;   // tabs with no known owner
const DETACH_MS = 60 * 1000;                  // drop the debugger (and its bar) after this long unused

// ---------- agent tab records ----------
// chrome.storage.local, not .session: records must survive an extension reload
// (2026-09-28 stress test: a reload orphaned every open tab). Tab ids reset when
// Chrome restarts, so stale records are pruned on startup and by the sweeper.
// All writes go through one queue: parallel `tab start`s used to overwrite each
// other's records (lost updates).
let queue = Promise.resolve();
function locked(fn) { const p = queue.then(fn, fn); queue = p.catch(() => {}); return p; }
async function agentTabs() { return (await chrome.storage.local.get(KEY))[KEY] || {}; }
function update(fn) {
  return locked(async () => {
    const t = await agentTabs();
    const r = await fn(t);
    await chrome.storage.local.set({ [KEY]: t });
    return r;
  });
}
function setAgent(tabId, rec) {
  return update((t) => { if (rec) t[tabId] = { ...(t[tabId] || {}), ...rec, touched: Date.now() }; else delete t[tabId]; });
}
function touch(tabId) {
  return update((t) => { if (!t[tabId]) return false; t[tabId].touched = Date.now(); return true; });
}
async function requireAgent(tabId) {
  const rec = (await agentTabs())[tabId];
  try { await chrome.tabs.get(tabId); } catch (e) {
    await setAgent(tabId, null);
    throw new Error('TAB_GONE: the agent tab was closed (by the user or the page)');
  }
  if (!rec) throw new Error(`tab ${tabId} is not an agent tab (only tabs /tab opened can be driven)`);
  return rec;
}

// ---------- windows and tabs ----------
async function normalWindows() { return chrome.windows.getAll({ windowTypes: ['normal'] }); }

async function pickWindow() {
  const wins = await normalWindows();
  if (!wins.length) return null;
  const focused = wins.find((w) => w.focused);
  if (focused) return focused.id;
  try { return (await chrome.windows.getLastFocused({ windowTypes: ['normal'] })).id; } catch (e) { return wins[0].id; }
}

// Where agent tabs go (2026-10-09, the user's call): when the profile already
// has a window, a background tab in that window, never switched to. Only when
// the profile has no window does /tab make its own unfocused one. A hidden tab
// still takes real mouse input, because every agent tab runs with focus
// emulation and an "active" lifecycle (see keepAwake), so clicks and drags land
// in about a second without bringing the tab forward. (Before this, hidden tabs
// got input ~4s per event late, which is why /tab once kept its own window.)
async function agentWindow() {
  const { agentWindowId } = await chrome.storage.local.get('agentWindowId');
  if (agentWindowId != null) {
    try { const w = await chrome.windows.get(agentWindowId); if (w.type === 'normal') return w.id; } catch (e) {}
  }
  return null;
}

// The user's window to put a tab in: the last one they focused, else any.
async function userWindow_() {
  const own = await agentWindow();
  const wins = (await normalWindows()).filter((w) => w.id !== own && !w.incognito);
  if (!wins.length) return null;
  try {
    const lf = await chrome.windows.getLastFocused({ windowTypes: ['normal'] });
    if (wins.some((w) => w.id === lf.id)) return lf.id;
  } catch (e) {}
  return (wins.find((w) => w.focused) || wins[0]).id;
}

let windowCreation = null;   // one background window at a time, even for parallel starts
async function openTabOnce({ url, session, ownerPid }) {
  let windowId = await userWindow_();
  let tab, createdWindow = null, newWindow = false;
  if (windowId != null) {
    // A background tab in the user's window: never active, so their view stays put.
    tab = await chrome.tabs.create({ url: 'about:blank', active: false, windowId });
  } else {
    windowId = await agentWindow();
    if (windowId == null) {
      newWindow = true;
      if (!windowCreation) {
        windowCreation = chrome.windows.create({ focused: false, url: 'about:blank' })
          .then(async (w) => { await chrome.storage.local.set({ agentWindowId: w.id }); return w; })
          .finally(() => setTimeout(() => { windowCreation = null; }, 2000));
        const w = await windowCreation;
        windowId = w.id;
        tab = w.tabs && w.tabs[0] ? w.tabs[0] : (await chrome.tabs.query({ windowId }))[0];
      } else {
        const w = await windowCreation;
        windowId = w.id;
        tab = await chrome.tabs.create({ url: 'about:blank', active: false, windowId });
      }
    } else {
      tab = await chrome.tabs.create({ url: 'about:blank', active: false, windowId });
    }
    createdWindow = windowId;
  }
  await setAgent(tab.id, { since: Date.now(), session: session || null, createdWindow, ownerPid: ownerPid || null });
  await chrome.tabs.update(tab.id, { url });
  return { tabId: tab.id, windowId, createdWindow: newWindow };
}

// A window /tab made can be closed (a `done`) while the next start still holds it:
// the shared creation promise lives 2s, and a user window can close mid-call. Then
// tabs.create fails with "No window with id". Forget that window and try once more
// (2026-12-19: this made stress starts fail right after a done closed the window).
async function openTab(args) {
  try {
    return await openTabOnce(args);
  } catch (e) {
    if (!/No window with id/i.test(String(e && e.message || e))) throw e;
    windowCreation = null;
    await chrome.storage.local.remove('agentWindowId');
    return openTabOnce(args);
  }
}

// The tab the user last had in front, per window, so a popup an agent tab
// opens in the user's window can be sent to the back again.
const lastUserTab = new Map();
chrome.tabs.onActivated.addListener(async ({ tabId, windowId }) => {
  const rec = (await agentTabs())[tabId];
  if (!rec || rec.borrowed) lastUserTab.set(windowId, tabId);
});

// Focus rule (2026-11-01): this extension never asks for focus (no `focused: true`,
// anywhere). An old guard focused "the user's last Chrome window" after agent
// actions, which pulled the user out of whatever app they were in.

// Popups and target=_blank tabs opened BY an agent tab belong to the same
// session: same owner, closed with it (they used to leak).
chrome.tabs.onCreated.addListener(async (tab) => {
  if (tab.openerTabId == null) return;
  const parent = (await agentTabs())[tab.openerTabId];
  if (!parent) return;
  await setAgent(tab.id, { since: Date.now(), session: parent.session, ownerPid: parent.ownerPid, group: parent.group,
                          createdWindow: parent.createdWindow, adoptedFrom: tab.openerTabId });
  chrome.tabs.sendMessage(tab.id, { op: 'mark' }).catch(() => {});
  if (tab.active && lastUserTab.has(tab.windowId) && tab.windowId !== (await agentWindow())) {
    chrome.tabs.update(lastUserTab.get(tab.windowId), { active: true }).catch(() => {});
  }
  // Chrome raises a window when a click opens a tab in it. Send /tab's window
  // back behind the user's windows (focused:false = "next window to the front").
  const agentWin = await agentWindow();
  if (agentWin != null && tab.windowId === agentWin) {
    for (const ms of [150, 600]) setTimeout(async () => {
      try { if ((await chrome.windows.get(agentWin)).focused) await chrome.windows.update(agentWin, { focused: false }); } catch (e) {}
    }, ms);
  }
});

// Stop managing a tab and leave it open: the debugger comes off, the icon comes
// back, the record goes. A dialog the page has up stays for the user to answer.
async function handBack(tabId) {
  await detach(tabId);
  dialogs.delete(tabId);
  chrome.tabs.sendMessage(tabId, { op: 'unmark' }).catch(() => {});
  await setAgent(tabId, null);
}

async function closeTabs({ tabIds }) {
  const t = await agentTabs();
  let closed = 0, released = 0; const windowsToCheck = new Set();
  for (const id of tabIds) {
    const rec = t[id];
    if (!rec) continue;                       // only agent tabs
    if (rec.borrowed) { await handBack(id); released++; continue; }   // the user's tab: never closed
    try {
      const tab = await chrome.tabs.get(id);
      if (rec.createdWindow) windowsToCheck.add(tab.windowId);
      // A pending dialog (alert, beforeunload) can block closing; answer it first.
      if (dialogs.has(id)) { try { await chrome.debugger.sendCommand({ tabId: id }, 'Page.handleJavaScriptDialog', { accept: true }); } catch (e) {} }
      await detach(id);
      if (tab.groupId !== -1) { try { await chrome.tabs.ungroup([id]); } catch (e) {} }  // no saved-group leftovers
      await chrome.tabs.remove(id); closed++;
    } catch (e) { /* already gone */ }
    await setAgent(id, null);
  }
  // Reverse of "no window -> new window": close a window this extension created
  // once nothing but blank tabs is left in it.
  let windowsClosed = 0;
  for (const wid of windowsToCheck) {
    try {
      const tabs = await chrome.tabs.query({ windowId: wid });
      if (tabs.every((x) => /^(about:blank|chrome:\/\/newtab\/?)$/.test(x.url || x.pendingUrl || 'about:blank'))) {
        await chrome.windows.remove(wid); windowsClosed++;
      }
    } catch (e) { windowsClosed++; }        // window already closed with its last tab
  }
  return { closed, released, windowsClosed, windowsLeft: (await normalWindows()).length };
}

// ---------- debugger (page control) ----------
const attached = new Map();   // tabId -> last used ms
const dialogs = new Map();    // tabId -> open JS dialog {type, message, defaultPrompt}
const dialogWaiters = new Map();
const frames = new Map();     // tabId -> Map(sessionId -> {url, targetId})  cross-origin iframes
const netLogs = new Map();    // tabId -> Map(requestId -> entry), only while `tab net start` is on
const NET_MAX = 1000;

async function ensureAttached(tabId) {
  if (attached.has(tabId)) { attached.set(tabId, Date.now()); return; }
  try {
    await chrome.debugger.attach({ tabId }, '1.3');
  } catch (e) {
    if (!/already attached/i.test(String(e.message || e))) throw e;
  }
  attached.set(tabId, Date.now());
  frames.set(tabId, new Map());
  // Dialog events, and a session per cross-origin iframe.
  try { await chrome.debugger.sendCommand({ tabId }, 'Page.enable'); } catch (e) {}
  try {
    await chrome.debugger.sendCommand({ tabId }, 'Target.setAutoAttach',
      { autoAttach: true, waitForDebuggerOnStart: false, flatten: true });
  } catch (e) {}
  await keepAwake(tabId);
  if (netLogs.has(tabId)) { try { await chrome.debugger.sendCommand({ tabId }, 'Network.enable'); } catch (e) {} }
}
// A background tab is "hidden": Chrome stops drawing it and holds real input
// ~4s per event. Focus emulation plus an active lifecycle make the page act as
// if it were in front (visibilityState 'visible', input handled at once), while
// the tab stays where it is (2026-10-09: a 12-step drag went from 66s to 0.6s).
async function keepAwake(tabId) {
  try { await chrome.debugger.sendCommand({ tabId }, 'Emulation.setFocusEmulationEnabled', { enabled: true }); } catch (e) {}
  try { await chrome.debugger.sendCommand({ tabId }, 'Page.setWebLifecycleState', { state: 'active' }); } catch (e) {}
}
async function detach(tabId) {
  frames.delete(tabId);
  netLogs.delete(tabId);
  if (!attached.has(tabId)) return;
  attached.delete(tabId);
  try { await chrome.debugger.detach({ tabId }); } catch (e) {}
}
chrome.debugger.onDetach.addListener((src) => { if (src.tabId != null) { attached.delete(src.tabId); frames.delete(src.tabId); } });

const windowOpens = new Map();   // tabId -> [{url, at}] from Page.windowOpen
function netEvent(tabId, sessionId, method, p) {
  const log = netLogs.get(tabId);
  if (!log) return;
  if (method === 'Network.requestWillBeSent') {
    log.set(p.requestId, { id: p.requestId, method: p.request.method, url: p.request.url, type: p.type, sessionId,
                           started: p.timestamp, status: null, ms: null, failed: null });
    if (log.size > NET_MAX) log.delete(log.keys().next().value);
    return;
  }
  const e = log.get(p.requestId);
  if (!e) return;
  if (method === 'Network.responseReceived') { e.status = p.response.status; e.mime = p.response.mimeType; e.type = p.type; }
  else if (method === 'Network.loadingFinished') { e.ms = Math.round((p.timestamp - e.started) * 1000); e.bytes = p.encodedDataLength; }
  else if (method === 'Network.loadingFailed') { e.ms = Math.round((p.timestamp - e.started) * 1000); e.failed = p.canceled ? 'canceled' : p.errorText; }
}

chrome.debugger.onEvent.addListener(async (src, method, params) => {
  const tabId = src.tabId;
  if (method.startsWith('Network.')) return netEvent(tabId, src.sessionId || null, method, params);
  if (method === 'Page.javascriptDialogOpening') {
    // In a tab /tab opened, leaving is what the agent asked for. In the user's
    // own tab, "Leave this page?" guards their unsaved work, so it gets asked.
    const borrowed = params.type === 'beforeunload' && (await agentTabs())[tabId]?.borrowed;
    if (params.type === 'beforeunload' && !borrowed) {
      // Leaving the page is what the agent asked for (go, close): always allow.
      chrome.debugger.sendCommand({ tabId }, 'Page.handleJavaScriptDialog', { accept: true }).catch(() => {});
      return;
    }
    dialogs.set(tabId, { type: params.type, message: params.message, defaultPrompt: params.defaultPrompt });
    for (const r of dialogWaiters.get(tabId) || []) r(dialogs.get(tabId));
  } else if (method === 'Page.javascriptDialogClosed') {
    dialogs.delete(tabId);
  } else if (method === 'Page.windowOpen') {
    // A link or window.open asked for a new tab. Chrome blocks that from a
    // background tab, so `tab click` reads this and opens the URL itself.
    if (!windowOpens.has(tabId)) windowOpens.set(tabId, []);
    windowOpens.get(tabId).push({ url: params.url, at: Date.now() });
  } else if (method === 'Target.attachedToTarget' && params.targetInfo && params.targetInfo.type === 'iframe') {
    if (!frames.has(tabId)) frames.set(tabId, new Map());
    frames.get(tabId).set(params.sessionId, { url: params.targetInfo.url, targetId: params.targetInfo.targetId });
    if (netLogs.has(tabId)) chrome.debugger.sendCommand({ tabId, sessionId: params.sessionId }, 'Network.enable').catch(() => {});
    chrome.debugger.sendCommand({ tabId, sessionId: params.sessionId }, 'Runtime.runIfWaitingForDebugger').catch(() => {});
  } else if (method === 'Target.detachedFromTarget') {
    frames.get(tabId)?.delete(params.sessionId);
  }
});

function whenDialog(tabId) {
  let resolve;
  const p = new Promise((r) => { resolve = r; });
  if (!dialogWaiters.has(tabId)) dialogWaiters.set(tabId, new Set());
  dialogWaiters.get(tabId).add(resolve);
  return { p, done: () => dialogWaiters.get(tabId)?.delete(resolve) };
}

async function cdp({ tabId, method, params, sessionId }) {
  await requireAgent(tabId);
  await ensureAttached(tabId);
  touch(tabId);
  if (method === 'Page.handleJavaScriptDialog') {
    if (!dialogs.has(tabId)) throw new Error('NO_DIALOG: no dialog is open in the agent tab');
    const d = dialogs.get(tabId);
    await chrome.debugger.sendCommand({ tabId }, method, params || {});
    dialogs.delete(tabId);
    return { handled: d };
  }
  if (dialogs.has(tabId)) {
    const d = dialogs.get(tabId);
    throw new Error(`DIALOG_OPEN: the page is showing a ${d.type} dialog: "${d.message}". ` +
                    'Answer it with `tab dialog accept|dismiss [text]`.');
  }
  // If the command opens a dialog (click -> alert), answer right away instead of
  // hanging until the dialog is closed.
  const w = whenDialog(tabId);
  const target = sessionId ? { tabId, sessionId } : { tabId };
  const send = () => Promise.race([
    chrome.debugger.sendCommand(target, method, params || {}),
    w.p.then((d) => ({ __dialog: d })),
  ]);
  try {
    try { return await send(); }
    catch (e) {
      // Chrome can drop the debugger without us hearing it (2026-11-01: a tab was
      // stuck failing every command). Attach again and retry once.
      if (!/not attached/i.test(String(e.message || e))) throw e;
      attached.delete(tabId);
      await ensureAttached(tabId);
      return await send();
    }
  } finally { w.done(); }
}

// ---------- sweeper ----------
const hostReplies = new Map();
function ownerAlive(pid) {
  return new Promise((resolve) => {
    if (!port) return resolve(true);                 // can't ask: keep the tab
    const rid = Math.random().toString(36).slice(2);
    hostReplies.set(rid, resolve);
    try { port.postMessage({ op: 'ownerAlive', pid, rid }); } catch (e) { hostReplies.delete(rid); resolve(true); }
    setTimeout(() => { if (hostReplies.delete(rid)) resolve(true); }, 5000);
  });
}

async function sweep() {
  const now = Date.now();
  for (const [id, used] of attached) if (now - used > DETACH_MS && !dialogs.has(id) && !netLogs.has(id)) await detach(id);
  const t = await agentTabs();
  for (const [id, v] of Object.entries(t)) {
    const tabId = Number(id);
    try { await chrome.tabs.get(tabId); } catch (e) { await setAgent(tabId, null); continue; }   // stale record
    if (v.borrowed) {                                 // the user's tab: only ever handed back
      if (!v.ownerPid || !(await ownerAlive(v.ownerPid))) await handBack(tabId);
      continue;
    }
    if (v.ownerPid) {
      if (await ownerAlive(v.ownerPid)) continue;     // its agent session still runs
    } else if (now - (v.touched || v.since || 0) < ORPHAN_IDLE_MS) continue;
    try {
      const tab = await chrome.tabs.get(tabId);
      if (tab.active) {
        const w = await chrome.windows.get(tab.windowId);
        if (w.focused) continue;              // never close what the user is looking at
      }
      await closeTabs({ tabIds: [tabId] });
    } catch (e) { await setAgent(tabId, null); }
  }
}

// ---------- request dispatch ----------
const OPS = {
  async ping() { return { version: VERSION, script: SCRIPT, windows: (await normalWindows()).length }; },
  async whoami() {
    const u = await chrome.identity.getProfileUserInfo({ accountStatus: 'ANY' });
    return { email: u.email, version: VERSION };
  },
  open: openTab,
  // Every web tab in this profile, the user's included. Read-only.
  async allTabs() {
    const t = await agentTabs();
    const wins = new Map((await normalWindows()).map((w) => [w.id, w]));
    return (await chrome.tabs.query({}))
      .filter((x) => wins.has(x.windowId) && /^https?:/.test(x.url || ''))
      .map((x) => ({ tabId: x.id, url: x.url, title: x.title, active: x.active, discarded: !!x.discarded,
                     front: x.active && wins.get(x.windowId).focused, session: t[x.id]?.session ?? null }));
  },
  // `tab attach`: take over a tab the user already has open. Checked and recorded
  // under the records queue, so two sessions can't both win the same tab.
  async attach({ tabId, session, ownerPid }) {
    const tab = await chrome.tabs.get(tabId);
    if (!/^https?:/.test(tab.url || '')) throw new Error(`NOT_WEB: ${tab.url}`);
    const held = await update((t) => {
      const rec = t[tabId];
      if (rec) return rec.session === session ? false : (rec.session || 'unknown');
      t[tabId] = { since: Date.now(), touched: Date.now(), session: session || null, ownerPid: ownerPid || null, borrowed: true };
      return false;
    });
    if (held) throw new Error('TAB_HELD: another /tab session is driving that tab');
    if (tab.discarded) await chrome.tabs.reload(tabId);   // Chrome put it to sleep; nothing live to lose
    chrome.tabs.sendMessage(tabId, { op: 'mark' }).catch(() => {});
    return { url: tab.url, woke: !!tab.discarded };
  },
  close: closeTabs,
  cdp,
  async frames({ tabId }) {
    await requireAgent(tabId); await ensureAttached(tabId);
    return [...(frames.get(tabId) || new Map()).entries()].map(([sessionId, f]) => ({ sessionId, url: f.url, targetId: f.targetId }));
  },
  async netStart({ tabId }) {
    await requireAgent(tabId); await ensureAttached(tabId);
    netLogs.set(tabId, new Map());
    await chrome.debugger.sendCommand({ tabId }, 'Network.enable');
    for (const sessionId of (frames.get(tabId) || new Map()).keys()) {
      chrome.debugger.sendCommand({ tabId, sessionId }, 'Network.enable').catch(() => {});
    }
    return { ok: true };
  },
  async netStop({ tabId }) {
    await requireAgent(tabId);
    netLogs.delete(tabId);
    try { await chrome.debugger.sendCommand({ tabId }, 'Network.disable'); } catch (e) {}
    return { ok: true };
  },
  async netList({ tabId }) {
    await requireAgent(tabId);
    const log = netLogs.get(tabId);
    return log ? [...log.values()] : null;
  },
  // Downloads this profile started since `since` (ms epoch).
  async downloads({ since }) {
    const items = await chrome.downloads.search({ startedAfter: new Date(since).toISOString(), orderBy: ['startTime'] });
    return items.map((d) => ({ filename: d.filename, url: d.finalUrl || d.url, state: d.state, bytes: d.bytesReceived, error: d.error || null }));
  },
  async dialog({ tabId }) { return dialogs.get(tabId) || null; },
  async tabinfo({ tabId }) {
    const tab = await chrome.tabs.get(tabId);
    return { url: tab.url, title: tab.title, status: tab.status, windowId: tab.windowId, groupId: tab.groupId,
             active: tab.active, agent: !!(await agentTabs())[tabId] };
  },
  async touch({ tabId }) { return { ok: await touch(tabId) }; },
  // URLs the page asked to open in a new tab since `since` (ms epoch).
  async windowOpens({ tabId, since }) {
    await requireAgent(tabId);
    return (windowOpens.get(tabId) || []).filter((w) => w.at >= (since || 0)).map((w) => w.url);
  },
  // Open a URL as a new agent tab next to tabId, same session and owner (a
  // popup Chrome blocked because its opener was a background tab).
  async openFor({ tabId, url }) {
    const rec = await requireAgent(tabId);
    const opener = await chrome.tabs.get(tabId);
    const tab = await chrome.tabs.create({ url, active: false, windowId: opener.windowId, openerTabId: tabId });
    await setAgent(tab.id, { since: Date.now(), session: rec.session, ownerPid: rec.ownerPid, group: rec.group,
                            createdWindow: rec.createdWindow, adoptedFrom: tabId });
    return { tabId: tab.id };
  },
  // Real mouse input is held for a hidden tab (2026-09-28: one click arrived
  // late, then twice). Wake the page with keepAwake instead of switching tabs,
  // so the user's view never changes; `tab` re-checks visibilityState after.
  async ensureVisible({ tabId }) {
    await requireAgent(tabId);
    const tab = await chrome.tabs.get(tabId);
    if (tab.active) return { visible: true };
    await ensureAttached(tabId);
    await keepAwake(tabId);           // never switch tabs: wake the hidden page instead
    return { visible: true, switched: true };
  },
  // `tab done --keep`: hand the tab to the user; /tab stops managing it.
  // /tab-group: put agent tabs (only) into one named group; reuse groupId when given.
  async group({ tabIds, title, color, groupId }) {
    const t = await agentTabs();
    const ids = (tabIds || []).filter((id) => t[id]);
    if (!ids.length) return { error: 'no agent tabs to group' };
    let gid = null;
    if (groupId != null) { try { await chrome.tabGroups.get(groupId); gid = groupId; } catch (e) {} }
    gid = gid != null ? await chrome.tabs.group({ groupId: gid, tabIds: ids }) : await chrome.tabs.group({ tabIds: ids });
    await chrome.tabGroups.update(gid, { title: title || 'Claude', color: color || 'purple', collapsed: false });
    return { groupId: gid, grouped: ids.length };
  },
  async ungroup({ tabIds }) {
    const t = await agentTabs();
    const ids = (tabIds || []).filter((id) => t[id]);
    if (ids.length) await chrome.tabs.ungroup(ids);
    return { ungrouped: ids.length };
  },
  async release({ tabId }) { await handBack(tabId); return { ok: true }; },
  async list({ session }) {
    const t = await agentTabs();
    const out = [];
    for (const [id, v] of Object.entries(t)) {
      if (session && v.session !== session) continue;
      let info = {};
      try { const tab = await chrome.tabs.get(Number(id)); info = { url: tab.url, title: tab.title }; } catch (e) { continue; }
      out.push({ tabId: Number(id), ...v, ...info });
    }
    return out;
  },
  // Read-only snapshot for tests and `tab inspect`: windows, groups, tab counts.
  async inspect() {
    const wins = await normalWindows();
    const out = [];
    for (const w of wins) {
      const tabs = await chrome.tabs.query({ windowId: w.id });
      const groups = await chrome.tabGroups.query({ windowId: w.id });
      out.push({ windowId: w.id, tabs: tabs.length,
                 groups: groups.map((g) => ({ title: g.title, tabs: tabs.filter((t) => t.groupId === g.id).length })) });
    }
    return out;
  },
  async reload() { setTimeout(() => chrome.runtime.reload(), 100); return { ok: true }; },
  // Tests only.
  async sweepNow({ tabId }) { await sweep(); return { stillOpen: !!(await agentTabs())[tabId] }; },
  async testUserClose({ tabId }) { await chrome.tabs.remove(tabId); return { ok: true }; },
  async testUngroup({ tabId }) { await chrome.tabs.ungroup([tabId]); return { ok: true }; },
  // Tests only: close every tab on the local stress-test site (http://127.0.0.1 / localhost), nothing else.
  async testCloseLocal() {
    const tabs = (await chrome.tabs.query({})).filter((t) => /^http:\/\/127\.0\.0\.1:876[56]\//.test(t.url || t.pendingUrl || ''));
    for (const t of tabs) { try { await detach(t.id); await chrome.tabs.remove(t.id); } catch (e) {} await setAgent(t.id, null); }
    return { closed: tabs.length };
  },
};

let port = null;
async function onRequest(msg) {
  if (msg.reply) { const r = hostReplies.get(msg.reply); hostReplies.delete(msg.reply); if (r) r(!!msg.alive); return; }
  const reply = (body) => { try { port && port.postMessage({ id: msg.id, ...body }); } catch (e) {} };
  const fn = OPS[msg.op];
  if (!fn) return reply({ ok: false, error: `unknown op ${msg.op}` });
  try { reply({ ok: true, result: await fn(msg.args || {}) }); }
  catch (e) { reply({ ok: false, error: String((e && e.message) || e) }); }
}

async function connect() {
  if (port) return;
  try {
    port = chrome.runtime.connectNative('com.claude.tab');
  } catch (e) { port = null; setTimeout(connect, 1000); return; }
  port.onMessage.addListener(onRequest);
  port.onDisconnect.addListener(() => { port = null; setTimeout(connect, 1000); });
  const u = await chrome.identity.getProfileUserInfo({ accountStatus: 'ANY' });
  if (!port) return;      // Chrome refused or dropped the link while we waited; the retry says hello
  port.postMessage({ op: 'hello', email: u.email || null, version: VERSION });
}

async function pruneRecords() {
  await update(async (t) => {
    for (const id of Object.keys(t)) { try { await chrome.tabs.get(Number(id)); } catch (e) { delete t[id]; } }
  });
}

chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (msg && msg.op === 'isAgent' && sender.tab) {
    agentTabs().then((t) => reply({ agent: !!t[sender.tab.id] }));
    return true;
  }
});
chrome.tabs.onRemoved.addListener((tabId) => { attached.delete(tabId); dialogs.delete(tabId); frames.delete(tabId); setAgent(tabId, null); });
chrome.tabs.onUpdated.addListener((tabId, info) => { if (info.status === 'complete') touch(tabId); });
chrome.windows.onRemoved.addListener(async () => {
  if ((await normalWindows()).length === 0) { try { port && port.postMessage({ op: 'noWindows' }); } catch (e) {} }
});
chrome.runtime.onStartup.addListener(() => { pruneRecords(); connect(); });
chrome.runtime.onInstalled.addListener(() => { pruneRecords(); connect(); });
chrome.alarms.create('sweep', { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener(() => { connect(); sweep(); });
connect();
