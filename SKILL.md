---
name: kitten4-editor
description: 操控编程猫 Kitten4 网页编辑器（kitten4.codemao.cn）。当用户要求「用 AI 操作/自动化 Kitten4」「读取编辑器里的积木、角色、舞台状态」「往画布拖积木、点运行、改参数」时使用。通过 Edge 扩展 + 本地桥，把页面能力暴露成 22 个工具给任意 agent。
---

# Kitten4 编辑器操控

把浏览器里的 [Kitten4 源码编辑器](https://kitten4.codemao.cn/) 变成 agent 能读能写的对象。

## 架构

```
Agent ──MCP(stdio) 或 HTTP──> bridge (Python 127.0.0.1:8765 WS / 8766 HTTP)
                                    │ WebSocket（扩展主动连出）
                              Edge 扩展 (MV3)
                    ┌───────────────┼────────────────┐
              content.js      inject-main.js      CDP(debugger)
             DOM/合成事件     Blockly/网络钩子      真实输入+截图
```

四层能力，任一层失效向下退化：**CDP 真实输入 → Blockly 语义 → DOM 合成事件 → 坐标点击**。

## 前置

### 方式 A：一键常驻（推荐，反复调试必用）

```
双击 start_all.bat      # 起两个最小化守护窗口：桥守护 + Edge 守护
双击 stop_all.bat       # 全停
```

常驻后浏览器只开一次，页面状态（登录态、已拖的积木、滚动位置）全部保留：

| 命令 | 作用 |
|---|---|
| `python browser.py status` | 看常驻实例、Kitten4 标签、调试端口 |
| `python browser.py reload` | 刷新页面（改了 content.js / inject-main.js 后用这个生效） |
| `python browser.py start` | 只起 Edge（桥不在此命令职责内） |
| `python verify_chain.py` | 11 项全链路验收，Agent 视角，不需要 Playwright |

Edge 用独立 profile `probe/edge_live`，不碰你日常用的 Edge。

### 方式 B：手动三步

1. **装扩展**：Edge 打开 `edge://extensions/` → 开「开发人员模式」→「加载解压缩的扩展」→ 选
   `<本项目>/extension`。加载成功会看到 "Kitten4 Agent Bridge 0.1.0"。
2. **起桥**：`python bridge/kitten_bridge.py`（默认 8765/8766）。
   验证：`curl http://127.0.0.1:8766/health` 返回 `{"ok": true, "extension": true}`。
   `extension: false` 就是扩展没连上——检查扩展是否启用、桥是否已在运行。
3. **开页面**：Edge 打开 `https://kitten4.codemao.cn/`，等编辑器渲染完（约 3–10 秒）。

手动启动 Edge 时**必须带这个参数**，否则扩展静默不加载（service worker 根本不存在）：

```
--disable-features=DisableLoadExtensionCommandLineSwitch
```

Chromium 136+ 把 `--load-extension` 关进了这个 feature flag。不加上，`edge://extensions` 里看不到扩展、
桥的 `/health` 永远是 `extension: false`，而且没有任何报错——这是最耗时的一个坑，实测于 Edge 158。

### 能力边界：编辑器页 vs 播放页

| 页面 | 域名 | 能力 |
|---|---|---|
| 编辑器（创作态） | `kitten4.codemao.cn` | 全量：读积木、拖积木、读变量、截图、真实点击 |
| 作品播放页 | `player.codemao.cn/new/{id}` | 扩展默认**未匹配该域**；页面内只有 1 张 canvas，无 Blockly、无 iframe、无 `__KITTEN_TEST__`，按钮也画在 canvas 里 |

播放页要用，需在 `manifest.json` 的 `matches` / `host_permissions` 里加 `https://player.codemao.cn/*`，
且只能提供截图 + 坐标点击 + 键盘。那里没有语义层可读。

## 多浏览器 / 多标签路由（0.2.0）

桥支持同时连多个浏览器（你的日常 Edge + 测试实例各算一个），每个连接有独立 `cid`，并且各自上报自己的标签列表。

```
kitten_status                        -> {online, active, connections:[{cid, version, tabs:[{id,url,title}]}]}
kitten_page_state {"tabId": 123}     -> 精确打到某个标签所在的浏览器
kitten_blocks     {"clientId":"4eb62d18"}  -> 钉死某个浏览器
（都不给）                            -> 最近活跃的那个连接
```

`tabId` 不属于任何在线连接时直接报错，不会误发到别的浏览器。

### 两个时效问题，踩过

1. **改过 `background.js` 后必须重载扩展**（`edge://extensions` 点刷新，或 CDP 执行 `chrome.runtime.reload()`）；
   **重载后还必须刷新页面**，否则旧页面的 content script 通道已断，所有调用报
   `Could not establish connection. Receiving end does not exist.`
2. 只改 `content.js` / `inject-main.js` 时，刷新页面即可生效，扩展不用重载。

另外：Edge 对 unpacked 扩展的 service worker 有字节码缓存。改了 `background.js` 但 manifest 版本没变时，
可能仍在跑旧代码（`typeof VERSION === 'undefined'` 就是这个症状）。改完代码顺手升 manifest 的 `version` 最稳。



MCP 客户端配置（Claude Code / Cursor / Cline / WorkBuddy 通用）：

```json
{
  "mcpServers": {
    "kitten4": { "command": "python", "args": ["<绝对路径>/bridge/mcp_server.py"] }
  }
}
```

不支持 MCP 的 agent 直接走 HTTP：`POST http://127.0.0.1:8766/call {"tool":"kitten_blocks","args":{}}`。

## 工具

| 工具 | 用途 | 关键参数 |
|---|---|---|
| `kitten_status` | 桥与扩展连通性 | — |
| `kitten_open` / `kitten_tabs` | 新开 / 列出 Kitten4 标签 | `url` |
| `kitten_reload` | **刷新页面并等 content script 就绪**。通道报 `Receiving end does not exist` 时第一个该试的 | `tabId`, `wait`, `timeout` |
| `kitten_probe` | 探测 content script 存活（只读，不改状态） | `tabId` |
| `kitten_caps` | 能力探测：Blockly 是否存在、workspace API、SVG 积木数 | — |
| `kitten_page_state` | URL、积木数、画布矩形、视口、DPR | — |
| `kitten_blocks` | **读积木**，返回 `id/type/text/rect/parentId` | `source`: auto｜dom｜flyout |
| `kitten_variables` | 变量列表 | — |
| `kitten_dom_query` | CSS 查询 | `selector`, `limit` |
| `kitten_stage_rect` | 舞台矩形 | — |
| `kitten_screenshot` | 截图，返回本地 PNG 路径 | `full` |
| `kitten_project_capture` | 取钩子抓到的作品 JSON | `index` |
| `kitten_trigger_save` | 触发保存让钩子抓数据 | — |
| `kitten_click` | 合成事件点击（无提示条） | `selector`｜`text`｜`x,y` |
| `kitten_cdp_click` | **CDP 真实点击**（首选） | `x`, `y`, `dbl` |
| `kitten_drag` | 合成拖拽 | `from{x,y}`, `to{x,y}` |
| `kitten_cdp_drag` | **CDP 真实拖拽**（拖积木首选） | `from`, `to`, `steps` |
| `kitten_type` / `kitten_press` | 输入 / 按键 | `text`, `key` |
| `kitten_wait_for` | 等元素出现 | `selector`, `timeout` |
| `kitten_netlog` | 最近网络请求 | — |
| `kitten_eval` | 页面上下文执行表达式（兜底） | `code` |
| `kitten_cdp_eval` | CDP Runtime.evaluate | `code` |

## 标准工作流

```
1. kitten_caps                    确认 Blockly 在、积木数 > 0
2. kitten_blocks source=auto      拿到现有积木（type + 屏幕坐标）
3. 展开积木栏：找左侧分类（class 含 blocklyTreeNode，文字「事件/控制/动作…」）
   → kitten_cdp_click 点它的中心坐标
4. kitten_blocks source=flyout    拿到可拖的积木及坐标
5. kitten_cdp_drag from=积木中心 to=画布空白
6. kitten_blocks + kitten_screenshot 验证
```

## 实测坑（每条都踩过）

1. **入口弹窗**：首次打开有「源码世界大门开启啦」遮挡，先点右上角 × 再操作。
2. **积木栏默认收起**：`flyoutCount = 0` 是正常状态，必须先点左侧分类才会展开（展开后约 20 个块）。
3. **积木 `<g>` 没有 `data-id`**：类型直接写在 class 上，如 `class="start_on_click blocklyDraggable"`。
   `kitten_blocks` 已用 `get_svg_root()` 反查 id 并写入 `data-k4id`，不需要你再处理。
4. **API 用 snake_case**：`get_all_blocks()` / `get_top_blocks()` / `get_block_by_id()`。
   标准 Blockly 的 `getAllBlocks()` 在这版里不存在。
5. **`get_all_blocks()` 数量滞后**：拖入新块后可能只返回旧数量，用 `source=dom` 复核。
6. **CDP 首次会弹「Edge 正在调试此浏览器」提示条**，属正常，工具不受影响；`popup` 里可点「解除调试」。
7. **合成事件（`kitten_click`）对部分 React 组件不生效**，能用 CDP 就别用合成。
8. **坐标是 CSS 像素，且 DPR=1**。若系统缩放 200%，CDP 仍吃 CSS 像素，但截图会放大。
9. **本机 HTTP 别用 urllib 默认配置**：系统里配了 `HTTP_PROXY`，会把 127.0.0.1 也送去代理导致超时。
   用 `http.client.HTTPConnection` 或 `ProxyHandler({})`。

## 故障排查

| 现象 | 原因 | 处理 |
|---|---|---|
| `扩展未连接` | 桥没起 / 扩展没启用 / 端口不同 | 看 `/health`，看扩展 popup 状态灯 |
| `main error` | MAIN world 未注入（页面在扩展加载前就打开了） | 刷新页面 |
| `no such method` | 工具名拼错或扩展版本旧 | `kitten_status` 查版本 |
| 拖拽后没落位 | 起点压在输入框上 / 目标被别的块占位 | 起点向右偏 12px，目标换空白区 |
| 截图全黑 | 页面在后台标签 | `kitten_tabs` + `tab.focus` 切前台 |

## 已验证结论（2026-11-27 实测）

- 页面结构：React + Redux + 定制 Blockly（内部代号 Blink），积木是 **SVG DOM**，不是 canvas。
- 默认项目 4 个积木：`当开始被点击 → 重复执行 → [下一个造型, 等待 0.2 秒]`。
- 拖拽实测：flyout 里 `start_on_click` 拖到画布，`g.blocklyDraggable` 从 24 增到 25，截图确认落位。
- 舞台上有一个角色（「编程猫跳跳」）+ 背景，舞台容器是 DIV 包裹的 canvas。
