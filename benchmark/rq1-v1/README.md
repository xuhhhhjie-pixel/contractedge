# ContractEdge 论文基准 · RQ1 v1

[发布页](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/contractedge-rq1-v1-20270101) · [变更与复测范围](CHANGES.md) · [逐案输入](cases.jsonl) · [逐案评价身份](evaluation.jsonl) · [诊断结果](diagnostics.json)

本版覆盖 87 个项目、150 个案例。R1–R5 各 30 案。保留原三批的成员、顺序、单元、种子、可编辑范围及全部缺陷源码。5 案补充公开行为要求，这 5 案和另外 10 案采用修订后的独立评分包。实验方法、模型和预算由实验协议另行指定。

公开安装器先核对历史归档，再在新目录中应用经过校验的修订，最后重新生成任务清单。无需手动改题、覆盖旧目录或重复下载未改动的源码。修订后的任务交接和原始任务有各自的版本标识。

## 版本固定

引用标签 `contractedge-rq1-v1-20270101` 及其实际 Git 提交。建议同时报告以下三个摘要，并在实验材料中单独保存方法版本、模型后端、资源合同和各臂实际收据。

| 标识 | SHA-256 |
|---|---|
| 公开版本 [release.json](release.json) | `625a3ecb9104f0e25ff2f6db52f54edf2c7238fd20fc7dfb0b6a3a3ad33384ad` |
| 逐案输入 [cases.jsonl](cases.jsonl) | `b184d16cde557a7dd3f2609b9c1f5f04b4a1112e027e78f5f4714c0941d71896` |
| 评价版本 [evaluation.json](evaluation.json) | `2d1f18e70c53f32c009c3e785e4a8d4b575dd215717eefd5bcbab4f8e1173474` |

前两批复用 [baseline100-public-20261214](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/baseline100-public-20261214)，第三批复用 [baseline-batch3-public-20261215](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/baseline-batch3-public-20261215)。基础清单与检索工具按字节固定，原发布继续可用。本版下载包只带安装工具、清单及变更文件。公开任务归档合计 17,478,635,520 字节，另需解包、工作区及可选的镜像空间。第三方材料见[来源与许可说明](../../THIRD_PARTY_NOTICES.md)。

## 公开安装与核验

建议使用 Linux/amd64、Python 3.10–3.13 和 Git，公开观察另需 rootless Docker。所有示例均从本标签的仓库根目录或同名发布包的解包根目录执行。以下步骤不调模型，不调用独立评分器。

```bash
set -eu
RQ1="$PWD/benchmark/rq1-v1"
DATA="$PWD/../rq1-data"
(cd "$RQ1" && sha256sum --quiet --strict -c SHA256SUMS)
python3 -B "$RQ1/ce_rq1.py" plan
python3 -B "$RQ1/audit_release.py"
(cd "$RQ1" && python3 -B -m unittest discover -s tests)
```

前四个核验命令完全离线，校验本地分发的公开文件、任务差分和评价元数据。要核对大归档和实际工作区，请继续执行以下命令。可按需只装一批。每批使用独立进程，同一目录内已安装的批次用 `verify` 复核。

```bash
for N in 1 2 3
do
  python3 -B "$RQ1/ce_rq1.py" fetch --batch "$N" --root "$DATA"
  python3 -B "$RQ1/ce_rq1.py" verify --batch "$N" --root "$DATA"
  python3 -B "$RQ1/ce_rq1.py" smoke --batch "$N" --root "$DATA"
done
```

- 已有归档缓存时可在 `fetch` 上加 `--cache /absolute/cache --offline`。默认缓存是 `$DATA/cache`。安装归档和模型工作区要分开。
- 若已按原版完整安装某批，可用 `python3 -B "$RQ1/ce_rq1.py" apply --base "$OLD_ROOT" --batch 1 --root "$DATA"` 代替该批 `fetch`。`OLD_ROOT` 是含 `batch-1` 的目录，源和目标互不包含。此操作先校验旧安装，复制公开输入，应用修订，复核新安装。原有补丁、领取和结果不复制。
- `smoke` 为 SWE-agent 与 OpenHands CodeAct 各试装一套工作区。成功只代表可以交接任务。镜像另用 `fetch-images`、`load-images` 和 `check-images`，各自带相同的 `--root`、`--batch`。如使用自定义归档缓存，请同时传入 `--cache`。
- 读 `batch-N/jobs.jsonl` 获取本批任务与入口。生成环境只提供单案任务、允许访问的源码、基础工具及获准的公开检查。不要把仓库、总清单、下文的评价材料或其他案例挂载给模型。

以位置 48 的 SWE-agent 工作区为例。按 `prepare` 的输出向代理提供任务和工作区。由用户自己的外部方法生成候选后，再运行收集步骤。`--method` 也可取 `openhands-codeact`。

```bash
python3 -B "$RQ1/ce_rq1.py" prepare --batch 1 --root "$DATA" \
  --case RW-HELM-CONTROLLER-1411 --method swe-agent
# 模型运行结束且候选已停止写入时执行
python3 -B "$RQ1/ce_rq1.py" collect --batch 1 --root "$DATA" \
  --case RW-HELM-CONTROLLER-1411 --method swe-agent
```

## 用于 ContractEdge 运行系统

