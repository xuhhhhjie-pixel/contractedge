# Baseline 重跑标准 v3（baseline-rerun-v3-20261216）

本目录记录 2026-12-16 开始的 Live 普通组（BASELINE）重跑：采用的标准、实际用到的操作脚本，以及轮次计划。代码层面的标准实现在本分支的两个提交里：

- `9fecbbf`：`src/contractedge/graph_repair/harness/rerun_standard.py` 以及运行时、模型、提示词、轮次校验的配套改动；
- `d0db952`：把 Python 字节码缓存和 pytest 缓存挪到每次运行独立的缓存目录。正式轮次都绑定这个提交，实现摘要为 `dd3569ab…`。

## 文件

| 路径 | 内容 |
|---|---|
| `BASELINE_RERUN_STANDARD_V3_ZH.md` | 完整标准与运行记录：参数、偏差表、预算与熔断、资产补齐、拆轮、§20 夜间运行记录 |
| `rounds-v1/ROUNDS.json` | 轮次计划：118 个就绪案例按类别均匀穿插，每轮 16 例；第 9–12 轮是补跑轮，`makeup_of` 和 `reason` 写明来由 |
| `rounds-v1/ROUNDS.v1-original.json` | 加入补跑轮之前的原始 8 轮计划 |
| `rounds-v1/round-NN.selection.json` | 每轮交给 `prepare_round.py` 的选择文件，摘要登记在 `ROUNDS.json` 中 |
| `operator/` | 服务器上实际运行的操作脚本（见下） |

## 操作脚本

运行目录是 lab-server 上的 `~/ce-rerun-v3-20261216/`。在那里，`stage_r3r5.py` 的文件名是 `stage_r3r5_rerun.py`，放在发布检出的 `system/release/` 下，其他脚本都按这个名字导入它。

| 脚本 | 用途 |
|---|---|
| `probe_model.py` | 模型版本探针（指纹、带日期的模型名）；密钥文件路径由命令行参数传入，不会打印密钥 |
| `run_trial.sh`、`verify_container.py` | 两例机制试跑，以及容器限额和环境核对 |
| `audit_assets.py`、`plan_r3r5_assets.py`、`stage_r3r5.py` | 资产审计，以及 R3–R5 公开任务和评分文件的暂存与绑定 |
| `fix_manifests.py`、`rebind_r5.py`、`fix_package_files.py` | 补评分注册表 `manifest.jsonl`、给共用 r5 根目录的案例单建评分根并重新绑定、按公开评分包补齐原生评分文件 |
| `plan_rounds.py` | 生成轮次计划和选择文件 |
| `rerun_driver.py` | 逐轮执行：准备轮次、写轮次批准，每个单元写 `HISTORY.json`、批准来源和执行锁，再调用 `run_pair.py`；有 STOP 文件、磁盘余量和累计花费三道闸 |
| `run_chain.sh`、`wait_then_chain.sh` | 按顺序串起多轮；前一条链没有正常结束时，后续链不启动 |
| `slim_round.py`、`slim_watcher.sh` | 一轮结束后原位瘦身：只删每例可重新生成的 `candidate/` 和 `clean-broken/` 源码树，写 `slimmed.json` 收据 |
| `archive_dirs.sh` | 流式归档到本机并核对 SHA-256（早期用过，后来改为原位瘦身） |

本目录不包含凭据、评分资产、隐藏评估器或运行工作区。
