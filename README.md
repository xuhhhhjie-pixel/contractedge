<div align="center">

# ContractEdge

**真实云原生声明式部署与配置的跨工件缺陷修复基准**

*A benchmark of real cross-artifact contract defects in cloud-native declarative deployment and configuration*

![cases](https://img.shields.io/badge/cases-150-blue)
![tracks](https://img.shields.io/badge/tracks-R1%E2%80%93R5%20%C3%97%2030-blue)
![platform](https://img.shields.io/badge/platform-Linux%2Famd64%20%C2%B7%20rootless%20Docker-lightgrey)
![python](https://img.shields.io/badge/python-3.10%2B-lightgrey)

[快速开始](#快速开始) · [数据集](#数据集) · [任务格式](#任务格式) · [评测](#评测) · [版本与发布](#版本与发布) · [实验系统](#实验系统) · [引用](#引用)

</div>

---

> **论文基准 RQ1 v1** · [正式发布](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/contractedge-rq1-v1-20270101) · [安装与核验](benchmark/rq1-v1/README.md) · [逐案变更与复测](benchmark/rq1-v1/CHANGES.md)
> 三批共 150 案。请使用新版入口装配论文数据。单独运行历史入口会得到旧版任务。

## 简介

ContractEdge 收集真实开源项目中的**跨工件契约缺陷**：声明（Helm 模板、CRD、配置、外部资源规格等）经过生产执行路径后，与另一个工件的约定被破坏，最终产生可观察的错误结果。每个案例给出自然语言需求、带缺陷的源码和可编辑范围，修复方法只需提交一个补丁；评价方在隔离环境中独立运行隐藏的行为评分，并另行计算与参考修复（GT）的相似度。

- **150 个案例，R1–R5 五类各 30 个**，全部来自真实项目的生产故障边界。
- **公开与评价严格分离**：模型只看得到公开任务；评分器、GT 和校准材料只发给评价方。
- **版本与核验**。公开任务和评分登记按摘要固定。可离线核对清单和修订边界。重现独立评分还需相应的评价材料与运行环境。

## 最新动态

- **2027-01-01**　[论文基准 RQ1 v1](benchmark/rq1-v1/README.md) 保持 150 案原序、缺陷源码和种子，修订 5 案公开要求及共 15 案评分包。主行相似度有 146 案具备参考资格。
- **2026-12-19**　第三批 50 案（第 101–150 位）并入 `main`，150 案公开任务入口齐备。`RW-DAPR-10220` 改为[通用评分包](benchmark/live-score32/README.md#3-安装-dapr-的-go-模块目录)，任何主机按相对布局安装即可评分，不再依赖发布者主机路径。
- **2026-12-19**　发布 [32 案 Live 评分锁补充包](benchmark/live-score32/README.md)，补齐普通组重跑缺少的评分材料。
- **2026-12-15**　发布[第三批公开数据](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/baseline-batch3-public-20261215)和 [R3–R5 独立评分包](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r3r5-score-20261215)。
- **2026-12-14**　发布[前两批 100 案公开数据](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/baseline100-public-20261214)及离线镜像。

## 数据集

### 五类故障边界

| 类别 | 生产故障边界 | 案例数 | 说明 |
|---|---|---:|---|
| [R1](benchmark/R1/) | Helm chart 生成 | 30 | v4.3 冻结名单 |
| [R2](benchmark/R2/) | Kubernetes 控制器调和 | 30 | v2.2 冻结名单 |
| [R3](benchmark/R3/) | 部署工件转换或生成 | 30 | v3.3 完整类别 |
| [R4](benchmark/R4/) | 外部控制平面资源协调 | 30 | v3.4，含重建案例 |
| [R5](benchmark/R5/) | 运行时配置消费 | 30 | v3.4，含重建案例 |

共同范围是“声明/事件 → 生产执行路径 → 被破坏的协调关系 → 可观察结果”。五类是本项目的操作性分类，不是 Kubernetes、Helm 或某篇论文规定的标准。完整定义见[分类说明](benchmark/RULES_AND_TAXONOMY.md)。

### 三批基础归档

150 案按正式普通组的原顺序分为三批，每批 50 案，可分别安装。

| 批次 | 位置 | 类别构成 | 清单 | 公开数据 |
|---|---|---|---|---|
| 第一批 | 1–50 | R1 30、R2 20 | [batch-1.jsonl](benchmark/baseline100/batch-1.jsonl) | [`baseline100-public-20261214`](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/baseline100-public-20261214) |
| 第二批 | 51–100 | R2 10、R3 30、R4 10 | [batch-2.jsonl](benchmark/baseline100/batch-2.jsonl) | 同上 |
| 第三批 | 101–150 | R4 20、R5 30 | [batch-3.jsonl](benchmark/baseline-batch3/batch-3.jsonl) | [`baseline-batch3-public-20261215`](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/baseline-batch3-public-20261215) |

清单逐案登记公开文件的大小、权限和 SHA-256，以及案序、种子、运行镜像和可编辑范围。第三批中有 8 案的实际登记输入与旧索引不同，差异列在 [index-differences.json](benchmark/baseline-batch3/index-differences.json)。

## 快速开始

论文数据请固定标签 `contractedge-rq1-v1-20270101`。以下示例核对所有清单并安装第一批，安装其他批次可将两处批号换成 2 或 3。使用空的新目录。完整说明见[论文版安装与核验](benchmark/rq1-v1/README.md)。

```bash
git clone --branch contractedge-rq1-v1-20270101 --depth 1 https://github.com/xuhhhhjie-pixel/contractedge.git contractedge-rq1
cd contractedge-rq1
(cd benchmark/rq1-v1 && sha256sum --quiet --strict -c SHA256SUMS)
python3 -B benchmark/rq1-v1/audit_release.py
python3 -B benchmark/rq1-v1/ce_rq1.py fetch --batch 1 --root ../rq1-data
python3 -B benchmark/rq1-v1/ce_rq1.py verify --batch 1 --root ../rq1-data
```

### 复现修订前的历史版本

环境要求：Linux/amd64、rootless Docker、git、Python 3.10 及以上（推荐 3.12）。以下命令在仓库根目录执行，只下载并核验公开材料、试装工作区，**不调用任何模型，也不运行正式评分**。

```bash
git clone https://github.com/xuhhhhjie-pixel/contractedge.git
cd contractedge

# 第一、二批（100 案）；单批可把 all 换成 1 或 2
python3 -B benchmark/baseline100/ce100.py fetch  --batch all
python3 -B benchmark/baseline100/ce100.py verify --batch all
python3 -B benchmark/baseline100/ce100.py smoke  --batch all

# 第三批（50 案）
python3 -B benchmark/baseline-batch3/ce3.py fetch  --batch 3
python3 -B benchmark/baseline-batch3/ce3.py verify --batch 3
python3 -B benchmark/baseline-batch3/ce3.py smoke  --batch 3
```

`verify` 逐文件核对摘要和镜像身份；`smoke` 为每案分别创建两个临时 Git 工作区（对应两种比较方法），核对原始目录、初始树与公开执行计划，结束后释放。工作区创建、补丁交回和自动批处理的详细步骤见[前两批说明](benchmark/baseline100/README.md)和[第三批说明](benchmark/baseline-batch3/README.md)。

## 任务格式

每个案例是一个独立的公开任务目录：

| 文件 | 内容 |
|---|---|
| `task.yaml` / `manifest.json` | 案例身份、版本与公开文件清单 |
| `requirement.md` | 自然语言需求，描述应满足的可观察行为 |
| `source.tar.gz` | 带缺陷的源码（Broken） |
| `environment.json` | 运行镜像、资源与超时契约 |
| 其他公开输入 | 依赖归档、公开桥接或专用检查程序（按案例登记） |

修复方法在 `allowed_paths` 允许、`forbidden_paths` 禁止的范围内修改源码，最终交回一个统一 diff 补丁。完整实验链为：公开任务 → 方法修改 Broken → 导出补丁 → 独立隐藏评分 → 指标汇总。Agentless、SWE-agent、OpenHands 等方法只需适配这一任务/补丁接口，可保留各自的检索和编辑流程。

公开检查（`EXECUTION_PASS`）只表示观察程序运行完成，**不等于**隐藏语义评分通过。不同案例的终点可以是渲染对象、控制决策、转换工件、外部 API 映射或运行时消费行为，并不一律代表真实集群或云资源最终收敛。

## 评测

论文版以[评价版本清单](benchmark/rq1-v1/evaluation.json)与[逐案登记](benchmark/rq1-v1/evaluation.jsonl)为准。评价方在候选封存后分别报告以下两项。

1. **行为评分**：在隔离容器中构建并运行隐藏判定，结果为 `PASS`、`SEMANTIC_FAIL`、`BUILD_FAIL`、`INVALID_PATCH` 等；`INFRA_ERROR` 表示评分环境问题，不构成结论。
2. **GT 相似度**：论文版单独报告符合条件的参考补丁与封存候选的行级 P/R/F1。4 个无适用参考的位置保留缺失原因，行为评价仍保留 150 案。

以下历史材料是原版评分来源。论文版另需[受控增量与绑定核验](benchmark/rq1-v1/README.md#独立评价)，旧包单独使用无法复现变更后的判据。

| 范围 | 评价侧材料 |
|---|---|
| R1、R2 | [`r1r2-score-20261210`](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r1r2-score-20261210) |
| R3–R5（90 案） | [`r3r5-score-20261215`](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r3r5-score-20261215) |
| 普通组重跑缺少的 32 案 | [`live-score32-20261219`](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/live-score32-20261219)，安装与 118 + 32 合并见[说明](benchmark/live-score32/README.md) |

> **隔离要求**：评分器、GT、校准补丁和管理员登记必须放在模型、检索工具和候选容器都看不到的位置。不要把仓库根目录或评分目录整体挂进生成环境。

## 版本与发布

数据集内容以 GitHub Release 附件和本仓库清单中的 SHA-256 为准，同一标签的内容不会变化。

| 标签 | 用途 |
|---|---|
| [`contractedge-rq1-v1-20270101`](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/contractedge-rq1-v1-20270101) | 论文版任务与评价清单、修订包、验收工具 |
| [`baseline100-public-20261214`](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/baseline100-public-20261214) | 第一、二批公开任务与离线镜像 |
| [`baseline-batch3-public-20261215`](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/baseline-batch3-public-20261215) | 第三批公开任务与离线镜像 |
| [`live-score32-20261219`](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/live-score32-20261219) | 32 案评分锁原件与间接依赖 |
| [`r3r5-score-20261215`](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r3r5-score-20261215) · [`r3r5-gt-20261216`](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r3r5-gt-20261216) | R3–R5 独立评分包与 GT |
| [`r1r2-score-20261210`](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r1r2-score-20261210) | R1 v4.3 / R2 v2.2 评分材料 |
| [`r1-v4.3-20261210`](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r1-v4.3-20261210) · [`r2-v2.2-20261210`](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r2-v2.2-20261210) · [`r3-v3.3-20261125`](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r3-v3.3-20261125) · [`r4-v3.4-rebuilt-20261126`](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r4-v3.4-rebuilt-20261126) · [`r5-v3.4-rebuilt-20261126`](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r5-v3.4-rebuilt-20261126) | 各类别验收版 |
| [`benchmark-v1-20261019`](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/benchmark-v1-20261019) | 历史完整实验包（仅供复现） |

各类别验收版的成员、发布说明和公开输入覆盖包见对应类别页（[R1](benchmark/R1/README.md) · [R2](benchmark/R2/README.md) · [R3](benchmark/R3/README.md) · [R4](benchmark/R4/README.md) · [R5](benchmark/R5/README.md)）。五类均为 30/30 通过行为与 GT 双指标验收。各版继承仓库/修复家族分区及开发暴露记录，公开历史训练暴露为 UNKNOWN。

<details>
<summary>下载历史完整实验包（benchmark-v1-20261019）</summary>

```bash
python3 tools/download_benchmark.py --tag benchmark-v1-20261019 --class R1 --dest ./datasets --extract
# 其余类别把 R1 换成 R2、R3、R4 或 R5，也可使用 --class all
```

GitHub Release 单个附件必须小于 2 GiB，较大的包会分卷。下载工具按发布索引获取各卷、校验 SHA-256 并合并，可选择安全解压。“Code → Download ZIP”只包含说明和工具，不包含实验包。

</details>

## 实验系统

修复系统与 Live 实验代码在独立分支维护，`main` 只提供数据与校验工具。正式实验固定使用以下提交，与数据工具中钉住的版本一致：

| 实验 | 分支 | 固定提交 |
|---|---|---|
| 普通组 150 案（DeepSeek，关闭思考，温度 0，每案 250 次调用 / 1000 万 token / ¥10） | `experiment/baseline-rerun-v3-20261216` | [`adbfe2a`](https://github.com/xuhhhhjie-pixel/contractedge/commit/adbfe2acfc6c125d6d4391f94a13d85ab95441c9) |
| 50 案普通组与研究组同条件配对 | `experiment/paired-rerun-v3-20261218` | [`584490e`](https://github.com/xuhhhhjie-pixel/contractedge/commit/584490e6260e0258ac11ddc1a88cac7453c224dc) |

开发交接版的系统源码、测试和设计文档见 [system/](system/README.md)。系统开发状态与基准冻结资源分别管理；历史开发成绩不代表 150 案正式结果，本仓库暂不收录正式模型成绩。

## 运行环境

| 项目 | 要求 |
|---|---|
| 操作系统 | Linux/amd64；macOS 可下载保存，原生执行未经验收 |
| 容器 | rootless Docker，使用 containerd 镜像存储 |
| Python | 3.10 及以上，需支持 `tarfile` data filter（推荐 3.12） |
| 资源 | 以每案运行契约为准；部分 Go 构建需约 20 GiB 可用内存，Dapr 评分需 18 GiB 临时空间 |

## 仓库结构

```text
contractedge/
├── benchmark/
│   ├── rq1-v1/             论文版入口、公开修订与评价版本清单
│   ├── baseline100/        第一、二批清单与 ce100.py（下载、核验、试装）
│   ├── baseline-batch3/    第三批清单与 ce3.py
│   ├── live-score32/       32 案评分锁补充工具（评价侧），含通用 Dapr 评分包
│   ├── R1/ … R5/           各类别成员、发布说明与公开输入覆盖包
│   ├── RULES_AND_TAXONOMY.md
│   └── RELEASE_INDEX.json
├── system/                 修复系统开发交接版
├── tools/                  历史完整包下载器
└── THIRD_PARTY_NOTICES.md
```

## 使用守则

- 模型进程只能访问公开白名单和允许修改的源码工作区，不得读取 `evaluation/`、GT、修复后源码或历史修复。
- 比较两种方法时使用同一批案例、同一案序和同一数据版本；不要把旧版普通组结果直接当作同条件配对。
- 发现数据问题请提交 Issue，并附上案例 ID、版本标签和相关文件的 SHA-256。

## 引用

如使用论文基准，请同时报告标签 `contractedge-rq1-v1-20270101`、实际数据提交、评价清单摘要与实验配置。历史实验请引用各自的冻结版本。

```bibtex
@misc{contractedgeRQ1v1,
  title        = {ContractEdge: A Benchmark of Real Cross-Artifact Contract Defects in Cloud-Native Declarative Deployment and Configuration},
  year         = {2027},
  note         = {Benchmark release contractedge-rq1-v1-20270101},
  howpublished = {\url{https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/contractedge-rq1-v1-20270101}}
}
```

## 许可

本仓库目前未附带统一的开源许可证。第三方源码、测试、依赖和镜像沿用各自许可，原始许可证随对应归档保留，见[来源与许可说明](THIRD_PARTY_NOTICES.md)。
