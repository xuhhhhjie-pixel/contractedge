# ContractEdge 共同能力接入正式 Live

正式入口为 `contractedge-common-live`，或等价的 `python3 -m contractedge.graph_repair.harness.common_entry`。起点为 GitHub `clean-baseline-20261126` 的 `e9abe0e291c67e493a68fd52ddb3242abc767a7f`。新增配置在本地独立分支，入口沿用 `ContractGraphAgent` 的 live-equivalent 变体及 mini-swe-agent 1.17.5 的 `DefaultAgent.run`。

## 接入清单

| 能力 | 发布版本中的调用 | 本地接入 |
| --- | --- | --- |
| M0 隔离与身份 | 正式入口已校验发布 task、源码包、模板与工具摘要，原生 Live 使用rootless Docker | 保留现有准备、隔离与工具调用 |
| M1 B′ | 发布的 `experiments.m1` 负责提取与机械交接。默认 Live 配置为关闭 | `configs/common-live-research-5940.json` 按摘要加载既有公开 B′ handoff；包括 clear、pending 和未解决项 |
| M3 C 动作与反馈 | Live 原来使用一个 Bash 代码块，保留解析失败和 Shell 返回结果 | 保留原生动作及历史。未启用结构化 `edits` 接口或 T 增量 |
| M4 公开检查 | 发布的普通 Live 可主动调用 `ce-public` | 研究配置启用既有 5940 trigger。接入 `a43b0b0ea9bc08c1f68c3c350292985251346f8b` 的 Krusty 入口及 YAML 读取，沿用 `7d6bcb89101a406c180a4dea39f46be5a6cc19aa` 的逐断言分类 |
| 请求与预算 | `common_model.LiveModel` 使用同一个请求、token、调用、费用及时钟账本 | 研究配置的发送前容量沿用 `68887d0ec0a1aa4ce2b742fcdfa4143219ca3bd8` 的完整正文估算，校验注册字节、上下文和单次费用，并使用同一累计余额。缺 usage 保留预约并停止 |
| M5/M7 运行和交付 | 原方法容器、停写确认、当前候选、原始 Broken 重放 | 研究动作后的快照、检查和回传共用原生命周期。交付仍由原 `common_entry.seal` 处理 |

`61765b7d0a7a22e5af887209c3678886991e8714` 的严格结构化编辑校验适用于实验 JSON 编辑协议。当前 Live 配置使用原生 Bash 工具动作，语法错误由 Live 解析器反馈，Shell 错误保留原输出及退出码。已有动作按原格式追加一次。具有改变状态的 Shell 命令应以实际产生的内容为准，原生 Shell 没有多文件事务承诺。

## 实际调用流程

```text
common_entry.run
  → 校验 profile、公开任务、工具、原始 Broken
  → [研究配置] 加载离线 B′ handoff，登记既有 Krusty trigger
  → ContractGraphAgent / DefaultAgent.run
    → LiveModel.query 用统一请求、容量和时间账本准入
    → DefaultAgent.parse_action 识别一个 Bash 代码块
    → CommonEnvironment.execute 运行原动作或 ce-public
    → [研究配置] 暂停自有写入容器，核对动作边界的源码身份
      → 检查条件相同且已有记录时沿用，改变时复制一致快照
      → Krusty 从该只读快照重建，运行本地 Helm，保存真实 YAML
      → 现有 Live 观察模板追加候选身份、公开依据及逐项实测
    → 原循环将动作与观察保留到下一次 LiveModel.query
  → CommonEnvironment.stop 确认自有写入停止
  → common_entry.seal 导出相对原始 Broken 的补丁并干净重放
```

研究调度选择在一个动作完成后检查有变化的一致候选。执行器比较全源码身份，缓存键绑定源码、检查、场景及其内容、镜像、依赖、Helm、适配器和 YAML 读取器。动作间暂停本轮方法容器，下一次授权工具动作恢复，终止时由既有容器所有权规则移除。正常工具 stdout 和退出码保持原样，结构化观察通过同一条用户观察消息追加一次。没有通过检查后的自动交付决策。

