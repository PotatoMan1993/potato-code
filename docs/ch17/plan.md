# CATIA 本地 MCP 工具 Plan

## 架构概览

整体分两块：

1. **CATIA 本地 MCP server（独立目录 `mcp_servers/catia/`）**
   - 纯 Python 模块集合，不依赖、不混入 `potatocode` 核心包，由 `.venv` 解释器以脚本方式启动
   - 内部按职责分层：
     - **工具层**：基于 `mcp.server.mcpserver.MCPServer`（mcp 2.1.1，v1 的 FastMCP 已更名为 MCPServer）注册 4 个工具，负责参数 schema 描述、结果文本格式化、把领域异常转为 `ToolError`
     - **会话层**：内存中的单实例状态机，实现“共享会话 + 自动补位 + 断连恢复 + 参数/路径校验”
     - **COM 适配层**：封装 `win32com` 对 CATIA 的全部调用（启动/存活检测/打开/查找曲面/偏置/另存/退出），通过 Protocol 抽象，便于 mock 替换
     - **运行支撑层**：单线程 COM 执行器（`ThreadPoolExecutor(max_workers=1)` + `pythoncom.CoInitialize`），保证所有 COM 调用在同一 STA 线程串行执行；日志统一走 stderr
2. **PotatoCode 侧 MCP 超时配置（核心最小改动）**
   - `src/potatocode/mcp/config.py`：server 配置新增可选 `timeout`
   - `src/potatocode/mcp/manager.py`：连接时把 server 的 `timeout` 传给工具适配
   - `src/potatocode/mcp/tool.py`：`McpTool` 持有自己的超时值，调用时优先使用，未配置回退现有 30 秒默认

配置注册：`.potatocode/mcp_servers.yaml` 新增 `catia` server（`command: .venv/Scripts/python.exe`，`args: ["mcp_servers/catia/catia_mcp_server.py"]`，`timeout: 300`）。

## 核心数据结构

```python
# catia_errors.py —— 领域异常（消息均为可读中文）
class CatiaError(Exception): ...
class CatiaUnavailableError(CatiaError): ...      # 未安装 CATIA / COM 不可用
class CatiaConnectionError(CatiaError): ...        # 启动、连接或调用 CATIA 失败
class CatiaPartFileError(CatiaError): ...          # 文件不存在 / 扩展名非法 / 参数非法
class CatiaSurfaceLookupError(CatiaError):         # 未找到或存在多个同名曲面
    candidates: list[str]                          # 可获取时附带候选名称

# catia_com_adapter.py —— COM 适配抽象
@dataclass
class CatiaApplicationHandle:
    application: Any                               # CATIA COM Application 对象
    process_id: int | None                         # 尽力获取，可为 None

class CatiaAdapter(Protocol):                      # 可被 Fake 实现替换
    def launch_new_application(self, visible: bool) -> CatiaApplicationHandle: ...
    def is_application_alive(self, handle: CatiaApplicationHandle) -> bool: ...
    def find_open_part_document(self, handle, absolute_path: str) -> Any | None: ...
    def open_part_document(self, handle, absolute_path: str) -> Any: ...
    def find_named_surfaces(self, document, surface_name: str) -> list[Any]: ...
    def collect_surface_names(self, document) -> list[str]: ...
    def create_offset_surface(
        self, document, source_surface: Any, surface_name: str, offset_distance: float
    ) -> Any: ...
    def save_document_as(self, document, output_path: str) -> None: ...
    def quit_application(self, handle: CatiaApplicationHandle) -> None: ...

# catia_session.py —— 会话结果与状态机
@dataclass
class StartResult:
    created_new: bool
    visible: bool
    process_id: int | None

@dataclass
class OpenPartResult:
    file_path: str                                 # 绝对路径
    reused: bool                                   # 是否复用已打开文档

@dataclass
class OffsetSurfaceResult:
    output_path: str                               # 绝对路径
    surface_name: str
    offset_distance: float

@dataclass
class CloseResult:
    closed: bool                                   # False 表示调用前本就未运行

class CatiaSessionManager:
    def __init__(self, adapter: CatiaAdapter) -> None: ...
    def start_catia(self, visible: bool = True) -> StartResult: ...
    def open_part(self, file_path: str) -> OpenPartResult: ...
    def offset_surface(
        self, file_path: str, surface_name: str, offset_distance: float,
        output_path: str | None,
    ) -> OffsetSurfaceResult: ...
    def close_catia(self) -> CloseResult: ...
    def close_on_shutdown(self) -> None: ...       # 尽力关闭，吞掉异常

# PotatoCode MCP 超时改动（已有结构的增量字段）
ServerConfig.timeout: float | None = None          # None 表示沿用默认 30s
McpTool.timeout: float | None = None
adapt_tool(server_name, tool, session, timeout: float | None = None)
```

