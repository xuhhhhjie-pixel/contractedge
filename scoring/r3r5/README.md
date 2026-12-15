# ContractEdge R3–R5 独立评分包

[下载独立评分包](https://github.com/xuhhhhjie-pixel/contractedge/releases/download/r3r5-score-20261215/contractedge-r3r5-score-20261215.tar.gz) · [校验清单](https://github.com/xuhhhhjie-pixel/contractedge/releases/download/r3r5-score-20261215/SHA256SUMS) · [发布页](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r3r5-score-20261215) · [90 案版本表](CASES.csv)

已完成模型实验的协作者可以自行评分。每个案例输入一份 Git 补丁，输出原评分器结果、逐案表格和汇总。无需申请管理员评分权限、登记运行轮次或提供模型密钥。评分不会调用模型。

**先生成补丁，再单独评分。** 公开发行包包含评测规则。请把它放在生成工作区之外，生成时不要向模型、检索服务或执行容器挂载评分目录、结果或日志。建议使用独立的评分账户或机器，保留生成结束时两份交付文件的摘要。使用本包的实验请注明评分规则公开及是否隔离。

## 1. 选对任务和版本

| 公开任务包 | 在原 150 案中的编号 | 本包可评分数量 | 选择命令 |
| --- | --- | ---: | --- |
| [第二批任务包](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/baseline100-public-20261214) | 61–100 | R3 共 30 案，R4 共 10 案 | `--batch 2` |
| [第三批](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/baseline-batch3-public-20261215) | 101–150 | R4 共 20 案，R5 共 30 案 | `--batch 3` |

本包覆盖 **R3、R4、R5 各 30 案**。第二批中的第 51–60 案属于 R2，不在本包内。按 `primary_class` 选类，一些案例 ID 以 `RW-` 等前缀开头。`--track R4` 跨两个交付目录，`--all` 仅覆盖这 90 案。

- R3 使用 `r3-v3.3-20261125`，R4 使用 `r4-v3.4-rebuilt-20261126`，R5 中 29 案使用 `r5-v3.4-rebuilt-20261126`。第 124 案 `CRI-O-7954` 按原登记使用 `v1-ce-v3.3-20261124` 评分。交付版本与评分版本分别列在 `CASES.csv` 的 `case_version` 和 `score_release` 中。
- 补丁应针对对应发布包内的初始源码生成。`handoff` 模式会逐一核对任务版本、基础提交和源码树。单个裸补丁没有这些元数据，工具会按指定的案例尝试应用。
- 同一目录下的 `manifest.json` 固定了每案的源文件、任务、镜像、可编辑路径、评分入口及摘要。请勿混用其他版本的索引或缓存。

## 2. 下载和安装

使用 Linux x86-64、Python 3.10、Git 和本机 rootless Docker。Python 入口只用标准库。Docker 需使用 containerd 镜像存储，以便按发布的 OCI 摘要识别镜像。启动前请确认 `docker info` 可用。完整安装建议为缓存、解包、镜像与评分临时文件预留至少 80 GiB 可用空间和 32 GiB 内存。批量评分请串行执行。个别大型 Go 案例会检查并等待空闲资源，尤其是第 79 案，需要至少 4 个逻辑 CPU、20 GiB 当时可用内存、24 GiB 可用磁盘，且检测到的 Go 容器少于 2 个。

以下命令在新目录执行。选择自定义的 `.tar.gz` 附件，GitHub 自动生成的 `Source code` 压缩包仅包含仓库源码。

```bash
set -eu
mkdir -p "$HOME/ce90-download"
cd "$HOME/ce90-download"
release=https://github.com/xuhhhhjie-pixel/contractedge/releases/download/r3r5-score-20261215
curl -fL --retry 3 -O "$release/contractedge-r3r5-score-20261215.tar.gz"
curl -fL --retry 3 -O "$release/SHA256SUMS"
grep '  contractedge-r3r5-score-20261215.tar.gz$' SHA256SUMS | sha256sum --strict -c -
tar -xzf contractedge-r3r5-score-20261215.tar.gz
cd contractedge-r3r5-score
sha256sum --strict --quiet -c SHA256SUMS
python3 -B score.py check-package
python3 -B score.py list --case 67
unset DOCKER_CONTEXT
export DOCKER_HOST="unix:///run/user/$(id -u)/docker.sock"
export CE90_HOME="$HOME/ce90-runtime"
python3 -B score.py install --case 67
python3 -B score.py verify --case 67
```

`PACKAGE_OK` 表示包内材料完整，`READY` 表示所选案例已装配并通过环境检查。切换终端后请恢复 `CE90_HOME` 和 Docker 环境，或用 `--home` 指定原安装目录。选用本机 Docker 可见的绝对路径，避免路径含逗号或冒号。

**一次装好 90 案**可用以下命令。首次安装会按需复用已加载镜像，下载并校验已有 GitHub Release 资产。使用 `--proxy cn` 时，Dapr 优先尝试 goproxy.cn，默认优先尝试 proxy.golang.org，失败会切换另一公开源。两者都须与固定摘要一致。

```bash
python3 -B score.py install --all --proxy cn
python3 -B score.py verify --all
```

已经安装前两批或第三批的协作者可用下面的命令替代上面的完整安装命令。将两处路径改成当时传给 `ce100.py` 和 `ce3.py` 的数据根目录。只具备一个目录时仅传一个 `--data`。已有内容经校验后复用，缺少的材料自动下载。

```bash
python3 -B score.py install --all --data /data/ce100 --data /data/ce3 --proxy cn
```

## 3. 先试一个案例

下面的空补丁只检查评分流程。请用新目录保存每次独立运行的结果。本地测试补丁不计入研究数据。

```bash
mkdir -p "$HOME/ce90-check"
: > "$HOME/ce90-check/empty.patch"
python3 -B score.py score --case 67 --patch "$HOME/ce90-check/empty.patch" \
  --method smoke --out "$HOME/ce90-check/run-67"
python3 -B score.py summary --out "$HOME/ce90-check/run-67"
cat "$HOME/ce90-check/run-67/results.csv"
```

第 67 案是 `R3-KUBESPAWNER-654`，初始代码的空补丁应得到 `SEMANTIC_FAIL`。这表示评分流程已完成并识别出原行为缺陷。要给自己的补丁评分，请把下面的路径换成实际文件。裸补丁为 UTF-8 Git diff，最大 4 MiB。

```bash
python3 -B score.py install --case R4-EXTERNAL-SECRETS-6933
python3 -B score.py score --case R4-EXTERNAL-SECRETS-6933 \
  --patch /data/submissions/candidate.patch --method research \
  --out "$HOME/ce90-results/external-secrets"
```

## 4. 批量评分并比较两种方法

`ce100.py` 与 `ce3.py` 生成的目录结构为 `DATA/handoff/<method>/<case_id>/`。每个已提交案例须同时包含 `candidate.patch` 和 `submission.json`。直接传入两个批次的 `handoff` 即可，无需重命名、复制候选或拼接清单。两个方法的输出目录要分开，放在交付目录以外。

先运行 `audit` 核对原交付。它不启动评分。若报告缺失，检查方法名、路径和原批次的交付情况。下面的完整示例假定两批材料齐备。

```bash
H2=/data/ce100/handoff
H3=/data/ce3/handoff
RESULTS="$HOME/ce90-results/batch-run-01"
for method in swe-agent openhands-codeact; do
  python3 -B score.py audit --all --method "$method" --handoff "$H2" --handoff "$H3"
  python3 -B score.py score --all --method "$method" \
    --handoff "$H2" --handoff "$H3" --out "$RESULTS/$method"
done
python3 -B score.py compare --left "$RESULTS/swe-agent" \
  --right "$RESULTS/openhands-codeact" --out "$RESULTS/paired"
```

若只做第三批的某个方法，使用 `--batch 3 --handoff "$H3"`。若只做 R3，使用 `--track R3 --handoff "$H2"`。还可以多次传入 `--case`。两个方法必须使用同一次发布和同一组案例，配对时只统计双方都有行为判定的案例，缺失项仍列在表中。

## 5. 读取结果和复核

| 文件 | 用途 |
| --- | --- |
| `PLAN.json` | 本次选案、方法名、交付状态和补丁摘要 |
| `results.csv` | 每案原始状态、行为、原因、运行秒数及摘要，可用表格软件打开 |
| `summary.json` | 按全体和各类别统计计划数、有效判定数、未知数、两种 PASS 比例和时间 |
| `<case_id>/RESULT.json` | 单案评分回执与绑定的版本、源码、补丁、适配器摘要 |
| `<case_id>/independent-score/score.json` | 原入口输出。未成功取得结果时可能不存在 |
| `comparison.csv`、`comparison.json` | 两个方法的逐案配对、可比较数量和结果分布 |

- `PASS` 与 `SEMANTIC_FAIL` 是已判定的行为结果。`BUILD_FAIL` 等原始状态单列，行为为 `UNKNOWN`。`EMPTY` 是实际提交的空补丁，仍会评分。`MISSING` 表示交付缺失。`NOT_RUN`、`INTERRUPTED`、`NOT_SCORED` 表示没有得到可用评分，排查时查看本案的 `stderr.log`、`stdout.log` 和 `wrapper-error.txt`。
- `pass_per_planned` 的分母是全部计划案例。`pass_per_decided` 只以行为已判定的案例为分母，无有效分母时为 `null`。`seconds` 是评分进程耗时，不含生成模型的时间和费用。`above_reference_time` 标记超过参考整案时间的本地结果。`pass_within_reference_time` 单列参考时间内的 PASS 数。
- 19 案保留单独登记的整案超时。其余 71 案由原评分器分别限制生成物、评测和清理各阶段，独立包只记录正式批量监督器的 900 秒参考值，避免在原清理流程结束前杀死进程。独立评分和原正式实验的账本分开保留。
- 命令退出 0 表示所有已计划任务均有可处理的终态，包含候选本身的编译或语义失败。退出 2 表示输入、资源、缺失或技术异常。请同时查看逐案结果。`audit` 在缺失时退出 2，`score` 可对部分存在的交付评分并保留其余缺失记录。完全未找到交付时会在启动前报错。
- `summary --out 结果目录` 重新核对已保存的提交和评分摘要，重建表格，不再调用评分器。`score` 每案完成后都会刷新汇总。用相同命令追加 `--resume` 只能继续同一计划中从未启动的案例。对已启动后中断或评分器未正常关闭的任务，先核对容器和日志，保留原目录。需要另做实验时使用新目录，不覆盖或合并原记录。

## 6. 离线迁移和排查

在有网的 Linux 机器上从空目录开始。`--fetch-only` 可在没有 Docker 的机器上预取，使用新缓存可避免依赖其他安装目录。请保留整个 `CE90_HOME`，包含 `objects/` 和 `cache/`。

```bash
export CE90_HOME="$HOME/ce90-portable"
python3 -B score.py install --all --fetch-only --proxy cn
```

将解压后的评分包和上述目录都带到目标机，重新指定 `CE90_HOME`。先配置本地 rootless Docker，再执行以下命令。

```bash
python3 -B score.py install --all --offline
python3 -B score.py verify --all
```

完全从零准备时，两个既有 Release 的 33 个任务归档和 12 个镜像归档合计 14,132,615,680 字节。Dapr 还需 166 个固定 Go 模块归档，合计 619,096,192 字节。其余评分材料和一个附加镜像随本包提供。普通评分阶段不下载任务或模型。若安装中断，可保留缓存再次运行安装命令。摘要不符时先核对版本和原文件，勿手工修改清单。

若报告 `No matching submissions`，检查 `--method` 与目录名称。若出现 `Wrong handoff identity`，核对基础提交和数据集版本。若 Docker 摘要与预期不符，使用发布的镜像归档及支持 OCI 摘要的本机引擎。不要将 API key、其他用户的工作区或评分材料挂入候选容器。

更多版本信息和测试范围见 [发行说明](VALIDATION_ZH.md)。本包保留上游项目、公开依赖及容器镜像各自的来源和许可，参见 [第三方说明](THIRD_PARTY_NOTICES.md)。