## 启动

以下命令从本仓库的 `system/` 执行。使用本机已有的 `mini-swe-agent==1.17.5`；安装项目的 `common-live` 可选依赖也可获得同版本。需要rootless Docker、两个已缓存固定镜像、发布数据集公共目录及发布工具。示例为当前服务器上的路径。用 `DOCKER_HOST` 显式选择本机套接字。

```bash
export DOCKER_HOST=unix:///run/user/1008/docker.sock
export PYTHONPATH="$PWD/src:$PWD:/home/xhj/contractedge-minimal-live-20261116/.venv/lib/python3.10/site-packages"
export MSWEA_SILENT_STARTUP=1
ce_live_release=/home/xhj/contractedge-exports/R3-quality30-full-20261019
ce_live_modules=/home/xhj/contractedge-reports/m1-m4-check-transfer-20261128/administrator/R3-KUSTOMIZE-5940/verified-module-cache
ce_live_helm=/home/xhj/contractedge-reports/m4-crosscase-20261129/health/R3-KUSTOMIZE-5940/public/helm-bin/helm
```

普通 Live 接受已有的闭环固定响应服务。将 `CE_LIVE_LOOPBACK` 设为该服务的 `http://127.0.0.1:端口/v1`，`CE_LIVE_NEW_RUN` 设为新的绝对输出路径。

```bash
python3 -m contractedge.experiments.m1 live --config configs/m1-live-baseline.json \
  --public "$ce_live_release/public" --tools "$ce_live_release/tools" \
  --live-yaml tests/graph_repair/livesweagent.fixture.yaml \
  --endpoint "$CE_LIVE_LOOPBACK" --out "$CE_LIVE_NEW_RUN"
```

研究配置使用同一正式入口和现有 Live 模型动作。给它另一个新的 `CE_LIVE_NEW_RUN` 路径。模块目录和 Helm 二进制是已登记运行时资产。可替换绝对位置，内容须符合配置摘要。

```bash
python3 -m contractedge.graph_repair.harness.common_entry \
  --profile configs/common-live-research-5940.json \
  --public "$ce_live_release/public" --tools "$ce_live_release/tools" \
  --live-yaml tests/graph_repair/livesweagent.fixture.yaml \
  --check-modules "$ce_live_modules" --check-helm "$ce_live_helm" \
  --endpoint "$CE_LIVE_LOOPBACK" --out "$CE_LIVE_NEW_RUN"
```

无付费验收脚本自建 loopback 服务，以原生动作格式返回固定响应，入口仍为上面的正式进程。历史补丁参数仅供工程夹具回放。生产研究配置无此参数，模型请求不从该文件取材。其期望 SHA-256 为 `855750742acc89135b37e2636ff4893973dca0328a1d8b7bc7d2ea973dc1cd70`。

```bash
python3 scripts/accept_common_live_single_loop.py \
  --dataset "$ce_live_release" --modules "$ce_live_modules" --helm "$ce_live_helm" \
  --fixture-patch /home/xhj/contractedge-reports/m3-5940-feedback-20261129/run/final/candidate.patch \
  --out "$CE_LIVE_NEW_RUN"
```

两个正式配置目前均使用本机 HTTP loopback 与合成记账。此入口拒绝非 loopback 的 endpoint。脚本子进程不传 provider 密钥，也不启动正式生成服务。

## 证据边界

研究配置绑定一个已暴露案例、已封存 B′ 输出和一个公开 trigger。检查范围是本地 Krusty/Helm 渲染的 Service namespace 和 release namespace 注解。历史已知错误的 control 未启用。独立保持场景、集群行为、身份未知的依赖和其他执行路线仍在本轮范围外。真实 provider 接入、自主定位、泛化修复与方法因果收益尚未验证。固定响应工程结果不计入修复成功率。
