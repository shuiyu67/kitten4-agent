/* Kitten4 Agent Bridge - popup */
'use strict';

const $ = (id) => document.getElementById(id);

function paint(s) {
  $('dot').classList.toggle('on', !!s.connected);
  $('connText').textContent = s.connected ? '已连接桥' : ('未连接' + (s.lastError ? ' · ' + s.lastError : ''));
  $('wsUrl').textContent = s.wsUrl || '-';
  $('tabText').textContent = s.tabId ? ('tab ' + s.tabId) : '未找到 Kitten4 标签';
  const cdp = s.cdpTabs && s.cdpTabs.length ? s.cdpTabs.join(', ') : '未附加';
  $('cdpText').textContent = cdp;
}

function show(obj) {
  $('out').textContent = typeof obj === 'string' ? obj : JSON.stringify(obj, null, 2);
}

function refresh() {
  chrome.runtime.sendMessage({ __k4ui: 1, op: 'status' }, (s) => {
    if (chrome.runtime.lastError) { show('SW 无响应：' + chrome.runtime.lastError.message); return; }
    paint(s || {});
  });
}

$('btnReconnect').onclick = () => {
  chrome.runtime.sendMessage({ __k4ui: 1, op: 'reconnect' }, () => { show('已请求重连'); refresh(); });
};

$('btnOpen').onclick = () => {
  chrome.tabs.create({ url: 'https://kitten4.codemao.cn/' }, () => { show('已打开 Kitten4'); refresh(); });
};

$('btnDetach').onclick = () => {
  chrome.runtime.sendMessage({ __k4ui: 1, op: 'detachAll' }, (r) => { show(r || '已解除'); refresh(); });
};

$('btnTest').onclick = () => {
  show('自检中…');
  chrome.runtime.sendMessage({ __k4ui: 1, op: 'selftest' }, (r) => {
    if (chrome.runtime.lastError) { show('自检失败：' + chrome.runtime.lastError.message); return; }
    show(r);
  });
};

refresh();
setInterval(refresh, 1500);
