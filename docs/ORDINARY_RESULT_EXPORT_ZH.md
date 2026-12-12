# 普通组实验的只读结果导出

`system/release/export_arm_results.py` 从现有轮次冻结和监督端收据读取数据。它不启动生成、公开验证、评分或 GT 计算。导出使用 `result_contract_v2.json`。上一版本字段定义继续供旧消费者使用。调用环境安装仓库的锁定依赖，使用具有相应收据读取权限的私有目录。

```bash
ROUND_SHA256="$(sha256sum "$CE_ROUND/ROUND.json" | cut -d' ' -f1)"
"$P" system/release/export_arm_results.py --round "$CE_ROUND" --round-sha256 "$ROUND_SHA256" > "$PRIVATE_EXPORT"
```

结果始终按计划臂列行，验证轮次、单元、角色、运行身份、评分身份和配置摘要。通过独立评分结果、封存补丁和原始结果摘要的交叉核验给出行为判定。陪测或替身保留工程标记，不进入正式统计。技术停止仍记录原始退出、评分分类和实际消耗。任何未开始的后继保留在分母，状态为 `UNSTARTED`。缺失值可在 `null_reasons` 中追溯。

| 字段 | 实际出处与确认条件 |
| --- | --- |
| 派发与拒绝 | 控制器关闭记录、`provider-attempts/*/transport_entry.json`、本地固定响应的 transport 记录和 `admission_stop.json`。未正常关闭时仍保存已确认派发计数，最终派发总数可为未知 |
| token 与费用 | 经 transport 摘要验证的 provider 用量及已结算账本。缓存命中、未命中为输入明细。费用列分别记录预约、已结算、未结算 |
| 交付与补丁 | 写入关闭收据、封存收据、候选与重放 Git 树和实际补丁摘要。空补丁、文件数、增删行数从封存内容取得 |
| 独立评分 | 评分运行的 `RESULT.json`、`SCORER_STARTED.json`、规范结果摘要和评分阶段退出收据。BUILD_FAIL 与语义失败分开 |
| 耗时 | 控制器结果或退出收据、公开启动与工具收据、评分阶段墙钟（含评分预检）。端到端使用准备阶段开始和完成或终止归档收据。公开检查耗时包含在控制器墙钟。逐案之和与观察到的整体区间分别保存 |
| 资源 | 现场预检容量和导出时的普通文件数、逻辑字节。既有正式流程未采集的 CPU 秒和峰值 RSS 为未知 |
| GT | 独立评价端用原 `patch_line_prf_v1` 计算，交叉绑定同案、候选 SHA-256 和 Broken SHA-256。LEMOD 参考值记录在独立字段 |

采用私有 GT 导出时，可增加 `--gt-index "$PRIVATE_GT_RESULTS"`。输入是按 `run_id` 索引的评价端已计算记录，包含 `metric`、`status`、`candidate_sha256`、`broken_sha256`、`reference_sha256` 和 P/R/F1。评价端须保留参考登记及同 base 来源证明。导出器校验传入的身份，并且仅在合法封存后关联指标。GT 文件、真实批准、原始评估结果和运行料不得上传到仓库。

统计的计划分母用于主结果。独立 PASS、合法交付且 PASS、合法交付、评分调用、行为判定与 GT 覆盖率都保留。本版输出分子与 `planned` 供统一计算比率。费用、请求、耗时和 P/R/F1 保存有效观测数、计划内缺失数、合计、均值及中位数。未来研究组只与同案匹配的共同合同键比较。 [共同实验合同](BASELINE_CONTRACT_ZH.md)
