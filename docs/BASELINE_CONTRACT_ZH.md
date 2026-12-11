# 普通组独立入口与实验合同

使用验收记录中的确定提交，在 Linux amd64、CPython 3.10 和 rootless Docker 环境装配。[安装和锁定依赖](DEPLOY_ZH.md)

普通组的角色是 `BASELINE`。独立轮次与普通配对使用同一个普通组 profile、消息渲染、控制器、公开 runner、封存和评分交接。普通组没有 M1、M2 检索或 literal-C。保留官方任务、原 Bash、编辑范围约束、`ce-public` 与提交入口。各案的显式公开检查范围由登记的公开路线决定。公开回执保留候选和执行状态，独立评分单独出具。

| 共同条件 | 普通正式入口 |
| --- | --- |
| 模型 | `deepseek-flash`，temperature 0，thinking disabled，最大输出保留 8,192 token |
| 额度 | 每臂最多 24 次，研究 M1 占同一额度。累计 1,600,000 token，单次请求正文最多 262,144 字节，上下文 102,400 token |
| 费用 | 单次最多预约 ¥0.30，每臂 ¥7.20。输入、输出保守计价每百万 token 分别 ¥2、¥8，按 provider 用量结算 |
| 时间和资源 | 每臂 3,600 秒，最后 180 秒保留给封存。Shell 120 秒，公开工具和评分按案例锁。阶段字节、inode、镜像、scratch、留存和现场前序保护来自冻结 |
| 交付和评分 | 关闭写入、核验物理树和 Git 树、与同一 Broken 干净重放，通过门槛后每臂一次 |
| GT | `patch_line_prf_v1`，封存后由评价端按同一参考补丁版本离线计算 |

旧的 `live.py prepare --mode single` 是已有的 12 次、¥3.60 发布构建入口。专门开发配对中的 CONTROL/TREATMENT 有自己的冻结合同。普通组独立 24 次轮次使用 `prepare_round.py` 和 `mode: baseline`。

## 单案与批量无传输准备

以下命令从已检出的仓库根执行。变量 `P` 指已安装锁定依赖的 Python。工作、公开资产和管理员登记根须在仓库之外。先按官方案例登记装配对应资产。对多案，在进场准备前逐案核对资格和资源。 [公开资产入口](DEVELOP_ASSET_INDEX_ZH.md) · [逐案资格](../system/release/CASE_QUALIFICATION.json)

```bash
install -m 600 system/release/examples/baseline.selection.example.json "$CE_WORK/single.json"
"$P" system/release/prepare_round.py --selection "$CE_WORK/single.json" \
  --root "$CE_WORK" --admin "$CE_WORK/admin" --output "$CE_WORK/baseline-single"
```

批量入口接受同一种选择格式。以下从已经决定、无空行重复的案例 ID 清单生成选择。每行必须对应现有登记 ID。按输入顺序每两个案例一个单元，保留所有单元和臂的顺序。每个单元包含一至两案，均只有 BASELINE。

```bash
"$P" - "$APPROVED_CASE_LIST" "$CE_WORK/baseline-selection.json" <<'PY'
import json
from pathlib import Path
import sys

cases = Path(sys.argv[1]).read_text().splitlines()
if not cases or any(not case or case != case.strip() for case in cases) or len(set(cases)) != len(cases):
    raise SystemExit('Expected one distinct registered case ID per line')
groups = [cases[start:start + 2] for start in range(0, len(cases), 2)]
units = [{'planning_unit': i, 'planning_seed_only': i, 'case_order': group,
          'arm_order': [{'case': case, 'arm': 'BASELINE'} for case in group]}
         for i, group in enumerate(groups, 1)]
with Path(sys.argv[2]).open('x') as output:
    json.dump({'mode': 'baseline', 'units': units}, output)
PY
"$P" system/release/prepare_round.py --selection "$CE_WORK/baseline-selection.json" \
  --root "$CE_WORK" --admin "$CE_WORK/admin" --output "$CE_WORK/baseline-multi"
```

检查 `ROUND.json`、`ENTRIES.json`、各 `*.profile.json`、`*.first-request.body` 和 `preparation/*.stdout`。首单元无传输预检应通过。后续单元在准备时应拒绝缺失的真实前序。评分 `--describe` 检查登记，调用数为零。共同合同可以从实际冻结导出。

```bash
ROUND="$CE_WORK/baseline-single"
BATCH="$ROUND/unit-01/batch"
FREEZE="$(sha256sum "$BATCH/freeze.json" | cut -d' ' -f1)"
"$P" system/release/compare_contracts.py --batch "$BATCH" --freeze "$FREEZE"
"$P" system/release/score_admin.py --describe --batch "$BATCH" \
  --freeze "$FREEZE" --slot R3-KUBEBUILDER-5708.BASELINE
```

