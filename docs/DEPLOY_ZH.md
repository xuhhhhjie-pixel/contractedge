# 从干净克隆部署

首次安装见 [协作者简明指引](COLLABORATOR_SETUP_ZH.md)，本文保留正式资金与评分步骤。

平台为 Linux amd64、CPython 3.10、glibc ≥ 2.28、rootless Docker（验证使用 29.x），以及 Git、curl、tar。请从有执行权限的本地磁盘运行 parser。默认资源场景中工作目录、Docker 目录和 /tmp 共盘，按设备去重。跨设备需要新的实测阶段预算才能正式启动。方法 Shell 使用 1 CPU、1 GiB、128 PID；公共构建、评分及阶段空闲量以案例锁和启动时收据为准。当前 R5 两个配对四组场景需约 6.14 GB 空闲和 31 万空闲 inode，资源只随已登记的案例和顺序计算。

以下命令从仓库根运行。将本地工作根设为仓库之外的私有目录。

```bash
git clone --branch develop-system --single-branch \
  https://github.com/xuhhhhjie-pixel/contractedge.git
cd contractedge
export CE_WORK="$HOME/contractedge-work"
umask 077
mkdir -p "$CE_WORK/mini-config"
chmod 700 "$CE_WORK"
export MSWEA_GLOBAL_CONFIG_DIR="$CE_WORK/mini-config" MSWEA_SILENT_STARTUP=1
export DOCKER_HOST="unix://${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/docker.sock"
unset PYTHONPATH DOCKER_CONTEXT DEEPSEEK_API_KEY OPENAI_API_KEY OPENAI_BASE_URL
python3.10 -m venv "$CE_WORK/venv"
P="$CE_WORK/venv/bin/python"
"$P" -m pip install --index-url https://pypi.org/simple --only-binary=:all: --require-hashes \
  -r system/release/requirements-linux-amd64-py310.lock
"$P" -m pip install --no-build-isolation --no-deps -e ./system
"$P" -m pip check
docker pull --platform linux/amd64 \
  docker.io/library/golang@sha256:a688600ca24f8a4d3ca77f95b0dd40704a9fc787c826660eb7ba0b641b8b175d
"$P" system/release/assets.py --root "$CE_WORK" --case RW-OTEL-COLLECTOR-10795 --with-research-tools
```

已有下载缓存可在 `assets.py` 加入 `--cache /path/to/verified-downloads`，脚本仍逐项核验 SHA-256。5940 需要再拉取独立 Krusty 镜像 `docker.io/library/golang@sha256:116d58cbd88c1297624acc6e967a060012422bacf9930927e23fb719189c6f36`；6237 的公共 bridge 也使用该镜像。研究 AST 及 Helm 无需用主机 Go 重编译。公共或评分场景要求的 Go 工具链在对应锁定镜像中。

## 无付费验收

```bash
"$P" system/release/qualify.py --root "$CE_WORK" --out "$CE_WORK/capture-01" --capture-only
"$P" system/release/qualify.py --root "$CE_WORK" --out "$CE_WORK/smoke-01"
export CONTRACTEDGE_TEST_M2_PARSER="$CE_WORK/bin/m2-go-parser-linux-amd64"
cd system
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 "$P" -m pytest -q \
  tests/test_m1_live_projection.py tests/test_research_fusion.py \
  tests/test_common_live_paid.py tests/test_ordinary_batch_preflight.py \
  tests/test_supplemental_baseline.py tests/test_supplemental_score_git_tree.py \
  tests/test_supplemental_score_launch.py tests/test_supplemental_score_source_scope.py \
  tests/graph_repair/test_m2_find_scan.py tests/graph_repair/test_m2_go_fields.py
cd ..
```

捕获模式用正式序列化器记录两个静态首请求与准入报价，研究组先捕获 M1。loopback 资格核对研究组动态请求、机械纠正坐标、正式独立提交、同一 Broken 的干净重放和重复启动拒绝。它使用 OTEL 的空补丁工程夹具，因此不启动生产包构建或评分。及时留意盘面；提交夹具保留 2 GiB Live 保护；没有公开构建和评分阶段。正式入口计算完整阶段共存和评分所需的独立资源。

## 准备正式单组、同案配对和跨案例串行

正式准备由有独立评估访问的操作者执行。先按 [资产锁与管理员获取条件](ASSETS_ZH.md) 安装实际 `evaluation/`、官方评分工具和镜像。以下路径以私有工作根为例，评估目录不挂到模型容器。绑定只检查各项资产及镜像身份。

```bash
CASE=RW-OTEL-COLLECTOR-10795
BATCH="$CE_WORK/pair-01"
"$P" system/release/bind_score_assets.py --case "$CASE" \
  --evaluation "$CE_WORK/restricted/R5/evaluation" \
  --tools "$CE_WORK/restricted/R5/tools" --admin "$CE_WORK/admin"
"$P" system/release/live.py prepare --root "$CE_WORK" --batch "$BATCH" \
  --admin "$CE_WORK/admin" --seed 2026120201 --case "$CASE"
FREEZE=$(sha256sum "$BATCH/freeze.json" | cut -d' ' -f1)
SLOT=$("$P" -c 'import json,sys; print(json.load(open(sys.argv[1]))["order"][0])' "$BATCH/freeze.json")
"$P" system/release/live.py preflight --batch "$BATCH" --freeze "$FREEZE" --slot "$SLOT"
"$P" system/release/score_admin.py --describe --batch "$BATCH" --freeze "$FREEZE" --slot "$SLOT"
```

