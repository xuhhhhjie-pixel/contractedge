# ContractEdge 前两批对照实验数据

这份发布用于在同一组公开任务上比较 SWE-agent 和 OpenHands CodeAct。**每种方法各跑 100 案**。两组可共享只读下载缓存和公开任务，各自使用全新工作区。第三批另行发布。

| 批次 | 原位置 | 单元 | 构成 | 任务文件 | 任务下载 | 该批镜像数 |
| --- | --- | --- | --- | ---: | ---: | ---: |
| [批次 1](batch-1.jsonl) | 1–50 | 1–25 | R1 × 30、R2 × 20 | 342 | 3.89 GB | 5 |
| [批次 2](batch-2.jsonl) | 51–100 | 26–50 | R2 × 10、R3 × 30、R4 × 10 | 443 | 7.33 GB | 7 |

## 1. 拿到可以直接装配的任务

使用 **Linux x86-64、Python 3.10–3.13、Git 2.34 或更新版本**。数据工具只需标准库。建议使用区分大小写、支持符号链接和文件权限的本地文件系统。两批缓存与公开文件共约 24.55 GB，另需给工作区、临时展开和 Docker 镜像留空间。不要把缓存、密钥或管理员目录挂进模型容器。

```bash
git clone --depth 1 --branch baseline100-public-20261214 https://github.com/xuhhhhjie-pixel/contractedge.git
cd contractedge
CE=benchmark/baseline100/ce100.py
DATA="$PWD/datasets/baseline100-public-20261214"
python3 -B "$CE" plan --batch all
python3 -B "$CE" fetch --root "$DATA" --batch all
python3 -B "$CE" verify --root "$DATA" --batch all
python3 -B "$CE" smoke --root "$DATA" --batch all
```

已有 `main` 检出的协作者可从设置 `CE` 和 `DATA` 的两行开始。固定标签可以避免后续分支更新改变本轮输入。**只跑一批时，三处命令的 `--batch all` 统一换成 `--batch 1` 或 `--batch 2`。** 同一个目录再次取得下一批会复用已校验的公共镜像。

- `fetch` 按 [发布锁](release.json) 从 [GitHub Release](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/baseline100-public-20261214) 下载，无需账号或旧发布包。合计 38 个任务归档、10 个镜像归档，约 13.33 GB。每个归档可独立校验，不要拼接分卷。下载中断后重新执行同一命令。已有文件校验失败时停止，先隔离出错文件，核对磁盘和来源后再重取。
- `verify` 离线检查公开文件、执行环境、依赖清单、镜像归档和两个任务索引。全量时应看到两条 `PUBLIC_INPUTS_VERIFIED`，各 50 案，以及一条 `IMAGE_ARCHIVES_VERIFIED`，共 10 个镜像。
- `smoke` 为每案分别创建两个临时 Git 工作区，核对原始目录、初始树与公开执行计划。全量通过时末行为 `SMOKE_COMPLETE`、100 案、200 个工作区。命令结束后释放这些临时工作区。只想先试一案，可用 `python3 -B "$CE" smoke --root "$DATA" --case RW-CAND-067`。
- 这些命令都不会调用模型、启动容器或执行私有评分。仅检查数据时，`fetch` 和 `verify` 均可加 `--no-images`。正式需要公共检查时先补齐镜像。

### 离线机器

可把联网机的 `$DATA/cache` 和本标签检出复制至目标机。也可下载全部 48 个 tar 并与本目录中的 [SHA256SUMS](SHA256SUMS) 核对。命令中的缓存路径在离线机器上应可写，以便创建互斥锁。

```bash
CACHE="$DATA/cache"
SUMS="$PWD/benchmark/baseline100/SHA256SUMS"
(cd "$CACHE" && sha256sum --quiet --strict -c "$SUMS")
python3 -B "$CE" fetch --offline --cache "$CACHE" --root "$DATA" --batch all
python3 -B "$CE" verify --cache "$CACHE" --root "$DATA" --batch all
```

## 2. 把数据接到已有的两个方法

每批生成 `$DATA/batch-N/jobs.jsonl` 和 `$DATA/batch-N/public/manifest.jsonl`。每行作业包含 `instance_id`、`case_id`、`problem_statement`、`public_task`、`allowed_paths`、`forbidden_paths`、源码与任务摘要、镜像、原位置、单元和种子。`public_task` 相对该批目录解析。单元种子用于复现原案序，不能替代模型自身采样参数的记录。

本包交付数据和方法接入工具。协作者继续使用各自已经安装的 SWE-agent 或 OpenHands CodeAct、模型配置和密钥。**不要把这份 JSONL 直接当成 SWE-bench 在线仓库清单**。这里的故障源码来自本地冻结包，无需拉取上游最新代码、提交历史或真实修复。

### 单案接口

下列命令新建一个真实工作区。如准备走下方自动批处理，使用前面的 `smoke` 试装即可，勿先在同一运行根手工创建同一方法的工作区。

