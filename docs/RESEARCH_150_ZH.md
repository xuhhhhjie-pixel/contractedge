# 研究组 150 案统一配置

`research150-v1` 是一份供新实验明确选用的研究组配置。[总表](research/RESEARCH_150.v1.json)给出完整的 150 案、75 个原单元和种子，选项只由公开路由与既有登记决定。每案只安排一个研究组槽位。总表不读取历史分数，不包含补丁、答案、执行授权或评分载荷。

## 本轮选什么

| 范围 | 固定设置 | 作用 |
| --- | --- | --- |
| 全部 150 案 | `baseline-rerun-v3-20261216` 及 `mode=research` | 与协作者配对版共用模型、预算、程序运行环境和计费口径。独立生成 M1，调用计入本案 |
| 全部 150 案 | `investigation-window-v3`、`public-feedback-v3` | 保留引文交接、按需检索、只读调查、literal-C 编辑和候选绑定的反馈。公开检查的范围以实际登记为准 |
| R1 的 30 案 | `post-edit-helm-inspection-v2` | 首次符合条件的修改后，对照两份公开输入与实际渲染结果。反馈仅覆盖受检快照 |
| 36 案公开桥接 | `public-dependency-locator-v1` | 31 案直接登记、5 案使用发布工具重建的公开环境。仅在已挂载合规归档时展示路径 |
| 上述 36 案中的 9 案 | `post-edit-public-validation-v1` | 既有 7 项扩展登记加 Prometheus 17807、External Secrets 6933。保留原有的编辑、时间、资源和引用门槛 |
| 其余 84 案 | 沿用该案已有公开路径 | 72 案为编译，11 案为专用公开入口，1 案保留 Kustomize 5940 的本地检查。构建通过不代表行为通过 |

9 案已经计入 36 案。公开检查实际是否启动、反馈是否送达、受检版本是否覆盖终版均需逐案记录。自动检查仍受资格和预算约束，显式 `ce-public` 保留。只有独立评分可以产生正式 PASS。

选择依据来自开发观察。部分任务在同一调查配置重复运行时也能由失败变为通过。Helm V2 有小范围正向对照，适合按已登记路由统一验证。新增的 V7/V8 调查恢复、字段观察、矩阵摘要及 Helm V3/V4 继续提供独立的实验开关。本计划也不启用旧提醒、路径提示实验或 Kubebuilder 专用对照。旧配置、已授权运行和普通组都不会自动切到本计划。

## 模块分工

一次研究组修复从公开任务和有缺陷的代码开始。模型在同一个 Live 会话中查资料、改代码、查看运行结果，自己决定下一步。M0 和 M7 负责两组共用的执行环境与交付，M1 至 M6 描述研究组增加或扩展的工作。编号表示分工，单案可以多次调查和编辑，也可能没有适用的行为检查。

```mermaid
flowchart TD
    A["M0 核对版本、环境与预算"] --> B["M1 提取要改变和应保留的行为"]
    B --> C["M2 查代码与公开依赖"]
    C --> D["M3 对当前版本执行修改"]
    B --> E["M4 按任务证据选择可用检查"]
    E --> F["M5 执行适用的公开检查"]
    D -->|候选变化且满足条件| F
    D -->|编辑被拒或依据不足| C
    F --> G["M6 返回覆盖范围、诊断与受检版本"]
    G -->|还需证据| C
    G -->|修正后再查| D
    G -->|提交或达到上限| H["M7 停写、封存、干净重放"]
    C -->|未编辑即结束| H
    D -->|无适用检查且结束| H
    H -->|交付和评分条件满足| I["独立评分器核对最终行为"]
```

