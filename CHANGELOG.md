# Changelog

本项目遵循 [语义化版本](https://semver.org/lang/zh-CN/)：`主版本.次版本.补丁`。

## [Unreleased]

### 计划

- XML 级积木增删（摸清 `Blockly.blocks_xml` API，摆脱 UI 拖拽）
- 角色 / 变量面板语义操作（选择角色、改变量值）
- 支持 `player.codemao.cn` 播放页（截图 + 坐标层）
- 积木参数直接赋值

---

## [0.3.0] - 2026-11-27

### 新增

- **`kitten_reload`（`tab.reload`）**：刷新标签页并轮询等待 content script 重新就绪（`status=complete` + `ping` 通），返回 `{reloaded, status, contentAlive, ms, tries}`。解决「装/重载扩展后页面通道断裂」这个反复出现的问题——以前必须人工按 F5
- **`kitten_probe`（`tab.probe`）**：只读探测 content script 是否存活，不刷新、不改任何状态
- content script 新增 `ping` 本地方法，供就绪检测

### 修复

- 扩展重载后 `Receiving end does not exist` 无法自愈：现在一条 `kitten_reload` 就能修好，实测 577ms 恢复

### 说明

- 工具总数 22 → 24

---

## [0.2.0] - 2026-11-27

### 新增

- **多浏览器并存**：桥从单连接改为 `{cid → 连接}` 映射，每个连接携带自己的标签列表
- **路由优先级**：`clientId` 指定 → `tabId` 定位拥有者 → 唯一连接 → 最近活跃
- `kitten_status` 返回结构化连接信息：`{online, active, connections:[{cid, version, tabs:[{id,url,title}]}]}`
- 扩展 hello 时上报本浏览器 Kitten4 标签，标签变化 400ms 节流主动同步
- 执行结果附带 `_tab:{id,url}`，让桥自动学习标签归属
- `browser.py reload-ext`：一条命令完成「重载扩展 + 刷新所有 Kitten4 标签」
- `bridge_daemon.py` / `browser_daemon.py`：守护进程，进程挂掉 2 秒自动重启
- `selftest_multi.py`：多连接路由测试（9 项）

### 修复

- **MCP 层被系统代理拦截**：`mcp_server.py` 原用 `urllib` 打 `127.0.0.1`，`HTTP_PROXY` 存在时会被送去代理导致必定超时。全部改 `http.client` 直连
- **扩展静默不加载**：Chromium 136+ 需显式 `--disable-features=DisableLoadExtensionCommandLineSwitch`
- **service worker 字节码缓存**：改 `background.js` 后版本号是新的、代码是旧的，需主动 `chrome.runtime.reload()`
- 扩展重载后旧页面 content script 通道断裂，`reload-ext` 会一并刷新页面

---

## [0.1.0] - 2026-11-27

首个可用版本。

### 新增

- MV3 扩展骨架：`background.js`（WS 客户端 + CDP）、`content.js`（隔离世界）、`inject-main.js`（MAIN world）、popup 状态面板
- 本地桥：WS 8765 + HTTP 8766，22 个工具
- MCP stdio server，兼容任意 MCP 客户端
- 四层能力：CDP 真实输入 / Blockly 语义 / DOM 合成事件 / 坐标点击
- 积木读取：workspace API（snake_case）+ SVG DOM 合并，补全 type / 文本 / 矩形 / 父子关系
- CDP 拖拽落位：点分类展开 flyout（20 块）→ 拖积木 → DOM 块数 24→25，截图确认
- 作品数据捕获：hook 保存请求拿完整 project JSON
- 舞台截图：页面内置钩子 `__KITTEN_TEST__.get_canvas_screenshot()`
- 自检：`selftest.py`（13 项）、`e2e_probe.py`（15 项）、`func_probe.py`（9 项）、`verify_chain.py`（11 项）

### 关键技术发现

- 积木是 SVG DOM 而非 canvas，节点如 `<g class="start_on_click blocklyDraggable">`，**无 `data-id`**，类型写在 class 上
- `window.Blockly = {Blocks, blocks_xml, version, inject}`，内部代号 Blink；API 为 snake_case
- 页面挂载 `window.__KITTEN_TEST__` 测试钩子（`get_canvas_screenshot` / `load_bcm_by_url`）
- 页面设置 `document.domain = "codemao.cn"`，存在跨子域 iframe，必须 `all_frames: true`
