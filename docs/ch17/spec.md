# CATIA 本地 MCP 工具 Spec

## 背景

PotatoCode 已有 MCP 客户端能力（`src/potatocode/mcp/`）：通过 `.potatocode/mcp_servers.yaml`（及用户级配置）配置 stdio / http server，把远端工具以 `mcp__<server>__<tool>` 命名注册进工具中心，对模型透明并自动继承权限护栏。

本机 Windows 环境已安装 CATIA（注册了 `CATIA.Application` COM），但 PotatoCode 目前无法驱动 CATIA 完成 CAD 操作，模型无法完成“启动 CATIA → 打开 `.CATpart` → 对指定曲面偏置 → 输出新 `.CATpart`”的自动化任务。

此外，PotatoCode 当前对 MCP 工具调用固定使用 30 秒超时；CATIA 启动与几何操作耗时较长，需要 server 级可配置超时以避免调用被截断。

本次新增一个独立的本地 stdio MCP server（server 名 `catia`），通过 CATIA COM 自动化暴露 4 个工具，并在 PotatoCode 侧增加 server 级 `timeout` 配置。

## 目标

- **G1**：提供独立的 stdio MCP server，暴露 `start_catia`、`open_part`、`offset_surface`、`close_catia` 四个工具
- **G2**：采用“共享会话 + 自动补位”——server 进程内维护 CATIA 会话状态；`open_part` / `offset_surface` 在未启动或未打开目标文件时自动启动/打开；`close_catia` 后状态清空，下次调用重新自动启动
- **G3**：按名称定位 A 面——`offset_surface` 接收 `surface_name`（默认 `"A_Surface"`），在 `.CATpart` 中按特征名称查找源曲面
- **G4**：偏置参数为带符号距离（mm），正负控制方向；输出 `.CATpart` 保留 A 面与新增 B 面，输入文件不被修改；输出路径可选，默认输入同目录 `<原名>_offset.CATpart`，已存在则覆盖
- **G5**：每次启动都新建 CATIA 实例（不附加本机已有的 CATIA）；`visible` 可选默认 true；`close_catia` 只退出本 server 启动的实例
- **G6**：PotatoCode 的 MCP 配置支持 server 级可选 `timeout`（秒），未配置时维持现有 30 秒
- **G7**：验收包含两层——mock COM 的单元测试 + 本机真实 CATIA 端到端（样例 `docs/part1.CATPart`，A 面名称 `A_Surface`）

## 功能需求

工具对外契约（server 名 `catia`，在 PotatoCode 中呈现为 `mcp__catia__<tool>`）。

### 启动 CATIA（`start_catia`）

- **F1**：
  - 入参：`visible`（可选布尔，默认 `true`，控制是否显示 CATIA 界面）
  - 若当前 server 会话已有本工具启动的 CATIA 实例：不重复启动，直接返回“已在运行”及可见性信息
  - 否则新建一个 CATIA 实例（不附加本机已有 CATIA），按 `visible` 设置界面可见性，并保存为共享会话实例
  - 返回实例运行信息（如 PID、可见性）；启动失败返回可读错误，且会话保持未启动状态

### 打开 .CATpart（`open_part`）

- **F2**：
  - 入参：`file_path`（必填，字符串）
  - 校验文件存在、扩展名为 `.CATpart`（不区分大小写）；校验失败返回错误
  - 若会话尚未启动 CATIA，自动以 `visible=true` 启动；若该文件已在会话中打开，直接复用不重复打开；否则在 CATIA 中打开并记为当前文档
  - 返回被打开文件的绝对路径与状态；打开失败返回错误，不破坏已有会话状态

### 偏置曲面并输出 B 面（`offset_surface`）

