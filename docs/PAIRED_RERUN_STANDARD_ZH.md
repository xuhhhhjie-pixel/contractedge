# 普通组与研究组共用重跑标准 v3：配对试验说明

本文给研究组做配对试验用。普通组（Live 原版）和研究组在同一份代码、同一套模型与预算、同一个容器环境下分轮运行，只保留研究方法本身的差异。本文写于 2026-12-18，对应分支 `experiment/paired-rerun-v3-20261218`。

本分支只是工程准备。研究组在本标准下还没有发出过任何真实模型请求，下面的结论都来自代码、测试和无模型演练。

## 1. 版本与来源

| 项目 | 值 |
| --- | --- |
| 分支 | `experiment/paired-rerun-v3-20261218` |
| 合并基础 | `develop-system` 60a0551（含 #114 共同 Go 环境、#116 研究组 v3） + 普通组重跑标准 624b84e |
| 标准版本 | `rerun_standard: baseline-rerun-v3-20261216`（名称沿用，适用范围已扩到研究组） |
| 实现摘要 | 以 `system/release/VERSION.json` 的 `implementation_sha256` 为准；准备轮次时由 `live.py` 自动核对 |
| 开发快照 | `develop-system-paired-rerun-standard-20261218`，`verify_development_snapshot.py` 结果为 PASS |
| 试验绑定 | `system/configs/trial-isolation-develop-system-paired-rerun-standard-20261218.example.json` |

合并时 10 个冲突文件的处理原则是两边都保留：

- 封存时的残留文件规则：学长新增的“可重定位目标文件 `.o` 和 `.build_opts`”，与普通组标准的“git 忽略的 ELF 共享库”并存。共享库规则只在标准开启时生效。
- 轮次校验：研究组选项校验和标准预算校验同时执行。
- 快照与清单：重新从磁盘计算 `SHA256SUMS`、`DEVELOP_SYSTEM_SHA256SUMS` 和开发快照，CI 不再因清单过期失败。

## 2. 两组共用的设置

选案文件写入 `"rerun_standard": "baseline-rerun-v3-20261216"` 后，下列设置对普通组和研究组完全相同。准备轮次时逐项写入冻结配置，执行时再核对一次，任一项不符都会拒绝运行。

| 类别 | 设置 | 12 月研究组 v3 的原值 |
| --- | --- | --- |
| 模型 | `deepseek-flash`（DeepSeek V4.1 Flash 1214），temperature 0，关闭思考，单次输出上限 8,192 token | 相同 |
| 单次请求时限 | 300 秒 | 120 秒 |
| 上下文 | 1,048,576 token（模型窗口），单请求线上限 16 MiB | 102,400 token |
| 每案请求次数 | 250 次（含研究组 M1 等阶段请求） | 24 次 |
| 每案累计 token | 10,000,000 | 1,600,000 |
| 每案费用上限 | ¥10.00，单笔预约最多 ¥10.00；缓存命中按 ¥0.04/百万 token 结算 | ¥7.20，单笔 ¥0.30 |
| 生成时长 | 3,600 秒，另留 180 秒封存 | 相同 |
| Shell 单条命令时限 | 300 秒；超时后杀掉该命令的进程，循环继续 | 120 秒，超时即停止 |
| 方法容器 | 2 CPU、4 GiB 内存、256 进程、/tmp 1 GiB；`docker --init` 回收僵尸进程 | 1 CPU 等旧值 |
| 构建缓存 | Go、Python、pytest 缓存放到每次运行独立的 `/ce-cache`，运行结束删除 | 无 |
| Go 镜像 | 有序轮次在 Go 方法镜像上必须使用 `pinned-go-tools-v1`：每条 Bash 命令前加一行 `export PATH="/usr/local/go/bin:$PATH"` | 学长分支已有，本分支对两组强制 |
| 独立评分外层时限 | 89 个案例（按学长统计为 92 条登记）的外层时限为 3,600 秒 | 学长分支已有，本分支两组共用 |
| 封存 | 停写、封存、干净重放、账务和真实前序与原合同相同；残留文件规则见第 1 节 | 相同 |

另有几点说明：

- 环境变量的优先次序：学长的 Go 策略把 `GOMODCACHE` 设为 `/tmp/go-mod`，把 `GOCACHE` 设为 `/tmp/go-build-cache`。标准开启时，`GOCACHE` 改为 `/ce-cache/go-build`，`GOMODCACHE` 保持 `/tmp/go-mod`。两组相同。
- 单案调试入口（`--mode single`）不自动启用 Go 策略，与学长分支一致。
- 研究组方法字段（M1、M2、literal-C、调查窗口、公开反馈、M5、依赖位置说明）只允许出现在有序研究轮次的 RESEARCH 槽。普通组带上任何一项都会被拒绝。

