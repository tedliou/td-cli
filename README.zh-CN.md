# td-cli

[English](README.md) | [繁體中文](README.zh-TW.md) | [简体中文](README.zh-CN.md)

<!-- doc-section: overview -->

td-cli 是 Codex 与 TouchDesigner Instance 之间的本机验证控制工具。公开的 `td`
接口提供类型化 Operator／Parameter 控制、有界项目观察、二进制导出、批量读取、项目元数据与
事件／错误观察。任意 Python 只能通过明确的 `python execute` Command，在 Instance 内像
Textport 一样执行；不接受远端网络控制。

冷启动进程服务与就绪、Request 等待共用 `td --timeout` 可见总期限（默认 30 秒）。`td-daemon start --timeout 30` 设置完整启动期限。启动超时代表结果未知；再次打开前先检查现有进程。

<!-- doc-section: requirements -->

## 系统需求

- Windows x86-64
- TouchDesigner `2025.32050`，td-cli 唯一支持的 build（[`agent/manifest.json`](agent/manifest.json)
  的 `locked_touchdesigner_version`）；其他 build，包括旧版，都不支持

<!-- doc-section: install -->

## 安装与第一次使用

在 PowerShell 安装最新稳定 Release。安装程序会验证已发布的 checksum，并将可执行文件加入用户
`PATH`：

```powershell
irm https://github.com/tedliou/td-cli/releases/latest/download/install.ps1 | iex
```

开启新的 PowerShell 窗口，确认安装：

```powershell
td --version
```

将 `%LOCALAPPDATA%\Programs\touchdesigner-cli\current\td-agent.tox` 拖入
TouchDesigner 项目。Agent Component 上线後，列出 Instance、选择 Online Instance，并创建一个
受支援的 Operator：

```powershell
td --json instances list
td --json --instance <selector> ops create /project1 constantTOP source
```

列出的每个 Instance 都会以 `project: {"name", "folder"}` 报告当前打开的项目（另存为或打开其他
`.toe` 后，下一次 heartbeat 就会更新），无需对每个 Instance 调用 `project metadata` 就能选对 selector。
比本 Release 旧的 Agent 会报告 `project: null`。

升级时再次执行相同安装命令并重新启动 Daemon。卸载会保留 Daemon 数据与 TouchDesigner
项目：

```powershell
irm https://github.com/tedliou/td-cli/releases/latest/download/uninstall.ps1 | iex
```

需要连接的 `td` 指令会按需在后台启动 Daemon；`--help`、`--version` 与离线
`ops types` 类型目录不会启动服务。可直接将 Agent 拖入已打开的作品，无须重开
TouchDesigner。Agent 的 Connection 页面显示 `waiting_for_daemon`、`connecting`、
`online` 或明确的认证／注册错误。Windows 采用本机 `Win32_Process.Create` 启动，
使 Daemon 与明确打开的 TD 不受调用端终端 Job 生命周期牵制；后台启动不显示控制台窗口。

需要明确打开已保存作品时：

```powershell
td --json project open C:/work/design.toe --executable 'C:/Program Files/Derivative/TouchDesigner/bin/TouchDesigner.exe'
td --json ops types choptoDAT
td-agent install-skill
```

`project open` 返回操作系统 PID，不代表 Agent 已上线，也不关闭已有 Instance。
`install-skill` 将随版本内嵌于 `td-agent.exe` 的 `td-cli` skill 安装到
`$CODEX_HOME/skills/td-cli`（默认 `~/.codex/skills/td-cli`），无须另外下载。
目标目录已有内容时须明确加 `--replace`，可用 `--destination` 指定其他 skill 目录。
Skill 按任务链接 Derivative 理论与真实的 CLI help，避免猜类型、参数和数值语义。

保存使用已有的 live `project save <当前路径> --expected-sha256 <磁盘哈希>`；
成功结果包含磁盘 SHA-256，无须关闭 TD。磁盘前置条件失败如实返回
`project_file_changed`，不再误报 `protocol_incompatible`。保存超时保留 Request ID，
先查 outcome 与磁盘状态再决定下一个 mutation。可执行文件升级仍不替换作品内嵌的 Agent。

<!-- doc-section: license -->

## 授权

td-cli 自有代码采用 [MIT 许可](LICENSE)。
[第三方许可清单](THIRD_PARTY_NOTICES.md) 保留依赖组件的许可、版权声明与源代码链接。
四个 Release Artifact 与 Python 包均附带这些文件。TouchDesigner 仍受 Derivative 的许可约束。


<!-- doc-section: development -->

## 开发