- **F3**：
  - 入参：
    - `file_path`（必填）：包含 A 面的输入 `.CATpart` 路径
    - `surface_name`（可选，默认 `"A_Surface"`）：A 面在特征树中的名称
    - `offset_distance`（必填，数值）：偏置距离，单位 mm，**带符号**；正数沿 A 面默认法向偏置，负数反向；值为 0 视为参数错误
    - `output_path`（可选）：输出 `.CATpart` 路径；不传时默认输出到输入文件同目录，命名为 `<输入文件名去扩展名>_offset.CATpart`；显式传入时必须以 `.CATpart` 结尾（不区分大小写），父目录不存在时自动创建；目标文件已存在则覆盖
  - 执行流程：
    1. 校验入参（文件存在且为 `.CATpart`、距离为非零数值、面名非空）
    2. 按 F2 的自动补位逻辑确保 CATIA 已启动、输入文件已打开
    3. 在部件的特征树/几何图形集中按 `surface_name` 查找源曲面；未找到时返回错误，并在错误信息中列出该文件中可用的曲面名称（若可获取）；找到多个同名曲面时返回歧义错误
    4. 以该曲面为参考创建偏置特征（采用 CATIA 默认偏置选项，不额外启用平滑/外插），距离为 `offset_distance`
    5. 更新部件后，将当前文档另存为输出路径，输出文件保留 A 面与新增 B 面，**输入文件内容不得被修改**
  - 返回输出文件的绝对路径及操作摘要（源面名、偏置距离）；任何失败均返回错误且不得修改输入文件

### 关闭 CATIA（`close_catia`）

- **F4**：
  - 入参：无
  - 若当前无本 server 启动的 CATIA 实例：幂等返回“未运行”
  - 若存在：关闭已打开文档（不保存未保存的修改、不因保存提示阻塞），退出该 CATIA 实例，释放引用并清空会话状态
  - 关闭后再次调用启动/打开/偏置工具，应按自动补位逻辑重新新建实例

### 共享会话与自动补位

- **F5**：
  - 单个 server 进程内最多维护一个由本工具启动的 CATIA 实例及当前文档状态，跨工具调用共享
  - `open_part` 与 `offset_surface` 均支持“未启动则自动启动、目标文件未打开则自动打开”
  - 若检测到 CATIA 进程已意外退出或 COM 连接失效，会话状态自动重置；后续启动/打开/偏置调用按自动补位逻辑重建实例，关闭工具返回幂等结果
  - 同一 server 内的工具调用串行执行，避免并发操作同一 CATIA 实例导致状态错乱

### PotatoCode 侧 MCP server 级超时配置

- **F6**：
  - `.potatocode/mcp_servers.yaml`（及用户级配置）的 server 定义新增可选字段 `timeout`：正数，单位秒，支持整数或小数
  - 该字段对该 server 下所有工具的调用等待生效；未配置时保持现有 30 秒默认值
  - `timeout` 非法（非数值、非正数等）时按现有配置容错策略跳过该 server 并记录告警
  - 对 stdio 与 http 两类 server 均生效
  - `.potatocode/mcp_servers.yaml` 中新增 `catia` server 配置（stdio 启动本地 CATIA MCP server，并配置足够大的 timeout）

### 工具描述与错误返回

- **F7**：
  - 4 个工具均提供清晰的名称、描述和参数 schema（参数说明包含单位、默认值、方向约定），便于模型正确构造调用
  - 所有预期错误（文件不存在、扩展名错误、面未找到、距离非法、CATIA 未安装/COM 调用失败、保存失败等）均以 MCP 工具错误结果返回可读中文信息，server 进程不得退出

## 非功能需求

- **N1 协议兼容**：采用标准 MCP stdio 协议，与 PotatoCode 现有 MCP 客户端兼容；工具在 PotatoCode 中呈现为 `mcp__catia__start_catia` 等；stdout 仅输出 MCP 协议消息，日志与诊断信息一律写 stderr
- **N2 健壮性与数据安全**：所有预期错误转为 MCP 工具错误结果并附可读中文信息，server 不得崩溃退出；失败时不得留下半初始化的会话状态；**任何情况下不得修改输入 `.CATpart` 文件**；CATIA 意外退出或 COM 连接失效后可恢复；server 进程正常退出时尽力关闭其启动的 CATIA 实例，避免遗留孤儿进程
- **N3 平台约束**：仅支持 Windows + 已安装 CATIA（通过 COM 自动化）；不满足条件（如未安装 CATIA、COM 不可用）时返回清晰错误
- **N4 权限与副作用**：4 个工具均视为非只读操作（不声明 read-only hint），自动纳入 PotatoCode 既有权限确认流程
- **N5 可测试性**：CATIA COM 交互层与工具/会话逻辑解耦，COM 交互层可替换，使单元测试在无 CATIA 环境下通过 mock 完整覆盖；同时提供可由 PotatoCode 直接接入的真机端到端验证路径
- **N6 代码规范**：
  - 命名见名知意且有功能区分度（允许较长）
  - 每个函数、类都有 docstring，最好不超过 100 字
  - 超过 50 行的函数按步骤加「第N步：动作描述」注释
  - 中文注释；通过仓库现有 ruff 检查与 pytest