## 3. 两组之间的差异（按设计保留）

| 环节 | 普通组 | 研究组 |
| --- | --- | --- |
| 交接与检索 | 无 | M1 原文引证（live B-prime）、M2 检索 |
| 修改方式 | Bash 直接改文件 | 候选目录对 Bash 只读，只能用 `ce-edit`（literal-C） |
| 调查呈现 | Live 原样输出 | `investigation-window-v3` 分页与预算提示 |
| 公开检查 | 显式 `ce-public` | `public-feedback-v3` 结构化反馈；9 案开启一次编辑后自动验证（M5） |
| 提示词 | Live 原版，保留“命令示例”“自建工具”两节和每轮反思提示 | 研究组自己的工作流，删除上述两节和反思提示 |

提示词差异（学长问题 2）：普通组恢复了 Live 原文，研究组仍按研究方法删除。删除的原因是这两节教模型用 `sed -i`、`cat >` 直接改文件，并建议“至少写一个编辑工具”，与研究组只读候选加 `ce-edit` 的设计冲突。本分支把它记为研究方法的一部分，没有改研究组提示。如果希望研究组保留“自建只读分析工具”的那部分，需要研究组另定一个提示版本，见第 8 节。

## 4. 选案与配对

学长的研究组 50 案（`docs/research/RESEARCH_50.v3.example.json`）：R3 27 案、R4 15 案、R5 8 案，共 30 个单元。

- 与普通组本次重跑的 118 案相比，交集为 34 案，另 16 案不在普通组计划内。这 16 案在普通组一侧缺评分资产，需要学长提供管理员评分资产后才能跑普通组：

  R3-KUBEBUILDER-5708、R3-CDK8S-327、R3-KUBEVELA-7041、R3-PULUMI-KUBERNETES-4293、R3-FLINK-OPERATOR-1152、R3-KUBEBUILDER-5119、R3-HELMFILE-2531、R3-KUBEVELA-7383、R4-CLUSTER-API-OPENSTACK-3393、R4-AWS-LBC-4847、R4-CAPA-5111、R4-EXTERNAL-DNS-6082、R4-PROVIDER-SQL-240-421、R4-PROVIDER-SQL-459、RW-OTEL-COLLECTOR-10795、RW-PROMETHEUS-17807

- 普通组正在运行的 118 案（实现 624b84e）没有 Go 路径修复，评分外层时限也是旧值。研究组 50 案中有 40 案的评分外层时限因此不同（学长统计为 43 案）。所以这批普通组结果只能作为“修复前”的同案历史对照，不能当作严格同条件配对。

配对试验需要两组都用本分支重新运行同一批案例。两份选案文件已经按单元、案序和种子一一对应：

| 文件 | 内容 |
| --- | --- |
| `docs/research/RESEARCH_50.v3.rerun-standard.example.json` | 学长原 50 案选案加上 `rerun_standard`，方法选项不变 |
| `docs/research/BASELINE_50.rerun-standard.example.json` | 同样 30 个单元、相同案序和种子，角色改为 BASELINE |

两组分别作为独立的有序轮次运行，不放在同一个单元里。

## 5. 运行步骤

需要准备三样东西：

- 本分支检出的 `system` 目录。
- 公开资产根 `$CE_WORK`，需含 `downloads/research-linux-amd64-tools.tar.gz`（仓库 Release 资产，SHA256 `48833deb…050f3`）。
- 管理员评分根 `$ADMIN`。

准备阶段不需要模型密钥，下面的命令会先清掉它。

```bash
cd system
export PYTHONPATH="$PWD/src:$PWD/release" PYTHONDONTWRITEBYTECODE=1
unset DEEPSEEK_API_KEY OPENAI_API_KEY OPENAI_BASE_URL
python -B release/prepare_round.py \
  --selection ../docs/research/RESEARCH_50.v3.rerun-standard.example.json \
  --output "$RESEARCH_ROUND" --root "$CE_WORK" --admin "$ADMIN"
python -B release/prepare_round.py \
  --selection ../docs/research/BASELINE_50.rerun-standard.example.json \
  --output "$BASELINE_ROUND" --root "$CE_WORK" --admin "$ADMIN"
```

准备完成后，`ROUND.json` 的 `limits` 应为每臂 250 次、每臂 ¥10.00。每个冻结配置里的 `rerun_standard`、`model`、`budget`、`tools.shell_environment` 都应与第 2 节一致。

无模型启动前检查（只检查首单元）：