## 模块设计

### `mcp_servers/catia/catia_errors.py`

**职责：** 定义领域异常层级，统一携带中文错误信息。
**对外接口：** `CatiaError`、`CatiaUnavailableError`、`CatiaConnectionError`、`CatiaPartFileError`、`CatiaSurfaceLookupError(candidates)`、`CatiaOffsetError`、`CatiaOutputError`。
**依赖：** 无。

### `mcp_servers/catia/catia_com_adapter.py`

**职责：** 封装所有 CATIA COM 操作，对外暴露 `CatiaApplicationHandle`、`CatiaAdapter` Protocol 与默认实现 `CatiaComAdapter`。
**对外接口：**
- `CatiaComAdapter` 实现 `CatiaAdapter` 的全部 9 个方法
- 内部辅助：`_iter_hybrid_bodies(container)` 递归遍历几何图形集；`_iter_named_shapes(part)` 产出 `(名称, 对象)`；`_get_process_id(application)` 尽力通过窗口句柄获取 PID；`_wrap_com_error(action, exc)` 转换异常
- 关键行为：
  - `launch_new_application(visible)`：`win32com.client.DispatchEx("CATIA.Application")` 新建实例（不附加已有实例），设置 `Visible = visible`、`DisplayFileAlerts = False`；启动前后用 `tasklist` 快照 CNEXT.exe 进程差集获取 PID
  - `is_application_alive(handle)`：尝试读取 `application.Documents.Count`，异常即视为失效
  - `find_open_part_document`：遍历 1 基 `Documents` 集合，按规范化后的 `FullName` 匹配
  - `open_part_document`：`Documents.Open(abs_path)`，校验可访问 `.Part`
  - `find_named_surfaces`：在 `Part.Bodies` 内各 Body 的 `HybridShapes` 与 `Part.HybridBodies` 递归几何图形集的 `HybridShapes` 中按 `Name` 精确匹配；命中 Body 名称时解析为该 Body 内部 `HybridShapes`（实测直接对 Body 引用偏置会导致 `Part.Update()` 失败）
  - `collect_surface_names`：收集去重排序后的 Body 名与全部 HybridShape 特征名，作为错误提示候选
  - `create_offset_surface`：`part.CreateReferenceFromObject(source_surface)` → `part.HybridShapeFactory.AddNewOffset(ref, abs(distance), orientation, 0.0)` → 写入/创建名为 `CATIA_MCP_Offset` 的几何图形集 → `part.Update()`；实测 `iOrientation=False` 为默认方向、`True` 为反向，故正距离取 `False`、负距离取 `True` 并传绝对值
  - `save_document_as`：确保父目录存在；若当前文档已位于目标路径则直接 `Save()`；否则先关闭同一 CATIA 实例中占用目标路径的其他文档，删除已存在目标文件，再 `document.SaveAs(output_path)`
  - `quit_application`：`DisplayFileAlerts = False`，逐个将文档标记为已保存（若属性可写）并 `Close()`，再 `Quit()`
  - `win32com` / `pythoncom` 延迟导入：缺失时抛 `CatiaUnavailableError`；COM 异常统一转 `CatiaConnectionError` / `CatiaOutputError` / `CatiaOffsetError`
**依赖：** `catia_errors`、标准库、`win32com`（延迟导入）。

### `mcp_servers/catia/catia_session.py`

