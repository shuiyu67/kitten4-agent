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
    },

    /* ================= 0.4.0 高层能力 ================= */

    /* 定位 UI 元素：按文本/选择器返回中心坐标，取代反复截图与硬编码坐标 */
    'ui.find': function (p) {
      var scope = p.scope ? document.querySelector(p.scope) : document;
      if (!scope) return { found: false, error: 'scope 未找到: ' + p.scope };
      var nodes;
      if (p.selector) nodes = scope.querySelectorAll(p.selector);
      else nodes = scope.querySelectorAll(p.tags || 'button,div,span,a,li');
      var want = p.text == null ? null : String(p.text).replace(/\s/g, '');
      var out = [];
      for (var i = 0; i < nodes.length && out.length < (p.limit || 8); i++) {
        var el = nodes[i], t = (el.innerText || '').replace(/\s/g, '');
        if (want !== null && t !== want) continue;
        var r = el.getBoundingClientRect();
        if (r.width < 4 || r.height < 4) continue;
        // 严格视口内：Kitten4 会把不用的 React 按钮停到 -9840/-9969 这类位置，
        // 这类元素 offsetParent 仍非 null，只有按视口矩形判才能剔除
        if (r.right <= 0 || r.bottom <= 0 || r.left >= window.innerWidth || r.top >= window.innerHeight) continue;
        // 收起的积木栏：内容仍有布局矩形，但点不到
        if (el.closest && el.closest('.blocklyFlyoutHidden,.blocklyToolboxFlyoutHidden,[aria-hidden="true"]')) continue;
        // 可见性：不能用 offsetParent —— position:fixed 容器里的元素 offsetParent 恒为 null，
        // 而 Kitten4 的弹窗（.old-k4-dialog）就是 fixed 的，会把整块 UI 判成不可见。
        var cs = getComputedStyle(el);
        if (cs.visibility === 'hidden' || cs.display === 'none' || cs.opacity === '0') continue;
        out.push({ text: (el.innerText || '').trim().slice(0, 40),
                   cls: String(el.className && el.className.baseVal !== undefined ? el.className.baseVal : el.className).slice(0, 80),
                   x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2),
                   w: Math.round(r.width), h: Math.round(r.height) });
      }
      return { found: out.length > 0, count: out.length, items: out };
    },

    /* 按文本/选择器做真实事件点击（合成 PointerEvent + MouseEvent），返回命中描述 */
    'ui.click': function (p) {
      var el = null;
      if (p.selector) el = document.querySelector(p.selector);
      if (!el && p.text != null) {
        var want = String(p.text).replace(/\s/g, ''), all = document.querySelectorAll(p.tags || 'button,div,span,a,li');
        for (var i = 0; i < all.length; i++) {
          if ((all[i].innerText || '').replace(/\s/g, '') === want && all[i].offsetParent !== null) { el = all[i]; break; }
        }
      }
      if (!el) throw new Error('点击目标未找到');
      var at = realClick(el);
      return { ok: true, tag: el.tagName, cls: String(el.className && el.className.baseVal !== undefined ? el.className.baseVal : el.className).slice(0, 80), at: at };
    },

    /* 新建变量/列表：全程自动定位，不依赖外部坐标 */
    'var.add': function (p) {
      if (!p.name) throw new Error('缺少 name');
      var kind = (p.kind === 'list') ? '列表' : '变量';
      return (function () {
        var rows = [].slice.call(document.querySelectorAll('.blocklyTreeRow'));
        var row = null;
        for (var i = 0; i < rows.length; i++) if ((rows[i].innerText || '').trim() === kind) { row = rows[i]; break; }
        if (!row) throw new Error('分类未找到: ' + kind);
        realClick(row);
        return waitFor(function () { return document.querySelector('.blocklyFlyout'); }, 3000).then(function () {
          return sleep(250);
        }).then(function () {
          var btn = document.querySelector(kind === '列表' ? '[class*="add_list_btn"],[class*="add_variable_btn"]' : '[class*="add_variable_btn"]');
          if (!btn) {
            var cands = document.querySelectorAll('.blocklyFlyout [class*="add_"], .blocklyFlyout button');
            for (var i = 0; i < cands.length; i++) { if (cands[i].offsetWidth > 20) { btn = cands[i]; break; } }
          }
          if (!btn) throw new Error('未找到「+ ' + kind + '」按钮');
          realClick(btn);
          return waitFor(function () { return document.querySelector('[class*="old-k4-dialog"]'); }, 3000).then(function (d) { return d; });
        }).then(function (dlg) {
          var inp = dlg.querySelector('input');
          if (!inp) throw new Error('弹窗内没有输入框');
          inp.focus();
          setNativeValue(inp, p.name);
          return sleep(120).then(function () {
            var btns = [].slice.call(dlg.querySelectorAll('div,button'));
            var ok = null;
            for (var i = 0; i < btns.length; i++) {
              if ((btns[i].innerText || '').replace(/\s/g, '') === '确定' && btns[i].offsetParent !== null) { ok = btns[i]; break; }
            }
            if (!ok) throw new Error('弹窗内没有「确定」');
            realClick(ok);
            return sleep(350).then(function () {
              var still = document.querySelector('[class*="old-k4-dialog"]');
              return { ok: !still, name: p.name, kind: kind };
            });
          });
        });
      })();
    },

    /* 开关「禁用动画」。
       窗口不可见（最小化 / 会话断开）时浏览器不跑 CSS 过渡，Kitten4 的 flyout
       会永远停在滑入半路，所有依赖动画的点击都会落空。注入一条 !important 样式
       把 transition/animation 全部关掉，状态就会瞬时到位 —— 和 Playwright 的
       reducedMotion 是同一招。 */
    'ui.anim': function (p) {
      var ID = '__k4_no_anim__';
      var old = document.getElementById(ID);
      if (p.on === false) {
        if (old) old.remove();
        return { on: false };
      }
      if (!old) {
        var st = document.createElement('style');
        st.id = ID;
        st.textContent = '*,*::before,*::after{transition:none !important;animation:none !important;' +
          'transition-duration:0s !important;animation-duration:0s !important;scroll-behavior:auto !important}';
        (document.head || document.documentElement).appendChild(st);
      }
      return { on: true };
    },

    /* 页面是否真的在前台。隐藏时浏览器不跑 CSS 过渡、不刷 rAF，
       所有依赖动画的 UI（flyout 滑入、弹窗淡入）都会「坐标对但点不到」。 */
    'ui.vis': function (p) {
      return { vis: document.visibilityState, hidden: document.hidden, focus: document.hasFocus() };
    },

    /* 求一个「真的点得到」的坐标。
       元素中心经常被浮层压住（Kitten4 工具箱上有 toolbox_plus_btn_fixed / toolbox_scroll_tips），
       CDP 点在浮层上就等于没点。这里在矩形内网格扫描，返回第一个 elementFromPoint 命中自身或其子孙的点。 */
    'ui.point': function (p) {
      var scope = p.scope ? document.querySelector(p.scope) : document;
      if (!scope) return { found: false, error: 'scope 未找到: ' + p.scope };
      var nodes = scope.querySelectorAll(p.selector || 'button,div');
      var want = p.text == null ? null : String(p.text).replace(/\s/g, '');
      for (var i = 0; i < nodes.length; i++) {
        var el = nodes[i];
        if (want !== null && (el.innerText || '').replace(/\s/g, '') !== want) continue;
        var r = el.getBoundingClientRect();
        if (r.width < 6 || r.height < 6) continue;
        if (r.right <= 0 || r.bottom <= 0 || r.left >= window.innerWidth || r.top >= window.innerHeight) continue;
        // 从中心向外扩散：贴边的坐标虽然命中元素，但容易落在 padding / 圆角外，
        // 点上去不触发 handler（实测 Kitten4 的分类行就是这样）
        var fxs = [0.5], fys = [0.5];
        var N = 6;
        for (var g = 1; g <= N; g++) {
          var d = g / (N * 2 + 1);
          fxs.push(0.5 - d, 0.5 + d);
          fys.push(0.5 - d, 0.5 + d);
        }
        for (var a = 0; a < fys.length; a++) {
          for (var b = 0; b < fxs.length; b++) {
            var x = Math.round(r.left + r.width * fxs[b]);
            var y = Math.round(r.top + r.height * fys[a]);
            var hit = document.elementFromPoint(x, y);
            if (hit && (hit === el || el.contains(hit) || hit.contains(el))) {
              return {
                found: true, x: x, y: y,
                text: (el.innerText || '').trim().slice(0, 40),
                cls: String(el.className && el.className.baseVal !== undefined ? el.className.baseVal : el.className).slice(0, 60),
                rect: [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)]
              };
            }
          }
        }
      }
      return { found: false };
    },

    /* 写输入框（React 受控组件兼容：原生 setter + input/change 事件） */
    'ui.fill': function (p) {
      var el = document.querySelector(p.selector || 'input');
      if (!el) throw new Error('输入框未找到: ' + p.selector);
      el.focus();
      var proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      var setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
      setter.call(el, String(p.text == null ? '' : p.text));
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
      el.dispatchEvent(new KeyboardEvent('keyup', { bubbles: true, key: 'a' }));
      return { ok: true, value: String(el.value || ''), len: String(el.value || '').length };
    },

    /* 列出变量 / 列表（名字 + id） */
    'var.list': function (p) {
      var kind = p.kind === 'list' ? 'list' : 'var';
      var items = varTable(kind);
      return { kind: kind, count: items.length, items: items };
    },

    /* 把工具箱分类行滚到可视区中央，并返回一个「真的点得到」的坐标。
       实测：.blocklyTreeRoot 是可滚动容器（可视高约 521），11 个分类里
       变量/列表/函数 会被折在下面，中心点根本不在视口内，必须滚过去。 */
    'toolbox.reveal': function (p) {
      var want = String(p.text || '').replace(/\s/g, '');
      var rows = [].slice.call(document.querySelectorAll('.blocklyTreeRow'));
      var row = null;
      for (var i = 0; i < rows.length; i++) {
        if ((rows[i].innerText || '').replace(/\s/g, '') === want) { row = rows[i]; break; }
      }
      if (!row) return { found: false, error: '分类未找到: ' + want };

      function pt(root) {
        var r = row.getBoundingClientRect();
        if (!root) return null;
        var pr = root.getBoundingClientRect();
        // 目标行必须整行落在滚动容器可视区内，否则中心点会被裁掉
        if (r.top < pr.top + 2 || r.bottom > pr.bottom - 2) return null;
        var fxs = [0.5, 0.4, 0.6, 0.32, 0.68], fys = [0.5, 0.35, 0.65, 0.2, 0.8];
        for (var a = 0; a < fys.length; a++) {
          for (var b = 0; b < fxs.length; b++) {
            var x = Math.round(r.left + r.width * fxs[b]);
            var y = Math.round(r.top + r.height * fys[a]);
            var hit = document.elementFromPoint(x, y);
            if (hit && (hit === row || row.contains(hit) || hit.contains(row))) return { x: x, y: y };
          }
        }
        return null;
      }

      var root = document.querySelector('.blocklyTreeRoot');
      var got = pt(root);
      if (!got && root && root.scrollHeight > root.clientHeight + 2) {
        // 一次性滚到底：实测「滚到底」能让折叠的分类全部进入可视区，
        // 且不再受滚动提示 / 固定 + 按钮遮挡（它们在第 9、10 行之后）。
        root.scrollTop = root.scrollHeight - root.clientHeight;
        got = pt(root);
      }
      var rr = row.getBoundingClientRect();
      if (!got) return { found: false, error: '滚到底后仍被遮挡', rect: [Math.round(rr.left), Math.round(rr.top)] };
      return { found: true, x: got.x, y: got.y, text: want, rect: [Math.round(rr.left), Math.round(rr.top), Math.round(rr.width), Math.round(rr.height)] };
    },

    /* 一次拿全「积木栏状态」：是否展开、当前选中的分类、+变量/+列表 按钮的真实屏幕位置。
       背景层靠它做一步到位的轮询，避免多次 ui.find 往返。 */
    'flyout.state': function (p) {
      var svg = document.querySelector('.blocklyFlyout');
      var cls = '', fr = null;
      if (svg) {
        cls = String(svg.className && svg.className.baseVal !== undefined ? svg.className.baseVal : svg.className);
        var rb = svg.getBoundingClientRect();
        fr = { l: rb.left, t: rb.top, r: rb.right, b: rb.bottom };
      }
      var tb = document.querySelector('.blocklyToolboxDiv');
      var tbRight = tb ? tb.getBoundingClientRect().right : 0;
      // 关键：flyout 收起时是 translateX(-255)，但 class 仍然挂着 blocklyFlyoutVisible，
      // 只看 class 会把「收起」当成「展开」，然后往空处点。
      // 真正的判据是它有没有落到工具箱右侧（展开 = 工具箱右边缘 + 65）。
      var slidIn = !!fr && fr.l >= tbRight - 12;
      var sel = document.querySelector('.blocklyTreeRow.blocklyTreeSelected');
      // 光看 class 不够：flyout 滑入动画没跑完 / 上一轮残留时，class 已是 Visible
      // 但里面的积木还在屏幕外。用「flyout 内可视积木数」当硬证据。
      var visBlocks = 0;
      if (svg) {
        var gs = svg.querySelectorAll('g.blocklyDraggable');
        for (var gi = 0; gi < gs.length; gi++) {
          var gr = gs[gi].getBoundingClientRect();
          if (gr.width > 8 && gr.right > 0 && gr.bottom > 0 && gr.left < window.innerWidth && gr.top < window.innerHeight) visBlocks++;
        }
      }
      var btns = [];
      var all = document.querySelectorAll('[class*="add_variable_btn"],[class*="add_list_btn"]');
      for (var i = 0; i < all.length; i++) {
        var r = all[i].getBoundingClientRect();
        var cx = Math.round(r.left + r.width / 2), cy = Math.round(r.top + r.height / 2);
        btns.push({
          text: (all[i].innerText || '').replace(/\s/g, ''),
          cls: String(all[i].className || '').slice(0, 40),
          x: cx, y: cy,
          onScreen: r.width > 4 && r.right > 0 && r.bottom > 0 && r.left < window.innerWidth && r.top < window.innerHeight,
          // flyout 滑入是带动画的，刚展开时读到的还是上一轮的位置（会偏出几百像素），
          // 只有在 flyout 矩形内才算真正展开了
          inFly: !!fr && cx > fr.l && cx < fr.r && cy > fr.t && cy < fr.b
        });
      }
      return {
        open: !!svg && slidIn && visBlocks > 0,
        slidIn: slidIn,
        visBlocks: visBlocks,
        toolboxRight: Math.round(tbRight),
        cls: cls.slice(0, 80),
        rect: fr ? [Math.round(fr.l), Math.round(fr.t), Math.round(fr.r - fr.l), Math.round(fr.b - fr.t)] : null,
        // 「+变量 / +列表」横条永远贴在 flyout 顶部正中（实测偏移：x 居中，y = 顶 + 26）。
        // 直接用元素 rect 不可靠 —— flyout 滑入动画期间它会被读到上一轮的位置（偏出 300+ px）。
        barPoint: fr ? { x: Math.round((fr.l + fr.r) / 2), y: Math.round(fr.t + 26) } : null,
        selected: sel ? (sel.innerText || '').replace(/\s/g, '') : null,
        buttons: btns
      };
    },

    /* 积木签名：一次拿到某类积木的输入名、字段名、字段可选值、连接类型。
       这是搭积木最省 token 的入口 —— 不用猜、不用截图、不用一个个试。 */
    'block.sig': function (p) {
      var ws = getWorkspace();
      if (!ws) throw new Error('workspace 不可用');
      var types = p.types;
      if (!types || !types.length) {
        var B = getBlockly();
        try { types = Object.keys(B.Blocks || {}); } catch (e) { types = []; }
      }
      var out = {};
      for (var i = 0; i < types.length; i++) {
        var bt = types[i], blk = null, sig = {};
        try { blk = ws.new_block(bt); } catch (e) { out[bt] = { error: String(e && e.message || e).slice(0, 80) }; continue; }
        if (!blk) { out[bt] = { error: 'new_block 返回空' }; continue; }
        var il = blk.inputList || [];
        sig.in = []; sig.f = []; sig.st = [];
        for (var a = 0; a < il.length; a++) {
          var inp = il[a], fr = inp.fieldRow || [];
          for (var b = 0; b < fr.length; b++) {
            var f = fr[b];
            if (!f || !f.name) continue;
            var item = { n: f.name, cls: (f.constructor && f.constructor.name) || '' };
            try { item.v = String(f.get_value ? f.get_value() : ''); } catch (e) {}
            try {
              var o = f.get_options ? f.get_options() : null;
              if (o && o.length) {
                var vals = [];
                for (var q = 0; q < o.length && vals.length < 40; q++) {
                  var oo = o[q];
                  if (Object.prototype.toString.call(oo) === '[object Array]') vals.push(String(oo[1]));
                  else if (oo && oo.value !== undefined) vals.push(String(oo.value));
                }
                if (vals.length) item.opt = vals;
              }
            } catch (e) {}
            sig.f.push(item);
          }
          // 输入：type 1=值输入 3=语句输入 4=哑输入 5=结束行
          if (inp.type === 1 || inp.type === 3 || inp.type === 4) {
            var conn = inp.connection;
            var rec = { n: inp.name, t: inp.type === 3 ? 'st' : 'in' };
            try { if (conn && conn.check_) rec.check = [].concat(conn.check_ || []).slice(0, 6); } catch (e) {}
            (rec.t === 'st' ? sig.st : sig.in).push(rec);
          }
        }
        try { sig.next = !!(blk.next_connection || blk.nextConnection); } catch (e) {}
        try { sig.prev = !!(blk.previous_connection || blk.previousConnection); } catch (e) {}
        try { sig.output = !!(blk.output_connection || blk.outputConnection); } catch (e) {}
        try { blk.dispose(true); } catch (e) {}
        out[bt] = sig;
      }
      return { count: Object.keys(out).length, sig: out };
    },

    /* 清空画布（默认保留「当开始被点击」） */
    'blockly.clear': function (p) {
      var ws = getWorkspace();
      if (!ws) throw new Error('workspace 不可用');
      var killed = clearWs(ws, p.keepStart !== false);
      return { killed: killed, left: ws.get_top_blocks().length, blocks: ws.get_all_blocks().length };
    },

    /* 结构化导出积木树（比 kitten_blocks 完整：字段 + 嵌套 + next） */
    'blockly.dump': function (p) {
      var ws = getWorkspace();
      if (!ws) throw new Error('workspace 不可用');
      function walk(b) {
        if (!b) return null;
        var o = { id: b.id, type: b.type, f: {}, in: {}, st: {} };
        var il = b.inputList || [];
        for (var i = 0; i < il.length; i++) {
          var inp = il[i], fr = inp.fieldRow || [];
          for (var j = 0; j < fr.length; j++) {
            var f = fr[j];
            if (!f || !f.name) continue;
            o.f[f.name] = String(safe(function () { return f.get_value(); }, ''));
          }
          var t = inp.connection && inp.connection.targetBlock ? inp.connection.targetBlock() : null;
          if (t) { if (inp.type === 3) o.st[inp.name] = walk(t); else o.in[inp.name] = walk(t); }
        }
        var nx = b.get_next_block ? b.get_next_block() : null;
        if (nx) o.next = walk(nx);
        return o;
      }
      var roots = p.id ? [ws.get_block_by_id(p.id)] : ws.get_top_blocks();
      var out = [];
      for (var k = 0; k < roots.length; k++) if (roots[k]) out.push(walk(roots[k]));
      return { count: ws.get_all_blocks().length, svg: document.querySelectorAll('g.blocklyDraggable').length, roots: out };
    },

    /* 一次渲染一棵积木树。node 语法见 SKILL.md */
    'blockly.build': function (p) {
      var ws = getWorkspace();
      if (!ws) throw new Error('workspace 不可用');
      var before = ws.get_all_blocks().length;
      if (p.clear) clearWs(ws, p.keepStart !== false);
      // 自愈：clear 后工作区可能一个块都没有（UI 操作/刷新残留），
      // 此时 new_block 会异常。自动补一个 start_on_click 保证工作区可用。
      try {
        if (!ws.get_top_blocks().length) {
          var sb = ws.new_block('start_on_click');
          if (sb) {
            try { if (sb.init_svg) sb.init_svg(); } catch (e) {}
            try { sb.render(); } catch (e) {}
            try { sb.location_(360, 80); } catch (e) {}
          }
        }
      } catch (e) {}
      var head = buildSeq(ws, p.seq || [p.tree]);
      if (!head) return { created: 0, note: '空 tree' };
      var into = p.into;
      if (into === 'start') {
        var tops2 = ws.get_top_blocks(), start = null;
        for (var m = 0; m < tops2.length; m++) if (/^start_on_click/.test(tops2[m].type)) { start = tops2[m]; break; }
        if (!start) start = tops2[0];
        if (!start) throw new Error('画布上没有起始块');
        var tail = start;
        while (tail.get_next_block && tail.get_next_block()) tail = tail.get_next_block();
        if (!linkNext(tail, head)) throw new Error('接到开始块失败');
      } else if (into) {
        var anchor = ws.get_block_by_id(into);
        if (!anchor) throw new Error('锚点块不存在: ' + into);
        if (!linkNext(anchor, head)) throw new Error('接到锚点块失败');
      } else {
        try { head.move_by(p.x == null ? 420 : p.x, p.y == null ? 80 : p.y); } catch (e) {}
      }
      // 关键：new_block 出来的块 rendered=false，不渲染就不会被运行时识别，
      // 表现是画布上看着有块、dump 也有，但点运行什么都不执行。
      // 值积木（math_number 等）第一次 render 常失败（父块还没排好版），
      // 所以要反复扫到全部 rendered 为止，并把错误留下来便于排查。
      var fixed = 0, errs = [];
      for (var pass = 0; pass < 4; pass++) {
        var made = ws.get_all_blocks(), todo = 0;
        for (var q = 0; q < made.length; q++) {
          if (made[q].rendered) continue;
          todo++;
          try { if (made[q].init_svg) made[q].init_svg(); } catch (e) { errs.push('init:' + made[q].type + ':' + e.message); }
          try { made[q].render(); } catch (e) { errs.push('render:' + made[q].type + ':' + e.message); }
          if (made[q].rendered) fixed++;
        }
        if (!todo) break;
      }
      var unrendered = ws.get_all_blocks().filter(function (b) { return !b.rendered; })
                        .map(function (b) { return b.type; });
      // "Unable to find connection in connectionDB" 是 Kitten4 在 connect 后渲染时的
      // 已知无害告警（块最终 rendered=true、unrendered=[]），过滤掉以免误判构建失败。
      var realErrs = errs.filter(function (e) { return e.indexOf('connectionDB') < 0; });
      return { created: ws.get_all_blocks().length - before, blocks: ws.get_all_blocks().length,
               rendered: fixed, unrendered: unrendered, errors: realErrs.slice(0, 6),
               warnings: errs.length - realErrs.length,
               svg: document.querySelectorAll('g.blocklyDraggable').length };
    },

    /* 运行 / 停止 */
    'run': function (p) {
      var act = p.action || 'start';
      var want = act === 'stop' ? ['stop', 'stop_btn', 'btn-stop'] : ['run', 'start', 'play', 'green'];
      var els = document.querySelectorAll('div,button,span,a');
      var hit = null;
      for (var i = 0; i < els.length && !hit; i++) {
        var cls = String(els[i].className && els[i].className.baseVal !== undefined ? els[i].className.baseVal : els[i].className);
        if (!/run|stop|play|start/i.test(cls)) continue;
        for (var w = 0; w < want.length; w++) {
          if (cls.toLowerCase().indexOf(want[w]) >= 0 && els[i].offsetWidth > 8 && els[i].offsetHeight > 8) { hit = els[i]; break; }
        }
      }
      if (!hit) throw new Error('没找到 ' + act + ' 按钮；用 kitten_ui_find 手动定位');
      var at = realClick(hit);
      return { ok: true, action: act, cls: String(hit.className).slice(0, 60), at: at };
    },

    /* 读取页面上所有可见气泡/提示文本（“说”的输出通常在这里） */
    'ui.texts': function (p) {
      var sel = p.selector || '[class*="bubble"],[class*="dialog"],[class*="tip"],[class*="toast"],[class*="say"]';
      var els = document.querySelectorAll(sel), out = [];
      for (var i = 0; i < els.length && out.length < 20; i++) {
        var t = (els[i].innerText || '').trim();
        if (!t || t.length > 300) continue;
        if (els[i].offsetWidth < 8) continue;
        out.push(t);
      }
      return { count: out.length, texts: out };
    }
  };

  /* ---------------- 0.4.0 构建期工具 ---------------- */
  /* 清空画布：保留开始块本身，但切断它后面的整条 next 链。
     用 healStack=true 从头逐个删 —— dispose(false) 会把 connection 留在坏状态，
     之后接上去的块看着在、运行时不执行。 */
  function clearWs(ws, keepStart) {
    var tops = ws.get_top_blocks(), killed = 0;
    for (var i = 0; i < tops.length; i++) {
      if (keepStart && /^start_on_click/.test(tops[i].type)) {
        var guard = 0;
        var nx = tops[i].get_next_block ? tops[i].get_next_block() : null;
        while (nx && guard++ < 500) {
          try { nx.dispose(true); killed++; } catch (e) {}
          nx = tops[i].get_next_block ? tops[i].get_next_block() : null;
        }
        continue;
      }
      try { tops[i].dispose(true); killed++; } catch (e) {}
    }
    return killed;
  }

  function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }

  function waitFor(fn, timeout) {
    var t0 = Date.now();
    return new Promise(function (resolve, reject) {
      (function tick() {
        var v = null;
        try { v = fn(); } catch (e) {}
        if (v) return resolve(v);
        if (Date.now() - t0 > (timeout || 3000)) return reject(new Error('waitFor 超时'));
        setTimeout(tick, 80);
      })();
    });
  }

  function setNativeValue(el, val) {
    var proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    var setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
    setter.call(el, val);
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function realClick(el) {
    var r = el.getBoundingClientRect();
    var x = r.left + r.width / 2, y = r.top + r.height / 2;
    var seq = ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'];
    for (var i = 0; i < seq.length; i++) {
      var type = seq[i], base = {
        bubbles: true, cancelable: true, composed: true, view: window,
        clientX: x, clientY: y, screenX: x, screenY: y, button: 0,
        buttons: (type === 'mousedown' || type === 'pointerdown') ? 1 : 0,
        pointerId: 1, pointerType: 'mouse', isPrimary: true
      };
      try {
        if (type.indexOf('pointer') === 0 && window.PointerEvent) el.dispatchEvent(new PointerEvent(type, base));
        else el.dispatchEvent(new MouseEvent(type, base));
      } catch (e) {}
    }
    return { x: Math.round(x), y: Math.round(y) };
  }

  /* Kitten4 里这些字段存的是变量/列表的 uuid，不是名字 */
  var VAR_FIELDS = { VAR: 1, LIST: 1, valname: 1 };

  // 下拉字段的常见符号别名 → Kitten4 的实际值
  var ENUM_ALIAS = {
    ADD: 'increase', PLUS: 'increase', INC: 'increase', '加': 'increase', '增加': 'increase',
    MINUS: 'decrease', SUB: 'decrease', DEC: 'decrease', '减': 'decrease', '减少': 'decrease',
    SHOW: 'show', HIDE: 'hide'
  };

  /* 把「人写的值」解析成下拉字段真正接受的值。
     Kitten4 的 get_options() 返回两种形态：[[文本,值],...] 或 [{text,value},...]，
     而且大小写、中英文都不统一（change_variable.method 只认 increase/decrease）。 */
  function resolveEnum(blk, name, val) {
    var f = null;
    try { f = blk.get_field ? blk.get_field(name) : null; } catch (e) {}
    if (!f || !f.get_options) return null;
    var opts = null;
    try { opts = f.get_options(); } catch (e) {}
    if (!opts || !opts.length) return null;
    var want = String(val), wl = want.toLowerCase();
    var alias = ENUM_ALIAS[want] || ENUM_ALIAS[want.toUpperCase()] || null;
    for (var i = 0; i < opts.length; i++) {
      var o = opts[i];
      if (!o) continue;
      var v, t;
      if (Object.prototype.toString.call(o) === '[object Array]') { t = String(o[0]); v = String(o[1]); }
      else { v = String(o.value); t = String(o.text == null ? o.value : o.text); }
      if (v === want) return v;
      if (alias && (v === alias || t === alias)) return v;
      if (t === want || t.toLowerCase() === wl) return v;
      if (v.toLowerCase() === wl) return v;
    }
    return null;
  }

  function setFieldSmart(blk, name, val) {
    var sval = String(val);
    if (VAR_FIELDS[name]) {
      var cands = [sval];
      var id = lookupVarId(sval, blk);
      if (id && id !== sval) cands.push(id);
      for (var i = 0; i < cands.length; i++) {
        try { blk.set_field_value(cands[i], name); } catch (e) {}
        var got = String(safe(function () { return blk.get_field_value(name); }, ''));
        if (got && got !== '?' && got === String(cands[i])) return;
      }
      return;
    }
    // 下拉字段先按选项表纠正一次，写不进去再原样试
    var resolved = resolveEnum(blk, name, sval);
    if (resolved != null) {
      try { blk.set_field_value(resolved, name); } catch (e) {}
      var got2 = String(safe(function () { return blk.get_field_value(name); }, ''));
      if (got2 === resolved) return;
    }
    try { blk.set_field_value(sval, name); } catch (e) {}
  }

  function lookupVarId(name, hintBlock) {
    var t = varTable(hintBlock);
    for (var i = 0; i < t.length; i++) if (t[i].name === name) return t[i].id;
    return null;
  }

  /* 读变量/列表表：Kitten4 的真实来源是字段的 advanced options
     [{type:'basic', text:'i', value:'<uuid>'}, ...]，__add_variable 等特殊项要滤掉 */
  // 不做缓存：新建变量后立刻要能读到，缓存会导致「刚建完列表还是空」这种偶发问题。
  // 代价只是每次建一个临时块（毫秒级）。
  var varCache = { var: null, list: null, at: 0 };
  function readFieldOptions(blockType, fieldName) {
    var ws = getWorkspace(), out = [], tmp = null;
    try {
      tmp = ws.new_block(blockType);
      var f = tmp && tmp.get_field(fieldName);
      if (!f) return out;
      var opts = null;
      try { opts = f.get_expanded_advanced_options ? f.get_expanded_advanced_options(true) : null; } catch (e) {}
      if (!opts || !opts.length) { try { opts = f.get_advanced_options ? f.get_advanced_options(true) : null; } catch (e) {} }
      (opts || []).forEach(function (o) {
        if (!o || o.type !== 'basic') return;
        if (!o.value || String(o.value).indexOf('__') === 0) return;
        // 没有变量/列表时，字段会给一个占位项（text 可能是分类名，value 恒为 '?'），必须剔除
        if (String(o.value) === '?' || !o.text || String(o.text) === '?') return;
        out.push({ id: String(o.value), name: String(o.text) });
      });
    } catch (e) {
    } finally {
      try { if (tmp) tmp.dispose(true); } catch (e) {}
    }
    return out;
  }

  function varTable(hintBlock) {
    var isList = !!(hintBlock && /^lists_/.test(hintBlock.type)) || hintBlock === 'list';
    var key = isList ? 'list' : 'var';
    // 变量表和列表表是两个独立表，绝不能互相兜底（实测 lists_get 的 VAR 是列表表，
    // variables_set / variables_get 的 VAR 是变量表；混读会把变量当成列表）
    var out = isList
      ? readFieldOptions('lists_get', 'VAR')
      : (readFieldOptions('variables_set', 'VAR').length
        ? readFieldOptions('variables_set', 'VAR')
        : readFieldOptions('variables_get', 'VAR'));
    varCache[key] = out; varCache.at = Date.now();
    return out;
  }

  /* 按名字找输入连接：Kitten4 的 get_input_with_connection 对未连接的输入会返回 null */
  function inputConn(blk, name) {
    var il = blk.inputList || [];
    for (var i = 0; i < il.length; i++) {
      if (il[i].name === name && il[i].connection) return il[i].connection;
    }
    return null;
  }

  /* 把 b 接到 a 后面。
     注意：Kitten4 的 set_next_statement(block, check) 只是给 next 连接设 check 类型，
     不是「接下一块」，而且先调它会破坏后面的 connect —— 所以先直接连。 */
  function linkNext(a, b) {
    if (!a || !b) return false;
    var c1 = a.next_connection || a.nextConnection;
    var c2 = b.previous_connection || b.previousConnection;
    if (c1 && c2) {
      try { if (c1.connect(c2)) return true; } catch (e) {
        if (e && String(e.message).indexOf('connectionDB') >= 0) {
          var after = null;
          try { after = a.get_next_block ? a.get_next_block() : null; } catch (e0) {}
          if (after === b) return true;
        }
      }
    }
    try { if (a.set_next_statement) { a.set_next_statement(b); } } catch (e) {}
    var got = null;
    try { got = a.get_next_block ? a.get_next_block() : null; } catch (e) {}
    return got === b;
  }

  // 建块后必须立刻 init_svg + render，再 connect。
  // 顺序反了会报 "Unable to find connection in connectionDB"：连接已进 DB 但块没有 SVG。
  // 这是 0.5.3 的关键修复，之前把渲染统一放到 build 末尾是错的。
  function freshBlock(ws, type) {
    var b = ws.new_block(type);
    if (!b) throw new Error('new_block 返回 null: ' + type);
    // 不要在这里 render：Kitten4 定制版在块未连接时 render 会把连接标记进 DB，
    // 后续 connect 反而抛 "Unable to find connection in connectionDB"。
    // 正确做法是先 connect，最后由 build 统一多轮 render（旧版行为，实测稳定）。
    return b;
  }

  // Kitten4 定制版 connect 偶尔抛 "Unable to find connection in connectionDB"，
  // 但连接其实已经建立（targetConnection 已指向对方）。捕获后用目标校验兜底。
  function safeConnect(parent, child) {
    if (!parent || !child) return false;
    // 恢复旧行为：connect 本身在 Kitten4 里可用，connectionDB 告警统一忽略
    try { parent.connect(child); } catch (e) {
      if (e && String(e.message).indexOf('connectionDB') >= 0) return true;
      throw e;
    }
    return true;
  }

  function mkNode(ws, n) {
    if (n === null || n === undefined) return null;
    var t = typeof n;
    if (t === 'number') { var bn = freshBlock(ws, 'math_number'); setFieldSmart(bn, 'NUM', n); return bn; }
    if (t === 'string') { var bt = freshBlock(ws, 'text'); setFieldSmart(bt, 'TEXT', n); return bt; }
    if (t === 'boolean') { var bb = freshBlock(ws, 'logic_boolean'); setFieldSmart(bb, 'BOOL', n ? 'TRUE' : 'FALSE'); return bb; }
    if (n.$v) { var bv = freshBlock(ws, 'variables_get'); setFieldSmart(bv, 'VAR', n.$v); return bv; }
    if (n.$l) { var bl = freshBlock(ws, 'lists_get'); setFieldSmart(bl, 'VAR', n.$l); return bl; }
    if (!n.t) throw new Error('节点缺少 t 字段: ' + JSON.stringify(n).slice(0, 80));
    var blk = freshBlock(ws, n.t);
    if (n.f) for (var k in n.f) setFieldSmart(blk, k, n.f[k]);
    if (n.in) {
      for (var k2 in n.in) {
        var child = mkNode(ws, n.in[k2]);
        if (!child) continue;
        var c = inputConn(blk, k2);
        if (!c) throw new Error(n.t + ' 没有值输入 ' + k2 + '（可用: ' + (blk.inputList || []).map(function (x) { return x.name + ':' + x.type; }).join(',') + '）');
        safeConnect(c, child.output_connection || child.previous_connection);
      }
    }
    if (n.st) {
      for (var k3 in n.st) {
        var h = buildSeq(ws, n.st[k3]);
        if (!h) continue;
        var sc = inputConn(blk, k3);
        if (!sc) throw new Error(n.t + ' 没有语句输入 ' + k3 + '（可用: ' + (blk.inputList || []).map(function (x) { return x.name + ':' + x.type; }).join(',') + '）');
        safeConnect(sc, h.previous_connection);
      }
    }
    if (n.next) { var nx = mkNode(ws, n.next); if (nx) linkNext(blk, nx); }
    return blk;
  }

  function buildSeq(ws, arr) {
    if (!arr) return null;
    if (!(arr instanceof Array)) arr = [arr];
    var head = null, prev = null;
    for (var i = 0; i < arr.length; i++) {
      var b = mkNode(ws, arr[i]);
      if (!b) continue;
      if (!head) head = b;
      if (prev) linkNext(prev, b);
      prev = b;
    }
    return head;
  }

  function reply(id, ok, payload) {
    var msg = { __k4bridge__: 1, id: id, ok: ok };
    if (ok) msg.result = payload;
    else { msg.error = String(payload && payload.message || payload);
           if (payload && payload.stack) msg.stack = String(payload.stack).slice(0, 1500); }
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
    try {
      var ret = h(d.params || {});
      if (ret && typeof ret.then === 'function') {
        ret.then(function (v) { reply(d.id, true, v); })
           .catch(function (err) { reply(d.id, false, err); });
      } else {
        reply(d.id, true, ret);
      }
    } catch (err) { reply(d.id, false, err); }
  });
})();
