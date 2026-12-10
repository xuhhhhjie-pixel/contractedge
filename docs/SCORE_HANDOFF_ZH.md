# 配对评分交接与本机验收

## 路径合同

OTEL-10795 r2 的编排器把授权写入批次顶层 `approvals/<slot>.score.json`。启动器原先接受该参数并领取评分槽，权限探测随后按已有合同读取 `FREEZE.json` 同目录的 `AUTHORIZATION.json`，因文件不存在退出。r2 保持 `PREFLIGHT_FAILED`，评分器调用为零，普通组未启动，研究补丁行为结果未知。

| 阶段 | 输入与产物 |
| --- | --- |
| 准备 | `score_admin.py` 消费本组 Live 的监督退出、写入者停止、账本关闭、交付、补丁和重放收据，并核对适配器及现场资源。输出 `batch/pending-score-bindings/<slot>/FREEZE.json`、交付收据及冻结摘要。 |
| 授权 | `run_pair.py` 核对准备输出和冻结字节，原子登记一次 `FREEZE.json` 同目录的 `AUTHORIZATION.json`。载荷字段为 `status`、`freeze_sha256`、`run_id`、`slot`、`patch_sha256`、`max_calls` 和真实 `source`。时间戳及路径、摘要登记到日志侧车。 |
| 领取 | 启动器要求授权是 canonical 同目录常规文件，验证载荷全字段、冻结字节、资产及资源，再排他创建评分输出目录。领取收据保存已校验授权与冻结字节的摘要。此前抓到的授权错误不会消耗评分槽。 |
| 权限和调用 | 原权限探测基于领取重读同一份授权，校验实际封存候选、重放和原 Broken；原 rootless Docker 探测检查文件可读性、UID/GID、摘要及隔离。调用前再次核对领取绑定。 |
| 结果和后继 | `INVOCATION.json` 表示调用意图。`SCORER_STARTED.json` 表示子进程已启动。`RESULT.json` 记录已收集结果。正式配对认可 `PASS`/退出 0 和 `SEMANTIC_FAIL`/退出 1，且原始结果必须绑定本案、补丁、适配器和原因码。包装器写完成收据后才启动后继组现场预检，后继正式关卡独立核验原件。 |

资源、容器权限或进程状态可能在领取后变化，失败时保留槽。进程在启动与落盘之间中断时，调用状态可能无法确定。缺少有效结果或完成收据时保留证据，禁止重复调用。评分输出、授权和验收目录均由操作者私有持有。旧冻结和 r2 领取记录继续原样保存。对没有 `slot` 字段的旧评分冻结，直接启动器仍校验该冻结原有载荷字段，并始终要求同目录授权。

## 本机验收

依照[部署指南](DEPLOY_ZH.md)初始化 CPython 3.10 环境和 rootless Docker。此项只需文档固定的 Go 镜像，先以同一摘要取得以下标签。测试所用案例、资料、补丁和评分输出都是合成的，由测试临时生成。生产 `Live`、历史资产和私有评分器不参与。

```bash
docker pull golang:1.26.8-bookworm@sha256:a688600ca24f8a4d3ca77f95b0dd40704a9fc787c826660eb7ba0b641b8b175d
(
  cd system
  export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONDONTWRITEBYTECODE=1
  export MSWEA_SILENT_STARTUP=1 CE_TEST_SCORE_HANDOFF=1
  "$P" -m pytest -q tests/test_release_score_handoff.py \
    tests/test_supplemental_score_launch.py tests/test_supplemental_score_source_scope.py \
    tests/test_supplemental_score_git_tree.py tests/test_ordinary_batch_preflight.py \
    tests/test_live_interruption_supervision.py
)
```

验收使用真实监督、停写、封存、重放、评分准备、授权 writer、领取、权限探测及后继现场预检。独立评分子进程替换为版本锁定的合成端点。用例覆盖通过、合法语义失败、授权错误、实际容器读取失败、并发与重复领取、异常结果和调用前后的中断。合成案例使用保留 ID 和专门标志，正式入口拒绝这些冻结。临时控制器无 provider，本机模型请求也为零。

## 正式配对包装器

新运行先按[部署指南](DEPLOY_ZH.md)建立全新私有根和 `batch/` 冻结。把核对后的账本映射保存为该根的 `HISTORY.json`。取得实际批准后，另存其来源为同根的 `APPROVAL_SOURCE.txt`。执行锁和批准来源都留在私有根。下列命令登记启动锁，需要已设置 `P` 和 `CE_WORK`，从仓库根运行。

