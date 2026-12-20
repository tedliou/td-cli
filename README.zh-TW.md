# td-cli

[English](README.md) | [正體中文](README.zh-TW.md) | [简体中文](README.zh-CN.md)

<!-- doc-section: overview -->

td-cli 是 Codex 與 TouchDesigner Instance 之間的本機驗證控制工具。公開的 `td`
介面提供型別化 Operator／Parameter 控制、有界專案觀察、二進位匯出、批次讀取、專案中繼資料與
事件／錯誤觀察。任意 Python 只能透過明確的 `python execute` Command，在 Instance 內像
Textport 一樣執行；不接受遠端網路控制。

冷啟動程序服務與就緒、Request 等待共用 `td --timeout` 可見總期限（預設 30 秒）。`td-daemon start --timeout 30` 設定完整啟動期限。啟動逾時代表結果未知；再次開啟前先檢查既有程序。

<!-- doc-section: requirements -->

## 系統需求

- Windows x86-64
- TouchDesigner `2025.32050`，td-cli 唯一支援的 build（[`agent/manifest.json`](agent/manifest.json)
  的 `locked_touchdesigner_version`）；其他 build，包括舊版，都不支援

<!-- doc-section: install -->

## 安裝與第一次使用

在 PowerShell 安裝最新穩定 Release。安裝程式會驗證已發布的 checksum，並將執行檔加入使用者
`PATH`：

```powershell
irm https://github.com/tedliou/td-cli/releases/latest/download/install.ps1 | iex
```

開啟新的 PowerShell 視窗，確認安裝：

```powershell
td --version
```

將 `%LOCALAPPDATA%\Programs\touchdesigner-cli\current\td-agent.tox` 拖入
TouchDesigner 專案。Agent Component 上線後，列出 Instance、選擇 Online Instance，並建立一個
受支援的 Operator：

```powershell
td --json instances list
td --json --instance <selector> ops create /project1 constantTOP source
```

列出的每個 Instance 都會以 `project: {"name", "folder"}` 回報目前開啟的專案（另存新檔或開啟別的
`.toe` 後，下一次 heartbeat 就會更新），不必對每個 Instance 呼叫 `project metadata` 就能選對 selector。
比本 Release 舊的 Agent 會回報 `project: null`。

升級時再次執行相同安裝命令並重新啟動 Daemon。解除安裝會保留 Daemon 資料與 TouchDesigner
專案：

```powershell
irm https://github.com/tedliou/td-cli/releases/latest/download/uninstall.ps1 | iex
```

需要連線的 `td` 指令會按需在背景啟動 Daemon；`--help`、`--version` 與離線
`ops types` 型別目錄不會啟動服務。可直接將 Agent 拖入已開啟的作品，不必重開
TouchDesigner。Agent 的 Connection 頁顯示 `waiting_for_daemon`、`connecting`、
`online` 或明確的認證／註冊錯誤。Windows 採本機 `Win32_Process.Create` 啟動，
使 Daemon 與明確開啟的 TD 不受呼叫端終端機 Job 生命週期牽制；背景啟動不顯示控制台視窗。

需要明確開啟已保存作品時：

```powershell
td --json project open C:/work/design.toe --executable 'C:/Program Files/Derivative/TouchDesigner/bin/TouchDesigner.exe'
td --json ops types choptoDAT
td-agent install-skill
```

`project open` 回傳作業系統 PID，不代表 Agent 已上線，也不關閉任何既有 Instance。
`install-skill` 將隨版本內嵌於 `td-agent.exe` 的 `td-cli` skill 安裝至
`$CODEX_HOME/skills/td-cli`（預設 `~/.codex/skills/td-cli`），不需另行下載。
目的資料夾已有內容時須明確加 `--replace`，可用 `--destination` 指定其他 skill 目錄。
Skill 依任務連結 Derivative 理論與真正的 CLI help，避免猜型別、參數及數值語意。

存檔使用既有的 live `project save <目前路徑> --expected-sha256 <磁碟雜湊>`；
成功結果包含磁碟 SHA-256，不需要關閉 TD。磁碟前置條件失敗會如實回傳
`project_file_changed`，不再誤報 `protocol_incompatible`。存檔逾時保留 Request ID，
先查 outcome 與磁碟狀態再決定下一個 mutation。執行檔升級仍不會替換作品內嵌的 Agent。

<!-- doc-section: license -->

## 授權

td-cli 自有程式碼採用 [MIT 授權](LICENSE)。
[第三方授權清單](THIRD_PARTY_NOTICES.md) 保留依賴元件的授權、著作權聲明與原始碼連結。
四個 Release Artifact 與 Python 套件均附上這些文件。TouchDesigner 仍受 Derivative 的授權規範。


<!-- doc-section: development -->

## 開發

