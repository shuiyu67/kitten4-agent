---
name: kitten4-editor
description: 操控编程猫 Kitten4 网页编辑器（kitten4.codemao.cn）。当用户要求「用 AI 操作/自动化 Kitten4」「读取编辑器里的积木、角色、舞台状态」「往画布搭积木、批量生成积木树、点运行、改参数」时使用。通过 Edge 扩展 + 本地桥，把页面能力暴露成 35 个工具给任意 agent；建积木走一次 JSON 调用，不需要截图、不需要手算坐标。
---

# Kitten4 编辑器操控

把浏览器里的 [Kitten4 源码编辑器](https://kitten4.codemao.cn/) 变成 agent 能读能写的对象。

**v0.5.0 的核心变化：查表代替试探。**

- 建积木 → `kitten_block_build` 传一棵 JSON 树，一次调用渲染几十上百块（11 块 ≈ 60 ms）
- 查积木结构 → **本地 `blocks.json`**（349 类的输入名/字段名/可选值），0 次网络往返、0 token 猜测
- 改画布 → `kitten_block_dump` 拿回结构化树，可原样回灌
- 点按钮 → 自动定位（`kitten_ui_click` / `kitten_var_add` / `kitten_run`），坐标由扩展自己算
- 唯一必须记住的坐标：**没有**

## 架构

```
Agent ──MCP(stdio) 或 HTTP──> bridge (Python 127.0.0.1:8765 WS / 8766 HTTP)
                                    │ WebSocket（扩展主动连出）
                              Edge 扩展 (MV3)
                    ┌───────────────┼────────────────┐
              content.js      inject-main.js      CDP(debugger)
             DOM/隔离世界     Blockly/MAIN world    真实输入+截图
```

## 启动

```
双击 start_all.bat          # 桥守护 + Edge 守护（常驻，只开一次）
双击 stop_all.bat           # 全停
python relaunch.py          # 改过 extension/src/*.js 之后必须跑这个
python verify_v04.py        # 全链路验收（10 项）
```

**改代码后的铁律**：`extension/src/` 里任何文件改动，只跑 `python relaunch.py`。

它会先 `chrome.runtime.reload()` 让 SW 重读 background.js（unpacked 扩展的 SW 有字节码缓存），
再杀掉 `probe/edge_live` 实例、由守护进程重新拉起（重载后调试会话会卡死，重启才能清干净），
最后等新连接上线。一般 2–6 秒，输出：

```json
{"cid": "9eff1fd2", "version": "0.5.0", "tabs": [948460192], "ms": 2005}
```

之后所有调用带 `clientId` 指到它。**只刷页面不生效**，别试。

## 开箱即用：新 agent 第一步

**先跑体检**（一条命令确认环境就绪，失败会给出确切原因）：

```bash
cd ~/.workbuddy/skills/kitten4-editor && PYTHONPATH=. python quickstart.py
```

它只读检查：桥/扩展连接、页面是否卡死（卡死会自动刷新恢复）、可见性（自动 focus）、
5 个高层工具冒烟、当前积木数、背景是否纯白。返回 `{"ok": true, ...}` 即可开工。

### 标准调用范式（不用写 kitten_eval）

```python
from lib import K
k = K()                              # 自动选在线 0.5.0 连接
k("kitten_focus")                    # 保证页面可见（所有 UI 操作前）
k("kitten_object_list")              # 有哪些角色/背景
k("kitten_object_select", name="编程猫", kind="actor")  # 真切换对象
k("kitten_object_code")              # 看作用域，别用 get_all_blocks 判断
seq = [...]                          # 积木树 DSL
k("kitten_block_build", seq=seq, clear=True, _timeout=300)  # 大树必须加 timeout
k("kitten_save_verified")            # 可靠保存 + 返回作品 ID
```

**致命坑：连续 `build(clear=True)` 会污染 Kitten4 的连接 DB**，第二次起报
`Unable to find connection in connectionDB`，表现是块建成一半或全丢。
正确流程：**刷新页面 → 一次 build 搭完整树 → 保存**。不要在已 build 过的页面上反复 clear+build。
若页面卡死（所有 CDP 超时）且刷新后草稿恢复成污染状态，就得新开标签页重搭。

**大树 build 必须传 `_timeout=300`**：1635 块约需 90-150 秒，默认 60 秒会超时，
表现是 `created=0` 且无错误——这不是工作区问题，是超时。
`q.call(tool, args, timeout=300)` 是底层等价写法。

`errors` 里的 `Unable to find connection in connectionDB` 是 Kitten4 已知无害告警，
只要 `unrendered=[]` 就是构建成功（0.5.3 起工具层会过滤掉它，返回 `warnings` 计数）。

## 零号铁律：页面必须可见

`document.visibilityState = hidden` 时，浏览器不执行 CSS 过渡、rAF 被节流到约 1 fps，
Kitten4 的分类栏滑入会停在半路 —— 表现就是「元素明明在那儿，点下去毫无反应」，
并且每个 UI 步骤从 40 ms 涨到 5 秒。

**任何 UI 操作前先 `kitten_focus`**（`kitten_var_add` / `kitten_run` 已内置）。
它依次做：`chrome.windows.update` 恢复窗口 → `Page.bringToFront` →
`Page.setWebLifecycleState({state:'active'})` → `Emulation.setFocusEmulationEnabled`。

其中 `setWebLifecycleState` 是关键：即使桌面会话被最小化/断开、窗口拉不出来，
它也能把页面标成 active，rAF 恢复正常。实测建变量 **22 s → 1.6 s**。

`kitten_ui_anim {on:true}` 再补一刀：注入 `transition:none !important` 关掉所有动画，
状态瞬时到位（等价 Playwright 的 reducedMotion）。

## 一号铁律：代码按对象作用域，切对象 ≠ 代码丢失

**这是最容易导致误判的一条**，2026-11-28 因为不懂它反复重建作品 N 次。

Kitten4 里角色、背景（场景）、造型都是独立对象（`theatre_state.actors / scenes / styles`），
当前编辑对象是 `theatre_state.current_entity` / `current_scene`。切到另一个对象后，
代码区显示的是那个对象的脚本（通常为空）——**看起来像"代码没了"，其实代码还在原对象下**。

判定代码时必须分清两个数字：

| 信号 | 含义 | 能不能用来判断当前对象代码 |
|---|---|---|
| `window.Blockly.mainWorkspace.get_all_blocks()` | **全局和**，切对象时恒为同一个数 | ❌ 不能 |
| `kitten_object_code` 的 `global_blocks` | 同上，全局和 | ❌ 不能 |
| 当前对象积木数（按 uuid 取） | 只属于当前选中对象 | ✅ 能 |

**禁止**：用 `get_all_blocks()` 在切对象前后比对来推断"代码被删了"。这个数不随对象变化。

正确流程：

```python
k("kitten_object_list")            # 有哪些对象、谁被选中
k("kitten_object_select", name="背景", kind="scene")  # 真切对象（触发 Redux，不是改 DOM class）
k("kitten_object_code")            # 看 current_entity / active_entity / active_scene + 全局块数
```

**询问积木只能挂在角色对象上，背景对象不响应询问**（2026-11-28 用户实测纠正）。
`self_ask` / `ask_and_choose` 必须在角色被选中时搭；切到背景再运行，询问不会发生。
所以"启动作品 → 问用户问题"这条链的角色不能删。

**注意**：DOM 上的 `selected` class 不等于 Redux 的 `current_entity`。
合成事件只改 class，不做真切换；`kitten_object_select` 走 store.dispatch，才是真切换。

## 核心工作流

```
0. kitten_focus                        确认 visible（见上）
1. kitten_status                       确认线上连接与 cid
2. kitten_page_state                   确认页面就绪（ready=complete、blockCount>0）
3. python sig.py <块类型>              本地查输入名/字段名（不耗 token）
4. kitten_var_add  {name, kind}        需要变量/列表就先建（可循环建一批，1.3 s/个）
5. kitten_block_build {into:"start", seq:[...]}   一棵树写完整个程序
6. kitten_block_dump                   复核结构（可直接回灌给 build）
7. kitten_run {action:"start"}         跑起来，返回按钮态是否变成「停止」
```

全程不截图。`kitten_screenshot` 只在必须看画面（舞台特效、UI 是否遮挡）时用，
返回的 base64 很大，能不用就不用。

## 查积木：本地优先

`blocks.json` 是 349 类积木的完整签名（构建时从编辑器导出，随仓库分发）。
**先查表，查不到再问编辑器**，这是最省 token 的一步。

```
python sig.py                 # 按前缀分组列出全部类型
python sig.py lists           # 模糊搜
python sig.py lists_append    # 打印输入名/字段名/可选值/连接能力
```

例如 `python sig.py lists_append` →

```
== lists_append | next=True prev=True output=False
   in  VALUE        check=['String', 'Number', 'Boolean', 'Array']
   in  VAR          check=['Array']
```

在线版：`kitten_block_sig {types:["lists_append"]}` 返回同构 JSON（省略 `types` 导出全部）。

## 积木树 DSL（`kitten_block_build`）

一次调用把 `seq` 里的节点顺序接成 next 链。

```json
{
  "into": "start",
  "seq": [
    {"t":"variables_set","f":{"VAR":"i"},"in":{"VALUE":0}},
    {"t":"repeat_n_times","in":{"times":10},"st":{"DO":[
      {"t":"change_variable","f":{"valname":"i","method":"increase"},"in":{"n":1}}
    ]}}
  ]
}
```

### 节点语法

| 写法 | 含义 |
|---|---|
| `{"t":"块类型", "f":{字段}, "in":{值输入}, "st":{语句输入}, "next":节点}` | 完整节点 |
| `3` / `0.5` | 自动包成 `math_number` |
| `"文本"` | 自动包成 `text` |
| `true` / `false` | 自动包成 `logic_boolean` |
| `{"$v":"i"}` | 取变量 i（`variables_get`） |
| `{"$l":"M"}` | 取列表 M（`lists_get`） |

- `f`＝字段，值写**变量名/列表名即可**，构建器自动查 uuid
- `in`＝值输入（插在凹槽里的表达式块）
- `st`＝语句输入（C 形块肚子里的语句序列，值是数组）
- `next`＝显式接后续块（一般用 `seq` 就够）

`into`：`"start"` 接到「当开始被点击」之后；块 id 接到该块之后；省略＝作为顶层块（用 `x`/`y` 摆位）。
`clear:true` 先清空（`keepStart` 默认 true，保留开始块本身但切断旧链）。

**下拉字段会自动纠正**：写 `ADD`/`PLUS`/`加` 都会被解析成 Kitten4 实际接受的 `increase`，
`MINUS`/`减` → `decrease`。不用记它内部那套拼写。

### 常用块速查（输入名照抄）

| 块 | 字段 f | 值输入 in | 语句输入 st |
|---|---|---|---|
| `variables_set` | `VAR` | `VALUE` | |
| `change_variable` | `valname`, `method`(increase/decrease) | `n` | |
| `variables_get` | `VAR` | | |
| `math_arithmetic` | `OP`(ADD/MINUS/MULTIPLY/DIVIDE/POWER) | `A`,`B` | |
| `math_number` | `NUM` | | |
| `math_single` | `OP`(ROOT/ABS/NEG/LN/LOG10/EXP/POW10) | `NUM` | |
| `math_round` | `OP`(ROUND/ROUNDUP/ROUNDDOWN) | `NUM` | |
| `math_modulo` | | `DIVIDEND`,`DIVISOR` | |
| `random` | | `a`,`b` | |
| `logic_compare` | `OP`(EQ/NEQ/LT/LTE/GT/GTE) | `A`,`B` | |
| `logic_operation` | `OP`(AND/OR) | `A`,`B` | |
| `logic_negate` | | `BOOL` | |
| `logic_boolean` | `BOOL`(TRUE/FALSE) | | |
| `controls_if` | `ADD_ELSE_IF` | `IF0` | `DO0` |
| `repeat_n_times` | | `times` | `DO` |
| `repeat_forever` | | | `DO` |
| `repeat_forever_until` | | `condition` | `DO` |
| `warp` | | | `DO`（关让步，跑得快） |
| `wait` | | `time` | |
| `lists_get` | `VAR` | | |
| `lists_append` | | `VALUE`,`VAR` | |
| `lists_insert_value` | | `VALUE`,`VAR`,`INDEX` | |
| `lists_replace` | `TYPE`(first/last) | `VAR`,`INDEX`,`VALUE` | |
| `lists_get_value` | `TYPE`(first/last) | `VAR`,`INDEX` | |
| `lists_delete` | `TYPE`(first/last/all) | `VAR`,`INDEX` | |
| `lists_length` | | `VAR` | |
| `text` | `TEXT` | | |
| `self_dialog` | `type`(say/think) | `text`,`time` | |
| `show_hide_variable` | `FUNC`(show/hide), `VAR` | | |

列表类块的 `VAR` 是**值输入**（要插一个 `{"$l":"M"}`），不是字段 —— 这点和 `variables_set` 不同。

`st` 的数组会被自动串成 next 链，不需要手写 `next`。

## 工具（51 个）

### 高层 / 首选

| 工具 | 用途 | 关键参数 |
|---|---|---|
| `kitten_block_build` | **一次渲染整棵积木树** | `seq`/`tree`, `into`, `clear`, `x`,`y` |
| `kitten_block_dump` | 结构化导出（可回灌 build） | `id` 只导某块及后续 |
| `kitten_block_sig` | 积木签名（输入名/字段/可选值） | `types` 省略=全部 |
| `kitten_block_clear` | 清空画布 | `keepStart` 默认 true |
| `kitten_var_add` | 新建变量/列表（自动点完整个弹窗，幂等） | `name`, `kind`:var/list |
| `kitten_var_list` | 列变量（名字+uuid） | `kind` |
| `kitten_run` | 开始/停止（幂等，先自动停） | `action`:start/stop |
| `kitten_focus` | **把页面拉成 visible** | — |
| `kitten_ui_anim` | 关/开所有 CSS 动画 | `on` |
| `kitten_ui_find` | 定位元素，返回中心坐标 | `text`/`selector`, `scope`, `limit` |
| `kitten_ui_point` | 求「真的点得到」的坐标（避开浮层） | `text`/`selector` |
| `kitten_ui_click` | **真实点击**（CDP，isTrusted） | `text`/`selector` |
| `kitten_ui_fill` | 写输入框（React 受控兼容） | `selector`, `text` |
| `kitten_ui_texts` | 读气泡/提示文本 | `selector` |
| `kitten_object_list` | **列出所有对象**（角色/背景/造型，uuid+名字+选中态） | — |
| `kitten_object_select` | **真切换当前对象**（走 Redux，非改 class） | `name`/`uuid`, `kind`:actor/scene/style |
| `kitten_object_code` | **代码作用域体检**：当前对象+全局块数+可见 SVG | — |
| `kitten_background_info` | 读当前背景（名字/cdn_url/是否纯白） | — |
| `kitten_background_new` | 确保纯白背景（已是则幂等返回） | `name` 可选 |
| `kitten_actor_remove` | 删角色（hover 图标→确认弹窗，实测通过） | `name`/`index` |
| `kitten_save_verified` | 可靠保存（真点按钮+验 toast+返回作品 ID） | — |
| `kitten_close` | 关标签页（仅 kitten4 域） | `tabId`/`tabIds` |

### 页面与通道

| 工具 | 用途 |
|---|---|
| `kitten_status` | 桥状态、在线连接（cid）、各连接的标签 |
| `kitten_tabs` / `kitten_open` | 列出 / 新开 Kitten4 标签 |
| `kitten_reload` | 刷新并等 content script 就绪 |
| `kitten_probe` | 只探测 content script 是否活着 |
| `kitten_page_state` | URL、积木数、画布矩形、视口、DPR |

### 低层（诊断用）

| 工具 | 用途 |
|---|---|
| `kitten_caps` | Blockly 是否存在、workspace API、SVG 积木数 |
| `kitten_blocks` | 读积木（`source`:auto/dom/flyout），带屏幕坐标 |
| `kitten_screenshot` | 截图，返回 base64（**大，慎用**） |
| `kitten_cdp_click` / `kitten_cdp_drag` | 按坐标真实点击/拖拽（兜底） |
| `kitten_click` / `kitten_drag` | 合成事件（快，但 React 组件常无效） |
| `kitten_type` / `kitten_press` | 输入 / 按键 |
| `kitten_eval` / `kitten_cdp_eval` | 页面上下文执行 JS（**排查利器**） |
| `kitten_dom_query` | CSS 查询返回 rect |
| `kitten_project_capture` / `kitten_trigger_save` | 抓作品 JSON |
| `kitten_netlog` | 最近请求元信息 |

## 多浏览器

```
kitten_status                        -> connections[{cid, version, tabs}]
kitten_blocks {"clientId":"4eb62d18"}  -> 钉死某个浏览器
kitten_page_state {"tabId": 123}     -> 按标签路由
（都不给）                            -> 最近活跃连接
```

日常 Edge 与测试实例会各占一个 cid。**先 `kitten_status` 看清楚再动手**，否则可能改错窗口。

## 排查

| 现象 | 原因 | 处理 |
|---|---|---|
| UI 点不动、每步 5 s | 页面 hidden，动画不跑 | `kitten_focus`，再 `kitten_ui_anim {on:true}` |
| `timeout after 60s`（所有工具） | 扩展 SW 卡死，或桥重启后旧 cid 变僵尸 | `python relaunch.py` |
| `no such method: xxx` | 扩展是旧版本 | `relaunch.py`，再 `kitten_status` 看 version |
| 桥报 `unknown tool` | 桥进程在跑旧代码 | 杀 `kitten_bridge.py` 进程让守护重拉，**然后必须 `relaunch.py`**（扩展的 WS 会变僵尸） |
| `Receiving end does not exist` | 页面与扩展通道断 | `kitten_reload` |
| 建块报 `没有值输入 X` | 输入名抄错 | `python sig.py <块>` |
| 字段没生效（显示 `?`） | 引用了不存在的变量 | 先 `kitten_var_add`，或 `kitten_var_list` 核对 |
| 截图全黑 | 标签在后台 | `kitten_focus` |

## 实测结论（踩过的坑）

1. 积木是 **SVG DOM** 不是 canvas：`<g class="start_on_click blocklyDraggable">`，无 `data-id`，类型写在 class 上。
2. Blockly 内部代号 Blink，API 全是 **snake_case**：`get_all_blocks` / `get_top_blocks` / `new_block` / `get_block_by_id`。
3. 程序化建块三件套：`ws.new_block(type)` → `b.set_field_value(值, 字段名)`（**注意参数倒序**）→ 连接。
4. 连接靠 `inputList` 里按 name 找 `connection`，`get_input_with_connection` 对未连接输入返回 null。
5. 接链：先 `next_connection.connect(other.previous_connection)`；先调 `set_next_statement` 会设 check 并破坏后续连接。
6. **`new_block` 出来的块 `rendered=false`，运行时**完全不执行**。build 结尾必须遍历 `get_all_blocks()` 补 `init_svg()+render()`。**
7. **变量表与列表表是两张独立的表**：`variables_set` / `variables_get` 的 `VAR` 是变量表，
   `lists_get` 的 `VAR` 才是列表表。互相兜底会把变量当成列表读出来。
   没变量时字段会给一个占位项（`text` 可能是分类名，`value` 恒为 `'?'`），必须剔除。
8. 变量表真源：字段的 `get_expanded_advanced_options(true)` 返回 `[{type:'basic', text:'名字', value:'uuid'}]`。
   `get_options()` 永远 `[]`（但普通下拉字段的 `get_options()` 有值，形如 `[["增加","increase"]]`）。
9. 新建变量只能走 UI 弹窗，且按钮**只认真实点击**（合成 PointerEvent 无效）——所以 `kitten_var_add` 是
   「MAIN 定位坐标 + CDP 点击」的组合；输入框要用原生 setter + `input` 事件写（React 受控）。
10. **弹窗的 class 是 `old-k4-dialog_CUI-dialog-wrapper`（一个整 token）**，CSS 写 `.old-k4-dialog`
    精确匹配不到，必须用 `[class*="old-k4-dialog"]`。这是「点完没反应」最隐蔽的一个原因。
11. **弹窗的遮罩 `CUI-dialog-mask` 是全屏的**：有弹窗没关掉时，后面所有点击都被吃掉。
    所以每轮操作前先 `closeDialogs`（取消 → 右上角关闭 → Esc，再校验是否真关掉）。
12. **`.blocklyFlyout` 收起时是 `translateX(-255)`，但 class 仍然挂着 `blocklyFlyoutVisible`。**
    只看 class 会把「收起」当「展开」，然后往空处点。真判据：rect.left ≥ 工具箱右边缘。
13. `.blocklyFlyout` 展开后 `+变量 / +列表` 横条在顶部正中（`x=flyout中心`, `y=flyout顶+26`）。
    不要用那个 React 元素的 rect —— 动画期间会读到上一轮位置（偏出 300 px）。
14. 工具箱 `.blocklyTreeRoot` 可滚动（可视高约 521），`变量/列表/函数` 会被折在下面；
    顶部滚动提示和底部固定的 `+` 按钮会盖住行中心。`ui.point` 在矩形内网格扫描避开遮挡，
    必要时把 `scrollTop` 拉到底让最后几行全进可视区。
15. **`ui.find` 不能用 `offsetParent` 判可见** —— `position:fixed` 容器里的元素 `offsetParent` 恒为 null，
    而 Kitten4 的弹窗就是 fixed 的，会把整块 UI 判成不可见（这也是「查不到输入框」的原因）。
16. 舞台的运行按钮是 `span.btn-start-icn`，文本在「开始」「停止」间切换——按文本找最稳。
17. 本机 HTTP 别用 urllib 默认配置：系统 `HTTP_PROXY` 会把 127.0.0.1 也送进代理导致超时，用 `http.client` 直连。
18. `procedures_2_callnoreturn` / `procedures_2_callreturn` 在 `new_block` 时 `mutationToDom` 抛错，
    自定义函数块**暂不支持**程序化创建 —— 需要复用逻辑就用列表 + 循环展开。
19. MCP 客户端配置：

```json
{
  "mcpServers": {
    "kitten4": { "command": "python", "args": ["<绝对路径>/bridge/mcp_server.py"] }
  }
}
```

不支持 MCP 的直接 HTTP：`POST http://127.0.0.1:8766/call` body `{"tool":"kitten_block_dump","args":{}}`。

## 运行时读数：能做到什么、做不到什么（2026-11-28 实测）

搭完积木不等于能验证。这块反复踩过，先看清楚再动手。

### 唯一可用的运行时文本出口：变量/列表监视器

Kitten4 的监视器是「先用 2D canvas 画字、再当纹理贴到 WebGL 舞台」上的。
所以 hook `CanvasRenderingContext2D.prototype.fillText` 就能拿到监视器上的文本：

```python
from mon import Mon
mon = Mon(k); mon.reset(); k.run(); time.sleep(1.0)
mon.summary()   # [{'cid':4,'canvas':[10,24],'texts':['0',' ']}, ...]
```

每个监视器一块独立小画布，`canvas` 尺寸可直接区分标签画布和值画布
（标签如 `[11,24]`，值如 `[10,24]`）。**这是目前唯一零截图的精确读数通道。**

### 值输入在编辑器预览里一律取空（阻塞点）

实测：`variables_set` 的 VALUE 无论接 `math_number` / `text` / `logic_boolean` / `logic_compare`，
运行时一律得到 `undefined`。表现与证据：

- 监视器值：`0` → `" "`（空字符串）
- `change_variable(increase, 777)` → `NaN`（= `undefined + 777`）
- Blockly 层完全正常：`valueTarget=math_number`、`child_blocks=["math_number"]`、
  `NUM="777"`、`rendered=true`、`unrendered=[]`
- `Blockly.mainWorkspace.xml` 返回 `{"grouped_blocks":[],"scoped_connections":[]}` —— 应用侧程序模型是空的
- 解释器**不在页面里**：扫遍 1573 个 React fiber、892 个 hook，没有任何对象持有
  `variables/lists/threads`（推断在 Worker / 独立 realm，页面 JS 够不到）
- 同一现象在：程序化连接、真实 CDP 拖拽连接、`fire_change_listener` 伪事件后**都复现**
- 画笔 `self_pen_down`+`self_go_forward` 零墨迹；`stamp` / `self_dialog` / `ask` 都不进 DOM、不走 `fillText`

**结论：不要指望在编辑器预览里做数值验证。** 验收敛、验梯度这条路在当前实例上不通。

### 可行的验收口径：dump → 解释执行 → 与参考实现比对

`dump2py.py` 把 `kitten_block_dump` 的树直接解释执行（支持全部数学/列表/比较/循环/条件积木），
再和一个独立的 Python 参考实现逐值比对。它验证的是**编辑器里真实那棵树**的接线与字面量，
能抓住节点错接、索引算错、循环边界错、字段没写进去这类真 bug。

实测样本（迷你 LLM 头 + 反向 + SGD，425 块，20 步）：`hist/W2/b2` 与参考最大偏差 `2.22e-16`。

### 其他两条硬结论

- **WebGL 画布不能直接读像素**：未开 `preserveDrawingBuffer`，
  `__KITTEN_TEST__.get_canvas_screenshot()` 返回花屏。要图就走 CDP
  `Page.captureScreenshot` + `clip`（已加进 `kitten_screenshot`），它是合成器输出。
- **背景可能是动画的**：本例整帧 33 万像素每帧都在变，帧间差分做位移测量无效。

## 硬上限：变量表 10 项、列表表 10 项（2026-11-28 实测）

`kitten_var_add` 建第 11 个变量或第 11 个列表时返回 `{"ok": false}`，且不抛异常——
**不校验就会静默少建一个，然后积木字段被写成 `?`，运行/校验时才炸。**

实测证据：页面上已有 10 变量 + 10 列表后，新建 `zz`(var) / `ll`(list) / `lr`(var) 全部 `ok=False`。

对策：
- `arch.py` 里 `ensure()` 创建后必须回读 `kitten_var_list` 校验，缺了重试，3 轮不齐就拒绝搭建。
- 设计层面按 10+10 配额规划：常量（学习率、目标类）用字面量，不占变量；
  中间量在原列表里原地改写（如 delta 覆盖回 `p`），腾出列表存日志。

## 两套已验证的积木架构（可直接复用/改档）

都用 `dump2py.py` 的解释器验收（把编辑器里真实的树跑一遍，与独立参考实现逐值比对）。

| 模型 | 块数 | 变量/列表 | 验收结果 |
|---|---|---|---|
| 迷你 LLM 头（Embedding→tanh MLP→softmax→CE→反向→SGD，V=4 d=3 H=3，20 步） | 411 | 10 / 10 | `hist` `W2` `b2` 偏差 ≤2.2e-16，loss 1.3436→0.0579 |
| 单头因果自注意力（n=3 D=2 V=3，Q/K/V 打包 Wqkv，softmax+因果掩码，只训输出头，60 步） | 644 | 10 / 9 | loss 1.0935→0.9442，注意力矩阵上三角严格 0（掩码正确）、行和 1.000000 |

生成器 `arch.py` / `arch2.py`，校验器 `dump2py.py` / `verify2.py`。

### 写积木时的两个坑

- **别用最后一个列表槽存中间量又指望它留证据**：一开始把 logits 复用进注意力矩阵 `S`，
  结果最终 `S` 被覆盖，"行和为 1" 的检查变成自证。改把 logits 放 `H` 前 V 格，`S` 才留得下来。
- **`kitten_open` 偶尔开了又消失**：返回了 tabId 但 `kitten_tabs` 里查不到。重试一次即可。

## 2026-11-28 新增实测（未完成验证的都标了）

### 询问/输入类积木：编辑器预览里全部沉默

13 个询问/回答类积木（`ask_and_choose`、`self_ask`、`show_stage_dialog`、`self_dialog_wait`、
`get_answer`、`get_voice_answer`、`self_ask_listen`、`self_ask_record`、`play_ask_record` …），
实测 4 个语句类（ask_and_choose / self_ask / show_stage_dialog / self_dialog_wait）：
全部执行（run_state 变化）但**不产生任何可见 DOM**。
`.ask-input` 元素常驻 DOM（182×27，舞台正下方），`visibility: hidden`，没有任何积木能让它显示。

### 关键推理陷阱：预览 runtime ≠ 发布 runtime

所有"运行时值输入 undefined"的结论，全部来自**编辑器预览环境**。
**没有测过发布后的正式 runtime**。不要把预览结论外推到发布作品——先发布一次再下结论。
（这是 2026-11-28 一次推理越界后收回的教训。）

### 监视器：显示时会把全部变量都画出来

hook `fillText` 后，只要页面里有任何监视器显示过，所有变量/列表的名字和值都会被画
（名字画布与值画布尺寸不同）。读 `mon.summary()` 时要按名字画布配对值画布。

### shadow 块路线：不通

输入口连接对象有 `respawn_shadow / get_shadow_dom / set_shadow_dom / set_shadow_from_string / remove_shadow`
方法（Kitten4 定制版），`respawn_shadow()` 执行成功但 `get_shadow_dom()` 返回 `undefined`，
无法写入值。值输入的死路绕不过去。

### 工具箱可见积木 vs 全量积木表

flyout 枚举只能拿到当前已启用扩展的积木（11 类共 126 个）；
`blocks.json` 的 349 类是构建时含扩展导出的全量签名。
**有签名 ≠ 能用**，要先用 UI 启用扩展积木才出现在工具箱。
