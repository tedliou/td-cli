# td-cli

一律使用正體中文與使用者溝通。

## 開發流程

用 [whetstone](https://github.com/tedliou/whetstone) 開發：`/align` → `/specify` → `/implement` → `/deliver`。spec 是 draft PR，不開 issue；用語在 `GLOSSARY.md`，架構決策在 `docs/adr/`。

- 一份 spec 一條分支、一個 PR，目標是 `main`，squash merge，PR 標題用 Conventional Commits。
- `main` 只能經 PR 改動，必要檢查是 CI 的 `ci` job 與審核閘門 `gate / gate`（Whetstone 的 `docs/gate.md`）。閘門核准後由 auto-merge 合併，session 只把 PR 標成 ready，不自己合併。
- 發版流程在 `docs/release-operations.md`。只有使用者要求發版時才改版號。
- 完整檢查的指令在 `CONTRIBUTING.md`。

## Runtime reliability

- 外部命令須有總逾時；輪詢須有截止時間，單次等待不超過 60 秒。逾時後查既有 Request outcome，不自動重送 mutation。
- 發版時維持 `td-agent upgrade-project` 的固定離線入口，依實際來源版本擴充明確 migration 白名單與冷啟／同版驗證；不得宣稱未驗證的任意跨版支援，也不得以一般 Command transport fallback 代替升級。

變更 Protocol、Daemon transport、RequestLifecycle、RequestStore、Agent callback／scheduler、
Socket.IO integration 或 TouchDesigner 實機驗收時，先讀取並遵循
`.claude/skills/td-runtime-reliability/SKILL.md`。

## TouchDesigner 實機

只支援 `agent/manifest.json` 的 `locked_touchdesigner_version` 這一版 TouchDesigner，舊版不維護。需要 TouchDesigner 的步驟（建置 `td-agent.tox`、重建 operator catalog、實機驗收）在作者的 Windows 電腦上做，雲端 session 只改程式與文件。改了 `agent/manifest.json` 或它列出的來源（含版本號），就要在作者電腦重建並提交 `agent/artifact/td-agent.tox` 與它的 build manifest，否則 CI 的 `agent-artifact` job 失敗。
