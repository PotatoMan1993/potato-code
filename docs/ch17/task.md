# CATIA 本地 MCP 工具 Tasks

## 文件清单

| 操作 | 文件 | 职责 |
|------|------|------|
| 新建 | `mcp_servers/catia/catia_errors.py` | 领域异常定义 |
| 新建 | `mcp_servers/catia/catia_com_adapter.py` | `CatiaAdapter` Protocol 与 `win32com` 实现 |
| 新建 | `mcp_servers/catia/catia_session.py` | 会话状态机、参数/路径校验、自动补位与恢复 |
| 新建 | `mcp_servers/catia/catia_tools.py` | 4 个 MCP 工具注册、单线程 COM 执行器、结果格式化 |
| 新建 | `mcp_servers/catia/catia_mcp_server.py` | stdio 入口与退出清理 |
| 修改 | `src/potatocode/mcp/config.py` | `ServerConfig.timeout` 解析与校验 |
| 修改 | `src/potatocode/mcp/tool.py` | `McpTool.timeout` 与调用超时 |
| 修改 | `src/potatocode/mcp/manager.py` | 透传 server 级 timeout |
| 新建 | `tests/catia_mcp/conftest.py` | 导入路径与 `FakeCatiaAdapter` 夹具 |
| 新建 | `tests/catia_mcp/test_catia_session.py` | 会话/校验/自动补位/错误场景单测 |
| 新建 | `tests/catia_mcp/test_catia_tools.py` | 工具 schema、返回文本、错误转换单测 |
| 新建 | `tests/catia_mcp/test_catia_stdio.py` | 真实 stdio 协议集成测试（不启动 CATIA） |
| 修改 | `tests/test_mcp_config.py` | timeout 配置用例 |
| 修改 | `tests/test_mcp_tool.py` | per-tool timeout 用例 |
| 修改 | `tests/test_mcp_manager.py` | server timeout 透传用例 |
| 修改 | `.potatocode/mcp_servers.yaml` | 注册 catia server（含 timeout） |
| 修改 | `docs/mcp/mcp-servers.example.yaml` | 补充 timeout 示例注释 |
| 新建 | `docs/ch17/evidence/e2e_catia_mcp.py` | 真机端到端验证脚本 |

## T1: 领域异常定义

**文件：** `mcp_servers/catia/catia_errors.py`
**依赖：** 无
**步骤：**
1. 定义 `CatiaError(Exception)` 基类，支持携带中文消息
2. 定义子类 `CatiaUnavailableError`、`CatiaConnectionError`、`CatiaPartFileError`、`CatiaSurfaceLookupError`、`CatiaOffsetError`、`CatiaOutputError`
3. `CatiaSurfaceLookupError.__init__(message, candidates=None)` 保存 `self.candidates: list[str]`（默认空列表）
4. 所有类与构造方法写 docstring（≤100 字），中文注释

**验证：** `.venv/Scripts/python.exe -c "import sys; sys.path.insert(0, 'mcp_servers/catia'); import catia_errors; e = catia_errors.CatiaSurfaceLookupError('未找到', ['A']); assert e.candidates == ['A']"` 成功

## T2: PotatoCode 配置支持 server 级 timeout

**文件：** `src/potatocode/mcp/config.py`、`tests/test_mcp_config.py`
**依赖：** 无
**步骤：**
1. `ServerConfig` 增加 `timeout: float | None = None`
2. `_RawServer` 增加 `timeout: Any = None`，`_load_file` 读取 `value.get("timeout")`
3. `_validate_server` 新增校验：`None` 放行；`bool`、非 `int/float`、非有限、`<= 0` 时记录 `skip server {name}: timeout must be a positive number` 并返回 `None`；合法时转 `float`
4. stdio 与 http 分支构造 `ServerConfig` 时传入 `timeout`
5. 在 `tests/test_mcp_config.py` 增加用例：合法 int/float 正确解析、未配置为 `None`、非法值（0、负数、`"abc"`、`true`）跳过该 server 并告警、项目级覆盖用户级 timeout
6. 每个函数写 docstring，中文注释

