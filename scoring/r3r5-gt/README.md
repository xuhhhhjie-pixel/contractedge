# ContractEdge R3–R5 参考补丁与行相似度

[下载 90 份 GT 和离线工具](https://github.com/xuhhhhjie-pixel/contractedge/releases/download/r3r5-gt-20261216/contractedge-r3r5-gt-20261216.tar.gz) · [外层校验清单](https://github.com/xuhhhhjie-pixel/contractedge/releases/download/r3r5-gt-20261216/GT_SHA256SUMS) · [逐案版本表](GT_CASES.csv) · [核验范围](VALIDATION_ZH.md) · [行为评分包](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r3r5-score-20261215)

**先完成生成并保存交付，再下载本包。** 请将 GT、工具和输出放在独立评价目录，禁止将它们挂载或索引到模型、检索服务和生成容器。使用已完成的实验时，可以直接读取原交付，无需重新生成或重新进行行为评分。公开参考可能影响今后的盲测，请记录隔离方式和版本。

| 范围 | 原始位置 | 第 2 批 | 第 3 批 | GT |
| --- | --- | ---: | ---: | ---: |
| R3 | 61–90 | 30 | 0 | 30 |
| R4 | 91–120 | 10 | 20 | 30 |
| R5 | 121–150 | 0 | 30 | 30 |
| 合计 | 61–150 | 40 | 50 | 90 |

## 1. 下载并核验

需要 Python 3.10 或更高版本。解包后用标准库离线计算，无需 Docker、模型、密钥或行为评分环境。GitHub 自动生成的 `Source code` 只提供源码和索引，GT 位于上方的单独附件。以下命令在新的评价目录执行。

```bash
set -eu
url=https://github.com/xuhhhhjie-pixel/contractedge/releases/download/r3r5-gt-20261216
pkg=contractedge-r3r5-gt-20261216.tar.gz
curl -fL --retry 3 -O "$url/$pkg"
curl -fL --retry 3 -O "$url/GT_SHA256SUMS"
grep -F "  $pkg" GT_SHA256SUMS | shasum -a 256 -c -
tar -xzf "$pkg"
cd contractedge-r3r5-gt
python3 -B similarity.py verify
```

Linux 若无 `shasum`，可把校验命令末段换成 `sha256sum -c -`。成功时 `verified` 为 90，`by_track` 各为 30。可选运行 `python3 -B similarity.py verify --score-dir /data/contractedge-r3r5-score`，核对另行解包的 `r3r5-score-20261215` 原始清单和全部案例身份。此操作只读清单。

## 2. 对已有提交计算相似度

### 一份 Git 补丁

```bash
python3 -B similarity.py score --case 67 \
  --patch /data/submissions/candidate.patch --out "$HOME/ce90-lines/one-67"
```

用实际文件替换示例路径。案号可用 `67` 或 `R3-KUBESPAWNER-654`。单份裸补丁只校验 Git diff 格式和编辑范围，记作 `RAW_UNBOUND`。请另核实来源和初始版本。需要核对基础提交、任务摘要及补丁身份时，请使用下面的批量入口。

### 两个方法的原始交付

`ce100.py` 与 `ce3.py` 交付结构为 `DATA/handoff/<method>/<case_id>/{submission.json,candidate.patch}`。替换下列两条输入路径和方法目录名。结果目录必须是交付目录以外的新目录。

```bash
set -eu
H2=/data/ce100/handoff
H3=/data/ce3/handoff
OUT="$HOME/ce90-lines/run-01"
for method in swe-agent openhands-codeact; do
  python3 -B similarity.py score --all --method "$method" \
    --handoff "$H2" --handoff "$H3" --out "$OUT/$method"
done
```

单个方法只运行一次 `score` 即可。`--all` 只取本包的 90 案。也可选 `--batch 2`（40 案）、`--batch 3`（50 案）、`--track R3`、`--track R4`、`--track R5` 或重复给出 `--case`。R4 横跨两批，请传入两处交付目录。工具只读提交，验证方法、案号、位置、任务、种子、基础提交与树、文件范围、补丁摘要及大小。重复来源、身份不符、文件不齐或格式错误会报错并停止写出。完全没有匹配的提交时，请检查方法名和路径。

## 3. 查看结果

| 文件 | 内容 |
| --- | --- |
| `results.csv`、`results.json` | 每案一行，两组 P/R/F1、匹配行数、候选与 GT 摘要、交付及计算状态 |
| `summary.json` | 整体和各类别的计划数、计算数、缺失数、空补丁数及可计算案例宏平均 |
| `GT_CASES.csv`、`index.json` | 逐案版本、初始源码及树、任务摘要、参考路径、参考摘要、应用后树和格式处理 |

- `precision`、`recall`、`f1` 是 `patch_line_prf_v1`。按文件路径、增删方向和原始行文本匹配，重复行按两边较小的次数计入。只看 Git hunk 的增删行，不比较行号和上下文。若候选改了 3 行，GT 改了 5 行，其中 2 行匹配，则 P 为 2/3，R 为 2/5，F1 为 4/8。
- `lemod_precision`、`lemod_recall`、`lemod_f1` 是普通组使用的 LEMOD 行文本口径。对增删行去空白、去空行、去重后计算集合交集，忽略路径和增删方向。见[上游版本和参数](THIRD_PARTY_NOTICES.md)。
- `EMPTY` 表示真实提交的零字节补丁，与本包非空 GT 的两组得分均为 0。`MISSING` 表示没有该案交付，分数在 JSON 为 `null`，CSV 留空。宏平均只使用 `COMPUTED` 行，包含真实空补丁。比较两个方法时，对齐同一个案号、源码、任务及参考摘要，只在双方均可计算的交集比较，并列出覆盖率。
- 行相似度衡量与登记修复的文本重合，功能等价的另一种实现也可能得低分。独立行为结果继续使用 `score.py`。按同一方法、案号和候选补丁摘要关联两份输出，分开报告相似度与 PASS。

## 4. 直接使用参考文件

每案一份 UTF-8 Git diff，路径为 `references/<R3|R4|R5>/<case_id>/reference.patch`。可按 `GT_CASES.csv` 的 `reference` 定位，读取前核对 `reference_sha256`。该字段总是指向实际交付字节。`registered_sha256` 记录登记时的文件摘要。`source_format_sha256` 仅用于追溯三份格式处理过的原件。不要把参考补丁当作候选交付。

本包对应[第二批的有效任务](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/baseline100-public-20261214)和[第三批的有效任务](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/baseline-batch3-public-20261215)。旧分类索引有 11 案差异，见版本表的 `category_index_difference`。请保持实验中实际使用的初始版本。

[发布与来源](THIRD_PARTY_NOTICES.md) · [逐案检查及边界](VALIDATION_ZH.md)
