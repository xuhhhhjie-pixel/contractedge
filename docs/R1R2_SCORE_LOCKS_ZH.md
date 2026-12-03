# R1 v4.2 / R2 v2.1 评分登记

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
- R1 沿用 `r1-v4.2-public-tasks.zip`。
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

由 [gen_r1r2_score_locks.py](../system/scripts/gen_r1r2_score_locks.py) 从冻结包生成，输入为 [spec](../system/release/r1r2_score_locks.spec.json)，逐案来源记在 [report](../system/release/r1r2_score_locks.report.json)。生成器只读冻结包，不调用评分器。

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