```bash
METHOD=swe-agent                       # 第二种方法填 openhands-codeact
CASE=RW-CAND-067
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

已有两种调用程序时，可直接读两个 `jobs.jsonl`，也可以使用 `run-batch`。后者要求提供一个**已安装的可执行适配脚本**，接口为 `适配脚本 /绝对路径/agent.json`。脚本读取上述字段并调用对应的方法。成功时在 `repo` 留下修改，或写出 `output_patch`，二者同时存在时优先收取该补丁。脚本退出码非零时停止，保留工作区。工具不仿造方法参数，也不会自动安装方法、调用评分或替方法执行预算控制。

```bash
# 为下列环境变量设置各自真实的可执行脚本路径后再运行。可能产生模型费用。
: "${SWE_DRIVER:?请指定 SWE-agent 的本机适配脚本}"
: "${OPENHANDS_DRIVER:?请指定 OpenHands CodeAct 的本机适配脚本}"
for batch in 1 2; do
  python3 -B "$CE" run-batch --root "$DATA" --batch "$batch" --method swe-agent --driver "$SWE_DRIVER" || break
  python3 -B "$CE" audit --root "$DATA" --batch "$batch" --method swe-agent || break
  python3 -B "$CE" run-batch --root "$DATA" --batch "$batch" --method openhands-codeact --driver "$OPENHANDS_DRIVER" || break
  python3 -B "$CE" audit --root "$DATA" --batch "$batch" --method openhands-codeact || break
done
```

同批同方法会固定脚本摘要。再次执行只跳过已通过完整性校验与重放的交付。对已创建工作区但无交付的案例，先核对原运行，再用单案接口交回已经生成的补丁。工具不会静默重新调用方法。工作区和两种方法的日志按运行分别保存，容量另计。

## 3. 按需执行公开检查

公开执行路线来自普通组配置。30 案为 Helm 渲染，39 案为公开构建，27 案使用公共桥接，3 案使用原版专用入口（Rollouts 4604、Pulumi 4426、Garden 6713）。`R3-KUSTOMIZE-5940` 在原普通组未启用公开检查，工具会明确返回 `PUBLIC_NOT_ENABLED_IN_ORIGINAL_PROFILE`，该案仍须提交。

需要本机非 root 账户、rootless Docker、containerd 镜像存储以及本地 Unix 套接字。按本地实际套接字设置 `DOCKER_HOST`。镜像按摘要校验，禁止把同名镜像当成本包替代品。专用原生构建的预检最多要求 24 GiB 可用磁盘和 20 GiB 可用内存，Rollouts 缓存还要求用户拥有的 tmpfs 至少 3 GiB 空闲。检查应逐案运行。

```bash
unset DOCKER_CONTEXT
export DOCKER_HOST="unix://${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/docker.sock"
python3 -B "$CE" load-images --root "$DATA" --batch all
python3 -B "$CE" check-images --root "$DATA" --batch all
# 在单案 prepare 后、需要观察公开构建或渲染时执行，输出目录须为新路径
python3 -B "$CE" public --root "$DATA" --case "$CASE" --method "$METHOD" --output "$DATA/observations/$METHOD/$CASE/01"
```

镜像导入会增加按摘要区分的本地标签。观察在当前工作区差异的独立重放副本运行，不会把隐藏断言反馈给方法。公开构建或渲染通过只能说明该命令成功执行。正式行为结果由受控评价流程给出。

## 4. 移交与结果可比性

- 每种方法提交 `$DATA/handoff/<method>/<case_id>/candidate.patch` 和同目录 `submission.json`。运行 `audit` 检查整批是否齐全。缺失案例保留在计划分母内，交付状态和行为评分分开。空补丁与未运行分开计数。
- 独立记录方法版本、模型及后端、参数、实际请求与 token、费用、运行时间、终止原因、交付情况。原普通组配置见 [release.json](release.json) 的 `original_reference_profile`。使用同预算对照时核对 deepseek-flash、温度 0、关闭思考、每案 24 次请求、每次 120 秒、输出至多 8,192 token、上下文 102,400、请求体 262,144 字节、累计 1,600,000 token、任务 3,600 秒并为封存保留 180 秒。单次预约上限 ¥0.30，每案 ¥7.20。两种方法的启动程序须自行落实并记录这些参数与差异。
- 将补丁和收据通过约定的受控渠道交给评价方。请勿将候选、日志、密钥或真实运行凭据推回公开仓库。独立行为评分、GT、校准凭据留在评价侧。`RW-CAND-166` 的行为评分资格保留，参考认定前相似度填 `null`，不要记为 0。
- 这两个批次只更新公开输入。原正式普通组的冻结、实际结果、领取记录和预算均不随本包转移。

## 5. 来源与一致性

[release.json](release.json) 固定了两批原始轮次摘要、数据集基点、实际登记摘要、公开案序和运行镜像。数据集基点为 `c23f3baab3e1e59371912b6f783ddbbc37e969e4`，并使用两批实际采用的逐案修订。R1 第 25 位为 `RW-CAND-166`，替换旧版 134。R2 沿用逐案 v2、v2.1、v2.2 登记。R3 使用 v3.3，R4 使用实际投放的十案。

[与分类索引的差异](index-differences.json) 单列 Kustomize 6237、Certmanager 9204 和 External Secrets 6821。后两案还保留原发布摘要与实际投放摘要。不要手工用旧分类目录的同名文件覆盖本包。

[source-trees.json](source-trees.json) 记录按统一权限解包后的完整目录摘要与初始 Git 树。保留 Git 的正常忽略规则。强制收录全部忽略文件会改变部分任务的基准树。[公开工具来源](public-tools.json) 列出每个工具的原始与交付摘要。专用入口保留发布字节。第三方许可和使用限制见 [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md)。

如需复核工具本身，可在仓库根运行 `python3 -B -m unittest discover -s benchmark/baseline100/tests -v`，全程使用合成材料。
