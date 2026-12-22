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
