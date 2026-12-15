# R3–R5 GT 发布核验

对应版本 `r3r5-gt-20261216`。行相似度与行为评分分别执行。发布核验没有调用模型或重新运行行为评分器。

| 轨道 | 原始位置 | 独立应用通过 | 参考新增行 | 参考删除行 | 参考字节 |
| --- | --- | ---: | ---: | ---: | ---: |
| R3 | 61–90 | 30/30 | 2,295 | 949 | 277,167 |
| R4 | 91–120 | 30/30 | 1,373 | 559 | 140,553 |
| R5 | 121–150 | 30/30 | 901 | 398 | 114,251 |
| 总计 | 61–150 | 90/90 | 4,569 | 1,906 | 531,971 |

## 逐案复核

1. 逐案核对 [r3r5-score-20261215](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r3r5-score-20261215) 的清单、有效任务、源码、基础提交和 Git 树、种子及可编辑范围。评分清单 SHA-256 为 `a6dff3d496418444f5dd80062a3ec6e81603d1dee079efdd0877982610019872`，原独立评分版本表 SHA-256 为 `a420a1d07e484fdb98c5bfc01696cde49ac3383f887d37568730a66707d78d3b`。
2. 用 `ce100.py`、`ce3.py` 的实际发布入口检查公开文件并在独立空目录初始化每案的缺陷源码。校验 GT 原件及版本摘要，执行 `git apply --check`，再用任务入口校验文件范围和实际应用。核对应用前后的 Git 树，记录在 `git_tree`、`applied_tree` 两列。90 份文件均非空且 SHA-256 互异。对照交付格式的隔离样例通过原行为评分包的 `score.py audit --all`。此次只检查交付，不产生独立 PASS。
3. 对照 [第二批差异表](https://github.com/xuhhhhjie-pixel/contractedge/blob/baseline100-public-20261214/benchmark/baseline100/index-differences.json) 和 [第三批差异表](https://github.com/xuhhhhjie-pixel/contractedge/blob/baseline-batch3-public-20261215/benchmark/baseline-batch3/index-differences.json)，逐项复核 11 处已记录版本差异。7 案仅任务摘要变化，4 案的源码归档与任务摘要均变化，分别是第 96、100、125、134 案。此处的比较对象是 [旧分类索引](https://github.com/xuhhhhjie-pixel/contractedge/tree/6a9e78dd301404320dba7508565241100b6463d1/benchmark)。有效发布任务与评分包 90/90 一致。
4. 对每案自比、空补丁及可对照的已封存候选分别计算两组 P/R/F1，与原指标实现、固定版本上游 `get_linePRF` 交叉复核。90 份自比均为 1，90 份空补丁均为 0。历史可复核候选共 87 份，全部与归档指标逐项一致。另外 3 个位置没有可用于这项历史对照的候选，参考补丁均已完成独立应用和指标自检。历史候选及逐案实验分数不随包发布。

## 参考处理

- 定义以任务登记的有效参考为准。`task_projection=True` 的 7 案使用经登记的任务范围投影，见第 79、81、102、124、148、149、150 案。该字段与格式处理独立。
- 87 案沿用登记的 Git diff 格式。第 73 案 Flux 和第 148 案 HAProxy 去除 Git 邮件封装，第 131 案 Istio 补入缺失的 Git 文件头。3 案均在对应初始树上分别应用两份文件，确认完整 Git 树相同。
- 下载后执行 `python3 -B similarity.py verify` 会检查内层校验清单、索引、90 个文件的 SHA-256、格式、编辑范围、行数和自比及空补丁结果。这个离线检查不下载源码，不重复上述全量应用试验。
- 在工具源码目录可以用 `python3 -B -m unittest discover -s tests -v` 运行合成回归。将本版已解包且通过校验的目录作为 `--from-dir`，执行 `python3 -B pack.py --from-dir /data/contractedge-r3r5-gt --out /tmp/new-gt.tar.gz` 可从固定文件清单重建压缩包。比较内层 SHA-256，压缩字节另取决于 Python 与 zlib 版本。