## 正式运行命令

以后取得该轮明确授权后，运营者按 `round_guard.approval` 完成私有顶层批准，按发布锁合同为当前单元登记真实批准来源、历史账本、provider 和执行锁。锁文件同时绑定 `ROUND.json`、顶层批准、单元冻结、模型配置和实际包装器。授权尚未登记时保留准备状态。每次从该单元的 `ENTRIES.json` 命令模板使用实际锁摘要。以下命令对单案和批量的每个当前单元通用。跨单元使用独立锁，等待真实前序。 [轮次授权与留存](EXPERIMENT_STORAGE_ROUND_ZH.md) · [现有锁及交接合同](SCORE_HANDOFF_ZH.md)

```bash
LOCK_SHA256="$(sha256sum "$UNIT/EXECUTION_LOCK.json" | cut -d' ' -f1)"
systemd-run --user --unit="$UNIQUE_SERVICE_ID" --working-directory="$PWD" \
  --setenv=DOCKER_HOST="$DOCKER_HOST" --setenv=MSWEA_GLOBAL_CONFIG_DIR="$MSWEA_GLOBAL_CONFIG_DIR" \
  "$P" "$PWD/system/release/run_pair.py" --lock "$UNIT/EXECUTION_LOCK.json" \
  --lock-sha256 "$LOCK_SHA256" --provider "$PROVIDER"
"$P" system/release/summarize.py "$UNIT/batch"
```

独立评分由包装器在验证封存、结算、候选身份及真实授权后交接。管理员按冻结评分版本提供受控评分代码、配置与匹配的 Docker 镜像。管理员导出 `RESULT.json` 的允许字段和评分调用收据的摘要，保留原始状态、原因和未知字段。正式评分或恢复评分都遵守每候选的单次领取合同。 [管理员评分和结果导出](R3_R5_SCORE_DELIVERY_ZH.md)

## 可比性与结果

将独立 BASELINE 与研究组的每个实际冻结分别用 `compare_contracts.py` 导出。按 `case_id` 和 `pair_key_sha256` 配对前还须核对运行身份唯一、额度、关闭收据与原始状态。键绑定有效任务、Broken、映像、公开路线、编辑合同所在的任务清单、模型、计量、预算、实现及评分资产合同。每个角色记录实际资源下限，同设备只计一次。个案资源量和临时路径可因运行阶段和方法开销不同，由实际冻结单独记录。

研究组 M1 交接、M2 工具、literal-C、方法说明、合法 M4 选择或弃权以及符合登记的可选验证和读出方式构成事先登记的方法差异。保留双方共同原工具与公共路线。在完整系统对照中，新增研究开关计入整体方案差异。

150 案沿用数据集提交 `c23f3baab3e1e59371912b6f783ddbbc37e969e4` 的 5 个正式成员文件及维护分支已有 [身份登记](../system/release/main140_cases.json)。150 BASELINE 与 50 RESEARCH 的配对只在合同一致的同案交集内。报告计划数、实际启动数、缺失和失败，交集之外仅列各自结果。 [结果字段合同](../system/release/result_contract_v1.json)

## 封存后 GT 指标

```bash
"$P" system/release/patch_line_prf.py \
  --candidate "$SEALED_PATCH" --candidate-sha256 "$SEALED_PATCH_SHA256" \
  --reference "$AUTHORIZED_GT_PATCH" --reference-sha256 "$GT_PATCH_SHA256"
```

管理员在独立离线评价根先从封存收据和参考登记验证同案例、同 Broken，再提供两个声明摘要。输入为 Git unified diff。键是仓库相对路径、增删方向和原始行字节，重复行按次数取交集。对删除用旧路径，对新增用新路径。忽略上下文、hunk 元数据和无换行标识，保留空行和空白。仅有模式或重命名元数据的改动计零行。双方都无文本变更时 P/R/F1=1，只有一方无文本变更时三项为零。二进制、combined diff、缺失、解析失败或版本无法确认分别保存为不可计算。相似度与独立行为 PASS 分开保存。

LEMOD 另行标注。上游 `SATD_tool.py:get_linePRF` 对行文本去重，缺省忽略空白，空输入置零。跨文件和增删方向未进入其匹配键。报告上游提交、输入投影与参数。一对 Git hunk 行的上游函数参考结果，只比较这一输入投影。GT、参考代码和逐行差分留在评价侧。 [LEMOD 上游复现包](https://github.com/RISElabQueens/SATD-Auto-Repayment/tree/92fe5587af3e4eed05df25cf366056da660a5044)
