/* Kitten4 Agent Bridge - background service worker
 * 主动连接本地桥 ws://127.0.0.1:8765/ws ，把 agent 命令路由到
 *   CDP（真实输入/截图）或 content script（DOM/MAIN world）。
 */
'use strict';

const BRIDGE_WS = 'ws://127.0.0.1:8765/ws';
const VERSION = '0.3.0';
const RECONNECT_MIN = 800;
const RECONNECT_MAX = 8000;

let ws = null;
let reconnectDelay = RECONNECT_MIN;
let state = { connected: false, lastError: null, lastPong: 0, tabId: null, url: null };
let cdpAttached = new Set();

/* ---------------- 日志 ---------------- */
function log(...a) { console.log('[k4bg]', ...a); }

/* ---------------- 标签上报 ---------------- */
async function listKittenTabs() {
  const tabs = await chrome.tabs.query({ url: 'https://kitten4.codemao.cn/*' });
  return tabs.map(t => ({ id: t.id, url: t.url, title: t.title, active: !!t.active }));
}

let reportTimer = null;
function reportTabs() {
  // 合并短时间内的多次变更，避免狂发
  if (reportTimer) clearTimeout(reportTimer);
  reportTimer = setTimeout(async () => {
    reportTimer = null;
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    try { send({ type: 'tabs', tabs: await listKittenTabs() }); } catch (e) {}
  }, 400);
}

/* 把"这次操作的是哪个标签"附在结果里，桥用它学习 tab 归属 */
function withTab(result) {
  if (!result || typeof result !== 'object' || Array.isArray(result)) return result;
  if (state.tabId == null) return result;
  return Object.assign({}, result, { _tab: { id: state.tabId, url: state.url } });
}

/* ---------------- WS ---------------- */
function connect() {
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
  try {
    ws = new WebSocket(BRIDGE_WS);
  } catch (e) {
    state.lastError = String(e.message || e);
    return scheduleReconnect();
  }

  ws.onopen = async () => {
    log('bridge connected');
    state.connected = true;
    state.lastError = null;
    reconnectDelay = RECONNECT_MIN;
    // hello 里带上本浏览器的 Kitten4 标签，桥据此把 tabId 路由到正确的浏览器
    let tabs = [];
    try { tabs = await listKittenTabs(); } catch (e) {}
    send({ type: 'hello', role: 'extension', version: VERSION, ua: navigator.userAgent, tabs });
    chrome.action.setBadgeText({ text: 'ON' });
    chrome.action.setBadgeBackgroundColor({ color: '#1a7f37' });
    reportTabs();
  };

  ws.onmessage = async (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch (e) { return; }
    if (msg.type === 'ping') { state.lastPong = Date.now(); send({ type: 'pong', t: msg.t }); return; }
    if (msg.type === 'pong') { state.lastPong = Date.now(); return; }
    if (msg.type === 'call' && msg.id) {
      const t0 = Date.now();
      try {
        const result = await dispatch(msg.tool, msg.args || {});
        const payload = (msg.tool === 'bridge.status') ? result : withTab(result);
        send({ type: 'result', id: msg.id, ok: true, result: payload, ms: Date.now() - t0 });
      } catch (e) {
        send({ type: 'result', id: msg.id, ok: false, error: String(e && e.message || e), ms: Date.now() - t0 });
      }
    }
  };

  ws.onclose = () => {
    state.connected = false;
    chrome.action.setBadgeText({ text: 'OFF' });
    chrome.action.setBadgeBackgroundColor({ color: '#a40e26' });
    scheduleReconnect();
  };

  ws.onerror = () => { state.lastError = 'ws error'; };
}

function scheduleReconnect() {
  setTimeout(connect, reconnectDelay);
  reconnectDelay = Math.min(RECONNECT_MAX, Math.round(reconnectDelay * 1.6));
}

function send(obj) {
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(obj));
}