| 模块 | 具体工作 | 复核时应查看什么 |
| --- | --- | --- |
| [M0 环境与身份](../system/release/live.py) | 核对任务、初始源码、镜像、依赖、预算和评分材料身份，建立隔离工作区。主机上的独立评分材料不进入模型工作区 | 案例编号、冻结版本、选案种子、初始请求和资源准入。共同条件须逐项匹配 |
| [M1 需求提取](../system/src/contractedge/graph_repair/harness/research_fusion.py) | 用第一条模型请求整理需要改变的行为、应保留的行为和待确认项。程序核对引用位置，把可追溯内容交给修复会话 | `m1_handoff.json` 及后续请求正文。引文可定位只证明有出处，仍需检查理解是否准确 |
| [M2 证据检索](../system/src/contractedge/retrieval/live_source.py) | 通过 `ce-m2` 查仓库内声明、用法和原文。研究组也可通过只读 Bash 调查。V3 按容量分页，允许续读，对部分相同长输出去重，并提示剩余预算 | 是否在编辑前取得所用 API 的真实签名或目标模板。依赖归档另从登记的只读挂载读取。调查提示不能强制模型停止重复搜索 |
| [M3 受限编辑](../system/src/contractedge/execution/literal.py) | 模型通过 `ce-edit` 提出具体修改。系统按当前源码快照、可写路径和原文锚点校验，接受后更新候选，拒绝时给出理由 | 是否形成了实质变更、改了哪些文件、有无范围拒绝。修改成功仍须验证行为 |
| [M4 选择检查](../system/src/contractedge/graph_repair/harness/research_fusion.py) | 核对公开任务、场景登记和适用的 M1 引文条件，决定能验证哪些要求。缺依据时记录弃权，保留该案原有公开入口 | 区分已登记、被选中和实际启动。某项行为检查弃权时，编译、显式 `ce-public` 或单独登记的自动检查仍可能可用 |
| [M5 执行验证](../system/src/contractedge/graph_repair/harness/post_edit_public.py) | 在绑定到同一候选的环境中，按路由运行生产编译、Helm 渲染、公开场景或专用工具。区分编译错误、执行失败、内容差异和没有可靠观察 | 哪个版本实际跑了什么、是否有产物、覆盖了哪些输入。只有编译结果的任务，仍可能存在配置或输出行为错误 |
| [M6 反馈与复查](../system/src/contractedge/graph_repair/harness/public_feedback.py) | 把可用的错误位置、受检版本和观察范围送回修复会话。模型可继续查证、修改或复查。源码发生变化后，旧观察只描述旧版本 | 分开记录诊断落盘、进入实际请求、收到响应、相关修改，以及最新快照是否复查。自动次数用完后仍可显式复查 |
| [M7 封存与交付](../system/src/contractedge/graph_repair/harness/common_entry.py) | 结束写入、导出补丁，在干净的初始源码上重放，核对候选一致性与账本。通过相应条件后交给[独立评分入口](../system/release/score_admin.py) | 分别保留交付状态、评分次数、独立结果、费用和时长。未评分的行为保持未知，空补丁单列 |

### 一条需求怎样经过这些模块

以 Helm 服务账号为例。用户设置关闭令牌自动挂载时，生成的清单可能仍写着开启。M1 记录输入开关和预期行为，M2 找到参数与模板的使用位置，M3 修改渲染逻辑。M4 核实适用的检查范围。若有登记的双输入检查且满足启动条件，M5 运行同一份候选的两档渲染。M6 可以在证据充分时指出输入值与同名账号输出的差异，让模型决定是否继续修正。M7 封存最后提交的代码，独立评分器再判定最终行为。

这个示例说明检查路径。两档渲染成功只表示能生成清单。V2 对长日志中的有限字段附加输入观察，区分键缺失、空值和显式布尔值。实际集群中的运行效果超出这项检查的范围。详见 [Helm 检查规则](RESEARCH_HELM_INSPECTION_ZH.md)。

### 哪些优化随这份配置启用

- **调查和反馈**使用 V3。保留 [V7 恢复](RESEARCH_LIVE_RECOVERY_ZH.md)、[V8 恢复](RESEARCH_EVIDENCE_RECOVERY_ZH.md) 及其他实验入口用于单独验证。两条恢复策略没有进入本次统一配置。
- **自动验证**只配置给 30 个 R1 案例和 9 个已登记的公开场景。9 案为 CDK8s 327、KubeSpawner 451 和 654、KubeVela 7041、Prefect 7244、YTT 550 和 1000、External Secrets 6933、Prometheus 17807。其他任务可能有各自原有的检查。这里的次数上限只约束这项额外的自动启动。
- **触发条件**包括当前候选发生实质变更、至少余下 3 次模型请求、动作时间和资源足够。同一候选已有适用的显式结果可避免重复自动执行。每案最多自动启动一次，启动意图写入后不会补跑。未触发时应报告原因。
- **其他可选检查**包括[字段观察](RESEARCH_CROSSED_OBSERVATIONS_ZH.md)、[矩阵摘要](RESEARCH_MATRIX_SUMMARY_ZH.md)和[扩展 Helm 复查](RESEARCH_HELM_RECHECK_ZH.md)。这些功能随代码保留，本次没有选用。历史配置应配合各自原提交复核，不能把不同尝试中表现最好的补丁拼成新一轮结果。

