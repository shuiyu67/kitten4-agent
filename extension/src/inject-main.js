/* Kitten4 Agent Bridge - MAIN world agent
 * 运行在页面上下文：能拿到 window.Blockly / Redux / fetch。
 * 与 content.js 通过 window.postMessage 通信（协议见 handle()）。
 */
(function () {
  'use strict';
  if (window.__K4_MAIN__) return;
  window.__K4_MAIN__ = true;

  var TAG = '__k4bridge__';
  var MAX_CAPTURES = 5;
  var captures = [];      // 环形缓冲：捕获到的作品/保存 payload
  var netlog = [];        // 最近网络请求（只记录元信息）
  var nonce = null;       // 首次握手后固定

  /* ---------------- 工具 ---------------- */
  function safe(fn, dflt) { try { return fn(); } catch (e) { return dflt; } }
  function clip(s, n) { s = String(s == null ? '' : s); return s.length > n ? s.slice(0, n) + '…' : s; }

  function jsonable(v, depth) {
    depth = depth || 0;
    if (v === null || v === undefined) return null;
    var t = typeof v;
    if (t === 'number' || t === 'boolean' || t === 'string') return t === 'string' ? clip(v, 4000) : v;
    if (t === 'function') return '[Function ' + (v.name || '') + ']';
    if (depth > 4) return '[depth]';
    if (Array.isArray(v)) return v.slice(0, 200).map(function (x) { return jsonable(x, depth + 1); });
    if (t === 'object') {
      var o = {}, ks = Object.keys(v).slice(0, 80);
      for (var i = 0; i < ks.length; i++) o[ks[i]] = safe(function () { return jsonable(v[ks[i]], depth + 1); }, null);
      return o;
    }
    return String(v);
  }

  /* ---------------- 网络捕获 ---------------- */
  function looksLikeProject(text) {
    if (!text || text.length < 40) return false;
    return /"blocks"|"scenes"|"actors"|"sprites"|"works"/.test(text) && /\"|\[/.test(text);
  }

  function record(url, method, body, source) {
    var entry = {
      at: Date.now(), url: clip(String(url), 300), method: method || 'GET',
      len: body ? String(body).length : 0, source: source, body: null
    };
    if (body && looksLikeProject(body)) {
      entry.body = clip(String(body), 4 * 1024 * 1024);
      captures.push(entry);
      if (captures.length > MAX_CAPTURES) captures.shift();
    }
    netlog.push(entry);
    if (netlog.length > 60) netlog.shift();
  }

  var _fetch = window.fetch;
  if (_fetch) {
    window.fetch = function (input, init) {
      var url = (typeof input === 'string') ? input : (input && input.url) || '';
      var method = (init && init.method) || (input && input.method) || 'GET';
      var body = (init && init.body) || null;
      if (typeof body !== 'string' && body) body = safe(function () { return String(body); }, null);
      record(url, method, body, 'fetch');
      return _fetch.apply(this, arguments);
    };
  }

  var XO = XMLHttpRequest.prototype.open, XS = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (m, u) {
    this.__k4 = { method: m, url: u };
    return XO.apply(this, arguments);
  };
  XMLHttpRequest.prototype.send = function (body) {
    var d = this.__k4 || {};
    if (typeof body === 'string') record(d.url, d.method, body, 'xhr');
    return XS.apply(this, arguments);
  };

  /* ---------------- Blockly 探测 ---------------- */
  function getBlockly() { return window.Blockly || null; }

  function getWorkspace() {
    var B = getBlockly();
    if (!B) return null;
    return safe(function () { return B.mainWorkspace; }, null)
      || safe(function () { return B.getMainWorkspace(); }, null)
      || safe(function () { return B.common && B.common.getMainWorkspace && B.common.getMainWorkspace(); }, null)
      || null;
  }

  function blocklyCaps() {
    var B = getBlockly(), ws = getWorkspace();
    var api = {};
    if (ws) {
      ['getAllBlocks', 'get_all_blocks', 'getTopBlocks', 'get_top_blocks', 'get_block_by_id',
        'getBlockById', 'getAllVariables', 'get_all_variables', 'newBlock'].forEach(function (k) {
        api[k] = typeof ws[k] === 'function';
      });
    }
    return {
      hasBlockly: !!B,
      blocklyKeys: B ? Object.keys(B).slice(0, 60) : [],
      hasWorkspace: !!ws,
      workspaceApi: api,
      svgBlocks: document.querySelectorAll('g.blocklyDraggable').length,
      flyoutBlocks: document.querySelectorAll('.blocklyFlyout g.blocklyDraggable').length,
      hasTestHook: !!window.__KITTEN_TEST__,
      testHookKeys: window.__KITTEN_TEST__ ? Object.keys(window.__KITTEN_TEST__) : [],
      readyState: document.readyState,
      url: location.href
    };
  }

  /* ---------------- 积木：DOM 解析（不依赖未公开 API） ---------------- */
  function textsIn(node) {
    var out = [], ts = node.querySelectorAll('text.blocklyText');
    for (var i = 0; i < ts.length; i++) {
      var t = (ts[i].textContent || '').trim();
      if (t) out.push(t);
    }
    return out;
  }

  function fieldsIn(node) {
    var out = [];
    var nodes = node.querySelectorAll('g.blocklyField, g.blocklyDropdown, g.blocklyEditableText, g.blocklyFieldTextInput');
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i];
      var input = el.querySelector('input, textarea');
      var val = input ? input.value : (el.textContent || '').trim();
      out.push({ cls: el.getAttribute('class') || '', field: el.getAttribute('data-field') || el.getAttribute('data-arg') || '', value: clip(val, 200) });
    }
    return out;
  }

  function parseBlockNode(g) {
    var r = safe(function () { return g.getBoundingClientRect(); }, null);
    return {
      id: g.getAttribute('data-id') || g.getAttribute('id') || null,
      type: g.getAttribute('data-type') || g.getAttribute('data-shape') || null,
      text: textsIn(g),
      fields: fieldsIn(g),
      rect: r ? { x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) } : null,
      disabled: /blocklyDisabled/.test(g.getAttribute('class') || '')
    };
  }

  function blocksFromDom(opts) {
    opts = opts || {};
    var sel = opts.flyout ? '.blocklyFlyout g.blocklyDraggable:not(.blocklyDraggable g.blocklyDraggable)' : 'g.blocklyDraggable';
    var root = opts.flyout ? document.querySelector('.blocklyFlyout') : document.querySelector('.blocklyWorkspace, .blocklySvg');
    if (!root) return [];
    var nodes = root.querySelectorAll('g.blocklyDraggable');
    var out = [];
    for (var i = 0; i < nodes.length; i++) {
      var g = nodes[i];
      // 只要最外层积木：父级最近的可拖拽祖先不是积木本身
      var p = g.parentElement;
      var nested = false;
      while (p && p !== root) {
        if (p.classList && p.classList.contains('blocklyDraggable')) { nested = true; break; }
        p = p.parentElement;
      }
      // flyout 内也要包含被包在 blocklyDraggable 里的嵌套积木
      if (nested && !opts.flyout) continue;
      out.push(parseBlockNode(g));
    }
    return out;
  }

  /* ---------------- 积木：API 读取 ---------------- */
  function blockToJson(b, depth) {
    depth = depth || 0;
    if (!b || depth > 8) return null;
    var o = {
      id: safe(function () { return b.id; }, null),
      type: safe(function () { return b.type; }, null),
      text: safe(function () { return typeof b.toString === 'function' ? clip(b.toString(false), 300) : ''; }, ''),
      fields: [],
      inputs: []
    };
    var lists = ['inputList', 'input_list', 'childBlocks_', 'child_blocks'];
    var ins = null;
    for (var i = 0; i < lists.length; i++) {
      if (Array.isArray(b[lists[i]])) { ins = b[lists[i]]; break; }
    }
    if (ins) {
      for (var j = 0; j < ins.length; j++) {
        var it = ins[j];
        if (!it) continue;
        var blk = it.block_ || it.block || it.childBlock_ || (it.targetBlock && it.targetBlock());
        o.inputs.push({ name: it.name || it.input_name || null, block: blockToJson(blk, depth + 1) });
      }
    }
    var next = safe(function () { return b.nextConnection && b.nextConnection.targetBlock ? b.nextConnection.targetBlock() : (b.getNextBlock && b.getNextBlock()); }, null);
    if (next) o.next = blockToJson(next, depth + 1);
    return o;
  }

  function blocksFromApi() {
    var ws = getWorkspace();
    if (!ws) return null;
    var list = safe(function () { return ws.getAllBlocks(); }, null);
    if (!list || !list.length) list = safe(function () { return ws.get_all_blocks(); }, null);
    if (!list) return null;
    var out = [];
    for (var i = 0; i < list.length; i++) out.push(blockToJson(list[i], 0));
    return out;
  }

  /* ---------------- 合并读取：API 给 id/type，DOM 给文本与屏幕坐标 ---------------- */
  // Kitten 的积木 <g> 没有 data-id，类型直接是 class（如 class="start_on_click blocklyDraggable"）
  function typeOf(g) {
    var cls = String(g.getAttribute('class') || '').split(/\s+/);
    for (var i = 0; i < cls.length; i++) {
      if (cls[i] && cls[i] !== 'blocklyDraggable' && cls[i].indexOf('blockly') !== 0) return cls[i];
    }
    return g.getAttribute('data-type') || null;
  }

  // 把 block id 写到对应 SVG 节点上，建立双向映射
  function stampBlockIds() {
    var ws = getWorkspace();
    if (!ws) return 0;
    var list = safe(function () { return ws.get_all_blocks ? ws.get_all_blocks() : (ws.getAllBlocks ? ws.getAllBlocks() : null); }, null);
    if (!list) return 0;
    var hit = 0;
    for (var i = 0; i < list.length; i++) {
      var b = list[i];
      var g = safe(function () {
        return b.get_svg_root ? b.get_svg_root() : (b.getSvgRoot ? b.getSvgRoot() : (b.svg_group_ || null));
      }, null);
      if (g && b.id) { g.setAttribute('data-k4id', b.id); hit++; }
    }
    return hit;
  }

  function domIndex() {
    var out = [];
    var gs = document.querySelectorAll('g.blocklyDraggable');
    for (var i = 0; i < gs.length; i++) {
      var g = gs[i];
      var r = safe(function () { return g.getBoundingClientRect(); }, null);
      var pid = null, p = g.parentElement;
      while (p) {
        if (p.classList && p.classList.contains('blocklyDraggable')) {
          pid = p.getAttribute('data-k4id') || p.getAttribute('data-id') || null;
          break;
        }
        p = p.parentElement;
      }
      var own = [], ts = g.querySelectorAll('text.blocklyText');
      for (var j = 0; j < ts.length; j++) {
        if (ts[j].closest('g.blocklyDraggable') === g) {
          var tx = (ts[j].textContent || '').replace(/\u00a0/g, ' ').trim();
          if (tx) own.push(tx);
        }
      }
      out.push({
        id: g.getAttribute('data-k4id') || g.getAttribute('data-id') || null,
        type: typeOf(g),
        text: own.join(' '),
        rect: r ? { x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) } : null,
        parentId: pid,
        inFlyout: !!(g.closest && g.closest('.blocklyFlyout')),
        n: own.length
      });
    }
    return out;
  }

  function blocksRich(source) {
    var api = null;
    if (source !== 'dom' && source !== 'flyout') {
      stampBlockIds();
      api = blocksFromApi();
    }
    var dom = domIndex();
    var byId = {};
    for (var i = 0; i < dom.length; i++) if (dom[i].id) byId[dom[i].id] = dom[i];

    if (api && api.length) {
      var flat = [];
      for (var k = 0; k < api.length; k++) {
        var b = api[k], d = byId[b.id] || {};
        flat.push({ id: b.id, type: b.type, text: d.text || '', rect: d.rect || null,
                    parentId: d.parentId || null, inFlyout: !!d.inFlyout });
      }
      return { source: 'api+dom', count: flat.length, blocks: flat };
    }

    var picked = [];
    for (var j = 0; j < dom.length; j++) {
      if (source === 'flyout' && !dom[j].inFlyout) continue;
      if (source === 'dom' && dom[j].inFlyout) continue;
      picked.push({ id: dom[j].id || ('fly:' + j), type: dom[j].type, text: dom[j].text,
                    rect: dom[j].rect, parentId: dom[j].parentId || null, inFlyout: dom[j].inFlyout });
    }
    return { source: 'dom', count: picked.length, blocks: picked };
  }

  /* ---------------- RPC ---------------- */
  var handlers = {
    ping: function () { return { ok: true, url: location.href, ready: document.readyState, ts: Date.now() }; },

    caps: function () { return blocklyCaps(); },

    'dom.query': function (p) {
      var nodes = document.querySelectorAll(p.selector || 'body');
      var out = [], max = Math.min(nodes.length, p.limit || 20);
      for (var i = 0; i < max; i++) {
        var el = nodes[i], r = el.getBoundingClientRect();
        out.push({
          tag: el.tagName, cls: el.className && el.className.baseVal !== undefined ? el.className.baseVal : el.className,
          text: clip((el.innerText || el.textContent || '').trim(), 300),
          rect: { x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) },
          visible: !!(r.width && r.height)
        });
      }
      return { total: nodes.length, items: out };
    },

    'blockly.caps': function () { return blocklyCaps(); },

    'blockly.blocks': function (p) { return blocksRich(p && p.source); },

    'blockly.eval': function (p) {
      var ws = getWorkspace();
      if (!ws) throw new Error('workspace 不可用');
      /* 在 workspace 上执行一段表达式，用于读变量/角色等 */
      // eslint-disable-next-line no-new-func
      var f = new Function('ws', 'Blockly', 'return (' + p.expr + ');');
      return jsonable(f(ws, getBlockly()));
    },

    'blockly.variables': function () {
      var ws = getWorkspace();
      if (!ws) throw new Error('workspace 不可用');
      var v = safe(function () { return ws.getAllVariables(); }, null)
        || safe(function () { return ws.get_all_variables(); }, null)
        || safe(function () { return ws.variableMap_ && Object.values(ws.variableMap_); }, null);
      return jsonable(v);
    },

    'project.captures': function (p) {
      var n = (p && p.index) || 0;
      var c = captures[captures.length - 1 - n];
      if (!c) return { found: false, total: captures.length };
      return { found: true, total: captures.length, url: c.url, at: c.at, len: c.len, body: c.body };
    },

    'project.triggerSave': function () {
      /* 触发一次保存：优先点顶栏“保存”，退化到 Ctrl+S */
      var btn = null;
      var cands = document.querySelectorAll('button, div, span, a');
      for (var i = 0; i < cands.length; i++) {
        var t = (cands[i].innerText || '').trim();
        if (t === '保存' && cands[i].offsetParent) { btn = cands[i]; break; }
      }
      if (btn) { btn.click(); return { triggered: 'click', text: '保存' }; }
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 's', ctrlKey: true, bubbles: true }));
      return { triggered: 'ctrl+s' };
    },

    netlog: function () { return netlog; },

    'stage.rect': function () {
      var el = document.querySelector('[class*="stage-container"], [class*="content_stage"], canvas');
      if (!el) return { found: false };
      var r = el.getBoundingClientRect();
      return { found: true, tag: el.tagName, x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height), isCanvas: el.tagName === 'CANVAS' };
    },

    eval: function (p) {
      // eslint-disable-next-line no-new-func
      var f = new Function('return (' + p.code + ');');
      return jsonable(f());
    }
  };

  function reply(id, ok, payload) {
    var msg = { __k4bridge__: 1, id: id, ok: ok };
    if (ok) msg.result = payload; else msg.error = String(payload && payload.message || payload);
    window.postMessage(msg, location.origin);
  }

  window.addEventListener('message', function (e) {
    var d = e.data;
    if (!d || d.__k4bridge__ !== 1 || !d.method) return;
    if (e.source !== window) return;
    if (d.method === 'hello') {      nonce = d.nonce || 'anon';
      reply(d.id, true, { main: true, nonce: nonce, url: location.href });
      return;
    }
    if (nonce && d.nonce !== nonce) return;
    var h = handlers[d.method];
    if (!h) { reply(d.id, false, 'no such method: ' + d.method); return; }
    try { reply(d.id, true, h(d.params || {})); }
    catch (err) { reply(d.id, false, err); }
  });
})();
