# R3–R5 评分交付与受控装配

评分代码分三层。GitHub 维护分支交付评分绑定、一次性领取、权限预检和结果规范化。数据集管理员按评分锁发放匹配的 `evaluation/` 和 `tools/`。候选生成侧只装配公开任务白名单和公开执行工具。

| 轨道 | 公开来源 | 当前登记 |
| --- | --- | --- |
| R3 | v1 完整包与 v3.3 公开覆盖层。小型工程公开包另见系统资产锁 | 30 案中 27 案具备普通／研究完整资格。v3.3 受控资产由评估管理员提供 |
| R4 | v1 完整包、v3.3 有资格的公开增量和 v3.4 新发布 | 30 案中 15 案具备普通／研究完整资格。按逐案评分锁取得准确版本 |
| R5 | v1 完整包、v3.3 有资格的公开增量和 v3.4 新发布 | 30 案中 8 案具备普通／研究完整资格。按逐案评分锁取得准确版本 |

公开历史完整包可下载，其中包含评估材料。仅在离线管理员根处理。增量和重建 Release 的名称、覆盖、摘要以对应版本索引为准。有效案例中的评分绑定以当前维护锁为准，请求管理员提供与锁一致的文件和镜像。下载历史整包或通过公共检查均不能替代有效版本的受控验收。 [逐案资格](../system/release/CASE_QUALIFICATION.json) · [评分锁](../system/release/main140_score_locks.json) · [发布资产索引](DEVELOP_ASSET_INDEX_ZH.md)

## 下载与登记

1. 从 [v1 完整发行](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/benchmark-v1-20261019) 下载 `BENCHMARK_ASSETS.json`、`SHA256SUMS` 和相应轨道的所有分片。按 manifest 中的分片次序、字节及摘要拼接，并检查完整包摘要。可在冻结的 GitHub 数据集提交检出 [发行下载器](https://github.com/xuhhhhjie-pixel/contractedge/blob/c23f3baab3e1e59371912b6f783ddbbc37e969e4/tools/download_benchmark.py) 使用其 `--help` 确认输入。对照 [R3 v3.3](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r3-v3.3-20261125)、[R4 v3.4](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r4-v3.4-rebuilt-20261126) 和 [R5 v3.4](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r5-v3.4-rebuilt-20261126) 的版本索引取得并验证相应增量。按任务公开 manifest 选择公开目录，使用 `stage_benchmark.py` 装配。准备 BASELINE 时，能独立下载的小型原发布案例也可通过 `assets.py` 装配。
2. 管理员从内置或补充评分锁取得预期镜像标识、`evaluation` 与 `tools` 的相对文件和摘要。使用登记的 OCI 来源、平台和 digest，或者管理员提供的 OCI 归档。在将要运行评分的同一 rootless daemon 执行 `docker image inspect <登记标识> --format '{{.Id}}'`，严格比较锁中的值。导入镜像而 ID 不匹配时停止，tag 不能代替身份。为私有评分工具和内容使用独立目录、限定读权限。管理员绑定会检查所有文件与镜像，避免用本机路径存在或本机 tag 作为证明。
3. 使用下面的命令建立新受控登记。准备后 `--describe` 检查登记匹配、输出资产数量和适配器哈希，确认实际评分调用为零。

```bash
"$P" system/release/bind_score_assets.py --case "$CASE" \
  --evaluation "$RESTRICTED_EVALUATION" --tools "$RESTRICTED_TOOLS" --admin "$CE_WORK/admin"
"$P" system/release/score_admin.py --describe --batch "$BATCH" --freeze "$FREEZE" --slot "$SLOT"
```

## 交接与导出

有覆盖正式评分的明确授权且 Live 完成合法封存后，按[正式操作说明](DEPLOY_ZH.md)由监督入口发起评分。若是单独授权的既有普通交接，管理员按原合同运行 `score_admin.py`（去掉 `--describe`）生成与封存身份绑定的评分冻结，再用其同目录正式批准执行 `supplemental_score_launch.py --freeze ... --authorization ...`。当实际调用状态未知时保留领取和收据，后继按合同停止。原历史评分与符合条件的恢复首次评分是独立记录。

管理员保留原始 `RESULT.json`、`INVOCATION.json`、`CLAIM.json` 和适用的进程收据，生成派生导出。公开的基本字段包括 run/slot 身份、封存补丁摘要、官方状态、原因、确认的调用数和允许披露的用量。使用 `summarize.py "$BATCH"` 作读回索引，再按[结果字段合同](../system/release/result_contract_v1.json)附带实际采集的来源与阶段时间。缺少收据或计量填 null。私有断言、GT、命令中的管理员路径和原始评分日志留在评价侧。BUILD_FAIL、未知和未评分分别记录，只有独立 PASS 与 SEMANTIC_FAIL 能给出已判定行为。

## R5 普通组补充评分登记

本增量登记 RW-ALERTMANAGER-4705、RW-DAPR-9173、RW-KUBE-STATE-METRICS-2918 的既有评分器，仅供 BASELINE 使用。维护登记固定当前公开用例、适配器、Broken、镜像、管理员文件摘要及 BASELINE 阶段资源。阶段下限沿用已登记评分交接的容量口径，以各案源码及已登记归档大小计算，并在当前运行站点验证。正式 RESEARCH 装配仍需独立的阶段登记。

验收复用已发布的评分版本和校准，使用固定回复完成新候选的公开执行、封存、重放和 rootless 挂载权限核对。管理员装配与 `--describe` 均在隔离目录完成。本增量不包含评估文件、参考补丁或运行批准。