登记第二个案例及其评估资产后可用两个 `--case` 做两对串行。每对两组各 24 次、各 ¥7.20，真实 M1 在研究组的 24 次之内。独立 24 次普通组轮次见 [普通组合同](BASELINE_CONTRACT_ZH.md)。历史单组普通发布构建入口用 `prepare --mode single`，上限 12 次、¥3.60；研究组正式对照使用配对入口。每次预约上限 ¥0.30，其他累计 token、正文、上下文、墙钟和最终封存预留仍由运行时控制。组序在冻结中登记。后序组必须有实际前序完成与评分收据，并按当时文件系统重新预检。

正式研究 Live 的第一个修复请求由当次真实 B′ 和适用校准动态生成，保存原始正文字节和准入收据。固定响应样例只用于验证。M4 弃权时，双方原公开能力照常运行。

## 独立授权、执行与评分

从 [provider 模板](../system/release/provider.example.json) 新建私有本地注册。API 密钥单独写入自有的 0600 文件，注册只写其绝对路径。模型别名、官方 endpoint、重试设定须与发布规则一致。当地运营者根据自己的有效账本创建 [历史映射](../system/release/history.example.json)。首次安装由运营者核对独立账本空间，并保存开账收据；空账本只适用于真实零记录空间。

```bash
"$P" system/release/live.py draft --batch "$BATCH" --freeze "$FREEZE" --slot "$SLOT" \
  --provider "$CE_WORK/provider.json" --history "$CE_WORK/history.json" --out "$BATCH/slot.draft.json"
```

草案无支出权限。取得匹配的独立批准后，运营者复制到新的私有文件，只把 `status` 更改为 `AUTHORIZED` 并补入实际 `source`，保持所有冻结字段原样。每组独立文件，后续组按前序收据再生成。

```bash
"$P" system/release/live.py execute --batch "$BATCH" --freeze "$FREEZE" --slot "$SLOT" \
  --provider "$CE_WORK/provider.json" --history "$CE_WORK/history.json" \
  --authorized "$BATCH/slot.approved.json"
"$P" system/release/score_admin.py --batch "$BATCH" --freeze "$FREEZE" --slot "$SLOT"
```

正式入口在 `live-supervision/$SLOT/` 保留控制器标准输出、标准错误、进程身份及外层实际收到的退出状态。可以从另一会话只读核对进程、末次生命周期事件、持久化账本、缺失的交付收据及公开检查采集状态。

```bash
"$P" system/release/live.py inspect --batch "$BATCH" --freeze "$FREEZE" --slot "$SLOT"
```

进程都已退出但遗留记录没有退出码时，检查报告退出原因未知。仅有公开工具原始结果、控制器已等到工具退出、控制器已写入候选观察是三种不同状态。中断时保留账本、领取和现有产物，按归属核查残留容器。`inspect` 只读。新冻结下准备评分或授权下一组时，在原有关闭及交付条件之外，还要求外层已记录对应控制器正常退出。

候选封存后，独立评分草案由交接入口绑定实际补丁与重放，核对原 Broken、权限、镜像和当前容量。评估操作者录入真实另行批准，采用 `AUTHORIZED_SUPPLEMENTAL_SCORE_ONCE`、`freeze_sha256`、`patch_sha256`、`run_id`、`slot`、`max_calls: 1` 和实际 `source`，保存为评分冻结同目录的 `AUTHORIZATION.json`。目录已领用或身份、挂载、资源不符会拒绝，禁止重置领用标记。评估子进程以 umask 022 启动，结果只在管理员侧。

```bash
SCORE="$BATCH/pending-score-bindings/$SLOT"
"$P" system/scripts/supplemental_score_launch.py \
  --freeze "$SCORE/FREEZE.json" --authorization "$SCORE/AUTHORIZATION.json"
"$P" system/release/summarize.py "$BATCH"
```

多组无需手工复制评分授权。使用[评分交接与配对包装器](SCORE_HANDOFF_ZH.md)按冻结顺序自动衔接，并可用合成端点进行无付费验收。

## 故障定位

- **缺公开或评分资产**。先核对案例、标签和锁。公开资产重新从同一 URL 校验下载，受控资产由管理员发放。
- **摘要或平台不同**。核对 Git 分支、Python wheel、镜像 ID、rootless socket 和工作空间路径。已有冻结不手改摘要。
- **资源不足**。查看预检中的字节、inode、设备与后续阶段留存。启动入口不会降级资源保护。
- **无评分权限**。只能做公开捕获和本机资格；正式此前序评分保护继续生效。
- **网络不可用或计量不明**。离线资格不测试模型服务；正式派发不自动重试，未知预约及拒绝记录保留。