**职责：** 维护单 CATIA 会话状态，执行参数/路径校验，编排“自动补位 + 自动恢复”流程。
**对外接口：**
- 校验辅助：`validate_part_file_path(file_path) -> Path`、`resolve_output_part_path(input_path, output_path) -> Path`、`validate_offset_distance(offset_distance) -> float`、`validate_surface_name(surface_name) -> str`
- `CatiaSessionManager` 的 5 个公开方法（见核心数据结构）
- 状态字段：`_adapter`、`_application: CatiaApplicationHandle | None`、`_visible: bool`、`_document: Any | None`、`_document_path: str | None`
**关键规则：**
- `validate_part_file_path`：文件必须存在且是文件，扩展名 `.CATpart`（忽略大小写）；否则 `CatiaPartFileError`
- `validate_offset_distance`：拒绝 `bool`、非数值、非有限值、0；返回 float
- `validate_surface_name`：去空白后非空
- `resolve_output_part_path`：`output_path` 为空时默认 `<输入去扩展名>_offset.CATpart`；显式路径扩展名必须为 `.CATpart`；解析为绝对路径；若与输入文件同一路径则报错（保护输入文件）；父目录在保存前自动创建
- `_ensure_application(visible=True)`：已有实例且存活则返回；实例失效则清空状态并重新启动；无实例则启动
- `start_catia`：存活实例直接返回 `created_new=False`；否则启动新实例
- `open_part`：校验路径 → 补位启动 → 在实例中按绝对路径找已开文档，找到则复用，否则打开并记录
- `offset_surface`：先完成全部参数与输出路径校验 → 补位打开 → 查找曲面（0 个：抛 `CatiaSurfaceLookupError` 并附候选项；多个：抛歧义错误）→ 创建偏置并保存输出 → 更新 `_document_path` 为输出路径 → 返回结果
- `close_catia`：无实例返回 `CloseResult(False)`；有实例则清空本地状态后调用 `quit_application`，退出失败也保持状态已清空并抛出领域异常
- `close_on_shutdown`：调用 `close_catia`，异常仅记警告
**依赖：** `catia_errors`、`catia_com_adapter` 的 Protocol 与 handle、标准库。

### `mcp_servers/catia/catia_tools.py`

**职责：** 注册 MCP 工具、封装 COM 单线程执行器、格式化中文返回文本、统一错误转换。
**对外接口：**
- `CatiaToolRuntime(session_manager)`：持有 `ThreadPoolExecutor(max_workers=1, initializer=_init_com_thread)`；`async run(function, *args)` 通过 `loop.run_in_executor` 串行执行；`shutdown()` 在 COM 线程内尽力关闭 CATIA 后关闭执行器
- `create_catia_mcp_server(adapter: CatiaAdapter | None = None) -> tuple[MCPServer, CatiaToolRuntime]`
- 4 个工具函数（命名、参数、描述）：
  - `start_catia(visible: bool = True)`：描述说明“启动本地 CATIA 软件实例（每次新建，不附加已有实例）；已启动则复用当前会话实例”；`visible` 描述说明默认 true
  - `open_part(file_path: str)`：描述说明“在本地 CATIA 中打开 .CATpart 文件；未启动时自动启动 CATIA，已打开则复用”
  - `offset_surface(file_path: str, offset_distance: float, surface_name: str = "A_Surface", output_path: str | None = None)`：描述及 `Field` 说明包含单位 mm、正负号方向约定、`offset_distance` 不能为 0、`surface_name` 默认 `A_Surface`、`output_path` 默认规则与已存在覆盖
  - `close_catia()`：描述说明退出本工具启动的 CATIA 实例、丢弃未保存修改、未运行幂等
- 参数描述用 `typing.Annotated[..., pydantic.Field(description=...)]`，保证 schema 带中文说明与默认值
- 每个工具函数为 `async def`：`await runtime.run(session_manager.xxx, ...)`；捕获 `CatiaError` 转为 `ToolError(str(exc))`；其余异常记 stderr 日志后转 `ToolError(f"CATIA 工具执行失败：{exc}")`
- 返回文本示例：
  - `CATIA 已启动（可见性：可见，PID：12345）` / `CATIA 已在运行（可见性：可见，PID：12345），未重复启动`
  - `已打开 .CATpart：<绝对路径>` 或末尾附 `（复用已打开文档）`
  - `偏置完成：源面 A_Surface，偏置距离 +5 mm；输出文件：<绝对路径>（已保留 A 面与新增 B 面）`
  - `CATIA 已关闭` / `CATIA 当前未运行，无需关闭`
- 工具不声明 `read-only` 注解
**依赖：** `mcp.server.mcpserver.MCPServer`、`mcp.server.mcpserver.exceptions.ToolError`、`pydantic.Field`、`catia_errors`、`catia_session`、`catia_com_adapter`、`asyncio`、`concurrent.futures`。

### `mcp_servers/catia/catia_mcp_server.py`

