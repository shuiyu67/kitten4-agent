# Kitten4 Agent Bridge

让任意 AI Agent 读和写你浏览器里的**编程猫 Kitten4 编辑器**。

不是录屏、不是模拟键盘。是结构化操控：读积木的类型与屏幕坐标，点分类展开积木栏，拖积木落位，截图验证结果。

```
Agent  ──MCP / HTTP──▶  本地桥 127.0.0.1:8765/8766  ──WS──▶  浏览器扩展  ──▶  Kitten4 页面
```

**当前版本 `v0.3.0`** · MIT License · 已实测 Edge 158 / Windows

**GitHub** https://github.com/shuiyu67/kitten4-agent ｜ **Gitee** https://gitee.com/shuiyu1123/kitten4-agent

> 非官方项目。与编程猫 / 点猫科技无关联。请自行遵守目标平台的服务条款，仅在自己的作品上使用。

---

## 为什么需要扩展

两个绕不过去的技术事实：

1. **积木区在跨域 iframe 里，且页面自己设了 `document.domain = "codemao.cn"`**。Playwright / PyAutoGUI 这类外部工具跨不进去，扩展的 content script 用 `all_frames: true` 才能覆盖。
2. **积木是 SVG DOM，不是 canvas**。实测节点形如 `<g class="start_on_click blocklyDraggable">` —— 类型直接写在 class 上，**没有 `data-id`**。所以要 `get_svg_root()` 反查 id 才能对上坐标。

扩展负责注入与桥接，决策交给模型。不写死任何自动化脚本。

---

## 组成

```
kitten4-agent/
├─ extension/            浏览器 MV3 扩展（加载这一层目录）
│  ├─ manifest.json
│  └─ src/
│     ├─ background.js   WS 客户端 + CDP 真实输入/截图 + 命令路由
│     ├─ content.js      隔离世界：DOM 读取、合成事件
│     ├─ inject-main.js  MAIN world：Blockly 读写、网络钩子
│     └─ popup.html/js   状态面板 + 一键自检
├─ bridge/
│  ├─ kitten_bridge.py   WS(8765) + HTTP(8766) + 24 个工具
│  └─ mcp_server.py      MCP stdio server（任何支持 MCP 的 agent 直接接）
├─ SKILL.md              给 agent 读的操作手册（含实测踩过的坑）
├─ browser.py            常驻调试浏览器的启停/重载
├─ browser_daemon.py     Edge 守护（挂了自动重启）
├─ bridge_daemon.py      桥守护（挂了自动重启）
├─ start_all.bat / stop_all.bat
└─ selftest*.py / verify_chain.py   自检脚本
```

---

## 快速开始

### 1. 装扩展

Edge 打开 `edge://extensions/` → 开「开发人员模式」→「加载解压缩的扩展」→ 选 **`extension` 目录**（不是 `src`）。

装成功会看到 `Kitten4 Agent Bridge 0.2.0`。

### 2. 起桥

```bash
python bridge/kitten_bridge.py
# 或：双击 start_all.bat（同时起桥 + 常驻浏览器）
```

验证：

```bash
curl http://127.0.0.1:8766/health
# {"ok": true, "extension": true, "online": 1, ...}
```

`extension: false` = 扩展没连上。检查扩展是否启用、桥是否已在运行。

### 3. 接 Agent

MCP（Claude Code / Cursor / Cline / WorkBuddy 等）：

```json
{
  "mcpServers": {
    "kitten4": {
      "command": "python",
      "args": ["<你的绝对路径>/kitten4-agent/bridge/mcp_server.py"]
    }
  }
}
```

不支持 MCP 的直接打 HTTP：

```bash
curl -X POST http://127.0.0.1:8766/call \
  -H "Content-Type: application/json" \
  -d '{"tool":"kitten_blocks","args":{"source":"auto"}}'
```

工具全集：`GET http://127.0.0.1:8766/tools`

---

## 工具列表（24 个）

| 工具 | 路由 | 说明 |
|---|---|---|
| `kitten_status` | `bridge.status` | 桥状态：在线浏览器连接列表（cid/tabs）、活跃连接、调用次数 |
| `kitten_open` | `tab.open` | 新开 Kitten4 标签页 |
| `kitten_tabs` | `tab.list` | 列出所有 Kitten4 标签页 |
| `kitten_reload` | `tab.reload` | 刷新标签页并等待 content script 重新就绪（`status=complete` + `ping` 通）。装/重载扩展后通道断了就用这个 |
| `kitten_probe` | `tab.probe` | 只读探测 content script 是否存活，不刷新不改状态 |
| `kitten_page_state` | `page.state` | 页面概况：URL、积木数、画布位置、视口、DPR |
| `kitten_caps` | `main.caps` | 能力探测：Blockly 是否存在、workspace API、SVG 积木数、测试钩子 |
| `kitten_blocks` | `main.blockly.blocks` | 读取积木。`source=auto` 优先走 workspace API，失败退回解析 SVG DOM；`flyout` 读积木栏 |
| `kitten_variables` | `main.blockly.variables` | 读取当前 workspace 的变量列表 |
| `kitten_dom_query` | `dom.query` | CSS 选择器查询，返回标签/class/文本/屏幕矩形 |
| `kitten_stage_rect` | `main.stage.rect` | 舞台/画布的屏幕矩形与是否 canvas |
| `kitten_screenshot` | `cdp.screenshot` | 页面截图 base64，`full=true` 截整页 |
| `kitten_project_capture` | `main.project.captures` | 取最近捕获的作品 JSON（hook 保存请求获得） |
| `kitten_trigger_save` | `main.project.triggerSave` | 触发一次保存，让捕获钩子拿到完整作品数据 |
| `kitten_netlog` | `main.netlog` | 最近的网络请求元信息 |
| `kitten_click` | `dom.click` | 合成事件点击（无调试提示条） |
| `kitten_cdp_click` | `cdp.click` | CDP 真实鼠标点击（`isTrusted=true`，最可靠） |
| `kitten_drag` | `dom.drag` | 合成事件拖拽 |
| `kitten_cdp_drag` | `cdp.drag` | CDP 真实拖拽（**拖积木用这个**） |
| `kitten_type` | `dom.type` | 向输入框写值并派发 input/change |
| `kitten_press` | `dom.press` | 按键 |
| `kitten_wait_for` | `dom.waitFor` | 等待元素出现 |
| `kitten_eval` | `main.eval` | 页面上下文执行表达式（兜底通道） |
| `kitten_cdp_eval` | `cdp.eval` | CDP `Runtime.evaluate`，`userGesture=true` |

