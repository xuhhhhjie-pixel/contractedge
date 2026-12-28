# 评测修订的离线配对核查

使用 `system/scripts/audit_calibration_pairs.py` 比较两版判据对同一批定向样例的判定。程序只读两个 JSON 索引，在标准输出写入一个汇总。程序不运行被评程序，不签发资格、修改实验结果或替换参考答案。

## 先确定样例与真值

先依据题面和独立的观察事实，标明哪些实现满足要求，哪些实现明确违反要求。每项记录缺陷源码、补丁和两版评测资产的身份。允许正确实现使用不同的代码结构。对任务文字有多种合理解释的样例，另列为待审。明确区分设计修订时已知的反例、后加的诊断样例和独立检验集。

把原始设计记录及所用版本锁定并另存摘要。事后为便于审计而编制的投影要引用原设计及其生成时间，如实说明投影制作的时间。先看到结果再补写的投影本身无法证明预先登记。

## 在受控端制作索引

所有摘要字段均用完整的小写十六进制 SHA-256。输入采用 UTF-8 编码，每个文件含一个对象。禁止重复字段和额外字段。

| 索引 | 字段 | 内容 |
|---|---|---|
| 计划 | schema、design、items | schema 为 `calibration.plan.v1`。design 为原设计文件的摘要。items 为非空数组。 |
| 计划中的一项 | id、expected、task、source、patch、before、after | id 是该补丁的唯一代号，由 1 至 128 个英文字母、数字、点、下划线或短横线组成。expected 为 correct 或 incorrect。task、source、patch 分别是任务、缺陷源码和补丁摘要。before 与 after 为同一任务下两个不同版本的完整评测资产绑定摘要。 |
| 证据 | schema、design、runs | schema 为 `calibration.pairs.v1`。design 与计划相同。runs 为数组，允许为空。 |
| 一次观察 | id、side、task、source、patch、tree、evaluator、receipt、status | side 为 before 或 after。前三种内容摘要必须与计划匹配。tree 为独立核实的候选树摘要。evaluator 为该侧资产绑定摘要。receipt 为本次唯一判定原件的摘要。status 为实际结果分类。 |

导出前，由有权访问受控原件的人员复核输入与版本、候选树、实际执行环境、评分入口、运行退出及回执内容，再将其投影为上述最少字段。脚本检查索引内部的一致性。原件真实性、标签正确性、环境等价和运行独立性需要单独的证据。不得把失败尝试覆盖成新调用。独立重复实验使用独立索引并单列所有尝试。未取得可绑定的回执时保留原计划位置，在 runs 中留缺，并在单独的事件记录中说明原因。

## 原样转交输出的完整性

仅对约定逐字节转交非空输出的入口，在制作索引前调用同文件的 `verify_observation(captured, observed, capture_sha256, observation_sha256, observation_bytes)`。传入同一次运行的采集原文、判据实际读取的观察文件、各自登记的 SHA-256 和登记的观察字节数。函数要求两份内容一致且与各自记录匹配。若捕获后损坏，保留技术异常和原始判定，暂停采纳这份判定。

该检查不访问其他候选，也不把参考答案的长度或内容用作要求。程序自己少输出一个对象、采集前内容不全、日志经过合法转换或两份记录的信任来源不明，均需另行核查。只读命令行只消费索引，无法代替原件核对。

## 复算

从仓库根执行。两份预期摘要应取自独立留存的记录。

```sh
python3 -B system/scripts/audit_calibration_pairs.py \
  --plan "$PLAN" --plan-sha256 "$PLAN_SHA256" \
  --evidence "$EVIDENCE" --evidence-sha256 "$EVIDENCE_SHA256"
```

- 身份错绑、重复的补丁或回执、同一棵树的相反真值、重复调用及未知类别，均导致命令报错。
- 只有 PASS 和 SEMANTIC_FAIL 参与配对。BUILD_FAIL、UNKNOWN、INFRA_ERROR、TIMEOUT、INVALID_PATCH、EXECUTION_FAIL、BUDGET_EXCEEDED、INVALID_OBSERVATION、UNCLASSIFIED、BYPASS_ATTEMPT 与缺项保留在 excluded_pairs。命令成功只表示汇总可读，需另查 complete 和缺失数。
- patches 按任务与补丁统计。trees 按任务与候选树去重，同一树的多份补丁必须两侧均有判定且同侧判定一致。有一处缺失即在树口径下整组记缺。若两侧都没有可核验的树，报告 unresolved_trees 并将整份树统计置为 null，以免推算分母。
- correct 统计能否接受符合要求的实现，incorrect 统计能否拒绝已知错误。planned 是计划数，paired 是行为判定完整的配对数。before 和 after 分别报告在这同一子集上的正确判定数。gains 与 losses 分别计数从误判转为正确、从正确转为误判的样例。complete 描述数据齐备性，允许存在误判或退化。

同一任务的多个定向变体往往相互关联。报告任务数和每个任务的分子、分母，解释样例构造及覆盖边界。不能用定向修复的结果估计全库误判率或智能体修复率。

## 独立回归

```sh
python3 -B system/tests/test_audit_calibration_pairs.py
```

测试只包含合成的标识和结果，不需要网络或容器。

## 按已登记的观察格式补查

在独立复核环境中，先用 `verify_observation` 比对本次捕获和实际传入的内容。调用 `audit_observation_format.verify_json_format` 可对已确认格式的有限字节流做第二项检查。先核实读取端的约定再选择模式，传入参数仅来自锁定版本。不要按候选输出猜测格式。以下为合成示例。

```python
from audit_observation_format import verify_json_format

verify_json_format(b'{"samples":[1]}', mode="document", root="object")
verify_json_format(b'[1]\n[2]', mode="json-lines", root="array", count=2)
verify_json_format(b'log\nRESULT [1]', mode="prefixed", root="array", selector="RESULT ")
verify_json_format(b'log\n{"samples":[1]}', mode="last-object", root="object", selector="samples")
```

`document` 消费整份 JSON。`json-lines` 检查逐行记录与规定的非空行数。`prefixed` 只接受一条带指定前缀的记录。`last-object` 选择最后一个仅含指定键的对象，若另给出 `tag` 则选择最后一个指定字段等于该字符串的对象。其余日志不参加严格判读。选中后按原文检查根类型、嵌套重复字段和非法数值常量。对明确允许日志的入口，追加合法日志应单列对照。若有独立旁证绑定原文摘要，应同时核实旁证。

失败会抛出 `ValueError`。复核工具不作行为归因，不能替代身份核验、独立评测或原协议对无效候选输出的处理。对 YAML、二进制和其他格式不适用。应在有内存、输入长度、时间和访问权限限制的离线环境中使用。未修改正式评分入口。

```sh
python3 -B system/tests/test_audit_observation_format.py
```