```bash
PAIR="$CE_WORK/next-pair-01"
PROVIDER="$CE_WORK/provider.json"
"$P" system/release/live.py prepare --root "$CE_WORK" --batch "$PAIR/batch" \
  --admin "$CE_WORK/admin" --seed 2026120201 --case RW-OTEL-COLLECTOR-10795
# 在此处核对冻结和实际批准，并由操作者准备上述两个私有文件。
"$P" - "$PAIR" "$PROVIDER" <<'PY'
import hashlib
import json
from pathlib import Path
import subprocess
import sys

root, provider = (Path(p).resolve(strict=True) for p in sys.argv[1:])
release = Path('system/release').resolve(strict=True)
scripts = release.parent / 'scripts'
freeze = root / 'batch/freeze.json'
files = [freeze, provider, root/'HISTORY.json', root/'APPROVAL_SOURCE.txt',
         *(release/name for name in ('run_pair.py', 'live.py', 'score_admin.py',
                                      'score_permission_probe.py', 'score_permission_tools.py')),
         *(scripts/name for name in ('supplemental_score_launch.py',
                                      'supplemental_score_preflight.py', 'supplemental_baseline.py'))]
hashes = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
frozen = json.loads(freeze.read_bytes())
with (root/'EXECUTION_LOCK.json').open('x') as stream:
    json.dump({'batch_freeze_sha256': hashes[str(freeze)], 'order': frozen['order'],
               'system_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(),
               'implementation_sha256': frozen['implementation_sha256'],
               'files': hashes}, stream, indent=2)
PY
LOCK=$(sha256sum "$PAIR/EXECUTION_LOCK.json" | cut -d' ' -f1)
systemd-run --user --unit="contractedge-next-pair-01" --working-directory="$PWD" \
  --setenv=DOCKER_HOST="$DOCKER_HOST" --setenv=MSWEA_GLOBAL_CONFIG_DIR="$MSWEA_GLOBAL_CONFIG_DIR" \
  "$P" "$PWD/system/release/run_pair.py" --lock "$PAIR/EXECUTION_LOCK.json" \
  --lock-sha256 "$LOCK" --provider "$PROVIDER"
```

每组使用真实前序、独立预算和现场预检。运行 stdout/stderr 和阶段退出记录位于 `logs/`。用 `journalctl --user -u contractedge-next-pair-01` 查看服务记录。不能把本机合成验收作为正式批次的前序收据。

## 原生评分结果合同（可选）

评分启动器、`ordinary_batch`、`run_pair` 与 `round_guard` 默认只认 `(status, reason_code)` 对 `(PASS, ALL_EXPECTED_CELLS_MATCH)`（退出码 0）与 `(SEMANTIC_FAIL, REQUIRED_BEHAVIOR_FAILED)`（退出码 1），并要求结果带 `adapter_sha256`。部分案例的冻结 runner 写的是另一种记录（`schema_version` 为 `contractedge.case_score.v2`，字段 `status`、`native_outcome`、`protocol_binding.adapter_sha256`，没有 `reason_code` 与顶层 `adapter_sha256`）。这类案例要在评分锁的 `score_admin_lock` 里显式写 `"result_contract": "contractedge.case_score.v2"`，启动器才按下表读取；锁里没有这个字段的案例走原有路径，行为不变。目前只有 `RW-ARGO-ROLLOUTS-4604` 声明它。

声明沿着锁、`bind_score_assets` 登记的私有绑定、案例的 `score_assets`、评分冻结（`score_admin.py` 的 `result_contract`）一路传下去，`live.py`、`score_admin.py`、`run_pair.py`、`round_guard.py` 各自核对前后两端一致，任何一处不一致都拒绝。

读取只用固定表，不信任结果里自带的 `reason_code` 与 `adapter_sha256`：适配器摘要取自锁与绑定，结果里的 `protocol_binding.adapter_sha256` 必须与之相等。

| 结果 `status` | 允许的 `native_outcome` | 映射后的 `reason_code` | 评分进程退出码 | 说明 |
| --- | --- | --- | --- | --- |
| `PASS` | `PASS` | `ALL_EXPECTED_CELLS_MATCH` | 0 | 需 `passed` 为真 |
| `SEMANTIC_FAIL` | `SEMANTIC_FAIL` | `REQUIRED_BEHAVIOR_FAILED` | 1 | 行为失败，进入配对 |
| `INVALID_PATCH` | `INVALID_PATCH` | `NATIVE_INVALID_PATCH` | 1 | 非行为结果，配对拒绝 |
| `BUILD_FAIL` | `BUILD_FAIL` | `NATIVE_BUILD_FAIL` | 1 | 非行为结果，配对拒绝 |
| `BUDGET_EXCEEDED` | `BUILD_FAIL`、`OBSERVER_FAIL` | `NATIVE_BUDGET_EXCEEDED` | 1 | 非行为结果，配对拒绝 |
| `INVALID_OBSERVATION` | `OBSERVER_FAIL` | `NATIVE_INVALID_OBSERVATION` | 2 | 非行为结果，配对拒绝 |
| `INFRA_ERROR` | `EXECUTION_ERROR`、`BUILD_FAIL`、`OBSERVER_FAIL` | `NATIVE_INFRA_ERROR` | 2 | 基础设施失败，配对拒绝 |

只有前两行进入 `PAIR_EXITS`。其余状态与 `case_runner` 的退出码一致，并落为 `RESULT.json` 里的非行为状态，`run_pair`、`round_guard` 与 `ordinary_batch` 照旧拒绝。下列情况一律不得判为通过，启动器记为 `NOT_SCORED` / `INVALID_SCORE_RESULT`，配对侧报错：结果不是对象、`schema_version` 不对、案例或补丁摘要不符（`patch_sha256` 与 `submitted_patch_sha256` 都要等于冻结补丁）、`status` 不在表内、`native_outcome` 与状态不匹配、`protocol_binding.adapter_sha256` 与绑定的适配器不同、`passed` 与状态矛盾、结果自带的 `reason_code` 或 `adapter_sha256` 与表值冲突、结果对应的退出码与评分进程的实际退出码不同。

管理员权限探针对这类案例用原生适配器视图（`score_permission_tools.native_adapter`）：只取候选容器镜像、资源上限、可改与禁改路径、Broken 摘要与挂载模式，不执行适配器内容，无公开依赖挂载。评分冻结另外钉住 `native_score_result.py`。恢复评分（`recovery_score.py`）没有扩展到这条路线，对声明了该合同的案例会因结果不合法而拒绝。