chrome.alarms.create('k4-keepalive', { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener((a) => { if (a.name === 'k4-keepalive') connect(); });
connect();

/* ---------------- 目标标签 ---------------- */
async function pickTab(args) {
  if (args && args.tabId) return args.tabId;
  if (state.tabId) {
    try { const t = await chrome.tabs.get(state.tabId); if (t && /kitten4\.codemao\.cn/.test(t.url || '')) return t.id; } catch (e) {}
  }
  const tabs = await chrome.tabs.query({ url: 'https://kitten4.codemao.cn/*' });
  if (!tabs.length) throw new Error('没有打开的 Kitten4 标签页');
  state.tabId = tabs[0].id;
  state.url = tabs[0].url;
  return tabs[0].id;
}

/* ---------------- CDP ---------------- */
async function cdp(tabId, method, params) {
  if (!cdpAttached.has(tabId)) {
    await chrome.debugger.attach({ tabId }, '1.3');
    cdpAttached.add(tabId);
  }
  const r = await chrome.debugger.sendCommand({ tabId }, method, params || {});
  return r;
}

chrome.debugger.onDetach.addListener((src) => { if (src.tabId) cdpAttached.delete(src.tabId); });
chrome.tabs.onRemoved.addListener((id) => cdpAttached.delete(id));

async function cdpMouse(tabId, type, x, y, extra) {
  const base = { type, x, y, modifiers: 0, button: 'left', clickCount: 1, pointerType: 'mouse' };
  return cdp(tabId, 'Input.dispatchMouseEvent', Object.assign(base, extra || {}));
}

async function cdpClick(tabId, x, y, dbl) {
  await cdpMouse(tabId, 'mouseMoved', x, y, { button: 'none', buttons: 0 });
  await cdpMouse(tabId, 'mousePressed', x, y, { buttons: 1, clickCount: 1 });
  await cdpMouse(tabId, 'mouseReleased', x, y, { buttons: 0, clickCount: 1 });
  if (dbl) {
    await cdpMouse(tabId, 'mousePressed', x, y, { buttons: 1, clickCount: 2 });
    await cdpMouse(tabId, 'mouseReleased', x, y, { buttons: 0, clickCount: 2 });
  }
}

async function cdpDrag(tabId, from, to, steps) {
  steps = steps || 25;
  await cdpMouse(tabId, 'mouseMoved', from.x, from.y, { button: 'none', buttons: 0 });
  await cdpMouse(tabId, 'mousePressed', from.x, from.y, { buttons: 1 });
  for (let i = 1; i <= steps; i++) {
    const t = i / steps;
    await cdpMouse(tabId, 'mouseMoved', Math.round(from.x + (to.x - from.x) * t), Math.round(from.y + (to.y - from.y) * t), { buttons: 1 });
    await new Promise(r => setTimeout(r, 12));
  }
  await cdpMouse(tabId, 'mouseReleased', to.x, to.y, { buttons: 0 });
}

/* ---------------- 命令分发 ---------------- */
async function dispatch(tool, args) {
  // 全局工具
  if (tool === 'bridge.status') return Object.assign({}, state, { cdpTabs: [...cdpAttached] });
  if (tool === 'tab.open') {
    const tab = await chrome.tabs.create({ url: args.url || 'https://kitten4.codemao.cn/' });
    state.tabId = tab.id;
    return { tabId: tab.id, url: tab.url };
  }
  if (tool === 'tab.list') {
    const tabs = await chrome.tabs.query({ url: 'https://kitten4.codemao.cn/*' });
    return tabs.map(t => ({ id: t.id, url: t.url, title: t.title, active: t.active }));
  }
  if (tool === 'tab.focus') {
    const id = await pickTab(args);
    await chrome.tabs.update(id, { active: true });
    return { tabId: id };
  }
  if (tool === 'tab.probe') {
    const id = await pickTab(args);
    try {
      const r = await chrome.tabs.sendMessage(id, { __k4: 1, cmd: { method: 'ping', params: {} } });
      return { tabId: id, alive: !!(r && r.ok), detail: r };
    } catch (e) {
      return { tabId: id, alive: false, error: String(e && e.message || e) };
    }
  }
  if (tool === 'tab.reload') {
    const id = await pickTab(args);
    const timeout = Number(args.timeout || 40000);
    await chrome.tabs.reload(id, { bypassCache: !!args.hard });
    if (args.wait === false) return { tabId: id, reloaded: true, waited: false };
    // 轮询：标签 status=complete 且 content script 的 ping 能通
    const t0 = Date.now();
    let alive = false, status = 'loading', tries = 0;
    while (Date.now() - t0 < timeout) {
      await new Promise(r => setTimeout(r, 400));
      tries++;
      try {
        const t = await chrome.tabs.get(id);
        status = t.status;
      } catch (e) { break; }
      if (status !== 'complete') continue;
      try {
        const r = await chrome.tabs.sendMessage(id, { __k4: 1, cmd: { method: 'ping', params: {} } });
        if (r && r.ok) { alive = true; break; }
      } catch (e) { /* content script 还没注入好 */ }
    }
    const tab = await chrome.tabs.get(id);
    return { tabId: id, reloaded: true, status, contentAlive: alive,
             ms: Date.now() - t0, tries, url: tab.url };
  }

  const tabId = await pickTab(args);

  // CDP 前缀
  if (tool.startsWith('cdp.')) {
    const op = tool.slice(4);
    if (op === 'screenshot') {
      const shot = await cdp(tabId, 'Page.captureScreenshot', { format: args.format || 'png', captureBeyondViewport: !!args.full });
      return { format: args.format || 'png', base64: shot.data, len: shot.data.length };
    }
    if (op === 'click') { await cdpClick(tabId, args.x, args.y, args.dbl); return { ok: true, x: args.x, y: args.y, trusted: true }; }
    if (op === 'drag') { await cdpDrag(tabId, args.from, args.to, args.steps); return { ok: true, trusted: true }; }
    if (op === 'move') { await cdpMouse(tabId, 'mouseMoved', args.x, args.y, { button: 'none', buttons: 0 }); return { ok: true }; }
    if (op === 'wheel') { await cdp(tabId, 'Input.dispatchMouseEvent', { type: 'mouseWheel', x: args.x || 400, y: args.y || 300, deltaX: args.dx || 0, deltaY: args.dy || 0 }); return { ok: true }; }
    if (op === 'type') { await cdp(tabId, 'Input.insertText', { text: args.text }); return { ok: true, len: args.text.length }; }
    if (op === 'key') {
      const k = { key: args.key, code: args.code || args.key, windowsVirtualKeyCode: args.vk || 0 };
      await cdp(tabId, 'Input.dispatchKeyEvent', Object.assign({ type: 'keyDown' }, k));
      await cdp(tabId, 'Input.dispatchKeyEvent', Object.assign({ type: 'keyUp' }, k));
      return { ok: true };
    }
    if (op === 'eval') {
      const r = await cdp(tabId, 'Runtime.evaluate', { expression: args.code, awaitPromise: true, returnByValue: true, userGesture: true });
      if (r.exceptionDetails) throw new Error(r.exceptionDetails.text || 'eval error');
      return { value: r.result && r.result.value };
    }
    throw new Error('unknown cdp op: ' + op);
  }

  // 其余走 content script
  const loc = tool.startsWith('main.') ? 'main' : 'content';
  const method = loc === 'main' ? tool.slice(5) : tool;
  const res = await chrome.tabs.sendMessage(tabId, { __k4: 1, cmd: { loc, method, params: args } }, { frameId: args.frameId || 0 });
  if (!res) throw new Error('no response from content script');
  if (!res.ok) throw new Error(res.error);
  return res.result;
}

/* ---------------- popup 通信 ---------------- */
chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || msg.__k4ui !== 1) return;
  if (msg.op === 'status') { sendResponse(Object.assign({}, state, { wsUrl: BRIDGE_WS })); return true; }
  if (msg.op === 'reconnect') {
    try { if (ws) ws.close(); } catch (e) {}
    ws = null; reconnectDelay = RECONNECT_MIN; connect();
    sendResponse({ ok: true });
    return true;
  }
  if (msg.op === 'detachAll') {
    Promise.all([...cdpAttached].map(id => chrome.debugger.detach({ tabId: id }).catch(() => {})))
      .then(() => { cdpAttached.clear(); sendResponse({ ok: true }); });
    return true;
  }
  if (msg.op === 'selftest') {
    (async () => {
      const out = [];
      try {
        const id = await pickTab();
        out.push({ step: 'tab', ok: true, tabId: id });
        const st = await dispatch('page.state', { tabId: id });
        out.push({ step: 'page.state', ok: true, data: st });
        const caps = await dispatch('main.caps', { tabId: id });
        out.push({ step: 'main.caps', ok: true, data: caps });
      } catch (e) { out.push({ step: 'fail', ok: false, error: String(e.message || e) }); }
      sendResponse({ ok: out.every(x => x.ok), out });
    })();
    return true;
  }
});

chrome.tabs.onUpdated.addListener((id, info, tab) => {
  if (info.status === 'complete' && /kitten4\.codemao\.cn/.test(tab.url || '')) {
    state.tabId = id; state.url = tab.url;
    reportTabs();
  }
});

chrome.tabs.onRemoved.addListener((id) => {
  cdpAttached.delete(id);
  if (state.tabId === id) { state.tabId = null; state.url = null; }
  reportTabs();
});

chrome.tabs.onCreated.addListener(() => reportTabs());