以下步骤仅供需要调用系统原生入口的人使用。前面的公开安装、试装和外部方法交接无需安装本节依赖。从新的工作目录固定工具，按 [Linux 部署说明](https://github.com/xuhhhhjie-pixel/contractedge/blob/aadf34a5cc759aeaf04061afcd96d042c21c46bb/docs/DEPLOY_ZH.md) 使用 CPython 3.10、Linux/amd64、glibc ≥ 2.28、Git、curl 和 rootless Docker。工具和依赖目录应在公开工作根之外。数据分支的 `system/` 及漂移的维护分支头均不能替代以下提交。

```bash
umask 077
TOOLS="$PWD/../rq1-tools"
PIN=aadf34a5cc759aeaf04061afcd96d042c21c46bb
test ! -e "$TOOLS"
git init --quiet "$TOOLS"
git -C "$TOOLS" fetch --depth=1 https://github.com/xuhhhhjie-pixel/contractedge.git "$PIN"
git -C "$TOOLS" checkout --detach FETCH_HEAD
test "$(git -C "$TOOLS" rev-parse HEAD)" = "$PIN"
VENV="$PWD/../rq1-venv"
test ! -e "$VENV"
python3.10 -m venv "$VENV"
P="$VENV/bin/python"
"$P" -m pip install --index-url https://pypi.org/simple --only-binary=:all: --no-deps \
  --require-hashes -r "$TOOLS/system/release/requirements-linux-amd64-py310.lock"
"$P" -m pip check
```

锁文件逐项给出直接和传递依赖的版本与哈希。上述命令显式安装每条锁定记录，避免解析器另选可选依赖版本。保留哈希核验和 `pip check`，任一步失败均应先排查环境。

使用 ContractEdge 自身的运行入口时，先完成三批安装。`stage_public.py` 为 145 个补充案导出新布局，对剩余 5 个原生路由返回 `needs_assets_py`。用上面锁定的系统检出 `TOOLS` 安装这 5 个公开包及研究工具。两次操作须指向同一份新的公开工作根。该转换不读取独立评价材料。

```bash
CE_WORK="$PWD/../rq1-public-work"
python3 -B "$RQ1/stage_public.py" --root "$DATA" --output "$CE_WORK"
PYTHONPATH="$TOOLS/system/src:$TOOLS/system" \
  "$P" -B "$TOOLS/system/release/assets.py" --root "$CE_WORK" \
  --case R3-KUSTOMIZE-5940 --case R3-KUSTOMIZE-6237 \
  --case RW-KUBE-STATE-METRICS-2955 --case RW-OTEL-COLLECTOR-10795 \
  --case RW-TEMPO-6435 --with-research-tools
```

## 独立评价

公开清单可独立验证任务身份、适用范围、计数和摘要。重现正式行为评价另需获准的原评分资产、固定镜像、依赖和本版受控增量。评价方可向基准维护者申请与本标签及以下摘要一致的材料，在隔离目录安装。仅有公开包时应报告公开核验的实际范围。

| 评价端对象 | 固定身份 |
|---|---|
| [系统工具提交](https://github.com/xuhhhhjie-pixel/contractedge/tree/aadf34a5cc759aeaf04061afcd96d042c21c46bb) | `aadf34a5cc759aeaf04061afcd96d042c21c46bb` |
| 受控增量 `contractedge-rq1-v1-20270101-evaluator.tar.gz` | SHA-256 `0a6fd95f385810f4b69cb821f819bbae92759862065d64582a7998992b1bb29e` |
| 由固定工具和增量生成的本地管理树 | `8ecd4abbfba5d9daf4901fd3d003a0c3f8a5911c` |

以下操作只供非 root 评价账号执行。先核对受控归档摘要并安全解包。`PRIVATE` 是仅评价账号可读写的已有私有目录，内含 `rq1-evaluator`。`DEPLOY` 必须是尚不存在的目录。先在评价侧独立完成上节固定工具与依赖的步骤。无需向生成端传递评价文件。

```bash
umask 077
SUP="$PRIVATE/rq1-evaluator"
DEPLOY="$PRIVATE/deployment"
python3 -B "$RQ1/stage_evaluation.py" --supplement "$SUP" --output "$DEPLOY" \
  checkout --source "$TOOLS"
python3 -B "$RQ1/audit_release.py" --supplement "$SUP" --deployment "$DEPLOY"
(cd "$DEPLOY" && sha256sum --quiet --strict -c system/release/SHA256SUMS \
  && sha256sum --quiet --strict -c system/release/DEVELOP_SYSTEM_SHA256SUMS \
  && python3 -B system/scripts/verify_development_snapshot.py)
```

对 [15 个改判据的案例](CHANGES.md) 逐个装配。`ORIGINAL_EVALUATION` 和 `ORIGINAL_TOOLS` 分别是该案例原登记的评价目录和工具目录，`ADMIN` 是新的受控绑定根。其他 135 案直接使用已验证的对应原包，位置 126 须先确认部署身份。示例只生成绑定。

```bash
CID=RW-HELM-CONTROLLER-1411
python3 -B "$RQ1/stage_evaluation.py" --supplement "$SUP" \
  --output "$PRIVATE/$CID" case --deployment "$DEPLOY" \
  --case "$CID" --evaluation "$ORIGINAL_EVALUATION"
PYTHONPATH="$DEPLOY/system/release:$DEPLOY/system/src:$DEPLOY/system" \
  "$P" -B "$DEPLOY/system/release/bind_score_assets.py" --case "$CID" \
  --tools "$ORIGINAL_TOOLS" --evaluation "$PRIVATE/$CID" --admin "$ADMIN"
```

本地管理树没有远端，只改数据登记及关联校验文件，不得上传。发布材料不含模型凭据、执行授权或正式结果。每个实验使用自己的冻结、前序及评分资格。独立行为结果与行相似度的分母、技术失败处理和历史数据迁移详见[变更说明](CHANGES.md)。