四层能力，上层失效自动退化：**CDP 真实输入 → Blockly 语义操作 → DOM 合成事件 → 坐标点击**。

---

## 自检

```bash
python selftest.py            # 协议层：桥 + WS 回环 + 假扩展，不碰浏览器
python selftest_multi.py      # 多浏览器路由：cid / tabId 分发
python verify_chain.py        # 全链路：HTTP → 桥 → 扩展 → 页面 → MCP
python e2e_probe.py           # 真实 Edge：装扩展、开 Kitten4、探测 DOM
python func_probe.py          # 功能层：点分类展开、CDP 拖积木落位
```

实测结果（`v0.2.0`）：`selftest 13/13` · `selftest_multi 9/9` · `verify_chain 11/11` · `e2e_probe 15/15` · `func_probe 9/9`。

---

## 能力边界

**已实测能做到**

- 读积木：`type`（`start_on_click` / `repeat_forever` …）+ 中文文本 + 屏幕矩形 + 父子关系
- 点分类展开积木栏（20 块），CDP 拖积木落画布（DOM 块数 24 → 25，截图确认落位）
- 页面截图（CDP）与舞台 canvas 截图（页面内置钩子 `__KITTEN_TEST__.get_canvas_screenshot()`）
- 抓保存请求里的作品 JSON（角色 / 造型 / 积木全量数据）
- 页面上下文任意表达式求值
- 多浏览器 / 多标签并存，按 `tabId` 或 `clientId` 精确路由

**还没做到**

- 直接改 Blockly 数据结构增删积木（`Blockly.blocks_xml` 模块存在但 API 未摸清），目前靠 UI 拖拽
- 舞台角色属性的读写（角色 / 变量面板选择器未测绘）
- 积木参数（输入框 / 下拉）的程序化修改，需先模拟点击再输入
- 桥内部串行化，同一时刻只执行一个 UI 操作

**播放页 `player.codemao.cn` 不支持**。实测那页只有 1 张 canvas、0 个 iframe、无 `window.Blockly`、无测试钩子，连「开始游戏」按钮都画在 canvas 里 —— 没有语义层可读，只能截图 + 坐标点击。

---

## 已知坑（血泪版）

1. **Chromium 136+ 把 `--load-extension` 关进了 feature flag**：不显式放行，扩展**静默不加载、零报错**。
   必须加 `--disable-features=DisableLoadExtensionCommandLineSwitch`。
2. **改 `background.js` 后扩展不会自动读新代码**（service worker 字节码缓存）。典型症状：
   `chrome.runtime.getManifest().version` 是新的，`typeof VERSION` 还是 `undefined`。
3. **扩展重载后必须刷新页面**，否则旧页面 content script 通道已断，所有调用报
   `Could not establish connection. Receiving end does not exist.`
   → 用 `python browser.py reload-ext` 一条命令搞定。
4. **系统代理会污染本机回环**：`HTTP_PROXY` 在时 `urllib` 会把 `127.0.0.1` 也送去代理，必超时。
   本项目所有请求走 `http.client` 直连。自己写脚本调 8766 时也要注意。
5. **Kitten 的 Blockly API 全是 snake_case**：`get_all_blocks()` / `get_top_blocks()` / `get_block_by_id()`，
   标准 Blockly 的 `getAllBlocks()` 在这版里根本不存在。

---

## 安全

- 桥只监听 `127.0.0.1`，HTTP 侧校验 `Origin`（挡网页 CSRF）。**不要**把端口暴露到公网。
- CDP 首次附加会在页面顶部显示「正在调试此浏览器」，这是浏览器安全机制，去不掉。只用 DOM 层工具不触发。
- 扩展需要 `debugger` / `tabs` / `<all_urls>` 权限，代码全在 `extension/src/` 下，可自行审阅。

---

## 版本

变更记录见 [CHANGELOG.md](CHANGELOG.md)。当前 `v0.2.0`。

## License

[MIT](LICENSE) © 2026 shuiyu67