**验证：** `.venv/Scripts/python.exe -m pytest tests/test_mcp_config.py -q` 全部通过

## T3: McpTool 支持 per-tool timeout

**文件：** `src/potatocode/mcp/tool.py`、`tests/test_mcp_tool.py`
**依赖：** T2
**步骤：**
1. `McpTool` 数据类尾部增加 `timeout: float | None = None`
2. `adapt_tool(server_name, tool, session, timeout: float | None = None)` 透传 timeout 到 `McpTool`
3. `execute` 计算 `effective_timeout = self.timeout if self.timeout is not None else call_timeout`，用于 `asyncio.wait_for` 与超时错误消息
4. 在 `tests/test_mcp_tool.py` 增加用例：设置 `McpTool.timeout` 覆盖模块 `call_timeout`（用极短 per-tool timeout 触发超时）、未设置时回退 `call_timeout`、错误消息包含实际使用秒数
5. 写 docstring 与中文注释

**验证：** `.venv/Scripts/python.exe -m pytest tests/test_mcp_tool.py -q` 全部通过

## T4: Manager 透传 server timeout

**文件：** `src/potatocode/mcp/manager.py`、`tests/test_mcp_manager.py`
**依赖：** T2、T3
**步骤：**
1. `_adapt_tools(name, remote_tools, session, timeout: float | None = None)` 增加参数并传给 `adapt_tool`
2. `_session_worker` 调用 `_adapt_tools(name, listed.tools, session, server.timeout)`
3. 在 `tests/test_mcp_manager.py` 增加用例：`ServerConfig(timeout=...)` 连接后得到的 `McpTool.timeout` 等于配置值；未配置时为 `None`
4. 写 docstring 与中文注释

**验证：** `.venv/Scripts/python.exe -m pytest tests/test_mcp_manager.py -q` 全部通过

## T5: CATIA COM 适配层

**文件：** `mcp_servers/catia/catia_com_adapter.py`
**依赖：** T1
**步骤：**
1. 定义 `CatiaApplicationHandle` 数据类（`application`、`process_id`）与 `CatiaAdapter` Protocol（9 个方法）
2. 实现 `CatiaComAdapter`：延迟导入 `win32com.client` / `pythoncom` / `win32process`；缺失抛 `CatiaUnavailableError`
3. 实现 `launch_new_application(visible)`：`DispatchEx("CATIA.Application")`，设置 `Visible`、`DisplayFileAlerts=False`，尽力取 PID
4. 实现 `is_application_alive`、`find_open_part_document`、`open_part_document`
5. 实现 `_iter_hybrid_bodies`、`_iter_named_shapes`、`find_named_surfaces`、`collect_surface_names`
6. 实现 `create_offset_surface`：`CreateReferenceFromObject` + `AddNewOffset(ref, abs(distance), orientation, 0.0)` + 追加到 `CATIA_MCP_Offset` 几何图形集 + `part.Update()`；定义模块级常量标明 orientation 映射便于真机校准
7. 实现 `save_document_as`（建父目录、删除旧目标、`SaveAs`）、`quit_application`（禁弹窗、标记已保存、关闭文档、`Quit`）
8. 统一将 COM 异常转换为对应 `CatiaError` 子类；所有函数/类写 docstring，超过 50 行函数按「第N步」注释

**验证：** `.venv/Scripts/python.exe -c "import sys; sys.path.insert(0, 'mcp_servers/catia'); import catia_com_adapter"` 成功；`ruff check mcp_servers/catia/catia_com_adapter.py` 通过

## T6: 会话状态机与参数校验

