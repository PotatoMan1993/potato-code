# CATIA 本地 MCP 工具验收记录

## 验收结论

- 本次新增功能与集成项全部通过真机与 mock 验证。
- 全量 pytest：`971 passed, 4 skipped, 2 failed`；两个失败用例在改动前基线上同样失败（已用 `git stash` 复现），与本次改动无关：
  - `tests/test_hook_e2e.py::test_e2e_stop_http_notifies_local_server`（HTTP hook 既有问题）
  - `tests/test_mcp_manager.py::test_real_http_server_headers_call_and_delete`（HTTP MCP 既有问题）
- 本次改动/新增文件 ruff 检查全部通过；仓库其他既有文件存在改动前即存在的 lint 问题（未在本次范围内修改）。

## 单元与协议测试

命令：`.venv/Scripts/python.exe -m pytest tests/catia_mcp tests/test_mcp_config.py tests/test_mcp_tool.py tests/test_mcp_manager.py -q -k "not real_http_server"`

结果：相关用例全部通过（含 38 项 `tests/catia_mcp` 新增测试，以及 `timeout` 配置/工具/Manager 测试）。

- 覆盖：会话状态机、自动补位、失活重建、参数/路径校验、候选曲面错误、同名歧义、Body 名称解析、偏置方向映射、工具 schema/描述/错误转换、stdio 协议握手与错误后存活、`timeout` 解析/非法跳过/透传/超时触发。

## 真机端到端（完整流程）

脚本：`.venv/Scripts/python.exe docs/ch17/evidence/e2e_catia_mcp.py`
证据文件：`docs/ch17/evidence/e2e_result.txt`

实际结果（退出码 0）：

- `tools/list`：`['close_catia', 'offset_surface', 'open_part', 'start_catia']`
- `start_catia(visible=true)` 返回可见性与 PID（如 `PID：24316`），进程存在
- `open_part("E:\\potato-code\\docs\\part1.CATPart")` 成功
- `offset_surface(surface_name="A_Surface", offset_distance=5)` 默认输出 `docs\\part1_offset.CATpart`，大小 75885 字节，输出文件同时包含 `A_Surface` 与 `A_Surface_Offset`
- 对同一默认输出路径再次执行成功（覆盖已存在目标）
- 负距离 `-5` + 显式嵌套 `output_path` 成功，父目录自动创建，输出 75972 字节
- `close_catia` 后原 PID 进程退出
- 新 server 进程不调用 `start`/`open`，直接 `offset_surface`（自动补位）成功，输出到独立路径；`close_catia` 后新 PID 退出
- 输入文件 SHA-256 前后一致：`c19a3b4fbba177d76330a988f79c6112339d9ce547cce42e671623ffe5de4137`
- 验证结束无残留 `CNEXT.exe` 进程

## 真机恢复与边界错误

脚本：`.venv/Scripts/python.exe docs/ch17/evidence/e2e_catia_recovery.py`
证据文件：`docs/ch17/evidence/recovery_result.txt`

实际结果（退出码 0）：

- `start_catia` 启动 PID 16548；外部终止后 `open_part` 自动重置并重建实例，新 PID 13152，调用成功
- `surface_name="Not_Exist_Surface"` 返回 `isError=true`，错误信息含候选：`A_Surface, 拉伸.1`
- `offset_distance=0` 返回 `isError=true`，提示“偏置距离不能为 0”
- 非 `.CATpart` 文件返回 `isError=true`，提示必须是 `.CATpart` 格式
- `close_catia` 关闭重建实例并确认 PID 退出；无残留 `CNEXT.exe`

## PotatoCode 接入

脚本：`.venv/Scripts/python.exe docs/ch17/evidence/verify_potatocode_integration.py`
证据文件：`docs/ch17/evidence/potatocode_integration_result.txt`

实际结果（退出码 0）：

- 从 `.potatocode/mcp_servers.yaml` 加载 `catia` server，`timeout=300.0`
- `manager.tools()` 返回 4 个工具：`mcp__catia__close_catia`、`mcp__catia__offset_surface`、`mcp__catia__open_part`、`mcp__catia__start_catia`
- 4 个工具 `timeout == 300.0`，`read_only() is False`
- 通过 `McpTool.execute` 调用 `close_catia` 返回“CATIA 当前未运行，无需关闭”（`is_error=false`）
- 通过 `McpTool.execute` 调用 `open_part` 不存在的文件返回 `is_error=true` 中文错误
- `manager.close()` 正常结束

## 配置与 lint

- `.potatocode/mcp_servers.yaml` 的 `catia` server 可由 `potatocode.mcp.load_config('.')` 解析为 `type=stdio, timeout=300.0`
- `ruff check src/potatocode/mcp/config.py src/potatocode/mcp/tool.py tests/test_mcp_config.py tests/test_mcp_tool.py tests/test_mcp_manager.py mcp_servers/catia tests/catia_mcp docs/ch17/evidence`：`All checks passed!`