### 历史机制如何保留

统一版沿用可核对的配对运行条件。对早期调查实验，保留对应实现和配置的固定来源，避免把互斥的提示策略同时打开。复查旧运行时仍以该次提交和冻结为准。

| 机制 | 保存位置与本轮处理 |
| --- | --- |
| 配对预算、M1 交接、M2 调查、M3 编辑 | [此前配对实现](https://github.com/xuhhhhjie-pixel/contractedge/tree/ac9939f021a8e0d4df50f164079a8259748f8a8d/system/src)与本轮 `system/src` 内容一致，按统一选案激活相应配置 |
| 早期调查干预 | [调查保护](https://github.com/xuhhhhjie-pixel/contractedge/tree/20d01ef933971aec24c8f168d915ff5b7e8c8ce0)、[V4](https://github.com/xuhhhhjie-pixel/contractedge/tree/808595f3fba7e326eb8e4359a505c9b9eae85d62)、[V5](https://github.com/xuhhhhjie-pixel/contractedge/tree/84e11f2ccaf932b6c575cf5b3f65d9a8442bba78)、[重复输出呈现](https://github.com/xuhhhhjie-pixel/contractedge/tree/5cc2db02c4c51cc6507e1dab7253e1eb59cc9e7f)、[请求差异提示](https://github.com/xuhhhhjie-pixel/contractedge/tree/166675004417547abee861aca39beed20cf601e0)保留在原实验提交，复现时不要直接把旧键写进新选案 |
| 公开证据、自动执行和复查 | 本分支保留[依赖说明和一次自动验证](../system/release/OPTIONAL_PUBLIC_VALIDATION_ZH.md)、[结构化回执](../system/release/PUBLIC_EXECUTION_RECEIPT.md)及上述后续检查。各案实际启用项以总表和冻结配置为准 |

## 核验和导出

在 Linux 上按[协作者说明](COLLABORATOR_SETUP_ZH.md)安装锁定环境并检出本次审查通过的提交。记录 `git rev-parse HEAD` 和 `system/release/VERSION.json` 的实现摘要。将 `PY` 设为锁定环境的 Python 绝对路径，`PLAN` 设为仓库外尚不存在的新目录。在仓库根目录执行以下命令。它们不启动模型或评分器。

```bash
sha256sum --quiet --strict -c system/release/SHA256SUMS
sha256sum --quiet --strict -c system/release/DEVELOP_SYSTEM_SHA256SUMS
export PYTHONPATH="$PWD/system/src:$PWD/system/release:$PWD/system/scripts:$PWD/system"
export CONTRACTEDGE_TOPOMEN_SOURCE="$PWD/system/vendor/topomen"
"$PY" -B system/release/research150.py --output "$PLAN"
"$PY" -B system/release/research150.py --check "$PLAN"
```

总表 SHA-256 为 `1c166f4d7865e106bf0a27c11c39c986900a920c60db93657cc9815188f2854d`。按发布三批各自拆分，保持单元内的顺序及原种子。每批前 12 份各含 2 个单元，最后一份含 1 个单元。共 39 份选案文件及一份 `PLAN.json`，每份 2 至 4 案，只有文件内的单元编号从 1 重新开始。请保持选案目录只读，另设输出目录。总表只用于复核，分批执行时不可再重复调度总表。

数据入口固定在 [a847516 的 benchmark 目录](https://github.com/xuhhhhjie-pixel/contractedge/tree/a8475166055df09f5ffbebd8548719d5143ea957/benchmark)。分别读取 `baseline100/batch-1.jsonl`、`baseline100/batch-2.jsonl` 和 `baseline-batch3/batch-3.jsonl`。可给上述校验命令加 `--benchmark "$DATA/benchmark"`，按文件摘要和原顺序重建总表。这里 `DATA` 指固定的数据仓库检出。不要用分类索引替换三批任务。5 个重建环境还须核对 [公开重建登记](../system/release/main140_rebuilt_public.json)。公开数据分发提交与 Live 内部记录的数据集身份是两个字段，保留各自的原值。

## 运行条件

- 250 次模型请求含 M1，累计上限 1,000 万 token，每案模型费用上限 ¥10。模型为 `deepseek-flash`，温度 0，关闭思考，输出上限 8,192 token，模型窗口 1,048,576 token，序列化上限 16 MiB。模型请求和普通 Shell 各限 300 秒。每案生成 3,600 秒，含 180 秒封存余量。方法容器 2 CPU、4 GiB。每案最多一次独立评分。研究组全量理论上限为 37,500 次模型请求、¥1,500 和 150 次独立评分。实际批准范围须单独核定。
- 评分端沿用配对版登记的适配器、镜像、时限和输入身份。新机器需要原有 118 案材料和 [32 案补包](https://github.com/xuhhhhjie-pixel/contractedge/tree/a8475166055df09f5ffbebd8548719d5143ea957/benchmark/live-score32)。该版补包工具限定系统检出，请用它认可的 [584490e](https://github.com/xuhhhhjie-pixel/contractedge/tree/584490e6260e0258ac11ddc1a88cac7453c224dc/system) 单独装配和绑定评分文件，再用当前系统复核。不要放宽工具的提交检查。Dapr 10220 需要便携评分包和匹配的 `dapr-gomod` 目录。评分资产放在模型工作区外。
- 40 个原先缺研究组资源表的案例，按各案已登记的任务、环境和评分身份单独登记。评分阶段空间和启动余量保持原值。Live 额外预留 2 GiB 和 60,000 个 inode，封存及评分后留存均增加 512 MiB 和 8,192 个 inode。另外，在 40 案的隔离固定响应测试中，保留候选和重放两份源码，按封存占用超过普通组基准的部分向上取整（256 MiB、8,192 个 inode），对其中 6 案同时补足两段留存预算。[实测下界与回归测试](../system/tests/test_research_150.py)只使用公开任务编号和占用统计。固定响应未运行真实修复或评分。启用自动验证的槽位另按原规则加计。数值是保守的准入预算，实测峰值须另采集。运行时缺登记仍会被拒绝。
- 使用 [分批准备说明](EXPERIMENT_STORAGE_ROUND_ZH.md) 复查共享设备、剩余空间、底层存储、镜像及管理员权限。每份都要核对 `PLAN.json` 的摘要、前序状态与未领取记录。每次只准备下一份待执行选案，在预定顺序中保存 150 案各自的首次结局。入口负责单份内的前序和停线，跨文件顺序、累计支出及重复领取由实验总账核对。技术停线保留原件，不得改用其它分片替换失败样本。

下例仅用于后续在有条件的实验主机上准备第一份。`CE_WORK` 为公开资产根，`ADMIN` 为对应评分登记根，`OUT` 为工作盘上仓库外的新轮次目录。不要把 `OUT` 放在 `PLAN` 内。准备会生成新冻结与运行身份，仍需独立批准才可执行。

```bash
"$PY" -B system/release/research150.py --check "$PLAN"
"$PY" -B system/release/prepare_round.py \
  --selection "$PLAN/batch-1-part-01.selection.json" \
  --output "$OUT" --root "$CE_WORK" --admin "$ADMIN"
```

## 报告约定

主指标按统一版本首次运行独立 PASS 数除以计划的 150 案计算，同时分列语义失败、构建失败、未评分和未启动。分别汇报已用于开发的案例、其它案例及五类任务，披露原成功退化、已知失败转通过、模型费用、控制器时间和独立评分时间。公开验证计入控制器耗时。将跨版本至少一次通过的累计覆盖放在开发记录中，不写入本轮成绩。

本计划只导出研究组选案。使用既有普通组记录时，先按案例、公开输入、预算、镜像、工具、实现与评分身份核对差异。只有符合预登记可比条件的记录进入严格配对分析，剩余记录列为历史参照。不自动重跑普通组。
