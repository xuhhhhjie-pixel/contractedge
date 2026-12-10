# R1 v4.3 / R2 v2.1 评分登记

本文先记录 2026-12-04 登记的 R1 v4.2 与 R2 v2.1，再记录 2026-12-10 的 R1 v4.3 增补（见 [R1 v4.3 增补](#r1-v43-增补2026-12-10)）。

## 结果

| 项 | 改动前 | 改动后 |
| --- | --- | --- |
| 登记案例 | 140 | 148（加入 R2 v2.1 追加冻结的 8 案） |
| 评分锁 | 45 | 100（R1 29、R2 26） |
| 卡在 `EXTERNAL_CURRENT_ADMIN_QUALIFICATION` 的案例 | 50 | 0 |

- **R1 29 案、R2 26 案**：已登记评分锁。`asset_registration` 记为 `TASK_AND_OPAQUE_ADAPTER_HASH_VERIFIED`。剩余要求与本仓库同类 R3–R5 案例一致，为 `ADMIN_PERMISSION_AND_CANDIDATE_HANDOFF_PENDING`，即需要在管理员主机上完成权限探针。
- **R2 3 案**（`RW-ARGO-ROLLOUTS-4604`、`RW-CLUSTER-API-13937`、`RW-KYVERNO-17395`）：评估清单带 `runner_entry`，评分走 `case_runner`，适配器不是 artifact adapter v2/v3，`score_permission_tools` 无法加载，因此没有登记锁行。这 3 案记为 `NATIVE_ADMIN_SCORE_ADAPTER_OR_PERMISSION_QUALIFICATION_REQUIRED`，与本仓库其他 dedicated 评分缺口同类。`RW-SOURCE-CONTROLLER-1904` 未冻结，不登记。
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

**评分侧**：受控评分交接包 `r1r2-score-restricted-20261204` 含隐藏判据，不进入 Git，由数据集维护者私下提供。
- 包内有 `R1/`、`R2/` 两个子目录，各含 `evaluation/`（只有锁内文件和对应的 `manifest.jsonl` 行）和 `tools/`。
- 顶层 `SHA256SUMS` 逐文件给出摘要，共约 5.1 GiB。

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
- 3 个 runner 型案例的评分登记需要扩展评分交接合同，才能支持 `case_runner`。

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

- **评分侧**：受控评分交接包 `r1r2-score-restricted-20261204` 不含 166。需要把冻结包 `evaluation/R1/RW-CAND-166/` 下 4 个锁内文件（`adapter.json`、`broken-source.tar.gz`、`evaluator.tar.gz`、`public-inputs.tar.gz`）和 `manifest.jsonl` 中 166 的一行补入交接包的 `R1/evaluation/`，并更新交接包的 `SHA256SUMS`；工具与 v4.2 相同，不用补。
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
