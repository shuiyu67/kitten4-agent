/* Kitten4 Agent Bridge - ISOLATED world content script
 * 职责：SW <-> 页面 的通道；DOM 级操作（合成事件、坐标、读取）。
 * 不直接碰页面 JS 对象（那在 MAIN world，见 inject-main.js）。
 */
(function () {
  'use strict';
  if (window.__K4_CONTENT__) return;
  window.__K4_CONTENT__ = true;

  var nonce = 'n' + Math.random().toString(36).slice(2) + Date.now().toString(36);
  var seq = 0;
  var pending = new Map();
  var mainReady = false;

  /* ---------------- MAIN world RPC ---------------- */
  function mainCall(method, params, timeout) {
    return new Promise(function (resolve, reject) {
      var id = 'c' + (++seq);
      var timer = setTimeout(function () { pending.delete(id); reject(new Error('main timeout: ' + method)); }, timeout || 20000);
      pending.set(id, { resolve: resolve, reject: reject, timer: timer });
      window.postMessage({ __k4bridge__: 1, id: id, method: method, params: params || {}, nonce: nonce }, location.origin);
    });
  }

  window.addEventListener('message', function (e) {
    var d = e.data;
    if (!d || d.__k4bridge__ !== 1 || !d.id) return;
    if (e.source !== window) return;
    if (d.method) return;   // 这是自己刚发出去的请求，不是响应
    var p = pending.get(d.id);
    if (!p) return;
    pending.delete(d.id);
    clearTimeout(p.timer);
    if (d.ok) p.resolve(d.result);
      else { var er = new Error(d.error || 'main error'); if (d.stack) er.stack = d.stack; p.reject(er); }
  });

  // 握手：MAIN world 是 document_start 注入，先打几次直到应答
  (function handshake(tries) {
    tries = tries || 0;
    mainCall('hello', {}, 1500).then(function () {
      mainReady = true;
    }).catch(function () {
      if (tries < 20) setTimeout(function () { handshake(tries + 1); }, 500);
    });
  })();

  /* ---------------- DOM 工具 ---------------- */
  function rectOf(el) {
    var r = el.getBoundingClientRect();
    return { x: r.left, y: r.top, w: r.width, h: r.height, cx: r.left + r.width / 2, cy: r.top + r.height / 2 };
  }

  function pick(sel) {
    if (!sel) return null;
    return document.querySelector(sel);
  }

  function firePointer(el, type, x, y, buttons) {
    var base = {
      bubbles: true, cancelable: true, composed: true, view: window,
      clientX: x, clientY: y, screenX: x, screenY: y,
      button: 0, buttons: buttons === undefined ? (type === 'mouseup' || type === 'click' ? 0 : 1) : buttons,
      pointerId: 1, pointerType: 'mouse', isPrimary: true
    };
    try { el.dispatchEvent(new PointerEvent(type.replace('mouse', 'pointer'), base)); } catch (e) {}
    el.dispatchEvent(new MouseEvent(type, base));
  }

  function clickAt(el, x, y, dbl) {
    var r = rectOf(el);
    x = x === undefined ? r.cx : x;
    y = y === undefined ? r.cy : y;
    firePointer(el, 'mousemove', x, y, 0);
    firePointer(el, 'mousedown', x, y, 1);
    firePointer(el, 'mouseup', x, y, 0);
    firePointer(el, 'click', x, y, 0);
    if (dbl) {
      firePointer(el, 'mousedown', x, y, 1);
      firePointer(el, 'mouseup', x, y, 0);
      firePointer(el, 'click', x, y, 0);
      el.dispatchEvent(new MouseEvent('dblclick', { bubbles: true, cancelable: true, view: window, clientX: x, clientY: y }));
    }
    return { x: Math.round(x), y: Math.round(y) };
  }

  function stepDrag(el, from, to, steps) {
    steps = steps || 24;
    firePointer(el, 'mousemove', from.x, from.y, 0);
    firePointer(el, 'mousedown', from.x, from.y, 1);
    for (var i = 1; i <= steps; i++) {
      var t = i / steps;
      var x = from.x + (to.x - from.x) * t;
      var y = from.y + (to.y - from.y) * t;
      var target = document.elementFromPoint(x, y) || el;
      firePointer(target, 'mousemove', x, y, 1);
      // 部分实现只监听 document 上的移动
      document.dispatchEvent(new MouseEvent('mousemove', { bubbles: true, clientX: x, clientY: y, buttons: 1 }));
    }
    var endEl = document.elementFromPoint(to.x, to.y) || el;
    firePointer(endEl, 'mouseup', to.x, to.y, 0);
    return { from: from, to: to, steps: steps };
  }

  /* ---------------- 命令表 ---------------- */
  var local = {
    'ping': function () {
      return { ok: true, v: 1, t: Date.now(), ready: document.readyState };
    },
    'page.state': function () {
      var blocks = document.querySelectorAll('g.blocklyDraggable').length;
      var canvas = document.querySelector('canvas');
      var cr = canvas ? rectOf(canvas) : null;
      return {
        url: location.href,
        title: document.title,
        ready: document.readyState,
        frames: window.top === window ? 'top' : 'child',
        blockCount: blocks,
        flyoutCount: document.querySelectorAll('.blocklyFlyout g.blocklyDraggable').length,
        canvas: cr ? { x: Math.round(cr.x), y: Math.round(cr.y), w: Math.round(cr.w), h: Math.round(cr.h) } : null,
        mainReady: mainReady,
        dpr: window.devicePixelRatio,
        viewport: { w: innerWidth, h: innerHeight },
        scroll: { x: scrollX, y: scrollY }
      };
    },

    'dom.query': function (p) {
      var nodes = document.querySelectorAll(p.selector);
      var out = [], max = Math.min(nodes.length, p.limit || 30);
      for (var i = 0; i < max; i++) {
        var el = nodes[i], r = rectOf(el);
        out.push({
          tag: el.tagName,
          cls: (el.className && el.className.baseVal !== undefined) ? el.className.baseVal : String(el.className || ''),
          text: (el.innerText || el.textContent || '').trim().slice(0, 200),
          attrs: { id: el.id || null, 'data-id': el.getAttribute('data-id'), 'data-type': el.getAttribute('data-type') },
          rect: { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.w), h: Math.round(r.h) }
        });
      }
      return { total: nodes.length, items: out };
    },

    'dom.click': function (p) {
      var el = null, x, y;
      if (p.selector) el = pick(p.selector);
      if (!el && p.text) {
        var all = document.querySelectorAll('button,div,span,a,li');
        for (var i = 0; i < all.length; i++) {
          if ((all[i].innerText || '').trim() === p.text && all[i].offsetParent) { el = all[i]; break; }
        }
      }
      if (!el && p.x != null && p.y != null) {
        x = p.x; y = p.y; el = document.elementFromPoint(x, y);
      }
      if (!el) throw new Error('click target not found');
      var at = clickAt(el, x, y, !!p.dbl);
      return { clicked: true, tag: el.tagName, cls: String(el.className || '').slice(0, 120), at: at };
    },

    'dom.drag': function (p) {
      var from = p.from, to = p.to, el;
      if (p.fromSelector) { el = pick(p.fromSelector); if (!el) throw new Error('drag source not found'); var r = rectOf(el); from = { x: r.cx, y: r.cy }; }
      if (!from || !to) throw new Error('drag needs from/to');
      el = document.elementFromPoint(from.x, from.y) || document.body;
      return stepDrag(el, from, to, p.steps);
    },

    'dom.type': function (p) {
      var el = p.selector ? pick(p.selector) : document.activeElement;
      if (!el) throw new Error('no input');
      el.focus();
      if (el.isContentEditable) { el.textContent = p.text; }
      else {
        var proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
        var setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
        setter.call(el, p.text);
      }
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
      return { typed: String(p.text).length };
    },

    'dom.press': function (p) {
      var el = document.activeElement || document.body;
      var opt = { key: p.key, code: p.code || p.key, bubbles: true, cancelable: true, ctrlKey: !!p.ctrl, shiftKey: !!p.shift, altKey: !!p.alt, metaKey: !!p.meta };
      el.dispatchEvent(new KeyboardEvent('keydown', opt));
      el.dispatchEvent(new KeyboardEvent('keyup', opt));
      return { key: p.key };
    },

    'dom.waitFor': function (p) {
      var deadline = Date.now() + (p.timeout || 5000);
      return new Promise(function (resolve, reject) {
        (function tick() {
          var el = pick(p.selector);
          if (el) return resolve({ found: true, waited: (p.timeout || 5000) - Math.max(0, deadline - Date.now()) });
          if (Date.now() > deadline) return reject(new Error('waitFor timeout: ' + p.selector));
          setTimeout(tick, 150);
        })();
      });
    }
  };

  /* ---------------- SW 入口 ---------------- */
  function route(cmd) {
    if (cmd.loc === 'main') return mainCall(cmd.method, cmd.params);
    var h = local[cmd.method];
    if (!h) return Promise.reject(new Error('no such local method: ' + cmd.method));
    return Promise.resolve(h(cmd.params || {}));
  }

  chrome.runtime.onMessage.addListener(function (msg, sender, sendResponse) {
    if (!msg || msg.__k4 !== 1) return;
    route(msg.cmd).then(function (r) {
      sendResponse({ ok: true, result: r });
    }).catch(function (e) {
      sendResponse({ ok: false, error: String(e && e.message || e) });
    });
    return true;
  });
})();
