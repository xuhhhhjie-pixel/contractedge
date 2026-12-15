# ContractEdge 第三批对照实验数据

本批包含原计划第 101–150 位，共 50 案，按原顺序组成第 51–75 单元。已完成前两批的协作者可直接从本页开始。SWE-agent 和 OpenHands CodeAct 分别处理相同的 50 案。两种方法可以共用公开材料，各自使用独立的工作区。

[50 案清单](cases.csv) · [逐案文件与摘要](batch-3.jsonl) · [方法作业表](batch-3.jobs.jsonl) · [下载归档和镜像](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/baseline-batch3-public-20261215) · [前两批使用说明](https://github.com/xuhhhhjie-pixel/contractedge/blob/baseline100-public-20261214/benchmark/baseline100/README.md)

| 位置 | 样本 | 公开检查 |
| --- | --- | --- |
| 101–120 | R4 外部控制平面资源协调 20 案 | 17 案构建、2 案公共桥接、1 案专用入口 |
| 121–150 | R5 运行时配置消费 30 案 | 16 案构建、7 案公共桥接、7 案专用入口 |

## 1. 下载并验证 50 案

使用 Linux x86-64、Python 3.10–3.13、Git 2.34 或更高版本。在支持大小写、权限和符号链接的文件系统上操作。工具只用 Python 标准库和 Git。以下命令无需 GitHub 登录、模型密钥或 Docker，不运行独立评分。

```bash
set -e
git clone --depth 1 --branch baseline-batch3-public-20261215 https://github.com/xuhhhhjie-pixel/contractedge.git contractedge-batch3
cd contractedge-batch3
CE=benchmark/baseline-batch3/ce3.py
DATA="$PWD/datasets/baseline-batch3-public-20261215"
python3 -B "$CE" plan --batch 3
python3 -B "$CE" fetch --root "$DATA" --batch 3
python3 -B "$CE" verify --root "$DATA" --batch 3
python3 -B "$CE" smoke --root "$DATA" --batch 3
```

检查末尾输出。

| 步骤 | 成功标记 | 预期计数 |
| --- | --- | --- |
| 获取与离线核验 | `PUBLIC_INPUTS_VERIFIED` | 第 3 批，50 案，471 个公开文件 |
| 镜像归档核验 | `IMAGE_ARCHIVES_VERIFIED` | 8 个 linux/amd64 镜像，尚未导入 Docker |
| 工作区试装 | `SMOKE_COMPLETE` | 50 案，100 个临时工作区，0 次模型调用，0 次评分 |

下载共 8.39 GB，包含 18 个独立的任务 tar 和 8 个镜像 tar。展开后的公开任务另占约 6.26 GB。缓存与任务合计约 14.65 GB，另为工作区、构建、Docker 镜像和日志留出空间。GitHub 页面自动生成的源码压缩包不含这 26 个归档。无需拼接分卷。

- 网络中断后重新执行同一条 `fetch` 即可。摘要不匹配时保留原件，查明原因后单独重取出错的归档。
- 如果只需源码与任务，在 `fetch` 和 `verify` 后都加 `--no-images`。需要执行公开检查时去掉该参数重做两步。
- 第三批可单独安装。已有前两批缓存时，给 `fetch`、`verify`、`load-images` 指定相同的 `--cache` 绝对目录，工具会核对并复用 3 个相同镜像，约少下载 1.03 GB。两套数据根目录仍独立。
- 试装单案可用 `python3 -B "$CE" smoke --root "$DATA" --case R4-EXTERNAL-SECRETS-6933`。工作区试装检查源码和命令配置，不会执行公开构建。

### 离线机器

将固定标签的检出目录和下载缓存复制到目标机。也可手工从本发布下载全部 26 个 tar 到缓存目录。进入目标机的仓库根目录，设置上述 `CE`、`DATA` 后执行。

```bash
CACHE="$DATA/cache"
SUMS="$PWD/benchmark/baseline-batch3/SHA256SUMS"
(cd "$CACHE" && sha256sum --strict --quiet -c "$SUMS")
python3 -B "$CE" fetch --offline --cache "$CACHE" --root "$DATA" --batch 3
python3 -B "$CE" verify --cache "$CACHE" --root "$DATA" --batch 3
python3 -B "$CE" smoke --root "$DATA" --batch 3
```

## 2. 接入两种方法

安装后的作业表位于 `$DATA/batch-3/jobs.jsonl`。每行含案例编号、任务正文、可编辑与禁止路径、原位置、原种子、镜像、任务和源码摘要、初始 Git 树。相对路径 `public_task` 从 `$DATA/batch-3/` 解析。可用下面的命令比对随仓库提供的相同作业表。

```bash
cmp benchmark/baseline-batch3/batch-3.jobs.jsonl "$DATA/batch-3/jobs.jsonl"
```

沿用前两批的方法安装、密钥和驱动程序。若驱动硬编码了前两批的批次号、发布摘要或总位置，请按本页 [release.json](release.json) 更新第三批配置。不要把这份清单当作在线仓库列表。方法从本地固定的缺陷源码开始，不能读取上游历史、参考修复或评价材料。

### 单案接口

下列命令新建一个真实工作区。如准备走下方自动批处理，使用前面的 `smoke` 试装即可，勿先在同一运行根手工创建同一方法的工作区。

```bash
METHOD=swe-agent                       # 第二种方法填 openhands-codeact
CASE=R4-EXTERNAL-SECRETS-6933
python3 -B "$CE" prepare --root "$DATA" --case "$CASE" --method "$METHOD"
JOB="$DATA/work/$METHOD/$CASE/agent.json"
python3 -m json.tool "$JOB"
```

把 `agent.json` 提供给**宿主端方法启动程序**。它给出以下路径和身份。

| 字段 | 含义 |
| --- | --- |
| `repo`、`base_commit`、`git_tree` | 只含一条初始提交的独立源码工作区。两种方法各自修改自己的副本 |
| `problem_file`、`problem_statement` | 任务描述和可编辑范围。以公开任务为准 |
| `inputs` | 本案对应的公开配置、工具输入和依赖，作为只读材料 |
| `output_patch` | 方法在其他环境完成生成时，可将 Git 补丁原样返回此处 |

只向智能体提供本案的任务和公开输入，并让它在独立的 `repo` 中编辑。上层工作目录含其他任务、工具和本地输出，不能整体暴露给模型。不要把宿主 Docker 套接字或凭据挂入工作区。在该方法正常结束后执行以下命令之一。

```bash
# 方法直接修改了 repo
python3 -B "$CE" collect --root "$DATA" --case "$CASE" --method "$METHOD"

# 如果方法单独返回一个 Git 补丁，改用下一条命令并指定实际路径
# python3 -B "$CE" collect --root "$DATA" --case "$CASE" --method "$METHOD" --patch "$PATCH_FILE"
```

`collect` 以独立原始工作区为基准，检查可编辑范围与补丁格式，重新应用并核对变更路径。工作区模式另核对重放树与候选 Git 树。支持空补丁和不超过 4 MiB 的 UTF-8 Git 文本补丁。二进制、模式变化、重命名和符号链接越界等按发布规则拒绝。请保留工具错误与未交付状态，勿将失败自动改为空补丁。

### 按原顺序逐案运行

这一步会调用协作者配置的方法，可能产生费用。请先确认独立的运行与预算安排。两个可执行驱动分别接收一个 `agent.json` 绝对路径，脚本放在数据目录外。只想验证数据时完成第 1 节即可。

```bash
set -e
test -x "${SWE_DRIVER:?请设置 SWE-agent 驱动的绝对路径}"
test -x "${OPENHANDS_DRIVER:?请设置 OpenHands CodeAct 驱动的绝对路径}"
python3 -B "$CE" run-batch --root "$DATA" --batch 3 --method swe-agent --driver "$SWE_DRIVER"
python3 -B "$CE" audit --root "$DATA" --batch 3 --method swe-agent
python3 -B "$CE" run-batch --root "$DATA" --batch 3 --method openhands-codeact --driver "$OPENHANDS_DRIVER"
python3 -B "$CE" audit --root "$DATA" --batch 3 --method openhands-codeact
```

一次运行固定脚本摘要。启动批处理前不要手工准备相同工作区。已完成的案例须通过重放核验才会跳过。中断后先核对原工作区和费用，再交回已有补丁。工具不会自动重复调用中断的案例。

## 3. 按需执行公开检查

使用非 root 的 Linux 账户、本地 rootless Docker 和 containerd 镜像存储。按下列步骤加载已下载的镜像。若使用外部缓存，记得给 `load-images` 指定相同的 `--cache`。

```bash
unset DOCKER_CONTEXT
export DOCKER_HOST="unix://${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/docker.sock"
python3 -B "$CE" load-images --root "$DATA" --batch 3
python3 -B "$CE" check-images --root "$DATA" --batch 3
```

在单案 `prepare` 完成后，在宿主端对当前候选执行下列命令。输出目录须为全新路径。

```bash
python3 -B "$CE" public --root "$DATA" --case "$CASE" --method "$METHOD" --output "$DATA/observations/$METHOD/$CASE/01"
```

公开入口包括 33 案生产构建、9 案公共桥接和 8 案专用运行器。Flink 1168、Alloy 6818、Istio 2944、OTel Operator 2171 支持预检计划。OpenClaw 111511 与 HAProxy 三案的入口会直接执行，`smoke` 只核对其命令接口和材料。请串行运行。部分原生任务要求至少 24 GiB 可用磁盘和 20 GiB 可用内存，Alloy 另需当前用户拥有且至少有 4 GiB 可用的 tmpfs 运行目录。运行前检查各自 [专用入口](tools/public_runners/) 的资源说明。

公开构建或观察只覆盖本案登记的范围。保留原始输出和失败原因。每次编辑都会改变受检候选，之前的成功不能当作新候选已经通过。

## 4. 交回补丁与统计

每种方法分别交回 `$DATA/handoff/<method>/<case_id>/candidate.patch`、`submission.json` 与运行统计。两份 `audit` 均应列全 50 案。记录空补丁、未启动、异常、缺失和实际开销，禁止用空补丁填补缺失。评价方在封存后独立计算行为结果和参考补丁相似度。公开数据不含隐藏断言、私有评分载荷或参考修复。

按相同预算对照时，对照 [参考配置](release.json) 的 `original_reference_profile`。普通组使用 deepseek-flash，温度 0，关闭思考，每案最多 24 次请求，每次 120 秒，最多输出 8,192 token。上下文上限 102,400，序列化请求体上限 262,144 字节，累计上限 1,600,000 token。每案 3,600 秒，预留 180 秒封存。单次预约至多 ¥0.30，每案至多 ¥7.20。实际方法的驱动负责落实预算，记录版本、偏差、后端、请求、费用、token 和耗时。下载与试装不授予方法付费额度。

## 5. 对齐版本

本批沿用公开数据集基点 `c23f3baab3e1e59371912b6f783ddbbc37e969e4` 和本批实际采用的逐案修订。原轮次摘要为 `fdd44968285949f6f07996f65bccd356580e86ff95daed328698b53ea76d1a08`。前两批共 100 案和本批 50 案没有重复，合计 R1–R5 各 30 案。

[差异表](index-differences.json) 记录与旧分类索引有出入的 8 案，其中 CoreDNS 7562 和 Kyverno 17310 的源码归档摘要也有变化。CoreDNS 的 3 处权限设置由任务环境在展开后恢复。使用本批工具装配，勿手工覆盖文件、改权限或替换上游版本。既有实验结果、授权和评分资格均单独保留。
