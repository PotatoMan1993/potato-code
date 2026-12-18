# CATIA 本地 MCP 工具 Checklist

> 每一项通过运行代码或观察行为来验证，聚焦系统行为。

## 实现完整性

- [x] CATIA MCP server 可独立启动并在 stdio 上完成 MCP 握手（验证：子进程启动后 `initialize` 成功）
- [x] 暴露 4 个工具 `start_catia`、`open_part`、`offset_surface`、`close_catia`（验证：MCP `tools/list` 返回恰好 4 个工具）
- [x] 工具描述与参数 schema 包含中文说明、单位 mm、默认值（`surface_name="A_Surface"`、`visible=true`）与方向约定（验证：检查 `tools/list` 返回的 description 与 inputSchema）
- [x] 4 个工具均未声明 read-only 注解（验证：schema 中无 `readOnlyHint=true`）
- [x] `start_catia` 启动新实例、已运行时不重复启动，返回可见性与 PID 信息（验证：真机调用两次观察返回文本与进程数）
- [x] `open_part` 校验文件存在与 `.CATpart` 扩展名，支持自动启动、复用已打开文档（验证：传入不存在文件/非法扩展名得到错误；重复打开同一文件返回复用）
- [x] `offset_surface` 校验入参（0 距离、非法扩展名、输入输出同路径等）（验证：逐项调用观察 `isError=true` 与中文错误信息）
- [x] `offset_surface` 按 `surface_name` 查找曲面，未找到时错误中列出候选曲面，多个同名时报歧义（验证：单测 + 真机错误面名调用）
- [x] `offset_surface` 输出默认路径 `<输入同目录>/<原名>_offset.CATpart` 与显式 `output_path` 均生效，父目录自动创建，已存在目标被覆盖（验证：真机调用后检查文件）
- [x] `close_catia` 关闭本 server 启动的实例；未运行时幂等返回；关闭后再次打开/偏置自动新建实例（验证：真机 + 单测）
- [x] CATIA 意外退出/COM 连接失效后会话自动重置并重建（验证：单测模拟失活 + 真机外部终止进程）
- [x] 领域错误统一转为 MCP `isError=true` 中文结果，server 不退出（验证：stdio 测试连续调用错误工具后仍能调用 `close_catia`）
- [x] stdout 仅输出 MCP 协议消息，日志写 stderr（验证：stdio 测试捕获进程输出，stdout 可被客户端正常解析且无杂散文本）

## 集成

- [x] PotatoCode `.potatocode/mcp_servers.yaml` 中 `catia` server 配置可被 `load_config` 解析且 `timeout=300`（验证：运行 `load_config` 检查）
- [x] PotatoCode 侧 server 级 `timeout` 正确解析、非法值跳过并告警、未配置保持 30 秒（验证：`tests/test_mcp_config.py` 通过）
- [x] `McpTool.execute` 使用所属 server 的 `timeout`，未配置回退 30 秒（验证：`tests/test_mcp_tool.py` 通过）
- [x] `Manager` 将 server timeout 透传到对应 `McpTool`（验证：`tests/test_mcp_manager.py` 通过）
- [x] 通过 PotatoCode `mcp.new_manager(load_config('.'))` 连接后可见 4 个 `mcp__catia__*` 工具（验证：接入验证脚本输出）
- [x] 通过 PotatoCode `McpTool.execute` 调用 `mcp__catia__close_catia` 成功且 `read_only()` 为 False（验证：接入验证脚本输出）
- [x] 所有公开模块可导入、工具函数均被 MCP server 真实注册调用（验证：导入检查 + `tools/list` + 调用测试）

## 编译与测试

- [x] 项目源码无语法/导入错误（验证：`.venv/Scripts/python.exe -c "import ..."` 与启动 server）
- [x] 新增 mock COM 单元测试全部通过，覆盖会话状态流转、自动补位、参数校验、错误处理、COM 调用顺序（验证：`pytest tests/catia_mcp -q`）
- [x] 全量 pytest 通过且既有测试无回归（验证：`.venv/Scripts/python.exe -m pytest -q`）
- [x] ruff 检查通过（验证：`.venv/Scripts/python.exe -m ruff check src tests mcp_servers` 或项目既有命令）
- [x] 代码规范抽查：新增函数/类有 ≤100 字 docstring，长函数有「第N步」注释，命名见名知意（验证：检查 `mcp_servers/catia/` 与修改文件）

## 端到端场景

- [x] 场景 1（完整真机流程）：经 stdio 启动 server → `start_catia(visible=true)` → `open_part("E:/potato-code/docs/part1.CATPart")` → `offset_surface(file_path=..., surface_name="A_Surface", offset_distance=5)` → 校验输出文件存在、非空、包含 A 面与偏置 B 面 → `close_catia`；结束返回文本、输出文件信息、CATIA 进程已退出
- [x] 场景 2（偏置方向与覆盖）：用负距离与显式 `output_path` 再次执行偏置，验证输出生成；对已存在输出文件再执行一次验证被覆盖；输入文件 sha256 前后一致
- [x] 场景 3（自动补位）：新起 server 进程，不调用 `start_catia`/`open_part`，直接调用 `offset_surface`，验证自动启动 CATIA、打开文件并生成输出；随后 `close_catia` 清理
- [x] 场景 4（边界错误）：传入不存在的面名、0 距离、非 `.CATpart` 文件，均返回 `isError=true` 中文错误且随后仍可正常调用工具
- [x] 场景 5（PodatoCode 接入）：通过 PotatoCode MCP 客户端加载 `.potatocode/mcp_servers.yaml` 配置，列出 4 个工具并调用 `close_catia` 成功，`manager.close()` 正常结束