```bash
F=$(sha256sum "$RESEARCH_ROUND/unit-01/batch/freeze.json" | cut -d' ' -f1)
RD=$(sha256sum "$RESEARCH_ROUND/ROUND.json" | cut -d' ' -f1)
(cd release && python -B live.py preflight --batch "$RESEARCH_ROUND/unit-01/batch" \
  --freeze "$F" --slot R3-KUSTOMIZE-5940.RESEARCH --round-sha256 "$RD")
```

正式运行沿用原有的执行锁、单元授权和 `run_pair.py` 监督入口。普通组重跑用过的逐轮驱动脚本在 `system/docs/baseline-rerun-v3-20261216/operator/`，可以照抄，但要把里面的检出路径和提交号改成本分支。

## 6. 费用与时间估计

- 上限：每案 ¥10，50 案每组最多 ¥500。
- 普通组实际：本标准下前 93 例平均每案约 ¥0.28，请求次数中位 35、p90 79；50 案约 ¥14。
- 研究组：多了 M1 阶段和分页续读，费用预计是普通组的 1 至 3 倍。这只是估计，以实际收据为准。
- 时间：普通组每案平均约 11 分钟（含评分），50 案约 9 至 10 小时。研究组要另加 M1 和公开检查的时间。

## 7. M5 自动验证的时间预留（学长问题 3）

自动验证要求剩余时间不少于“公开时限 + 60 + 3 × 请求时限 + 2 × Shell 时限”。不计公开时限，12 月口径为 660 秒，本标准为 1,560 秒，与学长的计算一致。演练中的公开时限为 300 秒，合计 1,860 秒，也就是开始后约 1,740 秒以后的修改不再自动验证。

实际影响：普通组本标准下 104 次运行，从第一个到最后一个工具调用的时长中位 211 秒、p90 798 秒、最长 1,654 秒，没有一次超过 1,740 秒。研究组会更慢一些，但按现有数据，预留增加基本不会挡住自动验证。本分支没有改这条公式。

## 8. 需要研究组决定的事项

1. 研究组提示词：保持现状（作为研究方法的差异写进报告），还是另定一个保留部分 Live 工具提示的版本。
2. 16 个缺资产案例：提供管理员评分资产，或者把配对范围限定为交集 34 案。
3. 是否接受第 2 节的共用设置，特别是 250 次请求和 1M 上下文。研究组的调查窗口按剩余额度给提示，额度大了，提示出现得会更晚。
4. 开发接触：学长文档已说明 27 案参与过方法开发，报告里仍应单列。

## 9. 本分支已验证的内容

| 检查 | 结果 |
| --- | --- |
| 开发快照 | PASS（源码 210、配置 42、测试 389、工具 143、仓库文件 1） |
| 定向测试 | 重跑标准、共同 Go 合同、研究组候选、调查窗口、公开反馈、M5 配对、有序批次等 12 个文件，全部通过 |
| 完整便携测试集 | 服务器上 4,639 通过、0 失败、41 跳过；另有 11 个错误，都出在 `test_runtime_session_integration.py`，原因是本机没有设置 CI 专用的 `CONTRACTEDGE_RUNTIME_IMAGE`，与本次改动无关 |
| 研究组无模型演练 | 服务器上用 2 个单元（R3-KUSTOMIZE-5940；R3-KUBESPAWNER-654 与 R3-PREFECT-7244，后两案带 M5）准备轮次成功。启动前检查 PASS。执行阶段的付费校验、研究融合校验、入口加载和 M5 配置核对全部通过 |
| 普通组无模型演练 | 同样 3 案按普通组准备成功，配置自动带上 `pinned-go-tools-v1`，预算与研究组相同 |

还没有验证的内容：

- 研究组在本标准下的真实模型运行，包括 M1 阶段在 1M 上下文下的行为、调查窗口提示在 250 次额度下的表现。建议先跑 2 至 3 个单元试运行，复核后再放量。
- GitHub CI：本分支推送后才会运行。

## 10. 已知问题

- R3-KUSTOMIZE-5940 的 `shared_public` 为空。同一单元中排在它后面的案例，前序检查会报错。研究组 50 案里它单独占第 1 单元，不受影响。今后编排时不要把其他案例排在它后面。
- DeepSeek 偶发 HTTP 504，按基础设施故障记录后重跑该案。
- 评分器返回 BUILD_FAIL 时，`run_pair` 不会继续该单元的下一个槽位。普通组的 R4-EXTERNAL-SECRETS-6933 就是这样停下的，记为有效的构建失败。
- 服务器磁盘：每轮结束后删除 `candidate/` 和 `clean-broken/`，可回收大部分空间。普通组用的 `slim_round.py` 可直接复用。
