# 封存后怎样核对行参考的使用范围

这项检查只复用既有 `patch_line_prf_v1`。公开侧程序不读取本清单。历史成绩、独立行为判定、训练或修复输入和正式运行默认配置均保持原样。

适用场景是同一批任务有不同题面或评分版本，或者某个旧参考已经被行为反例否定。评价人员应先确定每个任务适用的版本和参考，再查看拟比较的候选。两组使用同一份参考清单。旧结果需要独立保留，不能把版本不一致的记录直接归到新一轮。

## 必须由评价人员先完成的核验

1. 在受控环境核对任务、源码、评分版本、参考来源及行为校准，确认参考在相同起点应用后的 Git 树。历史邮件补丁如需去掉外层封装，另存原件摘要，并证明前后应用结果一致。
2. 独立验证每份候选的交付、封存、重放、原始摘要和任务归属。即使两份候选是相同的空文件，两份交付收据也应可区分。不得仅凭某个文件存在认定提交有效。
3. 从两个独立的核验结果生成参考清单与候选清单。保存计划位置及两个清单的可信 SHA-256。禁止用参考清单中的新题面或新评分版本填补原候选缺失的身份。正式评分失败与行指标缺失分开报告。
4. 将文件放在受控、不可被模型或并发写入者修改的目录，补丁对象按 SHA-256 直接命名。清单、对象、逐项输出均留在评价侧。

程序只能比较两个已核验投影中的记录，并检查提供的补丁字节。它无法自行证明交付合法、原参考正确、发布者许可、工作区起点或 Git 树生成过程。调用者提供的清单摘要须由独立可信记录取得。

## 输入格式

使用 UTF-8 JSON。清单字段全集、结构错误处理和合成例子见 `system/tests/test_audit_line_references.py`。每个 SHA-256 是 64 位小写十六进制字符串。当前项目的 Git 树 ID 为 40 位。

参考清单头部使用 `schema=contractedge.rq1.line_reference_policy.review.v1`、`freeze=review_only`、`metric=patch_line_prf_v1`、`timing=after_seal_only`、`missing=null`。其中 `missing` 的取值为字符串 `"null"`。字段 `preconditions` 按以下顺序列出七个字段。

```json
["position", "case", "source_sha256", "task_sha256", "score_adapter_sha256", "line_reference_sha256", "result_tree"]
```

`rows` 按原位置从 1 连续编号。每行包含以上七项、原题面 `old_task_sha256`，以及表中三项。表中“留空”均指 JSON 的 null。

| disposition | eligible | exploratory_sha256 | 主参考及对应树 |
|---|---|---|---|
| retained | true | 留空 | 两项必须齐全 |
| blocked_contradiction | false | 仅登记备选摘要，本程序不会用它替代主参考 | 两项留空 |
| unresolved_origin | false | 留空 | 两项留空 |

候选清单使用 `schema=contractedge.rq1.candidate_pool.review.v1`、`arm=BASELINE` 或 `arm=RESEARCH`。另含按原序固定的整数数组 `positions` 及同序 `rows`。每行包含上述七字段和 `candidate_sha256`、`seal_sha256`。这两项须同时存在或同时留空。未运行、未封存等位置保留，具体执行状态由主实验记录说明。主参考停用时，候选清单也不得向该任务传入任何行参考或结果树。

## 复算与解释

从仓库根目录，使用 Python 3.10 或以上版本，`REPORT` 指向新的、受控的输出文件。

```sh
umask 077
set -C
python3 -IB system/scripts/audit_line_references.py \
  --policy "$POLICY" --policy-sha256 "$PINNED_POLICY_HASH" \
  --cohort "$COHORT" --cohort-sha256 "$PINNED_COHORT_HASH" \
  --objects "$PATCH_OBJECTS" > "$REPORT"
```

只在退出码为零时使用输出。若结构或文件摘要错误，命令拒绝整个输入。正常输出保留计划行，按停用参考、无封存、缺少参考指针、版本或身份不一致的次序给出一个主要缺失原因。同时记录每行的 `mismatch`，所以 `mismatched_rows` 和 `policy_exclusions` 可能重叠。不能把它们相加来推算可用数。

`macro_f1` 是可计算行的 F1 算术平均。空候选与非空参考的 F1 为 0。没有任何文本增删的参考不能表示行级目标。所有位置都不能计算时，均值留空。新旧清单交叉测试的可算数只表明两个清单的兼容范围，不能据此重新选择主样本或更新已发布的实验结果。