**职责：** 程序入口。
**对外接口：** `main()`；`if __name__ == "__main__": main()`
**行为：**
1. 配置日志仅输出 stderr（自定义 `StreamHandler(sys.stderr)`，不写 stdout）
2. `server, runtime = create_catia_mcp_server()`
3. `try: server.run(transport="stdio") finally: runtime.shutdown()`，确保正常退出时尽力关闭 CATIA
**依赖：** `catia_tools`、标准库。

### PotatoCode MCP 超时配置（3 处增量修改）

1. `src/potatocode/mcp/config.py`
   - `ServerConfig` 增加 `timeout: float | None = None`
   - `_RawServer` 增加 `timeout: Any = None`，`_load_file` 读取 `value.get("timeout")`
   - `_validate_server` 校验：`None` 合法；否则必须是 `int`/`float`（排除 `bool`）、有限且 `> 0`，否者记录 `skip server {name}: timeout must be a positive number` 并返回 `None`；stdio/http 两条分支都把 `timeout` 写入 `ServerConfig`
2. `src/potatocode/mcp/tool.py`
   - `McpTool` 增加尾部字段 `timeout: float | None = None`
   - `adapt_tool(..., timeout: float | None = None)` 透传
   - `execute` 计算 `effective_timeout = self.timeout if self.timeout is not None else call_timeout`，`wait_for` 与超时提示均使用 `effective_timeout`
3. `src/potatocode/mcp/manager.py`
   - `_adapt_tools(name, remote_tools, session, timeout=None)` 与 `adapt_tool(..., timeout=timeout)` 透传
   - `_session_worker` 调用 `_adapt_tools(name, listed.tools, session, server.timeout)`

### 配置与文档

- `.potatocode/mcp_servers.yaml` 增加 `catia` server 配置，`timeout: 300`
- `docs/mcp/mcp-servers.example.yaml` 增加 `timeout` 字段示例注释

## 模块交互

**工具调用主链路：**

```
PotatoCode McpTool.execute
  └─ ClientSession.call_tool ──stdio──> MCPServer._handle_call_tool
        └─ catia_tools 工具函数 (async)
              └─ loop.run_in_executor(CatiaToolRuntime 单线程执行器)
                    └─ CatiaSessionManager.<tool_method>
                          ├─ 参数/路径校验（纯函数）
                          └─ CatiaComAdapter.<com_method> ──COM──> CATIA
              └─ CatiaError ──> ToolError ──> CallToolResult(isError=true)
```

**`offset_surface` 数据流：**

1. 校验 `file_path` / `offset_distance` / `surface_name` / `output_path`（纯校验，失败时不触碰 CATIA、不产生文件）
2. `_ensure_application`：无实例或实例失效 → `launch_new_application(visible=True)`
3. `find_open_part_document` 命中则复用，否则 `open_part_document`
4. `find_named_surfaces`：0 个 → 调 `collect_surface_names` 组装错误；多个 → 歧义错误
5. `create_offset_surface` 生成 B 面并 `part.Update()`
6. `save_document_as` 另存输出路径（保留 A+B，输入文件不改）
7. 更新会话记录的文档路径，返回 `OffsetSurfaceResult` → 工具层格式化为中文文本

**`close_catia` 数据流：**

```
工具函数 → 执行器 → CatiaSessionManager.close_catia
  ├─ 无实例：返回 closed=False
  └─ 有实例：清空状态 → adapter.quit_application（不保存修改退出）→ 返回 closed=True
```

**PotatoCode 超时链路：**

```
mcp_servers.yaml server.timeout
  → config.load_config → ServerConfig.timeout
  → new_manager → _session_worker → _adapt_tools → adapt_tool → McpTool.timeout
  → McpTool.execute 使用该 timeout（None 时回退模块级 call_timeout=30.0）
```

## 文件组织

