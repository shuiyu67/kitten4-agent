# Changelog

本项目遵循 [语义化版本](https://semver.org/lang/zh-CN/)：`主版本.次版本.补丁`。

## [Unreleased]

### 计划

- 角色面板语义操作（选择角色、改角色属性）
- 支持 `player.codemao.cn` 播放页（截图 + 坐标层）
- 自定义函数块（`procedures_2_call*` 在 new_block 时 mutationToDom 会抛错，待绕）

---

## 0.5.4 — 2026-11-28（连接稳定性 + 完整 LLM 架构）

### 关键发现

- **连续 `build(clear=True)` 会污染 Kitten4 连接 DB**：第二次起报
  `Unable to find connection in connectionDB`。正确流程是**刷新页面 → 一次搭完整树 → 保存**。
  页面卡死且草稿被污染时，新开标签页重搭（旧页可废弃）。
- **扩展源码改动只需刷新页面**：inject-main.js / content.js 在 MAIN world 每次页面加载重注入，
  不必重启浏览器（background.js 改动才需要重载扩展）。
- 错误透传：`inject-main.js` 的 `reply` 带 stack，`content.js` 重建 Error 时保留 stack，
  桥 `call` 返回 `stack` 字段。便于定位连接类错误。

### 交付

- 完整 LLM 架构：tab `1806853150`，1636 块，作品 `#338222298`。
  字符级分词 + 正弦位置编码 + 因果注意力 + FFN + 输出头 + CE/SGD + self_ask。
- 纯白背景判定修复：`cdn_url` 为空 = 默认白底，`background_info` 返回
  `is_white:true, white_source:default_no_image`，`background_new` 幂等。
- Python `%` 格式化陷阱：JS 字符串里的 `%` 会破坏 `% self._STORE_JS`，已改写。

---

## 0.5.3 — 2026-11-28（开箱即用）

### 修复

- **大树 build 超时误判**：`q.call` / `lib.K.__call__` 现在支持 `timeout` / `_timeout` 参数，
  透传到 HTTP body 和桥的 `asyncio.wait_for`。1635 块 build 实测需 >60s，
  默认 60s 超时会让 `created=0` 且无错误，极易误判为工作区故障。
- **connectionDB 告警过滤**：`render:...:Unable to find connection in connectionDB`
  是 Kitten4 已知无害告警（块最终 `rendered=true`、`unrendered=[]`），从 `errors` 移到 `warnings`。
- **build 渲染顺序**（源码层，需重载扩展生效）：`mkNode` 改为建块后立即 `init_svg()+render()`
  再 connect，避免连接进 DB 但块无 SVG。空工作区时自动补 `start_on_click` 自愈。
- `_eval_json` 不再把 falsy 值（0/False）当空：之前 `0` 被 `or ""` 变成 None，
  导致 `kitten_actor_add` 报 `'>' not supported between NoneType`。

### 新增

- `quickstart.py`：一条命令的开箱即用体检，自动发现/恢复卡死页面、自动 focus、
  冒烟 5 个高层工具。新 agent 第一步跑它。
- SKILL.md「开箱即用」章节：标准调用范式 + 大树 timeout 规则。

---

## 0.5.2 — 2026-11-28（桥工具层，扩展版本仍 0.5.0）

### 新增：开箱即用的对象作用域工具（P0）

- `kitten_object_list`：列出角色/背景/造型的 uuid、名字、选中态。
- `kitten_object_select`：**真触发 Redux current_entity/current_scene 切换**（走 store.dispatch），
  不是改 DOM class。实测切到"背景"后 current_scene 变成背景 uuid。
- `kitten_object_code`：代码作用域体检，明确区分 `global_blocks`（全局和）与当前对象。
- 起因：2026-11-28 误把"切对象后代码区变空"当成"代码被删"，反复重建作品。
  根因是 `mainWorkspace.get_all_blocks()` 在切对象时恒定，不能用来判断当前对象代码。

### 新增：背景与删除工具（P1）

- `kitten_background_info`：读当前背景（名字/cdn_url/是否纯白，自动 decodeURIComponent 判中文）。
- `kitten_background_new`：确保纯白背景，已是则幂等。非白时保守返回指引，不盲操作素材库。
- `kitten_actor_remove` 修复：确认弹窗按钮是 i18n key（`sprites/delete/delete`），
  中文文本定位无效；改从 `dialog_state.display.confirm` 判定 + `[class*=confirm_btn_text]` 末位按钮。
  实测删除成功，且**代码不被带走**（485 块保持）。

### 同步

- 工作副本 → skill 目录全量对齐，桥工具 46 → **51 个**；SKILL.md 工具表同步更新。
- SKILL.md 顶部新增「一号铁律：代码按对象作用域」，放在零号铁律之后。

---

## 0.5.1 — 2026-11-28

### 修复

- **值积木渲染漏一个**：`math_number` / `text` 这类值积木第一次 `render()` 会失败（父块还没排版），
  旧实现只扫一遍就结束，表现是 `blocks=6 / rendered=5` 且该输入在运行时为 `undefined`。
  现在最多扫 4 轮直到全部 `rendered`，并回传 `unrendered` / `errors` 便于定位。

### 新增

- `kitten_screenshot` 支持 `clip={x,y,width,height,scale}`。舞台是 WebGL 且未开
  `preserveDrawingBuffer`，`get_canvas_screenshot` 读出来是花屏，只能走 CDP 合成器裁剪。
- `mon.py`：hook `CanvasRenderingContext2D.fillText`，按监视器画布分组读运行时变量文本
  —— 目前唯一零截图的运行时读数通道。
- `stage.py`：舞台区域位图（全页截图 + 本地按 DPR 裁剪），idle 时 0 像素噪声。
- `readout.py`：把数值编码成角色位移再解码的通道（背景动画时不可靠，保留备查）。
- `arch.py` / `dump2py.py`：积木树 → 解释执行 → 与参考实现逐值比对，作为运行时不可读时的验收口径。

### 已知阻塞（不是 bug，是平台限制）

- 编辑器预览里所有值输入在运行时都是 `undefined`：Blockly 层连接正确（`child_blocks` 正常、
  `rendered=true`），但应用侧 `workspace.xml` 为空、解释器在 Worker 里不可达。
  程序化连接、真实拖拽、伪事件三种方式都复现。详见 SKILL.md「运行时读数」一节。

---

## 0.5.0 — 2026-11-27

稳定版。把 0.4.0 里所有「偶发失败」的根因一次挖干净，并加上查表能力。

### 新增工具（32 → 35）

- `kitten_block_sig` — 积木签名：输入名 / 字段名 / 可选值 / 连接能力
- `kitten_focus` — 把页面从 hidden 拉成 visible
- `kitten_ui_anim` — 关/开全部 CSS 动画（等价 Playwright reducedMotion）
- `blocks.json` — 349 类积木的完整签名随仓库分发，配 `sig.py` 本地查表，0 网络往返

### 关键修复（每一条都是「偶发失败」的真凶）

1. **`Page.setWebLifecycleState({state:'active'})`** —— 桌面会话被最小化/断开时
   `document.visibilityState` 是 `hidden`，浏览器不跑 CSS 过渡、rAF 被节流到 1 fps，
   Kitten4 分类栏永远停在滑入半路。建变量从 **22 s 降到 1.6 s**，且不再随机失败。
2. **`.old-k4-dialog` 选不中** —— 弹窗的 class 是 `old-k4-dialog_CUI-dialog-wrapper`
   （一个整 token），精确匹配不到，改成 `[class*="old-k4-dialog"]`。
3. **`.blocklyFlyout` 收起 = `translateX(-255)`，class 仍挂 `blocklyFlyoutVisible`** ——
   只看 class 会把「收起」当「展开」，然后往空处点。判据改为 rect 是否越过工具箱右边缘。
4. **`ui.find` 用 `offsetParent` 判可见是错的** —— `position:fixed` 容器内元素
   `offsetParent` 恒为 null，而弹窗就是 fixed 的，整块 UI 被判成不可见。
5. **`+变量 / +列表` 横条的 React 元素 rect 不可信** —— 动画期间读到上一轮位置（偏出 300 px）。
   改为由 flyout 矩形推算：`x = flyout 中心`、`y = flyout 顶 + 26`。
6. **工具箱 `.blocklyTreeRoot` 可滚动** —— `变量/列表/函数` 折在可视区外，
   顶部滚动提示和底部固定 `+` 按钮会盖住行中心；`toolbox.reveal` 滚到底 + 网格扫描绕遮挡。
7. **弹窗遮罩 `CUI-dialog-mask` 全屏吃点击** —— 残留弹窗会让后续所有点击失效，
   每轮操作前 `closeDialogs`（取消 → 关闭 X → Esc，并校验真的关掉）。
8. **下拉字段拼写** —— `change_variable.method` 只认 `increase`/`decrease`，
   构建器加 `ADD→increase` / `MINUS→decrease` 之类别名自动纠正。
9. **变量表与列表表是两张表** —— 互相兜底会把变量读成列表；占位项（`value='?'`）必须剔除。
10. **CDP / 页面内调用都加了超时** —— 超时即重置调试会话，避免整条链路被拖到桥的上限。

---

## 0.4.0 — 2026-11-27

高层语义层。目标：Agent 搭积木不再截图、不再手算坐标、不再逐块拖拽。

### 新增工具（24 → 32）

- `kitten_block_build`：传一棵 JSON 积木树，一次调用渲染整段程序（自动串 next、自动解析变量名→uuid）
- `kitten_block_dump`：结构化导出 type/字段/值输入/语句输入/next，可直接回灌 build
- `kitten_block_clear`：清空画布（保留开始块，切断它的旧链）
- `kitten_var_add`：自动点完「分类 → +按钮 → 弹窗 → 输入 → 确定」整个流程
- `kitten_var_list`：列出变量/列表的名字与 uuid
- `kitten_run`：开始/停止，按文本「开始」「停止」定位按钮
- `kitten_ui_find` / `kitten_ui_click` / `kitten_ui_fill` / `kitten_ui_texts`：定位、真实点击、React 兼容写值、读气泡

### 关键发现

- 变量表真实来源是字段的 `get_expanded_advanced_options()`（`{text:名字,value:uuid}`），`get_options()` 永远空
- `set_field_value(值, 字段名)` 参数是倒序的
- 接链 `set_next_statement` 会静默失败，兜底 `next_connection.connect(prev.previous_connection)`
- Kitten4 的 React 按钮**只认真实点击**，合成 PointerEvent 无效 → `bg.*` 组合层负责「MAIN 定位 + CDP 点击」
- 扩展 SW 有字节码缓存，改 background.js 必须 `chrome.runtime.reload()`；随后调试会话会卡死，需重启实例

### 脚本

- `relaunch.py`：一条命令重载扩展 + 重启实例 + 等新连接上线（2–6 秒）
- `verify_v04.py`：10 项高层链路验收，全程无截图

### 验收

`verify_v04.py` 10/10 通过；单次建 11 块耗时 22–41 ms（旧方式逐块拖拽约 1 分钟/块）。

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