**文件：** `mcp_servers/catia/catia_session.py`
**依赖：** T1、T5
**步骤：**
1. 定义结果数据类 `StartResult`、`OpenPartResult`、`OffsetSurfaceResult`、`CloseResult`
2. 实现纯校验函数：`validate_part_file_path`、`validate_offset_distance`、`validate_surface_name`、`resolve_output_part_path`（默认命名、扩展名、父目录准备、输入输出同路径拒绝）
3. 实现 `CatiaSessionManager`：状态字段与 `_ensure_application`（存活检测、失效清空、自动启动）
4. 实现 `start_catia`、`open_part`（复用已开文档）、`offset_surface`（全链路校验与查找/偏置/另存）、`close_catia`（先清状态再退出）、`close_on_shutdown`
5. 错误信息使用中文并带 `CatiaSurfaceLookupError` 候选列表
6. 写 docstring 与中文注释

**验证：** `.venv/Scripts/python.exe -c "import sys; sys.path.insert(0, 'mcp_servers/catia'); import catia_session"` 成功；`ruff check mcp_servers/catia/catia_session.py` 通过

## T7: 会话与校验单元测试

**文件：** `tests/catia_mcp/conftest.py`、`tests/catia_mcp/test_catia_session.py`
**依赖：** T6
**步骤：**
1. `conftest.py`：把 `mcp_servers/catia` 加入 `sys.path`；定义 `FakeCatiaAdapter`（可配置存活/曲面/异常/调用记录）与夹具
2. `test_catia_session.py` 覆盖：
   - 路径/距离/面名/输出路径校验（含 0 距离、扩展名错误、输入输出同路径、默认输出名）
   - `start_catia` 新建与已运行不重复启动、失效实例重建
   - `open_part` 自动启动、复用已打开文档
   - `offset_surface` 成功流程（调用顺序、返回绝对路径、更新文档路径）、未找到曲面附候选、多个同名曲面歧义
   - `close_catia` 幂等与状态清空、退出失败仍清状态
3. 每个测试写 docstring，中文注释

**验证：** `.venv/Scripts/python.exe -m pytest tests/catia_mcp/test_catia_session.py -q` 全部通过

## T8: 工具层与 stdio 入口

**文件：** `mcp_servers/catia/catia_tools.py`、`mcp_servers/catia/catia_mcp_server.py`
**依赖：** T6
**步骤：**
1. 实现 `CatiaToolRuntime`：单线程执行器 + `_init_com_thread`（`pythoncom.CoInitialize`，不可用则跳过）、`async run`、`shutdown`（执行器内 `close_on_shutdown` 后关闭）
2. 实现 `create_catia_mcp_server(adapter=None)`：创建 `MCPServer("catia", version="0.1.0")`，用 `Annotated` + `Field` 注册 4 个工具及中文描述、默认值、单位、方向约定；工具不声明 read-only 注解
3. 工具函数异常处理：`CatiaError` → `ToolError(str(exc))`；其他异常记 stderr 日志 → `ToolError` 中文说明
4. 实现中文结果格式化文本
5. `catia_mcp_server.py`：配置 logging 到 stderr；`main()` 创建 server/runtime，`try server.run(transport="stdio") finally runtime.shutdown()`
6. 写 docstring 与中文注释

**验证：** `.venv/Scripts/python.exe -c "import sys; sys.path.insert(0, 'mcp_servers/catia'); import catia_tools, catia_mcp_server"` 成功；`ruff check mcp_servers/catia` 通过

## T9: 工具层与 stdio 协议集成测试

**文件：** `tests/catia_mcp/test_catia_tools.py`、`tests/catia_mcp/test_catia_stdio.py`
**依赖：** T7、T8
**步骤：**
1. `test_catia_tools.py`：用 `FakeCatiaAdapter` 构建 server，`await server.list_tools()` 验证 4 个工具名称、描述与参数 schema（默认值、单位、方向描述、无 read-only 注解）；验证成功返回文本与 `CatiaError` 转 `ToolError`
2. `test_catia_stdio.py`：以子进程启动 `catia_mcp_server.py`，用 MCP stdio 客户端完成 initialize、`list_tools` 见 4 个工具；调用 `close_catia` 返回未运行成功文本；调用 `open_part` 传不存在路径得到 `isError=true` 中文错误且 server 仍可响应；验证 stdout 无杂散日志
3. 每个测试写 docstring，中文注释

