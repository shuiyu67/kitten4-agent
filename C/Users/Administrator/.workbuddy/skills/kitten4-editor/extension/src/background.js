/* Kitten4 Agent Bridge - background service worker
 * 主动连接本地桥 ws://127.0.0.1:8765/ws ，把 agent 命令路由到
 *   CDP（真实输入/截图）或 content script（DOM/MAIN world）。
 */
'use strict';

const BRIDGE_WS = 'ws://127.0.0.1:8765/ws';
const VERSION = '0.5.0';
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
/* CDP 调用。加两层保护：
   1) 扩展刚重启时 chrome.debugger.attach 偶尔永久挂起（上一个 SW 的会话没清干净），
      所以必须有超时，超时就丢掉缓存的已附加状态，下次重新 attach；
   2) sendCommand 在页面导航/渲染进程重建期间也可能不返回。 */
async function cdp(tabId, method, params, timeoutMs) {
  const to = timeoutMs || 8000;
  const run = async () => {
    if (!cdpAttached.has(tabId)) {
      await chrome.debugger.attach({ tabId }, '1.3');
      cdpAttached.add(tabId);
    }
    return chrome.debugger.sendCommand({ tabId }, method, params || {});
  };
  let timer = null;
  const guard = new Promise((_, rej) => {
    timer = setTimeout(() => {
      cdpAttached.delete(tabId);
      try { chrome.debugger.detach({ tabId }); } catch (e) {}
      rej(new Error('cdp.' + method + ' 超时（调试会话已重置，下次调用会重新附加）'));
    }, to);
  });
  try {
    return await Promise.race([run(), guard]);
  } finally {
    clearTimeout(timer);
  }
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

/* ---------------- 组合能力：MAIN 定位 + CDP 真实输入 ---------------- */
/* 页面内调用加超时：MV3 的 SW 或页面在动画/重渲染时偶发不回应，
   不设超时会把整条调用拖到桥的 30s 上限，排查时完全看不出卡在哪一步。 */
async function mainCall(tabId, method, params, timeoutMs) {
  const to = timeoutMs || 6000;
  const p = chrome.tabs.sendMessage(tabId,
    { __k4: 1, cmd: { loc: 'main', method, params: params || {} } }, { frameId: 0 });
  let timer = null;
  const guard = new Promise((_, rej) => { timer = setTimeout(() => rej(new Error('main.' + method + ' 超时')), to); });
  let r;
  try {
    r = await Promise.race([p, guard]);
  } finally {
    clearTimeout(timer);
  }
  if (!r) throw new Error('no response from content script');
  if (!r.ok) throw new Error(r.error);
  return r.result;
}

const sleep = (ms) => new Promise(r => setTimeout(r, ms));

/* 反复查询直到出现（或超时）。
   返回的是「真的点得到」的坐标：ui.point 会在元素矩形内网格扫描，
   跳过被浮层压住的位置（Kitten4 工具箱上有 + 按钮和滚动提示两个浮层）。 */
async function waitPoint(tabId, args, timeout) {
  const t0 = Date.now();
  let last = null;
  while (Date.now() - t0 < (timeout || 4000)) {
    try {
      const f = await mainCall(tabId, 'ui.point', args);
      if (f && f.found) return f;
      last = f;
    } catch (e) { last = e.message; }
    await sleep(120);
  }
  throw new Error('等待可点元素超时: ' + JSON.stringify(args) + ' / ' + JSON.stringify(last));
}

/* 兼容旧调用：仍返回 ui.find 结构（非坐标求解） */
async function waitFind(tabId, args, timeout) {
  const t0 = Date.now();
  let last = null;
  while (Date.now() - t0 < (timeout || 4000)) {
    try {
      const f = await mainCall(tabId, 'ui.find', Object.assign({ limit: 1 }, args));
      if (f && f.found && f.items && f.items.length) return f.items[0];
      last = f;
    } catch (e) { last = e.message; }
    await sleep(120);
  }
  throw new Error('等待元素超时: ' + JSON.stringify(args) + ' / ' + JSON.stringify(last));
}

/* 点到为止：求解命中点 → CDP 真点 → 可选校验 */
async function clickSmart(tabId, args, timeout) {
  const pt = await waitPoint(tabId, {
    selector: args.selector, text: args.text, scope: args.scope
  }, timeout || 4000);
  await cdpClick(tabId, pt.x, pt.y, !!args.dbl);
  return pt;
}

async function uiClickReal(tabId, args) {
  const pt = await clickSmart(tabId, args, args.timeout || 4000);
  return { ok: true, hit: pt };
}

async function typeInto(tabId, text) {
  await cdp(tabId, 'Input.dispatchKeyEvent', { type: 'keyDown', modifiers: 2, key: 'a', code: 'KeyA', windowsVirtualKeyCode: 65 });
  await cdp(tabId, 'Input.dispatchKeyEvent', { type: 'keyUp', modifiers: 2, key: 'a', code: 'KeyA', windowsVirtualKeyCode: 65 });
  await sleep(60);
  await cdp(tabId, 'Input.insertText', { text: String(text) });
}

/* 新建变量/列表：分类 → +按钮 → 弹窗输入 → 确定，全程自动定位 */
/* 把标签页真正拉到前台。
   页面处于 hidden 状态时，Chrome 不跑 CSS 过渡也不刷 rAF —— Kitten4 的
   flyout 滑入、弹窗淡入全部停在半路，表现就是「元素明明在，点下去没反应」。
   所以任何依赖动画的 UI 操作前都要先确保可见。 */
async function focusTab(tabId) {
  try { await chrome.tabs.update(tabId, { active: true }); } catch (e) {}
  try {
    const tab = await chrome.tabs.get(tabId);
    if (tab && tab.windowId) {
      await chrome.windows.update(tab.windowId, { state: 'normal', focused: true });
    }
  } catch (e) {}
  try {
    const w = await cdp(tabId, 'Browser.getWindowForTarget', {});
    if (w && w.windowId) {
      await cdp(tabId, 'Browser.setWindowBounds', {
        windowId: w.windowId,
        bounds: { left: 40, top: 40, width: 1400, height: 900, windowState: 'normal' }
      });
    }
  } catch (e) {}
  try { await cdp(tabId, 'Page.bringToFront', {}); } catch (e) {}
  // 桌面会话不可见（最小化 / RDP 断开）时窗口拉不出来，但可以把页面生命周期
  // 强行标成 active —— 这样 rAF 不再被节流，Kitten4 的滑入动画才会真的跑起来。
  try { await cdp(tabId, 'Page.setWebLifecycleState', { state: 'active' }); } catch (e) {}
  try { await cdp(tabId, 'Emulation.setFocusEmulationEnabled', { enabled: true }); } catch (e) {}
  await sleep(250);
  const v = await mainCall(tabId, 'ui.vis', {}).catch(() => ({ vis: 'unknown' }));
  return { vis: v.vis, hidden: !!v.hidden, focus: !!v.focus };
}

/* 确保页面可见；不可见就尽量拉起来，仍不可见则明确报错，别让调用方在黑暗里重试 */
async function ensureVisible(tabId) {
  const v = await mainCall(tabId, 'ui.vis', {}).catch(() => ({ vis: 'unknown' }));
  if (v.vis === 'visible') return v;
  const after = await focusTab(tabId);
  if (after.vis !== 'visible') {
    throw new Error('浏览器窗口处于隐藏/最小化状态（visibilityState=' + after.vis + '），' +
      '动画不会执行，UI 操作必然失败。请把受控的 Edge 窗口恢复出来再试');
  }
  return after;
}

/* 关掉任何残留的 Kitten4 弹窗。
   它的遮罩 CUI-dialog-mask 是全屏的，有弹窗没关掉时，后面所有点击都被吃掉，
   表现为「坐标明明对，点下去什么都没发生」。三条路依次试：取消 → 右上角关闭 → Esc。 */
async function closeDialogs(tabId) {
  let closed = false;
  for (let round = 0; round < 3; round++) {
    const dlg = await mainCall(tabId, 'ui.find', { selector: '[class*="old-k4-dialog"]', limit: 1 }).catch(() => ({ found: false }));
    if (!dlg.found) return closed;
    const tries = [
      { selector: '[class*="old-k4-dialog"] [class*="CUI-button"]', text: '取消' },
      { selector: '.CUI-dialog-btn-close' },
      { selector: '[class*="dialog"] [class*="close"]' }
    ];
    let acted = false;
    for (const t of tries) {
      const b = await mainCall(tabId, 'ui.find', Object.assign({ limit: 1 }, t)).catch(() => ({ found: false }));
      if (b.found) {
        await cdpClick(tabId, b.items[0].x, b.items[0].y, false);
        acted = true; break;
      }
    }
    if (!acted) {
      await cdp(tabId, 'Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
      await cdp(tabId, 'Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
    }
    closed = true;
    await sleep(400);
  }
  const still = await mainCall(tabId, 'ui.find', { selector: '[class*="old-k4-dialog"]', limit: 1 }).catch(() => ({ found: false }));
  if (still.found) throw new Error('有弹窗关不掉，请手动关一下（或重启浏览器实例）');
  return closed;
}

async function varAdd(tabId, args) {
  const steps = [];
  try {
    return await varAddInner(tabId, args, steps);
  } catch (e) {
    return { ok: false, error: String(e && e.message || e), name: args.name, kind: args.kind, steps };
  }
}

async function varAddInner(tabId, args, steps) {
  const name = args.name;
  if (!name) throw new Error('缺少 name');
  const kind = args.kind === 'list' ? '列表' : '变量';
  const T0 = Date.now();
  const mark = (n) => steps.push({ step: n, ms: Date.now() - T0 });
  // 动画一律关掉：窗口不可见时过渡不跑，flyout 会卡在滑入半路
  await mainCall(tabId, 'ui.anim', { on: true }).catch(() => {});
  mark('animOff');
  const vis = await mainCall(tabId, 'ui.vis', {}).catch(() => ({ vis: 'unknown' }));
  if (vis.vis !== 'visible') await focusTab(tabId).catch(() => {});
  steps.push({ step: 'prep', vis: (await mainCall(tabId, 'ui.vis', {}).catch(() => ({ vis: '?' }))).vis, ms: Date.now() - T0 });

  // 已存在就直接返回（幂等，省掉整轮 UI 操作）
  try {
    const have = await mainCall(tabId, 'var.list', { kind: args.kind === 'list' ? 'list' : 'var' });
    if ((have.items || []).some(x => x.name === name)) {
      return { ok: true, existed: true, name, kind: args.kind === 'list' ? 'list' : 'var' };
    }
  } catch (e) {}

  // 上一轮如果留下没关的弹窗，遮罩会吃掉后面所有点击 —— 先取消掉
  if (await closeDialogs(tabId)) {
    steps.push({ step: 'closedStaleDialog' });
    await sleep(400);
  }

  // 确保目标分类展开。实测要点：
  //  - 分类行是 toggle，盲点会点反，所以先读 flyout.state 再决定点不点；
  //  - 分类行中心被工具箱浮层压住（滚动提示 / 固定的 + 按钮），必须用命中点求解；
  //  - 「+变量 / +列表」按钮是 React 常驻渲染的，不在 flyout 内，不用的那个被停到 -9840；
  //  - 刚展开时第一次点「+」会被覆盖层挂载吃掉，所以点完要校验弹窗真的出现。
  let inp = null;
  for (let attempt = 0; attempt < 3 && !inp; attempt++) {
    let st = await mainCall(tabId, 'flyout.state', {});
    steps.push({ step: 'state#' + attempt, open: st.open, selected: st.selected, rect: st.rect, ms: Date.now() - T0 });

    // 重试时强制「关→开」一次：页面刚加载完首次展开，flyout 有时停在左侧占位位置
    // （x≈240，压在造型面板下面，点不动），重新展开一次才会归位到工具箱右侧。
    if (attempt > 0 && st.open && st.selected === kind) {
      const rp = await mainCall(tabId, 'toolbox.reveal', { text: kind }).catch(() => ({ found: false }));
      if (rp.found) {
        await cdpClick(tabId, rp.x, rp.y, false);
        await sleep(350);
        await cdpClick(tabId, rp.x, rp.y, false);
        await sleep(450);
        steps.push({ step: 'reopen', at: [rp.x, rp.y] });
        st = await mainCall(tabId, 'flyout.state', {});
      }
    }

    if (!(st.open && st.selected === kind)) {
      // 分类行可能被折在工具箱下面，先滚到可视区再点
      const pt = await mainCall(tabId, 'toolbox.reveal', { text: kind }).catch(e => ({ found: false, error: e.message }));
      if (!pt.found) { steps.push({ step: 'noRow', why: pt.error }); await sleep(250); continue; }
      await cdpClick(tabId, pt.x, pt.y, false);
      steps.push({ step: 'category', at: [pt.x, pt.y], ms: Date.now() - T0 });

      for (let w = 0; w < 18; w++) {
        await sleep(100);
        st = await mainCall(tabId, 'flyout.state', {});
        if (st.open && st.selected === kind) break;
      }
      if (!(st.open && st.selected === kind)) { steps.push({ step: 'stillClosed', sel: st.selected, open: st.open }); continue; }
    }

    // 「+变量 / +列表」按钮：add_variable_btn 只是占位层，真正可点的是压在上面的 CUI 按钮，
    // 命中测试会判成「不是它自己」，所以这里直接用 rect 中心点，靠弹窗是否出现来校验。
    // 点 flyout 顶部的「+变量 / +列表」横条。坐标由 flyout 自身矩形推出，
    // 不用那个 React 元素的 rect（动画期间会读到上一轮的位置）。
    let hit = null;
    for (let w = 0; w < 30; w++) {
      const s = await mainCall(tabId, 'flyout.state', {});
      if (s.open && s.selected === kind && s.barPoint && s.rect && s.rect[2] > 80) { hit = s.barPoint; break; }
      await sleep(100);
    }
    if (!hit) { steps.push({ step: 'noAddBtn' }); continue; }
    // 点之前清一次残留遮罩：有遮罩时坐标再对也点不动
    if (await closeDialogs(tabId)) steps.push({ step: 'clearedBeforeClick' });
    await sleep(250);
    await cdpClick(tabId, hit.x, hit.y, false);
    steps.push({ step: 'addBtn', at: [hit.x, hit.y], ms: Date.now() - T0 });

    for (let w = 0; w < 20; w++) {
      await sleep(120);
      const probe = await mainCall(tabId, 'ui.find', { selector: '[class*="old-k4-dialog"] input', limit: 1 });
      if (probe.found) { inp = probe.items[0]; break; }
    }
  }
  if (!inp) throw new Error('打不开「+ ' + kind + '」对话框');
  await cdpClick(tabId, inp.x, inp.y, false);
  await sleep(120);
  // 优先用页面内 React 兼容写入；写不进去再退回 CDP 键盘输入
  let filled = null;
  try { filled = await mainCall(tabId, 'ui.fill', { selector: '[class*="old-k4-dialog"] input', text: name }); } catch (e) {}
  if (!filled || !filled.len) { await typeInto(tabId, name); }
  steps.push({ step: 'input', at: [inp.x, inp.y], value: filled && filled.value, ms: Date.now() - T0 });
  await sleep(220);

  const ok = await waitFind(tabId, { selector: '[class*="old-k4-dialog"] [class*="CUI-button"]', text: '确定' }, 3000);
  await cdpClick(tabId, ok.x, ok.y, false);
  steps.push({ step: 'confirm', at: [ok.x, ok.y], ms: Date.now() - T0 });
  await sleep(450);

  const closed = await mainCall(tabId, 'ui.find', { selector: '[class*="old-k4-dialog"]' });
  return { ok: !closed.found, name, kind, steps };
}

/* 运行 / 停止：Kitten4 的按钮文本会在「开始」「停止」之间切换。
   做成幂等：要 start 时如果已在运行，先停再开（方便反复跑改过的程序）。 */
async function runAction(tabId, args) {
  await ensureVisible(tabId);
  const act = args.action || 'start';
  const cur = await mainCall(tabId, 'ui.find', { selector: '[class*="btn_trigger"],[class*="btn-start"]', limit: 4 });
  const labels = (cur.items || []).map(i => i.text);
  const running = labels.indexOf('停止') >= 0;

  if (act === 'start' && running) {
    const stopBtn = cur.items[labels.indexOf('停止')];
    await cdpClick(tabId, stopBtn.x, stopBtn.y, false);
    await sleep(400);
  }

  const label = act === 'stop' ? '停止' : '开始';
  let it = null;
  try {
    it = await waitFind(tabId, { selector: '[class*="btn_trigger"],[class*="btn-start"]', text: label }, 3000);
  } catch (e) {
    const sel = act === 'stop' ? '[class*="btn-stop"]' : '[class*="btn-start"]';
    it = await waitFind(tabId, { selector: sel }, 3000);
  }
  await cdpClick(tabId, it.x, it.y, false);
  await sleep(400);
  const after = await mainCall(tabId, 'ui.find', { selector: '[class*="btn_trigger"]', limit: 8 });
  return { ok: true, action: act, wasRunning: running, hit: it, now: (after.items || []).map(i => i.text) };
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

  // bg.* = 需要 CDP 真实输入的组合操作（MAIN 侧只负责定位）
  if (tool.startsWith('bg.')) {
    const op = tool.slice(3);
    if (op === 'uiClick') return uiClickReal(tabId, args);
    if (op === 'focus') return focusTab(tabId);
    if (op === 'varAdd') return varAdd(tabId, args);
    if (op === 'run') return runAction(tabId, args);
    throw new Error('unknown bg op: ' + op);
  }

  // CDP 前缀
  if (tool.startsWith('cdp.')) {
    const op = tool.slice(4);
    if (op === 'screenshot') {
      const opt = { format: args.format || 'png', captureBeyondViewport: !!args.full };
      if (args.clip) {
        const c = args.clip;
        opt.clip = { x: +c.x || 0, y: +c.y || 0, width: +c.width, height: +c.height, scale: c.scale || 1 };
        delete opt.captureBeyondViewport;
      }
      const shot = await cdp(tabId, 'Page.captureScreenshot', opt);
      return { format: args.format || 'png', base64: shot.data, len: shot.data.length, clip: opt.clip || null };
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