需要 Python 3.11、[uv](https://docs.astral.sh/uv/) 与 [rustup](https://rustup.rs/)。`td` 是
`native/td` 里的原生 Rust client，工具链由 `native/td/rust-toolchain.toml` 固定；测试运行 release 版
`td.exe`，所以先构建再跑 `pytest`：

```powershell
rustup set default-host x86_64-pc-windows-gnu
Push-Location native/td
cargo fmt --check
cargo clippy --release --all-targets --locked -- -D warnings
cargo test --release --locked
cargo build --release --locked --bins --examples
Pop-Location
uv sync --locked --python 3.11
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv lock --check
uv run td-agent inspect-artifact
```

完整贡献流程见 [CONTRIBUTING.md](CONTRIBUTING.md)。Protocol、Daemon runtime、RequestStore、
Agent scheduler 或 locked TouchDesigner 验收变更，必须遵循
[td-runtime-reliability skill](.claude/skills/td-runtime-reliability/SKILL.md)。

<!-- doc-section: daemon -->

## Daemon

Daemon 是每位 Windows 用户一个的验证背景程序，只绑定 `127.0.0.1:9982`，状态位於
`%LOCALAPPDATA%\touchdesigner-cli`。`td-daemon start` 会在背景程序就绪后返回，且不会留下
打开的控制台窗口。

```powershell
uv run td-daemon start
uv run td-daemon status --json
uv run td-daemon stop
uv run td-daemon serve
```

固定配置包含 `state\daemon.db`、`state\auth.token`、`logs\daemon.log`，以及执行期间的非权威
`run\daemon.json`。只有在 Daemon 停止时删除 `state\auth.token` 才是手动 token recovery；之後
所有 Agent Component 都必须重新连接。

Protocol v4 是唯一 runtime protocol，不提供 v3 alias 或 fallback。Request 从 `queued`
进入 `dispatched` 后才进入终态；`dispatched` 表示 Agent 已收到，可能正在执行。Daemon
必须先持久化再派发，每个 Instance 依 FIFO 仅允许一个 dispatched Request，且每次重连都以新的
Connection ID 隔离。断线后，dispatched 的 Request 等 Instance 重新注册：有保留的 outcome
就完成；有未完成的执行记录就保持执行中；没有记录就放回队列最前面，因为 Agent 在执行
dispatch 的同一个 callback 内登记它。Instance 30 秒内没回来或 Daemon 重启时，Request 会成为
`unknown`；td-cli 绝不自动重试，但同一 execution 保留的结果之后可将它细化为 `succeeded` 或
`failed`。

`--json` 命令失败时会输出一个错误 envelope，包含 `code`、`message`、`details` 与
`retryable`；若已有 Request，另附其 Request ID 与状态。错误码来自单一封闭词汇表
[`src/td_cli/error_catalog.py`](src/td_cli/error_catalog.py)。只有当错误码能证明 Command
从未开始、且状况是暂时性时，`retryable` 才是 `true`：`instance_busy`、`instance_offline`、
`instance_draining`、`instance_synchronizing`、`daemon_shutdown` 与 `execution_capacity_full`。
只有此时，才能以新的 Request 再次提交同一 Command 而不重复副作用。`wait_timeout`、
`daemon_unavailable` 与所有 `unknown` 结果都是 `false`，因为 Request 可能已存在或仍在执行；
请改用 `td requests get <request-id>` 查询。此 CLI 无法识别的错误码会报告为
`protocol_incompatible`，并保留 Request ID 与状态。
Command 或 `commands execute` 计划的字段在提交前验证失败时，`--json` envelope 中
`invalid_arguments` 的 details 会列出最多八条 `validation_errors`，并以
`validation_errors_truncated` 表示是否还有更多错误。每条包含 `location`、错误类型 `type`，
以及说明所违反规则或限制的 `message`。位置相对于 Command，所以输入字段以 `input` 开头
（例如 `["input","menu_names"]`）；在计划中则以 `commands` 与从 0 开始的 Command 索引开头。
跨越多个字段的规则报告包含它们的对象，例如 `["input"]`。消息依 schema 生成，不会返回被拒绝的值；
多余的字段名称会出现在位置中，最多 64 字符。文件无法读取、含 BOM、计划过大，或单一 Command
文档、`--names-json`／`--labels-json` 不是有效 JSON 时，`details` 保持为空。

每个 Command 子命令的 `--help` 都会列出选项的上下限与默认值。`td commands schema` 无需 Daemon
即可列出所有 Command 名称；`td commands schema <name>` 输出该 Command 的 `effect`、是否
`batchable`，以及其输入 JSON Schema，也就是 `--input`、`batch execute`（1–16 个只读 Command）
与 `commands execute` 计划（1–256 个 Command）所需的格式。在 Git Bash 中请设置
`MSYS_NO_PATHCONV=1`，否则开头的 `/project1` 会被改写成 Windows 路径而被拒绝。

`batch execute` 会依次报告每一项读取：`results[i]` 为 `{"ok":true,"result":{...}}` 或
`{"ok":false,"error":{"code":...}}`，`failed_count` 是失败的项数。部分读取失败时 Request 仍为
成功，所以请看 `failed_count`，而不是 Request 状态。Agent 若不支持这种报告方式，Daemon 会在发送前
以 `command_unsupported` 拒绝整批。

<!-- doc-section: agent-component -->

## Agent Component

`agent/` 下可审查的文件是规范来源。`td-agent.tox` 在固定版本 TouchDesigner 内由它们构建，
连同构建写出的 `td-agent.tox.manifest.json` 提交为 `agent/artifact/td-agent.tox`；Release
发布的就是这个文件。

```powershell
uv run td-agent inspect-source agent
uv run td-agent build-instructions
uv run td-agent inspect-artifact
```

`build-instructions` 打印为当前 source revision 构建 artifact 的 Textport 命令。
`inspect-artifact` 确认 artifact 对应该 revision、固定版本 TouchDesigner build 与必要
DAT／Operator topology；CI 会运行它，提交的 artifact 过期时失败。详见
[docs/release-operations.md](docs/release-operations.md)。

Agent 在 `request_dispatch` callback 内检查有界 outcome 容量、登记 dispatch 并执行
Command，只处理带着自己当前 Connection ID 的 dispatch。所有已登记的 `succeeded`、`failed`、
`unknown` outcome 会保留到 Daemon 完成记录。上限为 64 条、每条 canonical outcome 256 KiB、合计 16 MiB。Command、
超过锁定版 SocketIO DAT 单一事件实测范围的 outcome，会拆成依序且经过 identity 验证的 24 KiB
区块，重组完成后才提交公开结果。heartbeat 与 drain timer 使用 TouchDesigner
独立的 `TDResources` 时间参考；dispatch 的 Command 直接在 SocketIO DAT callback 内执行，
也就是主线程的 frame 开头，所有 TouchDesigner object 访问仍只在主线程。Extension
初始化使用官方 SocketIO Reset 参数，连接后清除暂存 auth DAT。Power Off 模式不受支持。

<!-- doc-section: offline-upgrade -->

## 升级项目内嵌 Agent

`td-agent upgrade-project` 是独立于 runtime Protocol 的固定离线升级入口。
它把 `src/td_cli/agent_upgrade.py` 记录的核可 canonical Agent（0.3.1 到 1.0.0）换成本版
Agent。这些 Agent 锁定 TouchDesigner 2025.32050，所以接受最后由该 build 保存的项目；升级后
的项目以固定版本打开。相同 Agent 仅验证、不改文件，不代表任意历史或未来版本都受支持。
先保存作品并关闭**所有 TouchDesigner 进程**；命令会拒绝仍有进程的情况，
不会自动关闭它们。使用新版 CLI 包及其可信 artifact／manifest：

```powershell
$bundle = "$env:LOCALAPPDATA/Programs/touchdesigner-cli/current"
$project = (Resolve-Path ./MyProject.toe).Path
$sha = (Get-FileHash $project -Algorithm SHA256).Hash.ToLower()
& "$bundle/td-agent.exe" upgrade-project $project --artifact "$bundle/td-agent.tox" --manifest "$bundle/manifest.json" --tools-dir "C:/Program Files/Derivative/TouchDesigner/bin" --expected-sha256 $sha --timeout 90
```

命令只在临时副本使用锁定版本的官方工具，识别既有 Agent、验证其余作品
文件不变，建立唯一且经过验证的备份，再原子替换原文件。未知或修改过的
Agent、多重匹配、外部链接、不支持的 build、输入变化及 round-trip 失败均拒绝。
停用的 external-TOX 路径作为无作用的元数据保留。
整个操作期间需独占已关闭的项目；替换前失败保留原文件，备份留供检查。

先启动升级后的 daemon，再打开项目并重新查询 Instance selector。
协议拒绝会停用连接直到下次 Agent 初始化，不重试不兼容协议。
历史 0.3.1 工具没有此入口，首次迁移应调用新版 `td-agent`。
后续版本维持命令入口，明确扩充已验证的迁移范围。

<!-- doc-section: operator-control -->

## 基本 Operator 控制

有多个 Instance 时务必使用明确 Selector。Protocol 提供 catalog 内建 Operator 创建、检查、
Parameter 设置与同 family 配线：

```powershell
td --json instances list
td --json --instance <selector> ops create /project1 constantTOP source --node-x -200
td --json --instance <selector> ops create /project1 nullTOP output
td --json --instance <selector> parameters set /project1/source colorr --number 0.25
td --json --instance <selector> parameters list /project1/source
td --json --instance <selector> ops connect /project1/source /project1/output
td --json --instance <selector> ops rename /project1/output renamed_output
td --json --instance <selector> ops children /project1 --op-type constantTOP
td --json --instance <selector> ops inspect /project1/source --max-items 100
```

配线要求两端 connector 的 family 相同。COMP 的一般 connector 采用其内部 In／Out Operator 的
family，所以 TOP 可以接进输入为 In TOP 的组件，组件的 Out TOP 输出也可以接到 TOP。COMP 对
COMP 也依同一规则：Out TOP connector 不能接 In CHOP connector，没有 In／Out Operator 的 COMP
connector 以 `operator_family_mismatch` 拒绝（0.10 之前两端都是 COMP 时一律接受）。

`parameters list` 描述每个 Parameter，可用选项缩小范围：`--include-values` 以 `parameters get`
的形状附上每个值（`mode`、`value`、`value_type`、`source`、`unsupported_reason`；读不到的值返回
`value_type: "unknown"` 与 `unsupported_reason: "value_unavailable"`）；`--non-default-only` 只列
TouchDesigner 不视为默认值的 Parameter（隐含附上值）；`--names a,b` 只列指定的 Parameter（名称不存在
时返回 `parameter_not_found`）；`--no-menu-options` 让 `menu_names` 与 `menu_labels` 返回 `null`，并返回 `include_menu_options: false`。结果
仍有上限，超过时返回 `result_too_large`，不会截断：

```powershell
td --json --instance <selector> parameters list /project1/select1 --non-default-only --no-menu-options
td --json --instance <selector> parameters list /project1/select1 --names channames,renamefrom --include-values
```

`project snapshot` 以广度优先列出子树的 `path`、`type`、`depth`（`--max-depth` 最多 8、
`--max-operators` 最多 1000），子树较大时返回 `result_too_large`。加上 `--paginate` 则返回一页并附
`next_cursor`；以相同 root 与 `--max-depth` 把它传给 `--cursor`，直到 `next_cursor` 为 `null`（每个 snapshot 都会返回，完整结果为 `null`）。
TouchDesigner 没有网络修改计数，所以各页不是同一时间点的一致结果：cursor 指向的下一个 Operator
被移动或删除时返回 `snapshot_cursor_stale`（请重新开始），其他分页之间的修改则不会被检测。
`--include-connections` 为每个 Operator 附上输出 `connections`（`target_path`、`output_index`、
`input_index`）。Parameter 值请用 `parameters list --non-default-only`：

```powershell
td --json --instance <selector> project snapshot /project1 --paginate --include-connections
td --json --instance <selector> project snapshot /project1 --cursor <next_cursor> --include-connections
```

`ops.inspect` 是 CHOP、DAT、TOP、SOP、POP、MAT、COMP 的被动有界读取。它不下载 pixels、geometry、
POP buffers、DAT content 或 Python objects，也不主动 cook。可变长度数据受 `--max-items`
限制（默认 100、最高 1000），溢位会失败而不截断。COMP 的 `details` 摘要其接口：`child_count`
（直属子节点数，列表请用 `ops children`）、`inputs`／`outputs` 以 `{index, operator, family}` 指出每个
普通 connector 背后的 In／Out Operator、`hierarchy_inputs`／`hierarchy_outputs` 数量，以及只列参数名称的
`custom_pages`（`{name, parameters}`）。connector、page 与参数名称合计受 `--max-items` 限制。比本 Release
旧的 Agent 会以 `operator_family_unsupported` 拒绝 COMP。

以 `ops state set /project1/geo/shape --display --render` 启用 SOP 几何标志，`--no-display` 与 `--no-render` 关闭。`ops state get` 可读回两者。Display 选择查看内容，Render 选择渲染几何；仍须设置 Geometry COMP 与 Render TOP。这些标志本身不会停止 cook 或释放内存。

<!-- doc-section: parameter-control -->

## Parameter 控制

Parameter inspection 依 style 区分 boolean、integer、number、string、menu、单一 OP、最多 256
条路径的 Multi-OP、Pulse、Sequence header 与不透明 Python value。Python value 只会报告不支援，
不会序列化。disabled、read-only、hidden／obsolete、类型不符及被 TouchDesigner clamp 的写入都不会
报告成功。

```powershell
td --json --instance <selector> parameters get /project1/source colorr
td --json --instance <selector> parameters set /project1/target Targetop --operator /project1/source
td --json --instance <selector> parameters set /project1/target Targets --operators-json '["/project1/a","/project1/b"]'
td --json --instance <selector> parameters set /project1/target Gain --bind-source-operator /project1/source --bind-parameter Gain
td --json --instance <selector> parameters sequence-get /project1/target Items
td --json --instance <selector> parameters sequence-replace /project1/target Items --blocks-json '[{"name":"first","parameters":[{"parameter":"value","mode":"constant","value":1.5}]}]'
```

Bind source 只由类型化 Operator／Parameter identity 产生。Export 只接受已存在的 CHOP
Operator／channel identity。Sequence replacement 最多 128 blocks、每 block 256 Parameters；失败时会
恢复并验证完整的 block 数量、顺序、名称、mode、value 与 source。

Sequence 读取会将每个实际 Parameter 列出一次，包括 Constant CHOP 的 name/value 复合组；替换时沿用此有序形状。

使用 `parameters page-create` 在 COMP 创建新的原生自定义参数页。每页支持 1–32 个标量 `float`、`toggle` 或 `menu` 控件。名称以大写 ASCII 字母开头，后接小写字母或数字（最多 32 字符）。浮点控件需有限的最小值、最大值与默认值，并启用硬性范围限制；菜单需 1–256 个唯一名称与对应标签。已存在的页面或参数名称会被拒绝，不覆盖。结果返回已验证的描述与值，后续以 `parameters list/get/set` 检查与修改。创建失败只移除本次新页面；回滚失败或结果未知时，须先查询再执行下一次修改。

ASCII 转义后的输入 JSON，加上每个参数一份序列化目标路径，合计限 16,384 bytes，以保留结果描述所需空间。

```powershell
td --json --instance <selector> parameters page-create --input-file controls.json
td --json --instance <selector> parameters list /project1/controls
```

```json
{"operator_path":"/project1/controls","page":"Controls","parameters":[{"name":"Gyrox","label":"Gyro X","kind":"float","default":0,"minimum":-1,"maximum":1},{"name":"Manual","label":"Manual","kind":"toggle","default":true},{"name":"Source","label":"Source","kind":"menu","default":"manual","menu_names":["manual","device"],"menu_labels":["Manual","Device"]}]}
```

使用 `parameters menu-set`（Command `parameters.menu.set`）替换已有自定义 `Menu` 参数的选项。输入 1–256 个唯一且非空的名称、等量的非空标签（每项最多 128 字符；`len(json.dumps(names + labels, ensure_ascii=True))` 不得超过 65,536，所以引号、分隔符与转义都计入，非 ASCII 字符每个算 6 bytes，基本多文种平面以外的字符算 12 bytes），以及必填的 `--preserve`：`index` 保留当前选中的位置，`name` 保留当前选中的名称。菜单 default 按同一规则对应；原本就不对应任何选项的 default 保持不变。从未指定过的 default 会返回第一个选项；规则需要移动它时会明确写入，而 TouchDesigner 无法把它还原为未指定，所以只要已经尝试写入它（包括写入 default 本身被拒绝，因为 TouchDesigner 可能已应用），之后的失败即使读回与原来相同，也返回 `parameter_rollback_failed`。只接受自定义、constant mode、选项不由 `menuSource` 生成的 `Menu` 参数；内置、`menuSource` 与 expression／export／bind 参数返回 `parameter_menu_not_writable`，其他样式（含 StrMenu）返回 `parameter_type_unsupported`，当前值或 default 无法按规则对应时返回 `parameter_value_invalid`，以上都在修改前拒绝。结果返回新的名称与标签，以及修改前后的值、索引与 default。被拒绝的写入会回滚并验证（`parameter_write_rejected`）；`parameter_rollback_failed` 或 `parameter_outcome_unknown` 须先查询再执行下一次修改。此 Command 属于 mutation，可放入 `commands execute` 计划，不可放入 `batch execute`。菜单较大时请用 `--input-file`，过长的 `--names-json`／`--labels-json` 可能超过 Windows 命令行长度上限。`parameters list` 会返回每个 menu 的全部选项，所以一个 Operator 若有数个接近预算的 menu，结果可能超过上限；这个读取会以 `result_too_large` 失败且不改变任何状态。`parameters list --no-menu-options` 仍可列出描述，`parameters get` 可读取单个值。

```powershell
td --json --instance <selector> parameters menu-set /project1/controls Source --names-json '["manual","device","replay"]' --labels-json '["Manual","Device","Replay"]' --preserve index
td --json --instance <selector> parameters menu-set --input-file source-menu.json
```

```json
{"operator_path":"/project1/controls","parameter":"Source","preserve":"index","menu_names":["manual","device","replay"],"menu_labels":["Manual","Device","Replay"],"before":{"value":"device","index":1,"default":"manual"},"after":{"value":"device","index":1,"default":"manual"}}
```

<!-- doc-section: regular-connections -->

## Regular Connection

变更 graph 前先检查所有 input／output connector；inventory 有界，溢位会失败：

```powershell
td --json --instance <selector> ops connections /project1/source --max-connections 256
```

Connect 默认拒绝已占用 input，只有明确 `--replace` 才可替换；disconnect 必须指定精确
source/output 与 target/input。

<!-- doc-section: hierarchy-connections -->

## COMP Hierarchy Connection

Hierarchy Connection 是 Object COMP 或 Panel COMP 的上到下 parent／child connector，与 Regular
Connection 不同，也不能跨 hierarchy kind。Connect 会在 mutation 前拒绝跨 kind、非 COMP、cycle、
缺少或已占用 endpoint；`--replace` 会保存并在失败时恢复原连接。

```powershell
td --json --instance <selector> ops hierarchy connections /project1/geo1 --max-connections 256
td --json --instance <selector> ops hierarchy connect /project1/geo1 /project1/geo2
td --json --instance <selector> ops hierarchy disconnect /project1/geo1 /project1/geo2
```

root、Agent Component 及其 ancestors／descendants 都受保护。Hierarchy 读取可批量；mutation 不可批量。

<!-- doc-section: structural-mutations -->

## 结构 mutation

Create、rename、copy、move、destroy 使用精确 path／name，拒绝 root、Agent tree、自动命名、collision
与超大 subtree。Destroy 非空或有连接的 Operator 需要明确 opt-in。Move 是已验证的
copy-then-destroy，会改变 Operator identity。

```powershell
td --json --instance <selector> ops copy /project1/source /project1/group copied
td --json --instance <selector> ops move /project1/source /project1/group moved --allow-connected
td --json --instance <selector> ops destroy /project1/group/moved --recursive --allow-connected
```

三种操作默认最多影响 256 Operators（最高 1000）。Copy／move 会验证精确结果，并在失败时移除
新 copy；无法证明最终状态时回传独立 rollback／uncertain-outcome error。

更大的子树（例如以 `ops tox import --inventory summary` 安装的组件）在 destroy、copy、move 时需加
`--inventory summary`（`--max-operators` 最高 10000）。结果改为 `operator_count`、`type_counts` 与
`inventory_sha256`（`{path, op_type}` 各行按 `path` 排序后，以 canonical JSON（排序 key、无空白、ASCII）
计算的 SHA-256；path 相对于被删除 Operator 或新 copy 的 parent）。只列出跨越子树边界的连线：destroy 的
`detached_connections` 不含子树内部的连线。边界连线超过 512 条时，在任何修改之前返回
`result_too_large`。各 Command 需要 Agent 声明 `ops.destroy:inventory_summary`、
`ops.copy:inventory_summary` 或 `ops.move:inventory_summary`：

```powershell
td --json --instance <selector> ops destroy /project1/projection/kantanMapper --recursive --allow-connected --inventory summary --max-operators 5000
```

<!-- doc-section: trusted-tox-import -->

## Trusted TOX Import

Trusted TOX Import 只接受 allowlist root 下既存的 absolute local `.tox`，且呼叫者必须传
`--trusted`。TOX 是可执行 TouchDesigner 内容；td-cli 不会 sandbox，也不能恢复 filesystem、network、
process 或其他 graph 外副作用。

```powershell
td --json --instance <selector> ops tox import /project1/imports C:\approved\asset.tox C:\approved asset --trusted
```

它会限制并验证目的 Operator graph，拒绝 external TOX linkage 与 VFS，也不保存项目。Replace
先创建、独立还原并比对 in-memory backup，再移除原目的。失败时恢复并验证；cleanup、identity 或
rollback 无法证明时回传明确 uncertain outcome。文件默认限制 64 MiB，inventory 默认 256、最高
1000 Operators，所有限制都以失败而非截断处理。

External TOX linkage 指 COMP 的 `externaltox` 或 `subcompname` 非空、由 expression／export／bind
驱动，或留有 expression／bind 来源；这些都可能在之后载入其他文件。`enableexternaltox` 单独为 on
是 TouchDesigner 的默认值，没有路径时不起作用，因此接受；导入不会清除或改写任何参数。Linkage 与
VFS 检查涵盖整个载入的 TOX，包括 `--root-child` 舍弃的外层。`tox_verification_failed` 的
`details.check` 指出失败的检查（`operator_limit`、`operator_type`、`operator_name`、
`external_tox`、`vfs`、`load_shape`、`root_child` 或 `inspection`），`details.subject` 指出检查对象：
`source`（TOX 本身；`relative_path` 相对于载入的 root，`.` 为 root）、`destination`（`--replace` 的既有
目的地）或 `installed`（刚安装的副本）。视情况另附 `op_type`、出问题的 `parameter` 与其 `mode`，或
`limit`。不回传参数值或 expression 内容。

官方 Palette TOX 把组件与 `icon` Operator 包在一起。`--root-child NAME` 只安装载入 root 下同名
的直属 COMP，与 Palette 拖拽相同。`--max-operators` 限制整个载入的 TOX，包括 `--root-child` 舍弃的
外层与兄弟节点（kantanMapper 为 4080，安装后的组件为 4077），`operator_limit` 回报的就是这个上限。
超过 1000 个 Operator 的组件需要 `--inventory summary`（最高
10000），结果以 `type_counts` 与 `inventory_sha256` 取代完整 `inventory`。后者是 `full` 会回传的
各行（`relative_path`、`name`、`op_type`、`family`，依 `relative_path` 排序，root 名称为目标名称）
以 canonical JSON（排序 key、无空白、ASCII）计算的 SHA-256。导入仍以完整 inventory 验证。只有当
Instance 的 Agent 声明 `ops.tox.import:root_child` 或 `ops.tox.import:inventory_summary` 时，Daemon
才接受对应选项；否则在派送前回传 `command_unsupported`，排队中的 Request 遇到 Agent 重连后不再声明
该 capability 时也一样：

```powershell
$palette = "C:\Program Files\Derivative\TouchDesigner\Samples\Palette"
td --json --instance <selector> ops tox import /project1/projection "$palette\Mapping\kantanMapper.tox" $palette kantanMapper --trusted --root-child kantanMapper --inventory summary --max-operators 5000
```

一次导入会多次实例化 TOX 内容：先载入暂存区，再把验证过的组件复制到目的地（`--replace` 另外会还原
旧目的地的备份）。因此 callback 可能执行多次。会读写文件的组件（例如 kantanMapper 在项目文件夹的
`Project` 文件）可能重复这些副作用，td-cli 不会回滚。

<!-- doc-section: operator-state -->

## Common Operator state

Common state 的读取与 atomic partial update 涵盖 node position／size、RGB color、comment、Bypass、
Lock、Viewer 与 Expose。每个栏位都会 read back；clamp 或拒绝会 rollback 整个 patch。

```powershell
td --json --instance <selector> ops state get /project1/source
td --json --instance <selector> ops state set /project1/source --node-x -100 --node-width 140 --color 0.1 0.2 0.3 --comment "source" --bypass --no-expose
```

Comment 最多 4096 字元，座标 -32768 到 32767，正尺寸最高 32767，RGB 是 0 到 1 的 finite number。
Family-specific Display／Render／Allow Cooking、selection、current viewer、storage、任意 attribute 与
Python object 不在此接口内。

<!-- doc-section: dat-content -->

## Text／Table DAT content

Text 读取与完整替换保留 Unicode 和空字串。Table 读取回传总尺寸与明确 rectangular window；replace
设置完整 table，patch 只更新既有范围而不 resize。

```powershell
td --json --instance <selector> dat text get /project1/notes
td --json --instance <selector> dat text set /project1/notes "繁体内容"
td --json --instance <selector> dat table get /project1/grid --row-offset 0 --column-offset 0 --row-count 16 --column-count 16
td --json --instance <selector> dat table replace /project1/grid '[["name","value"],["alpha",""]]'
td --json --instance <selector> dat table patch /project1/grid '[["updated"]]' --row-offset 1 --column-offset 1
```

文字读取接受内容为文字（`isText`）的任何 DAT，包括 Execute 系列与 Script DAT 的 callback，并报告其 `op_type`；文字写入限 `textDAT`，表格写入限 `tableDAT`；有界表格读取接受 `isTable` 为真的 DAT，包含用于读取实际 CHOP 输出值的 CHOP to DAT。读取遵循一般依赖 cook，不强制 cook。外部 File／Sync File、protected path、非 rectangular／非 string
cell 及越界 patch 都会被拒绝。Content 限制 32 KiB UTF-8、256 rows、256 columns、4096 cells、每
cell 16 KiB。较大的文字可用 `dat text get --offset N`（UTF-8 byte）分段读取：每次最多返回 `--max-bytes`
bytes 的完整字符，并附 `offset`、`next_offset`（读到结尾时为 `null`）、`total_utf8_bytes`，以及整份内容的
`text_sha256`；分段之间内容被修改时 sha256 会改变。offset 落在字符中间时返回 `invalid_arguments`。Mutation 会 read back 完整内容与尺寸，失败时恢复整份 DAT。这些 Command 不执行
DAT、不 import module、不 evaluate content，也不接受 filesystem path。

CHOP channel 值可直接读取，不需临时创建 CHOP to DAT：

```powershell
td --json --instance <selector> chop values get /project1/noise1 --channels tx,ty
td --json --instance <selector> chop values get /project1/noise1 --sample-offset 0 --sample-count 64
```

未指定 sample 范围时返回每个 channel 的当前值与当前 `frame`；指定 `--sample-offset` 与
`--sample-count`（两者须一起提供）时，每个 channel 返回该范围的 samples，并附 `sample_rate` 与
`total_samples`。`channels` 依序列出返回的 channel。`--channels` 以完整名称选取 channel，名称不存在时返回 `chop_channel_not_found`。NaN
与无限值以 `null` 表示，并计入 `non_finite_count`。每次最多返回 4096 个值，超过时返回
`result_too_large`，不会截断。

<!-- doc-section: python-execute -->

## 在 Instance 内运行 Python

`python execute` 在 TouchDesigner Instance 内运行 Python 源代码，效果如同 Textport：

```powershell
td --json --instance <selector> python execute --code "[c.name for c in op('/project1').children]"
td --json --instance <selector> python execute --file .\inspect.py
Get-Content .\inspect.py -Raw | td --json --instance <selector> python execute --file -
```

Agent 在 dispatch callback 内、主线程上运行源代码，上限为 32 KiB UTF-8。每次运行都从全新的
globals 开始：`td` 模块的名称、`td` 本身、`op`、`project`、`app`，以及代表根 COMP `/` 的
`me`；运行之间不保留任何状态。结果包含捕获的 `stdout` 与 `stderr`。最后一个语句是表达式时，
JSON 能表示的值放在 `value`、`value_type` 为 `json`，否则放在 `value_repr`、`value_type` 为
`repr`；没有表达式时 `value_type` 为 `none`。这些文本各自在 JSON 转义后 32 KiB 截断，并以
`stdout_truncated`、`stderr_truncated` 或 `value_truncated` 报告。

无法编译的源代码报告 `python_syntax_error`，附 `line` 与 `offset`，而且完全不运行。异常报告
`python_exception`，附 `exception_type`、`traceback` 与异常前写出的输出。不会 rollback：
异常前做的修改都会保留。不加 `--json` 时，`td` 先把 traceback 打印到 stderr 再打印错误码。这个
Command 是 mutation，不会进入 `batch execute` 或 Frame Batch；超时后请查询 Request，不要
重新提交代码。运行期间它占用 TouchDesigner 主线程；超过 Daemon 的 8 秒 execution lease 会
被视为连接中断，Request 会等待 Instance 回来，结果可能是 `unknown`。

有 typed Command 能完成工作时优先用它：它会验证输入、报告精确错误码，失败的 mutation 会
rollback。`python execute` 留给 typed Command 做不到的事。

<!-- doc-section: project-save -->
## 保存当前项目

`project.save` 只保存当前已存在的本地 `.toe`。先用 `project metadata` 确认
路径、排除其他写入者，再取得磁盘文件摘要：

```powershell
$projectPath = 'E:\artwork\Artwork.toe'
$digest = (Get-FileHash -LiteralPath $projectPath -Algorithm SHA256).Hash.ToLowerInvariant()
td --json --instance <selector> project save $projectPath --expected-sha256 $digest
```

路径与 SHA-256 必须在执行前相符；这不是跨进程的原子锁。文件上限 64 MiB，
拒绝链接／reparse 路径。成功结果包含实际磁盘路径、字节数及 SHA-256。
不另存新文件名，也不保存外部 TOX。保存后无法确认结果时报告
`project_save_outcome_unknown`；先查 retained Request 与磁盘，不自动重做。

Protocol v4 在 SocketIO 边界以 JSON 文本保留 Command 的布尔、整数及 null 类型。
CLI、Daemon 与项目内嵌 Agent 必须一起升级；v2/v3 双向拒绝注册。
可编辑的 `StrMenu`（例如 Select CHOP 的 `channames`）接受任意字符串，
普通 `Menu` 仍只接受列出的选项名称。

<!-- doc-section: operator-catalog -->

## 固定版本 Operator catalog

固定版本 TouchDesigner build 的 catalog 为七个 family 的每个 built-in type 分类：默认支持；
conditional，即具副作用或依赖环境、需要 `ops create --allow-conditional` 的 type；或不支持，
直到能证明并以 typed adapter 实现其非默认创建条件。`td ops types` 可离线列出。Custom、第三方及
其他 build 的 type 不在此 inventory，会以 unknown 拒绝。机器可读细节与失败证据位于
[`agent/operator-catalog.json`](agent/operator-catalog.json)，固定版本改变时由 probe 重新生成。

每个新 TouchDesigner build 都必须重新 probe，并依 supported／conditional／unsupported／unknown
流程审查。创建与 rename 拒绝 collision；mutation 不得进入 `batch.execute`，batch 仅供有界、
read-only Command 使用。

## 顺序执行多个 Command

`td --json --instance <selector> --timeout 120 commands execute --input-file plan.json`
接受 `{"commands":[{"name":"ops.get","input":{"operator_path":"/project1"}}]}`。
沿用现有 typed Command payload，最多 256 项查询或 mutation、1 MiB 输入；
Daemon 先验证整份计划，通过后才提交 Request。单一 CLI 进程依次提交各自独立的 Request，首个
非成功结果即停止；不具原子性，已完成的修改会保留。timeout 限制整轮执行。
固定输出 JSONL：提交前先记录从零开始的 index 与 Request ID，再记录完整
终态 snapshot。请保存输出；中断或 outcome unknown 后先查询已记录的 Request，
不要盲目重跑整份计划。不接受嵌套 `batch.execute`。

加上 `--frame-batch` 时，可共用一个 TouchDesigner frame 的连续 Command（快速读取与有界
mutation；扫描、导出、可信导入、`batch.execute` 与 `plan.execute` 不会放进去）合成一个 `plan.execute` Request，称为 Frame
Batch：最多 256 个 Command，Command 的紧凑 JSON（非 ASCII 转义）合计最多 65,536 bytes。
Agent 在同一个 dispatch callback 内依序执行，遇到第一个失败就停，超过 8 ms 就在两个
Command 之间停下；下一段从第一个没执行的 Command 开始。其他 Command 照旧一个 Request
一个。JSONL：每个 Request 一行 `submitting`（`index` 是第一个 Command，Frame Batch 另有
`count`）；每个已执行的 Command 一行 `completed`，含 `index`、所属 Frame Batch 的
`request_id` 与 `result`；最后是 `stopped` 或 `finished`。整段 Frame Batch 为 `unknown`
时，`stopped` 指向该段第一个 Command，段内任何 Command 都可能已执行。需要提供 `plan.execute`
能力的 Agent，Agent 较旧时 Daemon 以 `command_unsupported` 拒绝。不加此选项时输出不变。

0.11.0 离线升级除现有来源（含 0.7.0、0.7.1、0.8.0、0.9.0）外，新增精确 canonical 0.10.0 Agent 白名单，保留 Connectionstate 定义。Agent 读取接口新增：`batch execute` 逐项结果、Instance 的 `project`、`ops inspect` 的 COMP 接口摘要、Execute 系列与 byte offset 的 `dat text get`、`chop values get`、`parameters list` 的值与筛选选项、可分页的 `project snapshot`，以及 `ops destroy`／`copy`／`move` 的 `--inventory summary`。`td` 改以 onedir 发布，启动约 0.4 秒。新选项需要 0.11.0 Agent；内嵌较旧 Agent 时，CLI 与 Daemon 会以 `command_unsupported` 拒绝。

1.0.0 是破坏性版本，全面缩短 Command 延迟。`td` 换成 Rust 写的单一原生 `td.exe`：Daemon 已在运行时，`td --version` 与 `td --json instances list` 从约 1.5 秒降到约 10 ms。版本目录不再有 `td-runtime\`，卸载会移除残留的这个文件夹；`td-daemon` 与 `td-agent` 以 onedir 发布，附 `td-daemon-runtime\` 与 `td-agent-runtime\`。`td` 等待 Request 改用长轮询。Protocol v4 让 Agent 在收到 Command 的 callback 内登记并执行，60 fps 下一次 TouchDesigner 往返从约 62 ms 降到约一个 frame（17 ms）。`commands execute --frame-batch` 在一个 frame 内执行连续的 Command：256 个 `ops.create` 加 256 个 `parameters.set` 从约 10.8 秒降到约 2.5 秒。Command 与计划字段改由 Daemon 验证，`invalid_arguments` 的细节不变。`td` 照原样传送参数：不再展开 `~`、`$VAR`、`%VAR%` 与通配符，`NaN` 这类非标准 JSON 会被拒绝。Request 快照不再出现 `accepted` 与 `running`。Daemon 只接受 v4 Agent，所以内嵌较旧 Agent 的项目都要运行 `td-agent upgrade-project`；升级白名单新增精确 canonical 0.11.0 Agent。
