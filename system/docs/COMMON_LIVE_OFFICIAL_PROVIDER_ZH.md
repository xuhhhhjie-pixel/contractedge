# 正式 Live 的官方传输和单次试运行

运行使用原 `common_entry` → `ContractGraphAgent` → `DefaultAgent.run`。本地固定响应继承 loopback；真实模式复用 `experiments.m1.AuditedProvider`、去分块读取和现有 `OpenAICompatibleProvider`。Live 保持原生 Bash 文本模式。两种传输共用 `LiveModel`、调用/token/时间预算和 `MoneyBudget`，账本内容与运行目录按计量模式分别保存。

真实模式要求 `PROVIDER_REPORTED` 配置和一份绑定本次输出目录、模型、预算、运行文件摘要、公开资源路径与已核对历史账本的授权。端点须精确为 `https://api.deepseek.com`，HTTP 路径固定为 `/chat/completions`，关闭代理、重定向和自动重试。凭据仅在宿主发送路径读入内存。发送前记录实际正文字节、请求身份、尝试和费用预约。原始 HTTP 应用层字节在解析前保存。传输状态不明与未知 usage 保留预约并停止。已登记输出目录无法重启派发，即使首次进程异常中断。

## 当前服务器上的启动命令

从独立 worktree 的 `system/` 执行。工具容器仅挂载当次公开源码、只读 Git 元数据和公开输入，并禁用网络。新增公开检查仍在受控容器从一致候选重建。导出使用既有 M7 交付。

```bash
export DOCKER_HOST=unix:///run/user/1008/docker.sock
export PYTHONPATH="$PWD/src:$PWD:/home/xhj/contractedge-minimal-live-20261116/.venv/lib/python3.10/site-packages"
export MSWEA_SILENT_STARTUP=1
ce_release=/home/xhj/contractedge-exports/R3-quality30-full-20261019
ce_modules=/home/xhj/contractedge-reports/m1-m4-check-transfer-20261128/administrator/R3-KUSTOMIZE-5940/verified-module-cache
ce_helm=/home/xhj/contractedge-reports/m4-crosscase-20261129/health/R3-KUSTOMIZE-5940/public/helm-bin/helm
```

### 普通 Live，loopback，无 provider 费用

将 `CE_LIVE_LOOPBACK` 设为本地固定响应服务的 `http://127.0.0.1:端口/v1`，`CE_LIVE_NEW_RUN` 设为新输出目录。普通配置保持 M1 和附加 M4 关闭。若未来为普通 Live 单独登记真实配置和授权，同一正式入口使用相同的真实传输及预算，研究块仍可省略。本轮没有收费普通 Live 对照。

```bash
python3 -m contractedge.experiments.m1 live --config configs/m1-live-baseline.json \
  --public "$ce_release/public" --tools "$ce_release/tools" \
  --live-yaml tests/graph_repair/livesweagent.fixture.yaml \
  --endpoint "$CE_LIVE_LOOPBACK" --out "$CE_LIVE_NEW_RUN"
```

### 5940 研究配置，**会收费**

以下为正式真实启动形状。需对应一次明确授权，`CE_LIVE_AUTH` 与 `CE_LIVE_NEW_RUN` 必须匹配。本轮现有授权已消费，保留原目录用于复核。正式请求不读验收补丁。配置仅加载登记的离线 B′ handoff 与公开 trigger。

```bash
python3 -m contractedge.graph_repair.harness.common_entry \
  --profile configs/common-live-paid-research-5940.json \
  --public "$ce_release/public" --tools "$ce_release/tools" \
  --live-yaml tests/graph_repair/livesweagent.fixture.yaml \
  --check-modules "$ce_modules" --check-helm "$ce_helm" \
  --authorization "$CE_LIVE_AUTH" --provider-config /home/xhj/.config/contractedge/active-provider.json \
  --endpoint https://api.deepseek.com --out "$CE_LIVE_NEW_RUN"
```

### 固定响应与传输回归，无 provider 费用

第一条命令测试正式传输的本机分块响应、入账和拒绝。第二条启动正式 Live 并用默认测试场景提供固定原生 Bash 动作。历史补丁仅供该验收夹具。请使用新的输出目录。

```bash
python3 -m pytest -q tests/test_common_live_paid.py tests/test_model_provider.py \
  tests/test_money_budget.py tests/test_request_admission.py
python3 scripts/accept_common_live_single_loop.py \
  --dataset "$ce_release" --modules "$ce_modules" --helm "$ce_helm" \
  --fixture-patch /home/xhj/contractedge-reports/m3-5940-feedback-20261129/run/final/candidate.patch \
  --out "$CE_LIVE_NEW_RUN"
```

本轮冻结代码为 `73ee685e13e8d384ea22b50386c02ed8aef6d79b`。输入身份、实际模块路径、Helm 版本、固定镜像、资产摘要、费用以及独立评分证据位于 `/home/xhj/contractedge-reports/live-provider-5940-20261129/`。该目录内的冻结记录和资源是运行数据，正式 Live 代码全部在仓库内。