- **N7 结构边界**：CATIA MCP server 放在独立目录/独立包中，不混入 PotatoCode 核心；PotatoCode 核心仅做 MCP `timeout` 配置所需的必要改动，保持现有测试不回归

## 不做的事

- 不附加、不控制用户已打开的其他 CATIA 实例；`close_catia` 只退出本 server 启动的实例
- 不支持多个 CATIA 实例并行管理，也不跨 server 进程共享会话
- 不支持一次调用处理多个 `.CATpart` 或多个曲面；不提供偏置以外的 CAD 操作（删除、重命名、移动、测量等）
- 不自动校正偏置方向合理性，也不做几何质量检查、自相交检测、干涉检查或修复
- 不支持 `.CATProduct`、`.igs`、`.stp` 等其他格式的读写或转换
- 不做交互式选面或 GUI 自动化；隐藏运行（`visible=false`）仅依赖 CATIA 自身支持，不做额外兼容适配
- 不新增 MCP 传输类型，不修改 PotatoCode 权限系统与工具注册机制（仅新增 server 级 `timeout` 配置）
- 不持久化会话状态到磁盘，server 进程退出后不恢复上次会话
- `close_catia` 不保存未保存的文档修改（直接丢弃）

## 验收标准

- **AC1**（F1/G5）：未运行 CATIA 时调用 `start_catia` 成功新建实例并返回运行信息；`visible` 默认 true、传 false 生效；实例运行中再次调用不新建第二个实例
- **AC2**（F2）：`open_part` 对 `docs/part1.CATPart` 成功打开并返回绝对路径；文件不存在或扩展名非 `.CATpart` 返回错误；未启动 CATIA 时自动启动；重复打开同一文件不重复打开
- **AC3**（F3/G3/G4）：`offset_surface` 针对 `docs/part1.CATPart`、`surface_name="A_Surface"`、正负非零距离均能生成可被 CATIA 打开的输出 `.CATpart`；输出文件包含 A 面与偏置 B 面；默认输出路径 `<输入同目录>/part1_offset.CATpart` 生效；显式 `output_path` 生效且自动创建缺失父目录；输入文件执行前后哈希一致
- **AC4**（F3）：输出目标已存在时被成功覆盖；`surface_name` 不存在时返回错误并列出候选曲面；`offset_distance` 为 0、非法数值或缺失，以及 `output_path` 扩展名非法时均返回参数错误
- **AC5**（F4/F5）：`close_catia` 退出本 server 启动的 CATIA；无实例时幂等返回成功；关闭后再次调用打开/偏置自动新建实例；CATIA 被外部终止后，后续调用能检测并自动重置重建
- **AC6**（F6）：在 MCP 配置中为 server 设置 `timeout` 后，该 server 的工具调用按配置超时等待（用短超时触发超时错误验证）；未配置保持 30 秒；非法 `timeout` 跳过该 server 并告警；stdio 与 http 均生效
- **AC7**（F7/N1/N2）：所有预期错误均以 MCP 错误结果返回（`isError=true`）且 server 不退出；stdout 只有协议消息无杂散日志；4 个工具的名称、描述与参数 schema 包含单位、默认值和方向约定
- **AC8**（N5/N6）：mock COM 单元测试覆盖会话状态流转、自动补位、参数校验、错误处理、COM 交互顺序，全部通过；ruff 与全量 pytest 通过，既有测试无回归；抽查新增函数/类具备 docstring，超过 50 行的函数含分步注释
- **AC9**（N3/N4）：4 个工具未声明只读标注，纳入 PotatoCode 权限确认；CATIA 未安装或 COM 不可用时返回清晰中文错误（mock 模拟验证）
- **AC10**（端到端）：PotatoCode 经 stdio 真实接入 `catia` server 后 `tools/list` 可见 4 个 `mcp__catia__*` 工具；真机 CATIA 走完整流程 `start_catia(visible=true)` → `open_part(docs/part1.CATPart)` → `offset_surface(..., surface_name="A_Surface", offset_distance=...)` → 验证输出文件 → `close_catia`，结束后 CATIA 进程已退出；另验证不先 start/open 直接调用 `offset_surface` 的自动补位路径
