# R1 v4.3 / R2 v2.2 评分登记

本文先记录 2026-12-04 登记的 R1 v4.2 与 R2 v2.1，再记录 2026-12-10 的 R1 v4.3 增补（见 [R1 v4.3 增补](#r1-v43-增补2026-12-10)）和 R2 v2.2 增补（见 [R2 v2.2 增补](#r2-v22-增补2026-12-10)）。

## 结果

| 项 | 改动前 | 改动后 |
| --- | --- | --- |
| 登记案例 | 140 | 148（加入 R2 v2.1 追加冻结的 8 案） |
| 评分锁 | 45 | 100（R1 29、R2 26） |
| 卡在 `EXTERNAL_CURRENT_ADMIN_QUALIFICATION` 的案例 | 50 | 0 |

- **R1 29 案、R2 26 案**：已登记评分锁。`asset_registration` 记为 `TASK_AND_OPAQUE_ADAPTER_HASH_VERIFIED`。剩余要求与本仓库同类 R3–R5 案例一致，为 `ADMIN_PERMISSION_AND_CANDIDATE_HANDOFF_PENDING`，即需要在管理员主机上完成权限探针。
- **R2 3 案**（`RW-ARGO-ROLLOUTS-4604`、`RW-CLUSTER-API-13937`、`RW-KYVERNO-17395`）：评估清单带 `runner_entry`，评分走 `case_runner`，当时没有登记锁行。这 3 案记为 `NATIVE_ADMIN_SCORE_ADAPTER_OR_PERMISSION_QUALIFICATION_REQUIRED`，与本仓库其他 dedicated 评分缺口同类。2026-12-10 复核发现，当时写的“适配器不是 artifact adapter v2/v3”只对 `RW-ARGO-ROLLOUTS-4604` 成立（`argo4604_native_adapter.v2`）；`RW-CLUSTER-API-13937` 与 `RW-KYVERNO-17395` 的适配器是 `candidate_artifact_adapter.v3`，可被 `score_permission_tools` 加载，这两案仍未登记，见 [R2 v2.2 增补](#r2-v22-增补2026-12-10)。`RW-SOURCE-CONTROLLER-1904` 当时未冻结，v2.2 起已冻结并登记。
- **R2 v2.1 新增 8 案**（`release` 为 `r2-v2.1`）：其中 7 案的公开文件与数据集提交 `c23f3ba` 相同。`RW-CERTMANAGER-9128` 的任务文本有一处补句，按已有的 overlay 写法登记，`main_index_identity` 记 `c23f3ba` 的身份，`task_manifest_sha256` 记 v2.1 的身份。overlay 文件见 [public-assets/r2-v2.1-overlay](../system/release/public-assets/r2-v2.1-overlay/)，与 GitHub main（PR #39）的 `benchmark/R2/manifest.jsonl` 一致。`dataset_commit` 保持不变。

## 装配

**公开侧**
- R1 沿用的 29 案用 `r1-v4.2-public-tasks.zip`；v4.3 新增的 `RW-CAND-166` 用 `r1-v4.3-added-public-tasks.zip`（只含 166）。
- R2 沿用 v1 历史整包的公开任务目录。9128 另加 overlay：

```bash
"$P" system/release/stage_benchmark.py --root "$CE_WORK" --case RW-CERTMANAGER-9128 \
  --task-dir "$R2_V1_PUBLIC/R2/tasks/RW-CERTMANAGER-9128" \
  --overlay-dir system/release/public-assets/r2-v2.1-overlay/RW-CERTMANAGER-9128
```

**评分侧**：评分交接包 `r1r2-score-restricted-20261210`（R1 v4.3 与 R2 v2.2 各 30 案，含隐藏判据与 GT）不进入 Git，2026-12-12 起作为 [Release r1r2-score-20261210](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r1r2-score-20261210) 公开发布。下载全部分卷，按 Release 的 `SHA256SUMS` 核对，再按顺序拼接解包（`cat *.part-* | tar -xzf -`），得到目录 `r1r2-score-restricted-20261210/`，记为 `$RESTRICTED`。早期的 `r1r2-score-restricted-20261204` 不含 166，已被取代。
- 包内有 `R1/`、`R2/` 两个子目录，各含 `evaluation/`（只有锁内文件和对应的 `manifest.jsonl` 行）和 `tools/`。
- 顶层 `SHA256SUMS` 逐文件给出 454 个文件的摘要，解包后约 6.1 GiB；解包后用 `sha256sum -c SHA256SUMS` 核对。
- 评分包公开后，评估材料可能进入模型训练数据。用它报告结果时应注明这一点，必要时只报告发布前的运行。

绑定示例：

```bash
"$P" system/release/bind_score_assets.py --case RW-KEDA-7777 \
  --evaluation "$RESTRICTED/R2/evaluation" --tools "$RESTRICTED/R2/tools" --admin "$CE_WORK/admin"
```

**镜像**：锁内镜像按 digest 登记，与现有行相同。R1 部分案例使用自制镜像 `sha256:280008a6…`，获取方式见 [资产入口](DEVELOP_ASSET_INDEX_ZH.md)。

## 生成方式

由 [gen_r1r2_score_locks.py](../system/scripts/gen_r1r2_score_locks.py) 从冻结包生成，输入为 [spec](../system/release/r1r2_score_locks.spec.json)（v4.3 增补用 [r1_v43_score_locks.spec.json](../system/release/r1_v43_score_locks.spec.json)），逐案来源记在 [report](../system/release/r1r2_score_locks.report.json)。生成器只读冻结包，不调用评分器。

| 字段 | 来源 |
| --- | --- |
| 适配器定位 | 按包内 `evaluation/manifest.jsonl` 解析，与包内 `score_case.py` 相同；R2 的 `R4-OTEL-5594` 因此位于 `R5/` 下 |
| 评估文件 | 适配器、`broken_archive`、`evaluator_archive` 和全部 `public_mounts` |
| 工具 | 包内 `tools/`。12 个文件中只有 `scorer/artifact_scoring.py` 与 R3–R5 不同，它随各发布分别提供 |
| `runtime_resources`、`source_mount_mode` | 包内 `artifact_adapter.load_artifact_adapter` |
| `broken_source_sha256_with_permissions` | 包内 `executor.source_tree_sha256` |
| `baseline_tree` | 复现 `public-tools/prepare_case.py --git` |
| `resource_floors` | 沿用现有 45 行中最常见的默认下限 |

关于默认下限：R1/R2 中源码加依赖最大约 0.49 GiB（`RW-KEDA-7777`），远低于默认的 5 GiB 现场下限和 4 GiB 评分下限。

## 验证（2026-12-04，无模型请求，无正式评分）

1. **入口走通**：58 案（R1 29、R2 29）逐案经 `stage_benchmark.stage` 装配。R1 用公开 zip，R2 用冻结公开树，9128 用 v1 目录加 overlay。
   - 57 案经 `benchmark_index.supplementary_case` 加载出两组 profile 并带资源下限；4604 为 dedicated 路线，未在此脚本中加载。
   - 55 案经 `bind_score_assets.main()` 对受控交接包绑定成功，其余 3 案为 runner 型。
   - 绑定时只把 `verify_scoring_assets` 里的 `docker image inspect` 换成文件摘要核对，因为验证主机使用经典镜像库，镜像 Id 与 digest 不同。
2. **baseline_tree**：用本分支 `public-tools/prepare_case.py --git` 实际准备 5 案（`RW-CAND-067`、`RW-CAND-071`、`RW-KEDA-7777`、`RW-CERTMANAGER-9128`、`R4-OTEL-5594`），`HEAD^{tree}` 与锁内值全部相同。
3. **登记一致性**：评分用的 Broken 与登记的公开 `source_sha256` 逐案相同。R2 v2 原包与 v2.1 包生成的同名 18 行逐字节相同。
4. **交接包可评分**：用交接包作为评估根，跑了两次正确实现补丁的评分，评分器为本地副本（去掉 `--cpus`、私有镜像标签映射）。
   - `RW-CERTMANAGER-9128`（v2.1 新判据）：PASS。
   - `RW-CAND-071`（原生 id 为 `task-r1-0002`）：PASS，结果映射回登记 id。
5. **测试**：`tests/test_main140_*.py` 全部通过。其中两处断言随登记更新：总数 140 改为 148；无锁示例从 1411 改为 17395，因为 1411 现在已有锁。

## 未完成

- 权限探针（`CURRENT_QUALIFICATION_PATCH_AND_READONLY_CONTAINER_PASSED`）需要在管理员主机上跑，本次没有跑，因此 R1/R2 没有标为 COMPLETE。
- R2 有 16 案原本就有公开执行和资源关卡排队项，新增 8 案也还没有双组公开执行与重放，这些保持原状。
- 3 个 runner 型案例的评分登记需要扩展评分交接合同，才能支持 `case_runner`。（后续进展：13937、17395 见下文“R2 runner 型案例增补”，4604 见“R2 原生结果合同与 4604 增补”。）

## R1 v4.3 增补（2026-12-10）

R1 冻结版升至 `R1-quality30-full-20261019-v4.3-frozen-20261210`（GitHub main 的 PR #55）：新增 `RW-CAND-166`，顶替来源不可核的 `RW-CAND-134`，冻结名单仍为 30 条。

| 项 | 增补前 | 增补后 |
| --- | --- | --- |
| 登记案例 | 148 | 149（加入 `RW-CAND-166`） |
| 评分锁 | 100 | 101（R1 30、R2 26，其余 45 行不变） |
| 资格表 `PARTIAL` | 98 | 99（166 待双组公开执行及重放、管理员权限探针） |

- **沿用的 29 案不改动。** v4.3 发布说明记载这 29 案的公开输入与评估侧同 v4.2 逐字节相同。用 v4.3 冻结包重新生成这 29 行，与已登记的行逐字节相同，所以锁行、`release`（`r1-v4.2`）和 `case_version`（`R1-v4.2-frozen-20261125`）都保持原样，与上一轮对 R2 v2 的 21 案保留 `r2-v2` 的做法一致。这 29 行对 v4.3 冻结包同样能绑定。
- **`RW-CAND-166` 新增一行。** `release` 为 `r1-v4.3`，`case_version` 为 `R1-v4.3-frozen-20261210`，镜像与 R1 其他案例相同（`alpine/helm` 的 `sha256:76c375ee…` 与评分用 `python` 的 `sha256:bab1b7ef…`）。路线登记为 `r1-v4.3:helm-template-published-contract`，[benchmark_index.py](../system/release/benchmark_index.py) 把它和 v4.2 的同名路线一并识别为已发布的 Helm 渲染路线，29 案的路线不变。
- **134 无需改动。** 134 来源不可核，从 v4.2 起就不在冻结名单，案例登记、资格表和评分锁里都没有它的条目，所以这些文件中没有删除项。`benchmark/R1` 已同步自 main：`manifest.jsonl` 与 `case_ids.txt` 里的 134 随 PR #55 移除，`public-changes/RW-CAND-134/` 按 main 作为 v4.2 的历史记录保留。
- **公开输入**：`benchmark/R1` 与 main 的 PR #55 一致。166 的 7 个公开文件放在 [r1-v4.3-added-public-tasks.zip](../system/release/public-assets/r1-v4.3-added-public-tasks.zip)，其中 `task.yaml`、`environment.json` 与 `benchmark/R1/public-changes/RW-CAND-166/` 逐字节相同，`manifest.json` 的摘要即登记的 `task_manifest_sha256`（`bd9d9c4b…`），`source.tar.gz` 即登记的 `source_sha256`（`54f33cef…`）。装配方式与其他 R1 案例相同：

```bash
"$P" -m zipfile -e system/release/public-assets/r1-v4.3-added-public-tasks.zip "$CE_WORK/r1-public"
"$P" system/release/stage_benchmark.py --root "$CE_WORK" --case RW-CAND-166 \
  --task-dir "$CE_WORK/r1-public/RW-CAND-166"
```

- **评分侧**（已在 `r1r2-score-restricted-20261210` 中补齐，下述为当时的做法）：受控评分交接包 `r1r2-score-restricted-20261204` 不含 166。需要把冻结包 `evaluation/R1/RW-CAND-166/` 下 4 个锁内文件（`adapter.json`、`broken-source.tar.gz`、`evaluator.tar.gz`、`public-inputs.tar.gz`）和 `manifest.jsonl` 中 166 的一行补入交接包的 `R1/evaluation/`，并更新交接包的 `SHA256SUMS`；工具与 v4.2 相同，不用补。
- **生成**：[r1_v43_score_locks.spec.json](../system/release/r1_v43_score_locks.spec.json) 经同一生成器得到 166 的锁行，逐案来源追加到 [report](../system/release/r1r2_score_locks.report.json)。

### 验证（2026-12-10，无模型请求，无正式评分）

1. **入口走通**：R1 的 30 案（沿用 29 加 166）逐案经 `stage_benchmark.stage` 装配，全部加载出两组 profile（166 的 `case_version` 为 `R1-v4.3-frozen-20261210`），全部经 `bind_score_assets.main()` 对 v4.3 冻结包绑定成功。绑定时只把 `verify_scoring_assets` 里的 `docker image inspect` 换成文件摘要核对，原因同上。
2. **沿用 29 行**：用 v4.3 冻结包重新生成，29 行与已登记内容逐字节相同。
3. **baseline_tree**：用本分支 `public-tools/prepare_case.py --git` 实际准备 `RW-CAND-166`、`RW-CAND-067`、`RW-CAND-171`，`HEAD^{tree}` 与锁内值全部相同。
4. **登记一致性**：166 评分用的 Broken 与登记的公开 `source_sha256` 相同；登记的任务清单摘要与 main 的 `manifest.jsonl` 一致。
5. **可评分**：只用锁内 4 个文件加 `manifest.jsonl` 一行组成评估根，对 166 的参考修复补丁评分一次，结果 PASS（`ALL_EXPECTED_CELLS_MATCH`，8 个 cell 全部符合，改动 `templates/daemonset.yaml` 与 `templates/rolebinding.yaml`）。评分器为本地副本（去掉 `--cpus`、私有镜像标签映射），其余逻辑与冻结包一致。
6. **测试与摘要**：全量测试的失败集合与未改动的 develop-system（`d9fc2e2`）逐用例相同；`system/release/SHA256SUMS` 与 `DEVELOP_SYSTEM_SHA256SUMS` 已重算，`sha256sum --strict` 通过。测试断言只改了一处：已登记案例总数 148 改为 149。

### 未完成

- 166 的权限探针（`CURRENT_QUALIFICATION_PATCH_AND_READONLY_CONTAINER_PASSED`）需要在管理员主机上跑，本次没有跑。
- 166 没有双组真实公开执行及重放，资格表中保持 `PARTIAL`。
- 166 的 `resource_floors` 沿用默认下限，没有逐案核定；源码加依赖约 19 KB，远低于默认下限。
- 受控评分交接包尚未补入 166。

## R2 v2.2 增补（2026-12-10）

R2 冻结版升至 `R2-quality30-full-20261019-v2.2-frozen-20261210`（GitHub main 的 PR #56）：追加 `RW-SOURCE-CONTROLLER-1904`，冻结名单 30 条。与 v2.1 相比只有 1904 的评估侧变化（适配器、运行入口、运行冻结记录、新增隐藏 cell、校准证据）；公开侧没有变化，完整包 `public/manifest.jsonl` 仍为 `6543abbe…`。`benchmark/R2` 已同步自 main。

| 项 | 增补前 | 增补后 |
| --- | --- | --- |
| 登记案例 | 149 | 150（加入 `RW-SOURCE-CONTROLLER-1904`） |
| 评分锁 | 101 | 102（R1 30、R2 27，其余 45 行不变） |
| 资格表 `PARTIAL` | 99 | 100（1904 待双组公开执行及重放、管理员权限探针） |

- **其余 29 案不改动。** 用 v2.2 冻结包重新生成，已登记的 26 行与已登记内容逐字节相同，`release`（`r2-v2`、`r2-v2.1`）和 `case_version` 保持原样，口径同 R1。另外 3 个 runner 型案例（`RW-ARGO-ROLLOUTS-4604`、`RW-CLUSTER-API-13937`、`RW-KYVERNO-17395`）在本次增补时仍未登记；其中 13937、17395 随后已登记，见“R2 runner 型案例增补”。
- **1904 登记了锁行**：`release` 为 `r2-v2.2`，`case_version` 为 `R2-v2.2-frozen-20261210`，案例登记路线为 `generic:bridge:1`（公开任务与数据集提交 `c23f3ba` 中的身份相同，不需要 overlay）。公开任务目录（含约 250 MB 的 Go 模块包）来自完整包的 `public/` 树，不进入本仓库，装配方式同其他 R2 案例。
- **为什么 1904 可以登记。** 1904 的评估清单带 `runner_entry`，评分由 `score_case.py` 转给 `case_runner`，但它与上一轮未登记的 4604 不同：
  1. 它的适配器是 `candidate_artifact_adapter.v3`，`score_permission_tools` 与权限探针用到的适配器加载可以通过，评分入口 `score_case.py` 与 `case_runner.py` 已在锁的 12 个工具文件里；
  2. 运行入口声明的 43 个固定文件加运行入口本身共 44 个文件（含运行脚本、校验器、隔离 oracle、provider 桥与随包 scorer 副本），其中已包含适配器引用的全部归档，它们全部写入锁的 `evaluation`，`bind_score_assets` 按锁逐个核对摘要；
  3. 评分结果文件的字段符合评分启动器的校验：`(status, reason_code)` 为启动器认可的 `(PASS, ALL_EXPECTED_CELLS_MATCH)` 或 `(SEMANTIC_FAIL, REQUIRED_BEHAVIOR_FAILED)`，`adapter_sha256` 等于适配器摘要，退出码为 0 或 1。
- **生成器**：[gen_r1r2_score_locks.py](../system/scripts/gen_r1r2_score_locks.py) 新增可选的 `runner_cases`（见 [r2_v22_score_locks.spec.json](../system/release/r2_v22_score_locks.spec.json)）：只有 spec 列出的 runner 型案例才会尝试登记，且要求适配器能被加载、运行入口及其全部固定文件的摘要核对一致。不列入的 runner 型案例仍按原样跳过，因此原 spec 的输出不变。
- **评分侧**：受控评分交接包不含 1904。数据集维护者需要把锁的 `evaluation` 中 `R2/RW-SOURCE-CONTROLLER-1904/artifact-v3-preparation-v1/` 下的 44 个文件（其中公开挂载归档约 253 MB）和 `manifest.jsonl` 中 1904 的一行补入 `R2/evaluation/`，并更新交接包的 `SHA256SUMS`；工具与 v2.1 相同，不用补。

### 验证（2026-12-10，无模型请求，无正式评分）

1. **入口走通**：R2 的 30 案逐案经 `stage_benchmark.stage` 装配（R2 用冻结公开树，9128 用 v1 目录加 overlay），29 案加载出两组 profile（4604 为 dedicated 路线，未在此脚本中加载），27 案对 v2.2 冻结包 `bind_score_assets.main()` 绑定成功（26 个已登记锁加 1904），其余 3 案为未登记的 runner 型。1904 的 `case_version` 为 `R2-v2.2-frozen-20261210`。绑定时只把 `verify_scoring_assets` 里的 `docker image inspect` 换成文件摘要核对。
2. **沿用 26 行**：用 v2.2 冻结包重新生成，26 行与已登记内容逐字节相同。
3. **baseline_tree**：用本分支 `public-tools/prepare_case.py --git` 准备 1904，`HEAD^{tree}` 为 `8eecb4ba13518c8036af0af4ae9d519768f45140`，与锁内值相同。
4. **可评分**：只用锁内 44 个文件加 `manifest.jsonl` 一行组成评估根，用包内原样的 `tools/score_case.py` 对 1904 的参考修复补丁评分一次，结果 PASS（`ALL_EXPECTED_CELLS_MATCH`，两个 cell 都 PASS，改动 `internal/helm/getter/client_opts.go`），退出码 0，耗时 432 秒。docker 垫片去掉 `--cpus` 并把私有镜像摘要映射到本地标签，其余逻辑与冻结包一致。
5. **测试与摘要**：全量测试的失败集合与未改动的 develop-system（`d9fc2e2`）逐用例相同；摘要清单已重算，`sha256sum --strict` 通过。测试断言需要的改动：已登记案例总数 149 改为 150。

### 未完成与限制

- 管理员权限探针没有跑，1904 未标 COMPLETE；权限探针与评分启动器只在管理员主机上完整运行，本次没有在这条真实路径上演练 runner 型评分。
- 评分启动器给评分进程的上限是 900 秒，本次参考补丁评分在服务器上耗时 432 秒；管理员主机较慢时余量不大，适配器自身的超时是 1500 秒。
- runner 自己管理评分容器的生命周期，能否在管理员主机的 rootless 启动器下按预期运行，没有验证。
- 1904 没有双组真实公开执行及重放，资格表保持 `PARTIAL`。
- `resource_floors` 沿用默认下限，没有逐案核定；评分需要 2 个 CPU 与 6 GiB 内存。
- 本次没有登记 `RW-CLUSTER-API-13937` 与 `RW-KYVERNO-17395`，虽然它们的适配器同为 v3、可加载；二者已在下文“R2 runner 型案例增补”中登记。

## R2 runner 型案例增补（2026-12-10）

在 R2 v2.2 的 1904 之后，把另外两个 runner 型案例 `RW-CLUSTER-API-13937`、`RW-KYVERNO-17395` 也登记了评分锁；`RW-ARGO-ROLLOUTS-4604` 没有登记，原因见下。

| 项 | 增补前 | 增补后 |
| --- | --- | --- |
| 登记案例 | 150 | 150（不变） |
| 评分锁 | 102 | 104（R1 30、R2 29，其余 45 行不变） |
| 资格表 `PARTIAL` | 100 | 100（不变） |

- **13937、17395 登记了锁行**：由 [r2_runner_score_locks.spec.json](../system/release/r2_runner_score_locks.spec.json) 经同一生成器的 `runner_cases` 生成，锁绑定 R2 v2.2 冻结包。`release` 为 `r2-v2`，`case_version` 为 `R2-v2-frozen-20261126`，与同一冻结包里其余 R2 行一致。这两案在 v2 冻结时评估侧就已定型，v2.1、v2.2 没有改动它们的评估侧：用 v2 原包与 v2.2 包分别生成，两行逐字节相同，所以沿用原版本号而不改成 v2.2。适配器同为 `candidate_artifact_adapter.v3`，可被权限探针加载；运行入口声明的固定文件全部写入锁的 `evaluation`。资格表中二者由“需要原生适配器或权限资格”改为“管理员权限探针与候选交接待办”，与其余已登记案例一致。
- **4604 没有登记**：它走专用评分路线，原生评分器已用参考补丁实际跑通（PASS，196 秒），但结果文件格式与评分启动器的合同不同：结果为 `contractedge.case_score.v2`，只有 `status`、`native_outcome` 和 `protocol_binding.adapter_sha256`，没有启动器要求的 `reason_code` 与顶层 `adapter_sha256`，状态对也不在 `PAIR_EXITS` 内。要接入需要同时改动：评分启动器的结果校验与退出码映射、`round_guard`、`run_pair`、`ordinary_batch` 对结果字段的读取、交接合同文档与对应测试，以及权限探针对原生适配器的加载；这些文件是发布快照和 CI 绑定的核心代码，改动面超出登记范围，因此没有强行实现。冻结包里的 runner 不能改，在包内加规范化封装会改变评估侧身份。可选方案有两条：一是扩展上述四处消费者以识别 v2 结果合同；二是由数据集维护者在冻结包层面统一 4604 的结果格式。资格表与说明里 4604 标为“等待原生评分交接合同”，`NO_LOCK` 状态保持不变，不会被误认为可评分。
- **评分侧**：受控评分交接包需补入 13937、17395 的锁内文件和 `manifest.jsonl` 对应行（见新交接包）。

### 验证（2026-12-10，无模型请求，无正式评分）

1. **入口走通**：R2 的 30 案逐案经 `stage_benchmark.stage` 装配，30 案加载；对 v2.2 冻结包 `bind_score_assets.main()` 绑定成功 29 案，4604 无锁（`NO_LOCK`）。绑定时只把 `verify_scoring_assets` 里的 `docker image inspect` 换成文件摘要核对。
2. **baseline_tree**：用本分支 `public-tools/prepare_case.py --git` 准备 13937、17395，`HEAD^{tree}` 分别为 `952555c4…`、`2c81fc4c…`，与锁内值相同。
3. **可评分**：只用各自锁内文件加 `manifest.jsonl` 一行组成评估根，用包内原样的 `tools/score_case.py` 对参考修复补丁各评分一次：13937 PASS（`ALL_EXPECTED_CELLS_MATCH`，退出码 0，120 秒），17395 PASS（同上，退出码 0，507 秒）。`adapter_sha256` 与适配器摘要一致。docker 垫片去掉 `--cpus` 并把私有镜像摘要映射到本地标签。
4. **测试与摘要**：全量测试失败集合与未改动的 develop-system（`ecfe106`）比对；摘要清单已重算，`sha256sum --strict` 通过。测试断言只改了一处：无锁示例由 17395 改为 4604。

### 未完成与限制

- 4604 在本节时点未登记（见上），R2 为 29/30；随后已由下一节补上。
- 管理员权限探针没有跑，13937、17395 未标 COMPLETE；也没有在管理员主机的 rootless 启动器下演练 runner 型评分。
- 评分启动器给评分进程的上限是 900 秒；17395 参考补丁评分在服务器上耗时 507 秒，管理员主机较慢时余量有限。
- 两案没有双组真实公开执行及重放，`resource_floors` 沿用默认下限，没有逐案核定。

## R2 原生结果合同与 4604 增补（2026-12-10）

`RW-ARGO-ROLLOUTS-4604` 的冻结 runner 写原生结果记录（`contractedge.case_score.v2`），与评分启动器的 `(status, reason_code, adapter_sha256)` 合同不同，上一节因此没有登记。这次不改冻结包，而是给评分启动器加一条可选的读取路线，然后登记 4604 的锁，R2 的 30 案都有评分锁。

| 项 | 增补前 | 增补后 |
| --- | --- | --- |
| 登记案例 | 150 | 150（不变） |
| 评分锁 | 104 | 105（R1 30、R2 30，其余 45 行不变） |
| 资格表 `PARTIAL` | 100 | 100（不变） |

- **声明方式**：锁的 `score_admin_lock` 增加 `result_contract: "contractedge.case_score.v2"`，只有 4604 一行带它。选这个位置是因为锁已经承载评分入口、挂载模式、资源这类“怎么评分”的声明，并且会经 `bind_score_assets` 写入私有绑定、经 `score_admin` 写入评分冻结，逐层传到启动器；没有这个字段的锁行完全不受影响。已登记的 104 行与原文件逐字节相同（`git diff` 只有新增行）。
- **映射表**：固定表见 [评分交接合同](SCORE_HANDOFF_ZH.md)。`PASS` 对 `(PASS, ALL_EXPECTED_CELLS_MATCH)` 退出码 0，`SEMANTIC_FAIL` 对 `(SEMANTIC_FAIL, REQUIRED_BEHAVIOR_FAILED)` 退出码 1，其余状态保留为非行为结果，由配对侧拒绝。适配器摘要取自锁，不取自结果；未知状态、字段缺失、摘要不符、状态与退出码不符都记为 `NOT_SCORED` / `INVALID_SCORE_RESULT`，不会判为通过。
- **改动的消费方**：评分启动器（`supplemental_score_launch.py`）、`ordinary_batch.require_predecessor`、`run_pair` 与 `round_guard`（核对声明前后一致）、`live.py` 与 `score_admin.py`（传递并核对声明）、`bind_score_assets.py`（写入绑定）、`score_permission_tools.py`（权限探针的原生适配器视图）。共用读取逻辑在新增的 `native_score_result.py`。
- **生成**：[r2_native_result_score_locks.spec.json](../system/release/r2_native_result_score_locks.spec.json) 经同一生成器的 `native_result_cases` 得到 4604 的锁行，`release` 为 `r2-v2`，`case_version` 为 `R2-v2-frozen-20261126`。用 v2 原包与 v2.2 包分别生成，两行逐字节相同，所以沿用 v2 版本号。锁里 `evaluation` 22 个文件（适配器、Broken 源码、模块包、原生输入、私有判据、runner 入口及其固定文件），`tools` 12 个，同其他 runner 型案例。
- **评分侧**：受控评分交接包需补入 4604 的 22 个锁内文件和 `manifest.jsonl` 对应行（见新交接包）；工具不变。

### 验证（2026-12-10，无模型请求，无正式评分）

1. **绑定**：R2 的 30 案对 v2.2 冻结包 `bind_score_assets.main()` 全部绑定成功（30/30），R1 仍为 30/30。
2. **baseline_tree**：用本分支 `public-tools/prepare_case.py --git` 准备 4604，`HEAD^{tree}` 为 `c0acb144ece31c90a9b641efd5fb527ec9d3cfcf`，与锁内值相同。
3. **经新的启动器校验路径评分**：只用锁内文件加 `manifest.jsonl` 一行组成评估根，用包内原样的 `tools/score_case.py`，由启动器的 `invoke_scorer` 起评分进程并读取结果（docker 垫片去掉 `--cpus` 并映射镜像）。参考修复补丁得 `PASS` / `ALL_EXPECTED_CELLS_MATCH`，退出码 0；只加一行注释的补丁与空补丁都得 `SEMANTIC_FAIL` / `REQUIRED_BEHAVIOR_FAILED`，退出码 1，没有一个误判为通过。每次评分约 195 秒，在 900 秒上限内。这条路径不含权限探针容器、授权与认领文件、rootless 启动器。
4. **权限探针视图**：用真实适配器经 `score_permission_tools.tools()` 取视图并构造候选容器参数，没有运行容器。
5. **测试**：新增 `tests/test_native_score_result.py`，覆盖每个原生状态的映射、畸形或被篡改的结果被拒绝、经启动器与批次前序检查的完整路径（结果文件来自上面三次真实评分）、未声明合同的案例与原有路线不受影响。

### 未完成与限制

- 权限探针没有在管理员主机上完整运行，评分也没有走 rootless 启动器，4604 未标 COMPLETE。
- `recovery_score.py` 没有扩展到原生结果合同，对 4604 会因结果不合法而拒绝。
- 非行为状态（编译失败、补丁无效、预算超限、基础设施失败等）只有表和单元测试，没有真实评分样本；已有真实样本是通过、两个语义失败。
- 4604 的 `resource_floors` 沿用默认下限，没有逐案核定。

## Broken 归档文件名与 `live.score_binding`（2026-12-11）

正式入口检查（`live.py prepare --mode pairs`）发现 12 个 R1/R2 案例在 `score_binding()` 报 `Missing pinned admin file: broken-source.tar.gz`：R1 的 11 案（`RW-CAND-076-AGGREGATE-VERIFIER-001`、`RW-CAND-077`、`RW-CAND-081`、`RW-CAND-095-AGGREGATE-VERIFIER-001`、`RW-CAND-102`、`RW-CAND-106`、`RW-CAND-127`、`RW-CAND-130`、`RW-CAND-137`、`RW-HELM-KEDA-HTTP-LOGGING-001`、`RW-HELM-KEDA-RBAC-DISABLED-001`）和 `R4-PROVIDER-HELM-408`。

- **原因**：这些冻结包的评估目录把 Broken 归档存成 `source.tar.gz`（R1 的 11 案）或 `broken-source-v3.tar.gz`（408），而锁行 `score_public_identity` 一律写 `broken-source.tar.gz`（值是适配器声明的 Broken 摘要，摘要本身是对的）。`bind_score_assets` 按摘要找 Broken 归档，所以绑定成功；`score_binding` 却要求文件名和摘要同时相符，于是拒绝。
- **修正**：只改 `live.score_binding` 里 `score_public_identity` 的核对。对键 `broken-source.tar.gz`，除原有的文件名加摘要外，还接受“绑定里声明的 Broken 归档摘要等于该摘要，并且该归档文件在绑定的文件表里摘要也相同”。归档摘要才是身份，后面的评分命令行核对仍要求声明的 Broken 路径与摘要一致。其他键（如 `adapter.json`）仍要求文件名和摘要同时相符，没有变化。
- **没有改动**：冻结包、受控评分交接包、锁行（`main140_score_locks.json` 原样）。
- **测试**：`tests/test_score_binding_identity.py` 覆盖文件名为 `source.tar.gz` 或 `broken-source-v3.tar.gz` 且摘要相符时通过，摘要不符时失败，适配器改名或缺失时失败，原有 `broken-source.tar.gz` 命名仍通过，且该豁免不适用于其他键。

## 正式入口复核（2026-12-11，无模型请求，无正式评分）

在一台 Linux amd64 主机上全新克隆本分支，按 [安装与运行](COLLABORATOR_SETUP_ZH.md) 原样执行，环境为 rootless Docker 29.1.3、containerd 镜像库、`CPUCfsQuota=true`。

| 步骤 | 结果 |
| --- | --- |
| 两份摘要清单 `sha256sum --strict -c`、依赖安装、`live.py prepare --help`、`score_admin.py --help` | 通过 |
| 公开输入：R1/R2 Release 资产与本分支随附公开输入逐文件比对，两种来源各装配 6 案比对装配树 | 一致 |
| `stage_benchmark.py` 装配 R1、R2 共 60 案（公开输入取自 Release） | 60/60 |
| `bind_score_assets.py` 对受控评分包登记 60 案 | 60/60 |
| `live.py prepare --mode pairs`、`live.py preflight`、`score_admin.py --describe` | 60/60（含上节修正后的 12 案） |
| 无付费冒烟：OTEL（`qualify.py`）、`RW-CAND-067` 与 `RW-CAND-166` 的 Helm 冒烟（`qualify_benchmark.py`） | 通过 |

- 用到的镜像均按锁内摘要解析：`python@sha256:bab1b7ef…`、`python@sha256:2d97f691…`、`golang@sha256:a688600c…`、`alpine/helm@sha256:76c375ee…`、`alpine/helm@sha256:c6d8088d…`，以及自制 `contractedge/r1-helm-cli`（`sha256:280008a6…`，见 [资产入口](DEVELOP_ASSET_INDEX_ZH.md)）。
- `RW-ARGO-ROLLOUTS-4604` 的 `result_contract` 已写入管理员绑定和批次冻结；`score_admin.py --describe` 的输出不显示该字段。
- **未验证**：真实模型运行与正式评分、管理员主机权限探针、score plan（候选封存后才生成）中的合同字段。
