# ContractEdge 普通系统与完整研究系统

`develop-system` 交付当前采用的普通 Live 与完整研究组合，包括 PR #38 已集成的公开输入与执行兼容。普通组保留原生 Bash 和公共工具。研究组增加真实 B′、有界源码取材、strict literal-C、公开检查选择或弃权、候选检查及独立 reducer。两组共用统一预算、监督、停写、封存与干净重放。

固定数据集包含 150 案（含 R2 v2.1 追加冻结的 8 案、R1 v4.3 新增的 `RW-CAND-166` 和 R2 v2.2 追加的 `RW-SOURCE-CONTROLLER-1904`）。本版已为 150 案登记两组分阶段资源。既有资格记录中，92 案有双组真实公开执行及重放证据，50 案具备完整双组资格。新增资源表不改变既有资格记录。R1 v4.3 的 30 案（沿用 29 案加 166）和 R2 的 30 案已登记评分锁（`RW-ARGO-ROLLOUTS-4604` 经原生结果合同）。完整资格仍以当前设备、管理员资产和实际实验授权为前提。整体效果仍在研究中。

- [研究组 M0–M7 模块分工与流程图](docs/RESEARCH_150_ZH.md#模块分工)
- [新研究组 150 案统一配置、逐案核验与分批导出](docs/RESEARCH_150_ZH.md) · [固定研究组选案](docs/research/RESEARCH_150.v1.json)
- [研究组修复系统 v3 技术报告（设计、机制、实验结果与局限）](docs/RESEARCH_V3_TECHNICAL_REPORT_ZH.md)
- [研究组 150 案配置 v3.1（只修正 v3 的上下文计量，方法不变）](docs/RESEARCH_150_V3_1_ZH.md) · [v3.1 选案](docs/research/RESEARCH_150.v3.1.json)
- [研究组 150 案配置 v3（新轮次建议选用，含盲测对比与局限）](docs/RESEARCH_150_V3_ZH.md) · [v3 选案](docs/research/RESEARCH_150.v3.json)
- [研究组 150 案配置 v2（显式选用，v1 不变）](docs/RESEARCH_150_V2_ZH.md) · [v2 选案](docs/research/RESEARCH_150.v2.json)
- [协作者安装、运行与无付费冒烟](docs/COLLABORATOR_SETUP_ZH.md)
- [发布源、方法与资格口径](RELEASE_SOURCE_VERIFICATION.md)
- [150 案逐案接入状态](system/release/CASE_QUALIFICATION.json) · [R1/R2 评分登记](docs/R1R2_SCORE_LOCKS_ZH.md)
- [版本化资产与权限](docs/DEVELOP_ASSET_INDEX_ZH.md)
- [研究模块与证据](docs/SYSTEM_STATUS_ZH.md) · [正式运行与授权](docs/DEPLOY_ZH.md) · [评分交接](docs/SCORE_HANDOFF_ZH.md)

## Benchmark 原始入口

真实云原生声明式部署与配置缺陷修复 Benchmark。历史完整发布包含 **R1–R5 各 30 条，共 150 条**。R1 另有 27 条备用案例，保留于原资源池。

## 当前验收版

| 类别 | 行为与 GT 双指标合格 | 当前发布范围 | 入口 |
|---|---:|---|---|
| R1 | 30 案评分锁已登记，正式入口复核 30/30（至 `score_admin --describe`），待管理员权限探针 | 30 案（v4.3 冻结） | [成员与资产](benchmark/R1/README.md) · [发布说明](benchmark/R1/RELEASE-NOTES-v4.3.md) · [Release](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r1-v4.3-20261210) · [评分包](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r1r2-score-20261210) |
| R2 | 30 案评分锁已登记，正式入口复核 30/30（至 `score_admin --describe`），待管理员权限探针；`RW-ARGO-ROLLOUTS-4604` 用原生结果合同（见 [评分交接](docs/SCORE_HANDOFF_ZH.md)） | 30 案（v2.2 冻结） | [成员与资产](benchmark/R2/README.md) · [发布说明](benchmark/R2/RELEASE-NOTES-v2.2.md) · [Release](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r2-v2.2-20261210) · [评分包](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r1r2-score-20261210) |
| R3 | 30/30 | 完整类别 | [成员与资产](benchmark/R3/README.md) · [Release](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r3-v3.3-20261125) |
| R4 | 30/30 | 完整类别，含 v3.4 重建 | [成员与资产](benchmark/R4/README.md) · [Release](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r4-v3.4-rebuilt-20261126) |
| R5 | 30/30 | 完整类别，含 v3.4 重建 | [成员与资产](benchmark/R5/README.md) · [Release](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r5-v3.4-rebuilt-20261126) |

按类别页的公开输入覆盖包、成员清单和说明取得验收版。当前子集仅纳入清单所列案例。管理员评价和 GT 材料由实验管理者按同一版本提供。技术验收采用 Codex 辅助审查、自动校准和单一维护者授权。

历史完整实验包和历史成绩用于复现。下载脚本的默认发布标签为 `benchmark-v1-20261019`。 [历史完整 Release](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/benchmark-v1-20261019)

## Benchmark分类

| 类别 | 生产故障边界 | 历史登记成员 |
|---|---|---:|
| [R1](benchmark/R1/) | Helm chart 生成 | 30 |
| [R2](benchmark/R2/) | Kubernetes控制器调和 | 30 |
| [R3](benchmark/R3/) | 部署工件转换或生成 | 30 |
| [R4](benchmark/R4/) | 外部控制平面资源协调 | 30 |
| [R5](benchmark/R5/) | 运行时配置消费 | 30 |

五类是本项目的操作性分类，不是Kubernetes、Helm或某篇论文规定的标准。共同范围为“声明/事件 → 生产执行路径 → 被破坏的协调关系 → 可观察结果”。完整规范见[分类说明](benchmark/RULES_AND_TAXONOMY.md)。

## 下载历史完整实验包

```bash
git clone https://github.com/xuhhhhjie-pixel/contractedge.git
cd contractedge
python3 tools/download_benchmark.py --tag benchmark-v1-20261019 --class R1 --dest ./datasets --extract
# 其余类别将R1替换为R2、R3、R4或R5；也可以使用 --class all。
```

GitHub Release单个附件必须小于2GiB，本项目较大的包会分卷。下载工具按发布索引获取各卷、校验SHA-256并合并，可选择安全解压。仓库首页的“Code→Download ZIP”只包含说明和工具，不包含多GB实验包。

## 实验内容与运行范围

每类完整包包含：公开Requirement与Broken源码、可编辑范围、独立私有GT/评分器、固定依赖和运行镜像、成员与分区、身份绑定校准证据。

支持 **Linux/amd64、rootless Docker、git、Python3.10+且支持tarfile data filter（推荐3.12+）**。Mac可下载保存；原生macOS/Apple Silicon执行未经本版本验收。具体CPU、内存、空间与超时以每案运行契约为准，部分Go构建需20GiB可用内存。

完整修复实验链为：公开任务 → 方法修改Broken → 导出patch → 独立隐藏评分 → 指标汇总。Agentless、SWE-agent、OpenHands等比较方法需要适配该任务/patch接口，可保留自身检索与编辑流程。完整包交给实验管理者；模型进程仅可访问public白名单和允许的源码工作区，不能读取evaluation/、GT、Fixed或历史修复。

公开EXECUTION_PASS只是观察程序完成，不等于隐藏语义PASS。不同案例的终点可为渲染对象、控制决策、转换工件、外部API映射或运行消费行为，不一律声称真实集群/云最终收敛。完整 150 案尚未完成普通组和研究组的效果实验。已有开发案例与工程验收按各自身份保留。

## 版本、分区与来源

历史完整包来源为 `ContractEdge-benchmark150-v1-20261019`。v3.3 验收版以对应 Release 清单确定成员与分母。各版继承仓库／修复家族分区及开发暴露记录，公开历史训练暴露为 UNKNOWN。

第三方源码和镜像的原始许可证随对应归档保留，见[来源与许可说明](THIRD_PARTY_NOTICES.md)。

## 历史系统开发资料

当前系统源码、测试、TopoMen运行源码、配置和设计文档见 [system/](system/README.md)。请先读 [正式实验准入与最终优化实施计划](system/docs/superpowers/plans/2026-10-22-formal-experiment-delivery.md)。系统0.6.27尚未通过正式实验准入；历史开发成绩不代表150条正式结果。Benchmark冻结资源与系统开发状态分别管理。
