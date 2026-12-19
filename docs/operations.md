# ISP 自主优化接入和运行

[Workflow 4.0 离线研究与策略演进](research-v4.md)支持源码干预、数值原型、交接核对、迁移复验和可恢复的双组资格评估。[打开研究工作台](studio/research-v4-studio.html#research)。

在仓库或解压后的工作流目录执行 CLI。项目清单和资产可以放在单独目录，资产路径相对于该清单解析。使用 macOS 或 Linux 和 Python 3.10+。本机评估器的依赖由所选项目决定。内置 MATF 和点核夹具需要 `clang++`，并按发行包的 `requirements.txt` 安装 Python 依赖。

## 建立本机项目

```sh
WORK="$PWD/.runs"
mkdir -p "$WORK"
python3 -m ispopt.workflow scaffold "$WORK/point-project"
PROJECT="$WORK/point-project/project.json"
```

`scaffold` 要求目标目录尚不存在，生成独立的清单、样本、适配器、简单面积工具、预写提案和接入清单。生成的是点核 smoke 夹具。准备真实探索时，替换原始实现、IQ、训练数据、开发数据、留出生成器、画质门槛和面积工具，补齐适配器读取的本地依赖，然后将 `intent` 改为 `exploration`。文件和适配器契约见 [工作流适配器](workflow-adapter.md)。

## 运行前确认

用点核的本机预写提案试用时，在同一终端配置下列命令。项目路径在生成 JSON 时作为普通参数传递，可包含空格。

```sh
export ISPOPT_PROVIDER_COMMAND="$(python3 -c 'import json,sys; print(json.dumps([sys.executable, sys.argv[1]]))' "$WORK/point-project/fake_provider.py")"
python3 -m ispopt.workflow doctor "$PROJECT" --provider local --format markdown
```

若计划使用严格隔离，在 `doctor` 和 `prepare` 都指定 `--isolation sandbox`。预检检查后端是否存在，准备阶段验证系统会实际施加隔离。见 [评估器隔离](isolation.md)。

真实模型可使用 `--provider openai-compatible`，通过运行环境提供 `ISPOPT_OPENAI_URL`、`ISPOPT_OPENAI_MODEL` 和 `ISPOPT_OPENAI_API_KEY`。URL 指向 chat completions 端点。模型配置和密钥由执行终端提供。

`doctor` 使用真实准备入口的清单、冻结和提供方检查。它只检查文件、当前解释器和静态配置，不请求模型、不启动编译或导入适配器。JSON 和 Markdown 中的文件以角色和 SHA-256 标识。

- **Blockers** 表示清单、资产、环境或显式选择的提供方当前无法通过静态检查。退出码为 2。
- **Warnings** 包括 smoke 意图和样本角色共享文件身份。MATF 可以使用同一生成器派生不同切分。文件身份相异时仍需独立核验样本划分。
- **Confirm before prepare or dispatch** 给出需要人工前置确认的数据边界、依赖声明和适配器信任。真实编译能力、基线与门槛在 `prepare` 中检查。提供方可达性和模型行为在发出提案请求时观察。

在运行前确认项目允许改动的范围、训练和开发的使用边界、隔离的验收留出、基线和画质规则、面积代理、槽位预算及向提供方发送的数据。对于 `trusted:` 适配器，只有在审阅其代码和依赖后才提供 `--trust-local-adapter`。

```sh
RUN="$WORK/point-run"
python3 -m ispopt.workflow prepare "$RUN" "$PROJECT" \
  --provider local --trust-local-adapter --format markdown
python3 -m ispopt.workflow auto "$RUN"
```

`prepare` 评估并冻结基线，生成任务卡供核对。执行 `auto` 后，候选、评测、锁定、留出验收和交付使用冻结规则推进。点核命令使用固定提案和合成样本。

## 观察与恢复

```sh
python3 -m ispopt.workflow inspect "$RUN" --format markdown
python3 -m ispopt.workflow inspect "$RUN"
```

`inspect` 返回已保存的全局和分组进度，包括已占用槽位、当前轮次、提供方尝试、锁定、验收、保留结果和恢复方式。保存的 `dispatch_recorded` 只证明请求进入派发阶段。它无法判断网络请求当前是否仍在运行。查看进度时可以让 `auto` 继续运行。若账本恰在更新且未能取得一致快照，命令返回 `snapshot_changing`，可直接再读。

- `auto_after_current_writer_exits` 表示原进程退出后，可在相同冻结配置下重新执行 `python3 -m ispopt.workflow auto "$RUN"`。已缓存的提案及写入的槽位会由原流程接续。
- `restore_frozen_configuration_then_auto` 表示先恢复准备时的工具链、提供方选择和命令配置。文档或账本中的阻断码是排查线索。
- `review_delivery_conflict_then_auto` 表示先确认预期的兄弟交付目录，避免覆盖已有内容。
- `retry_budget_spent` 或 `review_ledger_integrity` 表示需要处理传输预算或账本完整性问题。保留现有账本以供排查；若需要新预算或更换冻结配置，先确认新项目配置，再选择新的运行目录。
- 对手工运行，恢复提示对应 `resume`、`tell`、`ask`、`run`、`lock`、`audit` 或 `export`。使用各子命令的 `--help` 查看参数。

交付后打开 `"${RUN}-delivery/studio.html"`，再校验交付文件和已记录的验收证据。

```sh
python3 -m ispopt.workflow verify "${RUN}-delivery" --format markdown
python3 -m ispopt.workflow replay "$RUN" --format markdown
```

多组账本为 `replay` 加上 `--group`，例如 `--group system-01`。
