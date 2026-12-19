# Live 评分锁补充包 · 32 案

[下载补充包](https://github.com/xuhhhhjie-pixel/contractedge/releases/download/live-score32-20261219/contractedge-live-score32-20261219.tar.gz) · [发布页](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/live-score32-20261219) · [32 案索引](CASES.csv) · [119 项逐文件摘要](MISSING_119.csv) · [完整装配清单](MANIFEST.json)

适用于已具备 118 案的普通组重跑，以及两组共用重跑标准中涉及的 16 案。本次保留原评分文件字节、评分锁和任务版本。原独立评分包 `r3r5-score-20261215` 继续独立发布。两种用途有同名异版文件，按下面的目录结构分别安装。

**只给评价侧使用。** 包含隔离判定程序、校准补丁和历史校准元数据。下载目录、管理员根、工具目录和 GT 均应留在模型、检索工具和候选容器可见范围之外。请勿把当前仓库根或评分目录整体挂进生成环境。上游源码、测试和依赖沿用各自许可，见[第三方声明](../../THIRD_PARTY_NOTICES.md)及相应发行包。

| 入口 | 案数 | 交付内容 |
|---|---:|---|
| `score_case.py` | 19 | 冻结适配器、隔离判定归档与清单 |
| `native_release_score.py` | 8 | 原生入口、校准和运行绑定 |
| `category_release_score.py` | 5 | 逐案类别清单、绑定及公开输入原件 |

清单覆盖 R3 10 案、R4 9 案、R5 13 案。119 项包含 89 项同名异版、25 项旧包未收录文件、5 项合法的零字节补丁。补充包还提供 39 项由 Dapr、OTel Collector 和两案 HAProxy 间接引用的依赖。共 158 个文件条目，另附内部校验清单。文件按 `cases/<case_id>/evaluation/<原相对路径>` 保存。多案的 `publisher/CASES.private.json` 或 `native/NATIVE.json` 不能合并到同一路径。

## 旧安装需要重建

早期装配的 872 项缺少 18 个通用入口读取的 `evaluation/manifest.jsonl`。即使评分登记、权限探针和 `describe` 都通过，实际选择适配器时仍会报 `PRIVATE_ROUTING_INVALID`。先用本版 `check` 复核。若缺少索引，请保留旧目录和已有实验记录，复用原下载缓存，在新路径依次执行 `assemble`、`check`、Dapr 模块安装、`bind` 和无传输准备。已有冻结保持原版本和身份。仅替换代码无法修复旧装配。

本版在全新的案例根中按照冻结路径与摘要生成 18 份单案索引，保留已锁定的第 19 份。19 份均与原始评分目录逐字节一致。增量压缩包、119 条缺项、原评分器、判定条件、镜像和运行预算均保持不变。

## 1. 下载并核验原件

以下命令从 GitHub `main` 检出的仓库根执行，假定已有 Linux x86-64、Python 3.10 和独立的 Live 实验代码检出。仅核对文件也可使用 Python 3.12，无需模型密钥、Docker 或评分调用。`main` 提供数据工具。**运行时另用对应实验提交的 `system/`**。

| 用途 | 受验提交 |
|---|---|
| 普通组 150 案（118 案原设置加本补充 32 案） | [adbfe2acfc6c125d6d4391f94a13d85ab95441c9](https://github.com/xuhhhhjie-pixel/contractedge/commit/adbfe2acfc6c125d6d4391f94a13d85ab95441c9) |
| 50 案普通组与研究组同条件配对 | [584490e6260e0258ac11ddc1a88cac7453c224dc](https://github.com/xuhhhhjie-pixel/contractedge/commit/584490e6260e0258ac11ddc1a88cac7453c224dc) |

两个提交分别在 `624b84e`（118 案第 1–20 轮）和 `1098101`（配对标准）之上，只把 `RW-DAPR-10220` 的评分锁指向第 3 节的通用评分包。普通组提交还包含第 21 轮已使用的 `a44018f`（`.o`/`.build_opts` 残留规则）；配对提交还包含研究组实际运行的 50 案选例 `f41cbbf`（`docs/research/ours50`）。其余 31 案的评分锁与原提交逐字节相同。

```bash
set -euo pipefail
umask 077
export KIT="$PWD/benchmark/live-score32"
export STORE="$HOME/ce-live32-20261219"
mkdir -p "$STORE"
cd "$KIT"
sha256sum --strict --check FILES.sha256
python3 -B live32.py fetch --cache "$STORE/cache"
export SUP="$STORE/cache/contractedge-live-score32-20261219.tar.gz"
python3 -B live32.py verify --archive "$SUP"
```

期望 `SUPPLEMENT_OK cases=32 requested=119 extra=39`。压缩包为 105,306,836 字节，SHA-256 为 `fc3268b5f8589f0f345979dd09b02266e4e36d861ea4aef00ad656b516a055a7`。`fetch` 还会取回 12 月 15 日的独立评分工具包。仅需补充文件时可加 `--only-supplement`，然后执行 `python3 -B live32.py unpack --archive "$SUP" --out "$STORE/originals"`。解包目录只含增量。

## 2. 在干净检出中装配

已有独立检出和锁定环境的操作者可直接设置 `SYS`、`PY`。从零准备实验代码可使用以下命令。配对实验请将 `REV` 换成上表第二个完整提交，两个角色保持相同版本。

```bash
REV=adbfe2acfc6c125d6d4391f94a13d85ab95441c9
git clone --no-checkout --filter=blob:none https://github.com/xuhhhhjie-pixel/contractedge.git "$STORE/live"
git -C "$STORE/live" checkout --detach "$REV"
export SYS="$STORE/live/system"
python3.10 -m venv "$STORE/venv"
export PY="$STORE/venv/bin/python"
"$PY" -m pip install --require-hashes -r "$SYS/release/requirements-linux-amd64-py310.lock"
"$PY" -B live32.py verify --archive "$SUP" --system "$SYS"
```

已有普通组公开资产的协作者优先使用第一种方式。将 `CE_WORK` 设为已经安装好 `benchmarks/`、`packages/` 等内容的**公开任务根**。可多次指定 `--work`。已有 CE90 独立评分缓存也可传 `--ce90-home "$CE90_HOME"`，已有公开批次数据可传 `--data /path/to/ce100 --data /path/to/ce3`。所有输入按完整摘要复核。所有输出使用新目录。

```bash
: "设置好 CE_WORK、SYS、PY 后继续"
"$PY" -B live32.py assemble --cache "$STORE/cache" --system "$SYS" \
  --work "$CE_WORK" --out "$STORE/assembled"
"$PY" -B live32.py check --root "$STORE/assembled" --system "$SYS"
```

**缺本地公开文件时**，也可直接从已有 GitHub Releases 装配这 32 案的评分侧文件。以下是替代安装方式，选用一次即可。`objects` 从 23 个原始分卷提取 126 个不同的公开对象，首次下载约 7.90 GB，缓存约 5.36 GB。保留已验证的对象，网络中断后可再次执行。`assemble` 另需约 5.54 GB。镜像、模型环境及实验留存另计。

```bash
"$PY" -B live32.py objects --cache "$STORE/cache"
"$PY" -B live32.py assemble --cache "$STORE/cache" --system "$SYS" --out "$STORE/assembled"
```

完整装配应显示 `TREE_OK cases=32 files=890 locked=781 additional=109 generic_routes=19`。890 项包括补充包 158 项、原独立评分包 584 项、公开对象 130 项和直接从锁定信息还原的单案索引 18 项。按文件落点统计，重复引用同一内容时分别计数。每份通用索引须与冻结适配器一致。

**5 个重建案例的生成端**。如缺它们的公开投影，以下命令在新目录恢复，调用目标系统的 `stage_benchmark.py` 并核对产物。只将核对通过的 `benchmarks/<case_id>` 放入新公开工作根。已有同名目录请先对照 `MANIFEST.json` 的 `rebuilt` 部分，保留原件。完整 `CE_WORK` 还需原有案例、工具、解析器及镜像。

```bash
"$PY" -B live32.py fetch --cache "$STORE/cache" --include-public
"$PY" -B live32.py stage-public --cache "$STORE/cache" --system "$SYS" --out "$STORE/rebuilt"
```

## 3. 安装 Dapr 的 Go 模块目录

`RW-DAPR-10220` 的原发布绑定写死了发布者主机上的绝对路径，只能在那台主机或经主机专属改写后评分。本版改为**通用评分包**，见 [`dapr-portable/`](dapr-portable/PORTABLE.json)。

- 6 个冻结输入、模块树摘要、两个镜像、评分器委托程序和资源上限全部不变。
- 只改 4 个文件：`BINDING.json` 的输入改为相对原生目录的路径；`run_dapr_score_release.py` 在每次评分前把相对路径解析成私有的 `BINDING.resolved.json` 再交给原委托程序；`NATIVE.json` 与路由文件随之更新摘要。
- `assemble` 先按原摘要核对已发布的 4 个原件，再换成通用版。`PORTABLE.json` 同时登记原件与通用版的大小和 SHA-256。
- 布局固定为：评估根 `cases/RW-DAPR-10220/evaluation`，Go 模块目录 `cases/RW-DAPR-10220/dapr-gomod`。不需要管理员预建目录，也不依赖主机路径。该案在 150 案内，不在配对 50 案内。

**新机器须完整安装模块。** 原独立评分包的 `--fetch-only` 只缓存下载件，后续复制需要展开的 `$CE90_HOME/gomod`。若此前执行过该选项，保留缓存，用下面的完整命令续装。安装需要 Linux x86-64、非 root 用户、Git、使用 containerd 镜像存储的 rootless Docker。安装器校验 2 个镜像和 166 个模块归档，缺镜像时按原包规则加载。命令中的 `--proxy cn` 优先选用国内 Go 镜像，直接访问官方源时可省略。模块目录展开约 2.82 GB，复制进装配目录时还需容纳一份副本。安装和核验都不发起行为评分。

```bash
unset DOCKER_CONTEXT
export DOCKER_HOST="unix:///run/user/$(id -u)/docker.sock"
export CE90_HOME="$STORE/ce90"
export CE90="$STORE/old-kit/contractedge-r3r5-score/score.py"
if ! test -f "$CE90"
then
  mkdir -p "$STORE/old-kit"
  printf '%s  %s\n' '36db9ed9a72908a612f25d02acff393159999c73107d55da5b61d32a82225f38' "$STORE/cache/contractedge-r3r5-score-20261215.tar.gz" | sha256sum --strict --check -
  tar -xzf "$STORE/cache/contractedge-r3r5-score-20261215.tar.gz" -C "$STORE/old-kit"
fi
"$PY" -B "$CE90" install --case RW-DAPR-10220 --proxy cn
"$PY" -B "$CE90" verify --case RW-DAPR-10220
test -d "$CE90_HOME/gomod"
"$PY" -B live32.py install-dapr --root "$STORE/assembled" --gomod "$CE90_HOME/gomod"
"$PY" -B live32.py check-dapr --root "$STORE/assembled"
```

完整安装及验证应分别返回 `READY`。`install-dapr` 把模块目录复制到 `cases/RW-DAPR-10220/dapr-gomod`，`check-dapr` 按文件类型、权限、相对路径和内容核对 91,929 个条目，最后输出 `DAPR_PATHS_AND_CACHE_OK`。`paths` 只打印这两个位置。

Dapr 评分前会检查临时目录至少有 18 GiB 空闲，不足时返回 `INFRA_ERROR: insufficient runner scratch capacity`，不产生评分结论。

若暂时无法安装模块目录，允许先用 `bind --skip-dapr` 验收其余 31 案。跳过时不可宣称 32 案或 150 案齐备。

## 4. 新建管理员登记并执行无调用验收

需使用已装好锁定镜像的 rootless Docker 及独立检出的 Live 锁定依赖。复用 118 案时应保留所有旧资产根。以下命令在新目录写入 32 案的管理员登记。`verify_prepare.py` 要求 23 个检查单元全部在场、首单元预检通过、其余单元遵守真实前序、32 个 `describe` 全部符合冻结身份且评分调用为零。该检查计划不提供实验授权。

```bash
unset DEEPSEEK_API_KEY OPENAI_API_KEY OPENAI_BASE_URL DOCKER_CONTEXT
export DOCKER_HOST="unix:///run/user/$(id -u)/docker.sock"
export PYTHONPATH="$SYS/src:$SYS/release:$SYS/scripts:$SYS"
export PYTHONDONTWRITEBYTECODE=1 MSWEA_SILENT_STARTUP=1
export MSWEA_GLOBAL_CONFIG_DIR="$STORE/empty-config"
mkdir -p "$MSWEA_GLOBAL_CONFIG_DIR"
"$PY" -B live32.py bind --root "$STORE/assembled" --system "$SYS" --admin "$STORE/admin32"
: "PROBE_PARENT 应设为与 Docker root 同设备、可写且在仓库外的私有目录"
"$PY" -B "$SYS/release/prepare_round.py" \
  --selection "$KIT/check-32.selection.json" --output "$PROBE_PARENT/prepare32" \
  --root "$CE_WORK" --admin "$STORE/admin32"
"$PY" -B "$KIT/verify_prepare.py" "$PROBE_PARENT/prepare32"
```

**合并 118 + 32**。将 `OLD_ADMIN` 指向保留的 118 案管理员 JSON 所在目录。只读出原始资产位置与标识，按当前 `SYS` 的发布锁逐案重新核验并登记。合并前额外核对通用入口的唯一索引行、适配器、独立运行器及间接引用的归档，并核验原生入口绑定的文件和离线模块目录。旧命令不会运行，旧目录不会修改。输出中引用的原件和新装配均需保留。

```bash
"$PY" -B live32.py bind --root "$STORE/assembled" --system "$SYS" \
  --existing-admin "$OLD_ADMIN" --admin "$STORE/admin150"
```

期望 `BIND_OK count=150/150 score_calls=0`。后续以管理员根和原公开工作根重新执行目标实验的无传输准备。每轮资源、实际前序和独立运行权限由对应 Live 版本检查。

### 从零安装的前提

补充工具以管理员保留的 118 案为起点。尤其要核对 `R3-KPT-4673`、`R3-SKAFFOLD-9732` 和 `R3-SKAFFOLD-9892` 的 `adapter-v2.json` 和 `isolated-oracle-v2.tar.gz` 共六个原件。原独立评分包提供的同名文件与 Live 锁的摘要不同。请让评分管理员从原实验材料交接这六项并依照冻结锁复核。缺少这些原件时应停止对应案例的装配。保留离线缓存和受控评分材料的访问隔离。

## 使用边界

- 保持协作者已运行 118 案的实验设置时，请固定其原提交和原参数，单独为剩余案例准备身份。要做严格配对，推荐在[同一版本](https://github.com/xuhhhhjie-pixel/contractedge/blob/584490e6260e0258ac11ddc1a88cac7453c224dc/docs/PAIRED_RERUN_STANDARD_ZH.md)分别准备普通组和研究组。不可把旧普通组结果自动当作同条件配对。
- 遇到 `LOCKS_OK` 后仍然失败，请依次核对容器镜像、运行账号、输入路径、权限、剩余字节和 inode。`prepare_round.py` 还会检查主机资源与前序依赖。文件核验不能预测独立评分结果。
- [验收口径与来源](VALIDATION_ZH.md)列出文件数量与核验范围。本工具不包含模型凭据、资金授权、正式领取记录或生产执行锁，不启动模型或正式独立评分。