**验证：** `.venv/Scripts/python.exe -m pytest tests/catia_mcp -q` 全部通过

## T10: 配置注册与文档示例

**文件：** `.potatocode/mcp_servers.yaml`、`docs/mcp/mcp-servers.example.yaml`
**依赖：** T8
**步骤：**
1. `.potatocode/mcp_servers.yaml` 新增 `catia` server：`type: stdio`、`command: .venv/Scripts/python.exe`、`args: ["mcp_servers/catia/catia_mcp_server.py"]`、`timeout: 300`，附中文注释
2. `docs/mcp/mcp-servers.example.yaml` 为示例 server 补充 `timeout` 字段注释说明（秒、可选、默认 30）
3. 不删除现有配置项

**验证：** `.venv/Scripts/python.exe -c "from potatocode.mcp import load_config; cfg = load_config('.'); s = cfg.servers['catia']; assert s.type == 'stdio' and s.timeout == 300"` 成功

## T11: 全量测试与 lint

**文件：** 无新增
**依赖：** T2–T10
**步骤：**
1. 运行全量 pytest
2. 运行 ruff check
3. 修复发现的问题（不改变已批准行为）

**验证：** `.venv/Scripts/python.exe -m pytest -q` 全部通过；`.venv/Scripts/python.exe -m ruff check src tests mcp_servers`（或项目既有 ruff 命令）通过

## T12: 真机端到端验证脚本

**文件：** `docs/ch17/evidence/e2e_catia_mcp.py`
**依赖：** T8、T10
**步骤：**
1. 脚本通过 MCP stdio 客户端启动 `catia_mcp_server.py`
2. 依次调用：`start_catia(visible=true)`、`open_part`（`docs/part1.CATPart`）、`offset_surface`（`surface_name="A_Surface"`、正数距离，默认输出）、再次 `offset_surface`（负数距离、显式 `output_path` 到新文件）、`close_catia`
3. 校验：输入文件 sha256 前后一致；输出文件存在且非空；start 返回 PID 对应 CATIA 进程在 close 后已退出；记录每步返回文本
4. 另起一次流程验证不先 start/open 直接调用 `offset_surface` 的自动补位路径（同样输出到独立路径并清理）
5. 脚本输出 JSON/文本证据，供 checklist 引用

**验证：** `.venv/Scripts/python.exe docs/ch17/evidence/e2e_catia_mcp.py` 退出码 0，输出证据符合预期

## T13: 真机问题修正（如有）

**文件：** `mcp_servers/catia/catia_com_adapter.py` 等
**依赖：** T12
**步骤：**
1. 根据 T12 真机报错修正 COM 调用细节（如偏置方向布尔映射、几何图形集追加、另存覆盖、关闭弹窗处理）
2. 保持单测与接口约定不变，必要时同步调整 Fake 期望
3. 重跑 T11、T12

**验证：** 全量 pytest + ruff + 真机 e2e 脚本均通过

## T14: PotatoCode 接入验证

**文件：** `docs/ch17/evidence/`（验证命令记录）
**依赖：** T10、T12
**步骤：**
1. 通过 PotatoCode 的 `mcp.load_config('.')` + `mcp.new_manager(...)` 连接配置中的 `catia` server（含 context7 失败时跳过不影响 catia）
2. 验证 `manager.tools()` 存在 4 个 `mcp__catia__*` 工具且参数 schema 完整
3. 通过 `McpTool.execute` 调用 `mcp__catia__close_catia` 验证 PotatoCode 客户端链路与权限元数据（`read_only() is False`）
4. 记录输出作为 AC10 证据

**验证：** 验证脚本（或命令行内联脚本）输出 4 个工具名且 `close_catia` 调用成功，`manager.close()` 正常结束

## 执行顺序

```
T1 ─┬─> T5 ─> T6 ─> T7 ─┐
    │                   ├─> T9 ─> T11 ─> T12 ─> T13 ─> T14
T2 ─> T3 ─> T4 ─────────┤
T8 ─> T10 ──────────────┘
```