需要 Python 3.11、[uv](https://docs.astral.sh/uv/) 與 [rustup](https://rustup.rs/)。`td` 是
`native/td` 裡的原生 Rust client，工具鏈由 `native/td/rust-toolchain.toml` 固定；測試執行 release 版
`td.exe`，所以先建置再跑 `pytest`：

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

完整貢獻流程見 [CONTRIBUTING.md](CONTRIBUTING.md)。Protocol、Daemon runtime、RequestStore、
Agent scheduler 或 locked TouchDesigner 驗收變更，必須遵循
[td-runtime-reliability skill](.claude/skills/td-runtime-reliability/SKILL.md)。

<!-- doc-section: daemon -->

## Daemon

Daemon 是每位 Windows 使用者一個的驗證背景程序，只綁定 `127.0.0.1:9982`，狀態位於
`%LOCALAPPDATA%\touchdesigner-cli`。`td-daemon start` 會在背景程序就緒後返回，且不會留下
開啟的控制台視窗。

```powershell
uv run td-daemon start
uv run td-daemon status --json
uv run td-daemon stop
uv run td-daemon serve
```

固定配置包含 `state\daemon.db`、`state\auth.token`、`logs\daemon.log`，以及執行期間的非權威
`run\daemon.json`。只有在 Daemon 停止時刪除 `state\auth.token` 才是手動 token recovery；之後
所有 Agent Component 都必須重新連線。

Protocol v4 是唯一 runtime protocol，不提供 v3 alias 或 fallback。Request 從 `queued`
進入 `dispatched` 後才進入終態；`dispatched` 表示 Agent 已收到，可能正在執行。Daemon
必須先持久化再派送，每個 Instance 依 FIFO 僅允許一個 dispatched Request，且每次重連都以新的
Connection ID 隔離。斷線後，dispatched 的 Request 等 Instance 重新註冊：有保留的 outcome
就完成；有未完成的執行紀錄就維持執行中；沒有紀錄就放回佇列最前面，因為 Agent 在執行
dispatch 的同一個 callback 內登記它。Instance 30 秒內沒回來或 Daemon 重啟時，Request 會成為
`unknown`；td-cli 絕不自動重試，但同一 execution 保留的結果之後可將它細化為 `succeeded` 或
`failed`。

`--json` 指令失敗時會輸出一個錯誤 envelope，內含 `code`、`message`、`details` 與
`retryable`；若已有 Request，另附其 Request ID 與狀態。錯誤碼來自單一封閉詞彙表
[`src/td_cli/error_catalog.py`](src/td_cli/error_catalog.py)。只有當錯誤碼能證明 Command
從未開始、且狀況是暫時性時，`retryable` 才是 `true`：`instance_busy`、`instance_offline`、
`instance_draining`、`instance_synchronizing`、`daemon_shutdown` 與 `execution_capacity_full`。
唯有此時，才能以新的 Request 再次送出同一 Command 而不重複副作用。`wait_timeout`、
`daemon_unavailable` 與所有 `unknown` 結果都是 `false`，因為 Request 可能已存在或仍在執行；
請改用 `td requests get <request-id>` 查詢。此 CLI 無法辨識的錯誤碼會回報為
`protocol_incompatible`，並保留 Request ID 與狀態。
Command 或 `commands execute` 計畫的欄位在送出前驗證失敗時，`--json` envelope 中
`invalid_arguments` 的 details 會列出最多八筆 `validation_errors`，並以
`validation_errors_truncated` 表示是否還有更多錯誤。每筆包含 `location`、錯誤類型 `type`，
以及說明所違反規則或限制的 `message`。位置相對於 Command，所以輸入欄位以 `input` 開頭
（例如 `["input","menu_names"]`）；在計畫中則以 `commands` 與從 0 起算的 Command 索引開頭。
跨越多個欄位的規則回報包含它們的物件，例如 `["input"]`。訊息依 schema 產生，不會回傳被拒絕的值；
多出的欄位名稱會出現在位置中，最多 64 字元。檔案無法讀取、含 BOM、計畫過大，或單一 Command
文件、`--names-json`／`--labels-json` 不是有效 JSON 時，`details` 保持空白。

每個 Command 子命令的 `--help` 都會列出選項的上下限與預設值。`td commands schema` 不需 Daemon
即可列出所有 Command 名稱；`td commands schema <name>` 印出該 Command 的 `effect`、是否
`batchable`，以及其輸入 JSON Schema，也就是 `--input`、`batch execute`（1–16 個唯讀 Command）
與 `commands execute` 計畫（1–256 個 Command）所需的格式。在 Git Bash 中請設定
`MSYS_NO_PATHCONV=1`，否則開頭的 `/project1` 會被改寫成 Windows 路徑而遭拒絕。

`batch execute` 會依序回報每一項讀取：`results[i]` 為 `{"ok":true,"result":{...}}` 或
`{"ok":false,"error":{"code":...}}`，`failed_count` 是失敗的項數。部分讀取失敗時 Request 仍為
成功，所以請看 `failed_count`，而不是 Request 狀態。Agent 若不支援這種回報方式，Daemon 會在送出前
以 `command_unsupported` 拒絕整批。

<!-- doc-section: agent-component -->

## Agent Component

`agent/` 下可審查的檔案是權威來源。`td-agent.tox` 在鎖定版 TouchDesigner 內由它們建置，
連同建置寫出的 `td-agent.tox.manifest.json` 提交為 `agent/artifact/td-agent.tox`；Release
發布的就是這個檔案。

```powershell
uv run td-agent inspect-source agent
uv run td-agent build-instructions
uv run td-agent inspect-artifact
```

`build-instructions` 印出為目前 source revision 建置 artifact 的 Textport 指令。
`inspect-artifact` 確認 artifact 對應該 revision、鎖定版 TouchDesigner build 與必要
DAT／Operator topology；CI 會執行它，提交的 artifact 過期時失敗。詳見
[docs/release-operations.md](docs/release-operations.md)。

Agent 在 `request_dispatch` callback 內檢查有界 outcome 容量、登記 dispatch 並執行
Command，只處理帶著自己目前 Connection ID 的 dispatch。所有已登記的 `succeeded`、`failed`、
`unknown` outcome 會保留到 Daemon 完成記錄。上限為 64 筆、每筆 canonical outcome 256 KiB、合計 16 MiB。Command、
超過鎖定版 SocketIO DAT 單一事件實測範圍的 outcome，會拆成依序且經 identity 驗證的 24 KiB
區塊，重組完成後才提交公開結果。heartbeat 與 drain timer 使用 TouchDesigner
獨立的 `TDResources` 時間參考；dispatch 的 Command 直接在 SocketIO DAT callback 內執行，
也就是主執行緒的 frame 開頭，所有 TouchDesigner object 存取仍只在主執行緒。Extension
初始化使用官方 SocketIO Reset 參數，連線後清除暫存 auth DAT。Power Off 模式不受支援。

<!-- doc-section: offline-upgrade -->

## 升級專案內嵌 Agent

`td-agent upgrade-project` 是獨立於 runtime Protocol 的固定離線升級入口。
它把 `src/td_cli/agent_upgrade.py` 記錄的核可 canonical Agent（0.3.1 到 1.0.0）換成本版
Agent。這些 Agent 鎖定 TouchDesigner 2025.32050，所以接受最後由該 build 儲存的專案；升級後
的專案以鎖定版開啟。相同 Agent 僅驗證、不改檔，不代表任意歷史或未來版本都受支援。
先儲存作品並關閉**所有 TouchDesigner 程序**；命令會拒絕仍有程序的情況，
不會自動關閉它們。使用新版 CLI 套件及其可信 artifact／manifest：

```powershell
$bundle = "$env:LOCALAPPDATA/Programs/touchdesigner-cli/current"
$project = (Resolve-Path ./MyProject.toe).Path
$sha = (Get-FileHash $project -Algorithm SHA256).Hash.ToLower()
& "$bundle/td-agent.exe" upgrade-project $project --artifact "$bundle/td-agent.tox" --manifest "$bundle/manifest.json" --tools-dir "C:/Program Files/Derivative/TouchDesigner/bin" --expected-sha256 $sha --timeout 90
```

命令只在暫存副本使用鎖定版本的官方工具，辨識既有 Agent、驗證其餘作品
檔案不變，建立唯一且驗證過的備份，再原子替換原檔。未知或改過的 Agent、
多重匹配、外部連結、不支援的 build、輸入變更及 round-trip 失敗均拒絕。
停用的 external-TOX 路徑作為無作用的中繼資料保留。
整個操作期間需獨占已關閉的專案；替換前失敗保留原檔，備份留供檢查。

先啟動升級後的 daemon，再開啟專案並重新查詢 Instance selector。
協議拒絕會停用連線直到下次 Agent 初始化，不重試不相容協議。
歷史 0.3.1 工具沒有此入口，首次遷移應呼叫新版 `td-agent`。
後續版本維持命令入口，明確擴充已驗證的遷移範圍。

<!-- doc-section: operator-control -->

## 基本 Operator 控制

有多個 Instance 時務必使用明確 Selector。Protocol 提供 catalog 內建 Operator 建立、檢查、
Parameter 設定與同 family 配線：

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

配線要求兩端 connector 的 family 相同。COMP 的一般 connector 採用其內部 In／Out Operator 的
family，所以 TOP 可以接進輸入為 In TOP 的元件，元件的 Out TOP 輸出也可以接到 TOP。COMP 對
COMP 也依同一規則：Out TOP connector 不能接 In CHOP connector，沒有 In／Out Operator 的 COMP
connector 以 `operator_family_mismatch` 拒絕（0.10 之前兩端都是 COMP 時一律接受）。

`parameters list` 描述每個 Parameter，可用選項縮小範圍：`--include-values` 以 `parameters get`
的形狀附上每個值（`mode`、`value`、`value_type`、`source`、`unsupported_reason`；讀不到的值回報
`value_type: "unknown"` 與 `unsupported_reason: "value_unavailable"`）；`--non-default-only` 只列
TouchDesigner 不視為預設值的 Parameter（隱含附上值）；`--names a,b` 只列指定的 Parameter（名稱不存在
時回 `parameter_not_found`）；`--no-menu-options` 讓 `menu_names` 與 `menu_labels` 回報為 `null`，並回傳 `include_menu_options: false`。結果
仍有上限，超過時回 `result_too_large`，不會截斷：

```powershell
td --json --instance <selector> parameters list /project1/select1 --non-default-only --no-menu-options
td --json --instance <selector> parameters list /project1/select1 --names channames,renamefrom --include-values
```

`project snapshot` 以廣度優先列出子樹的 `path`、`type`、`depth`（`--max-depth` 最多 8、
`--max-operators` 最多 1000），子樹較大時回 `result_too_large`。加上 `--paginate` 則回傳一頁並附
`next_cursor`；以相同 root 與 `--max-depth` 把它傳給 `--cursor`，直到 `next_cursor` 為 `null`（每個 snapshot 都會回報，完整結果為 `null`）。
TouchDesigner 沒有網路修改計數，所以各頁不是同一時間點的一致結果：cursor 指向的下一個 Operator
被移動或刪除時回 `snapshot_cursor_stale`（請重新開始），其他分頁之間的修改則不會被偵測。
`--include-connections` 為每個 Operator 附上輸出 `connections`（`target_path`、`output_index`、
`input_index`）。Parameter 值請用 `parameters list --non-default-only`：

```powershell
td --json --instance <selector> project snapshot /project1 --paginate --include-connections
td --json --instance <selector> project snapshot /project1 --cursor <next_cursor> --include-connections
```

`ops.inspect` 是 CHOP、DAT、TOP、SOP、POP、MAT、COMP 的被動有界讀取。它不下載 pixels、geometry、
POP buffers、DAT content 或 Python objects，也不主動 cook。可變長度資料受 `--max-items`
限制（預設 100、最高 1000），溢位會失敗而不截斷。COMP 的 `details` 摘要其介面：`child_count`
（直屬子節點數，清單請用 `ops children`）、`inputs`／`outputs` 以 `{index, operator, family}` 指出每個
一般 connector 背後的 In／Out Operator、`hierarchy_inputs`／`hierarchy_outputs` 數量，以及只列參數名稱的
`custom_pages`（`{name, parameters}`）。connector、page 與參數名稱合計受 `--max-items` 限制。比本 Release
舊的 Agent 會以 `operator_family_unsupported` 拒絕 COMP。

以 `ops state set /project1/geo/shape --display --render` 啟用 SOP 幾何旗標，`--no-display` 與 `--no-render` 關閉。`ops state get` 可讀回兩者。Display 選擇檢視內容，Render 選擇算圖幾何；仍須設定 Geometry COMP 與 Render TOP。這些旗標本身不會停止 cook 或釋放記憶體。

<!-- doc-section: parameter-control -->

## Parameter 控制

Parameter inspection 依 style 區分 boolean、integer、number、string、menu、單一 OP、最多 256
條路徑的 Multi-OP、Pulse、Sequence header 與不透明 Python value。Python value 只會回報不支援，
不會序列化。disabled、read-only、hidden／obsolete、型別不符及被 TouchDesigner clamp 的寫入都不會
回報成功。

```powershell
td --json --instance <selector> parameters get /project1/source colorr
td --json --instance <selector> parameters set /project1/target Targetop --operator /project1/source
td --json --instance <selector> parameters set /project1/target Targets --operators-json '["/project1/a","/project1/b"]'
td --json --instance <selector> parameters set /project1/target Gain --bind-source-operator /project1/source --bind-parameter Gain
td --json --instance <selector> parameters sequence-get /project1/target Items
td --json --instance <selector> parameters sequence-replace /project1/target Items --blocks-json '[{"name":"first","parameters":[{"parameter":"value","mode":"constant","value":1.5}]}]'
```

Bind source 只由型別化 Operator／Parameter identity 產生。Export 只接受已存在的 CHOP
Operator／channel identity。Sequence replacement 最多 128 blocks、每 block 256 Parameters；失敗時會
復原並驗證完整的 block 數量、順序、名稱、mode、value 與 source。

Sequence 讀取會將每個實際 Parameter 列出一次，包括 Constant CHOP 的 name/value 複合群組；替換時沿用此有序形狀。

使用 `parameters page-create` 在 COMP 建立新的原生自訂參數頁。每頁支援 1–32 個純量 `float`、`toggle` 或 `menu` 控制。名稱以大寫 ASCII 字母開頭，後接小寫字母或數字（最多 32 字元）。浮點控制需有限的最小值、最大值與預設值，並啟用硬性範圍限制；選單需 1–256 個唯一名稱與對應標籤。已存在的頁面或參數名稱會被拒絕，不覆蓋。結果回傳驗證過的描述與值，後續以 `parameters list/get/set` 檢查與修改。建立失敗只移除本次新頁面；回復失敗或結果未知時，須先查詢再執行下一次修改。

ASCII 跳脫後的輸入 JSON，加上每個參數一份序列化目標路徑，合計限 16,384 bytes，以保留結果描述所需空間。

```powershell
td --json --instance <selector> parameters page-create --input-file controls.json
td --json --instance <selector> parameters list /project1/controls
```

```json
{"operator_path":"/project1/controls","page":"Controls","parameters":[{"name":"Gyrox","label":"Gyro X","kind":"float","default":0,"minimum":-1,"maximum":1},{"name":"Manual","label":"Manual","kind":"toggle","default":true},{"name":"Source","label":"Source","kind":"menu","default":"manual","menu_names":["manual","device"],"menu_labels":["Manual","Device"]}]}
```

使用 `parameters menu-set`（Command `parameters.menu.set`）替換既有自訂 `Menu` 參數的選項。輸入 1–256 個唯一且非空的名稱、等量的非空標籤（每項最多 128 字元；`len(json.dumps(names + labels, ensure_ascii=True))` 不得超過 65,536，所以引號、分隔符與跳脫都計入，非 ASCII 字元每個算 6 bytes，基本多文種平面以外的字元算 12 bytes），以及必填的 `--preserve`：`index` 保留目前選取的位置，`name` 保留目前選取的名稱。選單 default 依同一規則對應；原本就不對應任何選項的 default 保持不變。從未指定過的 default 會回報第一個選項；規則需要移動它時會明確寫入，而 TouchDesigner 無法把它還原成未指定，所以只要已經嘗試寫入它（包括寫入 default 本身被拒絕，因為 TouchDesigner 可能已套用），之後的失敗即使讀回與原本相同，也回報 `parameter_rollback_failed`。只接受自訂、constant mode、選項不由 `menuSource` 產生的 `Menu` 參數；內建、`menuSource` 與 expression／export／bind 參數回傳 `parameter_menu_not_writable`，其他樣式（含 StrMenu）回傳 `parameter_type_unsupported`，目前值或 default 無法依規則對應時回傳 `parameter_value_invalid`，以上都在修改前拒絕。結果回傳新的名稱與標籤，以及修改前後的值、索引與 default。被拒絕的寫入會復原並驗證（`parameter_write_rejected`）；`parameter_rollback_failed` 或 `parameter_outcome_unknown` 須先查詢再執行下一次修改。此 Command 屬於 mutation，可放入 `commands execute` 計畫，不可放入 `batch execute`。選單較大時請用 `--input-file`，過長的 `--names-json`／`--labels-json` 可能超過 Windows 命令列長度上限。`parameters list` 會回傳每個 menu 的全部選項，所以一個 Operator 若有數個接近預算的 menu，結果可能超過上限；這個讀取會以 `result_too_large` 失敗且不改變任何狀態。`parameters list --no-menu-options` 仍可列出描述，`parameters get` 可讀取單一值。

```powershell
td --json --instance <selector> parameters menu-set /project1/controls Source --names-json '["manual","device","replay"]' --labels-json '["Manual","Device","Replay"]' --preserve index
td --json --instance <selector> parameters menu-set --input-file source-menu.json
```

```json
{"operator_path":"/project1/controls","parameter":"Source","preserve":"index","menu_names":["manual","device","replay"],"menu_labels":["Manual","Device","Replay"],"before":{"value":"device","index":1,"default":"manual"},"after":{"value":"device","index":1,"default":"manual"}}
```

<!-- doc-section: regular-connections -->

## Regular Connection

變更 graph 前先檢查所有 input／output connector；inventory 有界，溢位會失敗：

```powershell
td --json --instance <selector> ops connections /project1/source --max-connections 256
```

Connect 預設拒絕已占用 input，只有明確 `--replace` 才可替換；disconnect 必須指定精確
source/output 與 target/input。

<!-- doc-section: hierarchy-connections -->

## COMP Hierarchy Connection

Hierarchy Connection 是 Object COMP 或 Panel COMP 的上到下 parent／child connector，與 Regular
Connection 不同，也不能跨 hierarchy kind。Connect 會在 mutation 前拒絕跨 kind、非 COMP、cycle、
缺少或已占用 endpoint；`--replace` 會保存並在失敗時復原原連線。

```powershell
td --json --instance <selector> ops hierarchy connections /project1/geo1 --max-connections 256
td --json --instance <selector> ops hierarchy connect /project1/geo1 /project1/geo2
td --json --instance <selector> ops hierarchy disconnect /project1/geo1 /project1/geo2
```

root、Agent Component 及其 ancestors／descendants 都受保護。Hierarchy 讀取可批次；mutation 不可批次。

<!-- doc-section: structural-mutations -->

## 結構 mutation

Create、rename、copy、move、destroy 使用精確 path／name，拒絕 root、Agent tree、自動命名、collision
與超大 subtree。Destroy 非空或有連線的 Operator 需要明確 opt-in。Move 是已驗證的
copy-then-destroy，會改變 Operator identity。

```powershell
td --json --instance <selector> ops copy /project1/source /project1/group copied
td --json --instance <selector> ops move /project1/source /project1/group moved --allow-connected
td --json --instance <selector> ops destroy /project1/group/moved --recursive --allow-connected
```

三種操作預設最多影響 256 Operators（最高 1000）。Copy／move 會驗證精確結果，並在失敗時移除
新 copy；無法證明最終狀態時回傳獨立 rollback／uncertain-outcome error。

更大的子樹（例如以 `ops tox import --inventory summary` 安裝的元件）在 destroy、copy、move 時需加
`--inventory summary`（`--max-operators` 最高 10000）。結果改為 `operator_count`、`type_counts` 與
`inventory_sha256`（`{path, op_type}` 各列依 `path` 排序後，以 canonical JSON（排序 key、無空白、ASCII）
計算的 SHA-256；path 相對於被刪除 Operator 或新 copy 的 parent）。只列出跨越子樹邊界的連線：destroy 的
`detached_connections` 不含子樹內部的連線。邊界連線超過 512 條時，在任何修改之前回
`result_too_large`。各 Command 需要 Agent 宣告 `ops.destroy:inventory_summary`、
`ops.copy:inventory_summary` 或 `ops.move:inventory_summary`：

```powershell
td --json --instance <selector> ops destroy /project1/projection/kantanMapper --recursive --allow-connected --inventory summary --max-operators 5000
```

<!-- doc-section: trusted-tox-import -->

## Trusted TOX Import

Trusted TOX Import 只接受 allowlist root 下既存的 absolute local `.tox`，且呼叫者必須傳
`--trusted`。TOX 是可執行 TouchDesigner 內容；td-cli 不會 sandbox，也不能復原 filesystem、network、
process 或其他 graph 外副作用。

```powershell
td --json --instance <selector> ops tox import /project1/imports C:\approved\asset.tox C:\approved asset --trusted
```

它會限制並驗證目的 Operator graph，拒絕 external TOX linkage 與 VFS，也不儲存專案。Replace
先建立、獨立還原並比對 in-memory backup，再移除原目的。失敗時復原並驗證；cleanup、identity 或
rollback 無法證明時回傳明確 uncertain outcome。檔案預設上限 64 MiB，inventory 預設 256、最高
1000 Operators，所有上限都以失敗而非截斷處理。

External TOX linkage 指 COMP 的 `externaltox` 或 `subcompname` 非空、由 expression／export／bind
驅動，或留有 expression／bind 來源；這些都可能在之後載入其他檔案。`enableexternaltox` 單獨為 on
是 TouchDesigner 的預設值，沒有路徑時不起作用，因此接受；匯入不會清除或改寫任何參數。Linkage 與
VFS 檢查涵蓋整個載入的 TOX，包括 `--root-child` 捨棄的外層。`tox_verification_failed` 的
`details.check` 指出失敗的檢查（`operator_limit`、`operator_type`、`operator_name`、
`external_tox`、`vfs`、`load_shape`、`root_child` 或 `inspection`），`details.subject` 指出檢查對象：
`source`（TOX 本身；`relative_path` 相對於載入的 root，`.` 為 root）、`destination`（`--replace` 的既有
目的地）或 `installed`（剛安裝的副本）。視情況另附 `op_type`、出問題的 `parameter` 與其 `mode`，或
`limit`。不回傳參數值或 expression 內容。

官方 Palette TOX 把元件與 `icon` Operator 包在一起。`--root-child NAME` 只安裝載入 root 底下同名
的直屬 COMP，與 Palette 拖曳相同。`--max-operators` 限制整個載入的 TOX，包括 `--root-child` 捨棄的
外層與兄弟節點（kantanMapper 為 4080，安裝後的元件為 4077），`operator_limit` 回報的就是這個上限。
超過 1000 個 Operator 的元件需要 `--inventory summary`（最高
10000），結果以 `type_counts` 與 `inventory_sha256` 取代完整 `inventory`。後者是 `full` 會回傳的
各列（`relative_path`、`name`、`op_type`、`family`，依 `relative_path` 排序，root 名稱為目標名稱）
以 canonical JSON（排序 key、無空白、ASCII）計算的 SHA-256。匯入仍以完整 inventory 驗證。只有當
Instance 的 Agent 宣告 `ops.tox.import:root_child` 或 `ops.tox.import:inventory_summary` 時，Daemon
才接受對應選項；否則在派送前回傳 `command_unsupported`，排隊中的 Request 遇到 Agent 重連後不再宣告
該 capability 時也一樣：

```powershell
$palette = "C:\Program Files\Derivative\TouchDesigner\Samples\Palette"
td --json --instance <selector> ops tox import /project1/projection "$palette\Mapping\kantanMapper.tox" $palette kantanMapper --trusted --root-child kantanMapper --inventory summary --max-operators 5000
```

一次匯入會多次實例化 TOX 內容：先載入暫存區，再把驗證過的元件複製到目的地（`--replace` 另外會還原
舊目的地的備份）。因此 callback 可能執行多次。會讀寫檔案的元件（例如 kantanMapper 在專案資料夾的
`Project` 檔）可能重複這些副作用，td-cli 不會回滾。

<!-- doc-section: operator-state -->

## Common Operator state

Common state 的讀取與 atomic partial update 涵蓋 node position／size、RGB color、comment、Bypass、
Lock、Viewer 與 Expose。每個欄位都會 read back；clamp 或拒絕會 rollback 整個 patch。

```powershell
td --json --instance <selector> ops state get /project1/source
td --json --instance <selector> ops state set /project1/source --node-x -100 --node-width 140 --color 0.1 0.2 0.3 --comment "source" --bypass --no-expose
```

Comment 最多 4096 字元，座標 -32768 到 32767，正尺寸最高 32767，RGB 是 0 到 1 的 finite number。
Family-specific Display／Render／Allow Cooking、selection、current viewer、storage、任意 attribute 與
Python object 不在此介面內。

<!-- doc-section: dat-content -->

## Text／Table DAT content

Text 讀取與完整替換保留 Unicode 和空字串。Table 讀取回傳總尺寸與明確 rectangular window；replace
設定完整 table，patch 只更新既有範圍而不 resize。

```powershell
td --json --instance <selector> dat text get /project1/notes
td --json --instance <selector> dat text set /project1/notes "繁體內容"
td --json --instance <selector> dat table get /project1/grid --row-offset 0 --column-offset 0 --row-count 16 --column-count 16
td --json --instance <selector> dat table replace /project1/grid '[["name","value"],["alpha",""]]'
td --json --instance <selector> dat table patch /project1/grid '[["updated"]]' --row-offset 1 --column-offset 1
```

文字讀取接受內容為文字（`isText`）的任何 DAT，包括 Execute 系列與 Script DAT 的 callback，並回報其 `op_type`；文字寫入限 `textDAT`，表格寫入限 `tableDAT`；有界表格讀取接受 `isTable` 為真的 DAT，包含用於讀取實際 CHOP 輸出值的 CHOP to DAT。讀取遵循一般相依 cook，不強制 cook。外部 File／Sync File、protected path、非 rectangular／非 string
cell 及越界 patch 都會被拒絕。Content 上限 32 KiB UTF-8、256 rows、256 columns、4096 cells、每
cell 16 KiB。較大的文字可用 `dat text get --offset N`（UTF-8 byte）分段讀取：每次最多回傳 `--max-bytes`
bytes 的完整字元，並附 `offset`、`next_offset`（讀到結尾時為 `null`）、`total_utf8_bytes`，以及整份內容的
`text_sha256`；分段之間內容被修改時 sha256 會改變。offset 落在字元中間時回 `invalid_arguments`。Mutation 會 read back 完整內容與尺寸，失敗時復原整份 DAT。這些 Command 不執行
DAT、不 import module、不 evaluate content，也不接受 filesystem path。

CHOP channel 值可直接讀取，不需暫時建立 CHOP to DAT：

```powershell
td --json --instance <selector> chop values get /project1/noise1 --channels tx,ty
td --json --instance <selector> chop values get /project1/noise1 --sample-offset 0 --sample-count 64
```

未指定 sample 範圍時回傳每個 channel 的目前值與目前 `frame`；指定 `--sample-offset` 與
`--sample-count`（兩者須一起提供）時，每個 channel 回傳該範圍的 samples，並附 `sample_rate` 與
`total_samples`。`channels` 依序列出回傳的 channel。`--channels` 以完整名稱選取 channel，名稱不存在時回 `chop_channel_not_found`。NaN
與無限值以 `null` 表示，並計入 `non_finite_count`。每次最多回傳 4096 個值，超過時回
`result_too_large`，不會截斷。

<!-- doc-section: python-execute -->

## 在 Instance 內執行 Python

`python execute` 在 TouchDesigner Instance 內執行 Python 原始碼，效果如同 Textport：

```powershell
td --json --instance <selector> python execute --code "[c.name for c in op('/project1').children]"
td --json --instance <selector> python execute --file .\inspect.py
Get-Content .\inspect.py -Raw | td --json --instance <selector> python execute --file -
```

Agent 在 dispatch callback 內、主執行緒上執行原始碼，上限為 32 KiB UTF-8。每次執行都從全新的
globals 開始：`td` 模組的名稱、`td` 本身、`op`、`project`、`app`，以及代表根 COMP `/` 的
`me`；執行之間不保留任何狀態。結果包含擷取的 `stdout` 與 `stderr`。最後一個敘述是運算式時，
JSON 能表示的值放在 `value`、`value_type` 為 `json`，否則放在 `value_repr`、`value_type` 為
`repr`；沒有運算式時 `value_type` 為 `none`。這些文字各自在 JSON 跳脫後 32 KiB 截斷，並以
`stdout_truncated`、`stderr_truncated` 或 `value_truncated` 回報。

無法編譯的原始碼回報 `python_syntax_error`，附 `line` 與 `offset`，而且完全不執行。例外回報
`python_exception`，附 `exception_type`、`traceback` 與例外前寫出的輸出。不會 rollback：
例外前做的修改都會保留。不加 `--json` 時，`td` 先把 traceback 印到 stderr 再印錯誤碼。這個
Command 是 mutation，不會進入 `batch execute` 或 Frame Batch；逾時後請查詢 Request，不要
重送程式碼。執行期間它占用 TouchDesigner 主執行緒；超過 Daemon 的 8 秒 execution lease 會
被視為連線中斷，Request 會等待 Instance 回來，結果可能是 `unknown`。

有 typed Command 能完成工作時優先用它：它會驗證輸入、回報精確錯誤碼，失敗的 mutation 會
rollback。`python execute` 留給 typed Command 做不到的事。

<!-- doc-section: project-save -->
## 保存目前專案

`project.save` 只保存目前已存在的本機 `.toe`。先以 `project metadata` 確認
路徑、排除其他寫入者，再取得磁碟檔案摘要：

```powershell
$projectPath = 'E:\artwork\Artwork.toe'
$digest = (Get-FileHash -LiteralPath $projectPath -Algorithm SHA256).Hash.ToLowerInvariant()
td --json --instance <selector> project save $projectPath --expected-sha256 $digest
```

路徑與 SHA-256 必須在執行前相符；這不是跨程序的原子鎖。檔案上限 64 MiB，
拒絕連結／reparse 路徑。成功結果包含實際磁碟路徑、位元組數及 SHA-256。
不另存新檔名，也不保存外部 TOX。保存後無法確認結果時回報
`project_save_outcome_unknown`；先查 retained Request 與磁碟，不自動重做。

Protocol v4 在 SocketIO 邊界以 JSON 文字保留 Command 的布林、整數及 null 型別。
CLI、Daemon 與專案內嵌 Agent 必須一起升級；v2/v3 雙向拒絕註冊。
可編輯的 `StrMenu`（例如 Select CHOP 的 `channames`）接受任意字串，
一般 `Menu` 仍只接受列出的選項名稱。

<!-- doc-section: operator-catalog -->

## 鎖定版 Operator catalog

鎖定版 TouchDesigner build 的 catalog 為七個 family 的每個 built-in type 分類：預設支援；
conditional，即具副作用或依賴環境、需要 `ops create --allow-conditional` 的 type；或不支援，
直到能證明並以 typed adapter 實作其非預設建立條件。`td ops types` 可離線列出。Custom、第三方及
其他 build 的 type 不在此 inventory，會以 unknown 拒絕。機器可讀細節與失敗證據位於
[`agent/operator-catalog.json`](agent/operator-catalog.json)，鎖定版改變時由 probe 重新產生。

每個新 TouchDesigner build 都必須重新 probe，並依 supported／conditional／unsupported／unknown
流程審查。建立與 rename 拒絕 collision；mutation 不得進入 `batch.execute`，batch 僅供有界、
read-only Command 使用。

## 順序執行多個 Command

`td --json --instance <selector> --timeout 120 commands execute --input-file plan.json`
接受 `{"commands":[{"name":"ops.get","input":{"operator_path":"/project1"}}]}`。
沿用現行 typed Command payload，最多 256 項查詢或 mutation、1 MiB 輸入；
Daemon 先驗證整份計畫，通過後才提交 Request。單一 CLI 程序依序提交各自獨立的 Request，首個
非成功結果即停止；不具原子性，已完成的修改會保留。timeout 限制整輪執行。
固定輸出 JSONL：提交前先記錄從零起算的 index 與 Request ID，再記錄完整
終態 snapshot。請保存輸出；中斷或 outcome unknown 後先查詢已記錄的 Request，
不要盲目重跑整份計畫。不接受巢狀 `batch.execute`。

加上 `--frame-batch` 時，可共用一個 TouchDesigner frame 的連續 Command（快速讀取與有界
mutation；掃描、匯出、可信匯入、`batch.execute` 與 `plan.execute` 不會放進去）合成一個 `plan.execute` Request，稱為 Frame
Batch：最多 256 個 Command，Command 的精簡 JSON（非 ASCII 跳脫）合計最多 65,536 bytes。
Agent 在同一個 dispatch callback 內依序執行，遇到第一個失敗就停，超過 8 ms 就在兩個
Command 之間停下；下一段從第一個沒執行的 Command 開始。其他 Command 照舊一個 Request
一個。JSONL：每個 Request 一行 `submitting`（`index` 是第一個 Command，Frame Batch 另有
`count`）；每個已執行的 Command 一行 `completed`，含 `index`、所屬 Frame Batch 的
`request_id` 與 `result`；最後是 `stopped` 或 `finished`。整段 Frame Batch 為 `unknown`
時，`stopped` 指向該段第一個 Command，段內任何 Command 都可能已執行。需要提供 `plan.execute`
能力的 Agent，Agent 較舊時 Daemon 以 `command_unsupported` 拒絕。不加此選項時輸出不變。

0.11.0 離線升級除既有來源（含 0.7.0、0.7.1、0.8.0、0.9.0）外，新增精確 canonical 0.10.0 Agent 白名單，保留 Connectionstate 定義。Agent 讀取介面新增：`batch execute` 逐項結果、Instance 的 `project`、`ops inspect` 的 COMP 介面摘要、Execute 系列與 byte offset 的 `dat text get`、`chop values get`、`parameters list` 的值與篩選選項、可分頁的 `project snapshot`，以及 `ops destroy`／`copy`／`move` 的 `--inventory summary`。`td` 改以 onedir 發佈，啟動約 0.4 秒。新選項需要 0.11.0 Agent；內嵌較舊 Agent 時，CLI 與 Daemon 會以 `command_unsupported` 拒絕。

1.0.0 是破壞性版本，全面縮短 Command 延遲。`td` 換成 Rust 寫的單一原生 `td.exe`：Daemon 已在執行時，`td --version` 與 `td --json instances list` 從約 1.5 秒降到約 10 ms。版本目錄不再有 `td-runtime\`，解除安裝會移除殘留的這個資料夾；`td-daemon` 與 `td-agent` 以 onedir 發佈，附 `td-daemon-runtime\` 與 `td-agent-runtime\`。`td` 等待 Request 改用長輪詢。Protocol v4 讓 Agent 在收到 Command 的 callback 內登記並執行，60 fps 下一次 TouchDesigner 往返從約 62 ms 降到約一個 frame（17 ms）。`commands execute --frame-batch` 在一個 frame 內執行連續的 Command：256 個 `ops.create` 加 256 個 `parameters.set` 從約 10.8 秒降到約 2.5 秒。Command 與計畫欄位改由 Daemon 驗證，`invalid_arguments` 的細節不變。`td` 照原樣傳送參數：不再展開 `~`、`$VAR`、`%VAR%` 與萬用字元，`NaN` 這類非標準 JSON 會被拒絕。Request 快照不再出現 `accepted` 與 `running`。Daemon 只接受 v4 Agent，所以內嵌較舊 Agent 的專案都要執行 `td-agent upgrade-project`；升級白名單新增精確 canonical 0.11.0 Agent。