```
mcp_servers/
└── catia/
    ├── catia_mcp_server.py      — 入口：日志配置、创建 server/runtime、stdio 运行与收尾
    ├── catia_tools.py           — 4 个 MCP 工具注册、单线程 COM 执行器、结果/错误转换
    ├── catia_session.py         — 会话状态机、自动补位/恢复、参数与路径校验
    ├── catia_com_adapter.py     — CatiaAdapter Protocol + win32com 实现
    └── catia_errors.py          — 领域异常定义
src/potatocode/mcp/
    ├── config.py                — ServerConfig.timeout 解析与校验
    ├── manager.py               — 透传 server.timeout 到工具适配
    └── tool.py                  — McpTool.timeout 与调用超时
tests/
├── catia_mcp/
│   ├── conftest.py              — 把 mcp_servers/catia 加入 sys.path + FakeCatiaAdapter 夹具
│   ├── test_catia_session.py    — 会话/校验/自动补位/错误场景单测
│   ├── test_catia_adapter.py    — COM 适配层纯逻辑单测（Body 解析、方向映射、候选名）
│   ├── test_catia_tools.py      — 工具 schema、返回文本、错误转换单测
│   └── test_catia_stdio.py      — 真实 stdio 协议集成测试（不启动 CATIA）
├── test_mcp_config.py           — 补充 timeout 配置解析/校验用例
├── test_mcp_tool.py             — 补充 per-tool timeout 用例
└── test_mcp_manager.py          — 补充 server timeout 透传用例
.potatocode/mcp_servers.yaml     — 新增 catia server 配置
docs/mcp/mcp-servers.example.yaml — 补充 timeout 示例
docs/ch17/evidence/              — 真机 e2e 脚本与验证记录（验收阶段生成）
```

## 技术决策

| 决策点 | 选择 | 理由 |
|--------|------|------|
| MCP server 实现 | `mcp.server.mcpserver.MCPServer`（mcp 2.1.1） | 已安装版本为 2.x（FastMCP 更名 MCPServer），自动由类型注解生成 schema，错误按协议转为 `isError` 结果 |
| 代码组织 | 仓库内独立目录 `mcp_servers/catia/`，不安装为包、不进入 potatocode wheel | 满足 N7 结构边界；脚本直接启动，测试通过 conftest 注入路径 |
| CATIA 启动方式 | `win32com.client.DispatchEx("CATIA.Application")` | 不附加已有实例，符合“每次新建实例”；动态绑定避免 gen_py 缓存因 CATIA 版本失效 |
| COM 线程模型 | 独立单线程 `ThreadPoolExecutor(max_workers=1)` + `pythoncom.CoInitialize` | 满足 COM STA 线程亲和性，同时天然串行化工具调用（F5），不阻塞 asyncio 事件循环与 stdio 读取 |
| 会话状态 | 内存单实例状态机；每次使用前做存活检测，失效即清空重建 | 实现共享会话、自动补位与 CATIA 意外退出后的自动恢复（F5） |
| 曲面查找 | 遍历 `Part.Bodies` 内 `HybridShapes` 与 `Part.HybridBodies` 递归几何图形集中的 `HybridShapes`，按名称精确匹配；命中 Body 名称时解析为其内部曲面特征 | 实测样例文件的 `A_Surface` 是 Body 名（内部为 Extrude 曲面特征）；直接对 Body 引用偏置会导致 `Part.Update()` 失败，必须解析到内部 HybridShape |
| 偏置调用 | `CreateReferenceFromObject` + `HybridShapeFactory.AddNewOffset(ref, abs(distance), orientation, 0.0)` | 对应 CATIA V5 Automation 官方签名；实测 `iOrientation=False` 为默认方向、`True` 反向，正距离用 `False`、负距离用 `True` + 绝对值 |
| 输出保存 | 校验输出不与输入同路径；父目录自动创建；当前文档已在目标路径则 `Save()`，否则关闭占用目标路径的其他文档后删除旧目标再 `SaveAs` | 保证覆盖语义且绝不修改输入文件（F3/N2）；实测重复保存到同一输出路径时需先释放旧文档，否则 `SaveAs` 失败 |
| 关闭语义 | `DisplayFileAlerts=False`，文档标记已保存后逐个 `Close()`，再 `Quit()`；清理状态在退出调用前完成 | 不弹保存提示、直接丢弃未保存修改；即使退出报错也不残留脏状态 |
| 工具错误处理 | 领域异常 `CatiaError` 在工具层转 `ToolError`，`ToolError` 由 SDK 转为 `isError=true` 结果 | 模型可读中文错误且 server 不退出（F7/N2） |
| 超时配置 | server 级可选 `timeout`，写入 `McpTool.timeout`，未配置回退既有模块级 `call_timeout=30.0` | 对现有测试与行为零回归，仅对配置了 timeout 的 server 生效（F6） |
| 测试策略 | Fake 适配器单测 + 内存/真实 stdio 协议测试 + 真机 e2e | 无 CATIA 也能覆盖核心逻辑与协议；真机验证 COM 行为与几何输出（N5/G7） |
