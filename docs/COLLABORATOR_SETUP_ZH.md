# develop-system 安装与运行

支持 Linux amd64、CPython 3.10、glibc ≥ 2.28、Git、curl、tar 和 rootless Docker（29.x，须启用 containerd 镜像库）。工作盘须允许执行 parser。未显式绑定临时目录的旧入口要求运行输出、Docker 和宿主临时目录位于同一设备。新轮次可把宿主临时目录和输出冻结到 Docker 所在设备的私有目录。CPU、内存、PID、临时盘与时间按各案合同检查。 [跨单元准备和交付恢复](EXPERIMENT_STORAGE_ROUND_ZH.md)

新一轮研究组 150 案建议选用 [v3 配置](RESEARCH_150_V3_ZH.md)，分批、准备和执行步骤见[统一配置与分批说明](RESEARCH_150_ZH.md)，显式选择配对版 V3 预算与已登记的研究方法。下方通用安装示例保留原有默认设置。

## 安装并验证文件

```bash
git clone --single-branch --branch develop-system https://github.com/xuhhhhjie-pixel/contractedge.git
cd contractedge
sha256sum --strict --quiet -c system/release/DEVELOP_SYSTEM_SHA256SUMS
sha256sum --strict --quiet -c system/release/SHA256SUMS

umask 077
export CE_WORK="$(mktemp -d "${TMPDIR:-/tmp}/contractedge.XXXXXXXX")"
export MSWEA_GLOBAL_CONFIG_DIR="$CE_WORK/mini-config" MSWEA_SILENT_STARTUP=1
mkdir -p "$MSWEA_GLOBAL_CONFIG_DIR"
export DOCKER_HOST="unix://${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/docker.sock"
unset PYTHONPATH DOCKER_CONTEXT DEEPSEEK_API_KEY OPENAI_API_KEY OPENAI_BASE_URL
export PYTHONDONTWRITEBYTECODE=1

python3.10 -m venv "$CE_WORK/venv"
P="$CE_WORK/venv/bin/python"
"$P" -m pip install --index-url https://pypi.org/simple --only-binary=:all: --require-hashes \
  -r system/release/requirements-linux-amd64-py310.lock
"$P" -m pip install --no-build-isolation --no-deps -e ./system
"$P" -m pip check
"$P" -c 'import contractedge; print(contractedge.__file__)'
"$P" system/release/live.py prepare --help
"$P" system/release/score_admin.py --help
docker info --format '{{.CPUCfsQuota}} {{json .SecurityOptions}} {{json .DriverStatus}}'
```

确认 Docker 返回 `true`、`name=rootless` 和 `["driver-type","io.containerd.snapshotter.v1"]`。Python 导入位置应属于本次克隆。

案例锁和评分锁记录的是镜像的 OCI index 摘要，`docker image inspect sha256:<摘要>` 只在 containerd 镜像库下能解析。经典 overlay2 镜像库会在 `bind_score_assets.py`、`live.py prepare` 和冒烟的镜像核对处报 `No such image`。rootless Docker 在 `~/.config/docker/daemon.json` 加 `"features": {"containerd-snapshotter": true}` 后重启即可切换，原 overlay2 镜像仍留在磁盘但不再可见。`CPUCfsQuota` 为 `false` 时 `--cpus` 会报 `NanoCPUs can not be set`，需让 rootless 守护进程获得 cpu 控制器；实测在 systemd 已委派 cpu 的主机上，把 rootless 守护进程从 24.0.7 换成 29.1.3 后变为 `true`。同一账号另有 rootless 实例时，用 `DOCKERD_ROOTLESS_ROOTLESSKIT_STATE_DIR` 给本实例指定独立状态目录。

完整包的 `runtime/` 目录附带该类别用到的镜像归档（R1 含自制 `contractedge/r1-helm-cli`，即 `sha256:280008a6…`），用包内 `tools/load_images.py --runtime-root <包>/runtime` 载入，脚本同样要求 containerd 镜像库。也可按摘要从 Docker Hub 拉取公开镜像；自行 `docker save` 导出时不要加 `--platform`，否则外层 index 丢失、镜像 ID 与锁不符。

## 获取公共资产并运行无付费冒烟

```bash
GO_IMAGE=golang@sha256:a688600ca24f8a4d3ca77f95b0dd40704a9fc787c826660eb7ba0b641b8b175d
docker image inspect "$GO_IMAGE" --format '{{.Id}}' || docker pull --platform linux/amd64 "$GO_IMAGE"
"$P" system/release/assets.py --root "$CE_WORK" --case RW-OTEL-COLLECTOR-10795 --with-research-tools
"$P" system/release/qualify.py --root "$CE_WORK" --out "$CE_WORK/capture-01" --capture-only
"$P" system/release/qualify.py --root "$CE_WORK" --out "$CE_WORK/otel-smoke-01"
```

下载按 [资产锁](../system/release/assets.json) 核验。已有下载可传给 `assets.py --cache`，脚本仍校验摘要。OTEL 夹具用正式模型适配器、两组模板、rootless 方法容器、回环固定响应、监督和封存重放。它以空补丁提交，公开构建和独立评分均不运行。

下面的附加冒烟使用真实公开执行。中性注释分别走普通 Bash 和 literal-C，随后运行同一候选的两个 Helm 场景、接收反馈、封存并重放。

```bash
HELM_IMAGE=alpine/helm@sha256:76c375eed56144c68d6197c55bc5a4552fb42002190b796729901cbab3ae6e51
docker image inspect "$HELM_IMAGE" --format '{{.Id}}' || docker pull --platform linux/amd64 "$HELM_IMAGE"
"$P" -m zipfile -e system/release/public-assets/r1-v4.2-public-tasks.zip "$CE_WORK/r1-public"
"$P" system/release/stage_benchmark.py --root "$CE_WORK" --case RW-CAND-067 \
  --task-dir "$CE_WORK/r1-public/RW-CAND-067"
"$P" system/release/qualify_benchmark.py --root "$CE_WORK" --case RW-CAND-067 \
  --out "$CE_WORK/r1-smoke-01" --target helm/schautrack/values.yaml \
  --anchor 'replicaCount: 1' --comment '# ContractEdge offline qualification source marker.'
```

对其他 Helm 案例做同样冒烟时，`--target` 取该任务 `environment.json` 的 `editable_paths` 中的值文件，路径相对归一化后的源码根。例如 `RW-CAND-166` 用 `--target values.yaml --anchor 'hostNetwork: false'`，不带 chart 目录前缀，否则报 `The neutral edit is not allowed by this benchmark`。

正式 M2 解析器通过 `assets.py` 获取。其 [Go 源码](../system/src/contractedge/retrieval/live_go_parser.go) 只使用标准库。可按下例在锁定镜像离线构建开发版本。正式 profile 仍要求发布二进制的固定摘要。

```bash
PARSER_IMAGE=golang:1.26.6-bookworm@sha256:116d58cbd88c1297624acc6e967a060012422bacf9930927e23fb719189c6f36
docker image inspect "$PARSER_IMAGE" --format '{{.Id}}' || docker pull --platform linux/amd64 "$PARSER_IMAGE"
docker run --rm --network=none --read-only --cap-drop=ALL --cpus=1 --memory=1g --pids-limit=128 \
  --tmpfs /tmp:rw,nosuid,nodev,size=512m,mode=1777 -e GOCACHE=/tmp/go-cache \
  -e GOTOOLCHAIN=local -e GOPROXY=off -e CGO_ENABLED=0 -e GOOS=linux -e GOARCH=amd64 \
  --mount "type=bind,src=$PWD/system/src/contractedge/retrieval,dst=/src,readonly" \
  --mount "type=bind,src=$CE_WORK,dst=/out" --entrypoint go "$PARSER_IMAGE" \
  build -trimpath -o /out/m2-parser-local /src/live_go_parser.go
sha256sum "$CE_WORK/m2-parser-local"
```

## 装配案例和准备两组

[逐案资格表](../system/release/CASE_QUALIFICATION.json) 记录 150 案的版本、公开路线和缺口。50 案具备完整双组资格，100 案部分完成。资格表示接线与交接满足要求。正式运行还需当前资产、现场资源和授权。

- 五个原发布案例和 parser 可用 [资产锁](../system/release/assets.json) 自动获取。R1 沿用的 29 案公开输入随本分支交付，按上例逐案装配；v4.3 新增的 `RW-CAND-166` 在 `system/release/public-assets/r1-v4.3-added-public-tasks.zip` 中，解压和装配方式相同。每案使用自己登记的镜像。
- R1/R2 公开输入也可直接取自 [R1 v4.3 Release](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r1-v4.3-20261210)（完整公开任务包，任务目录在 `public/R1/tasks/<case>/`）和 [R2 v2.2 Release](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r2-v2.2-20261210)（应用于 v1 R2 包的 3 文件覆盖层），与本分支随附的公开输入装配结果相同。
- R2 公开任务沿用同身份的 v1 文件；`RW-CERTMANAGER-9128` 另传 `--overlay-dir system/release/public-assets/r2-v2.1-overlay/RW-CERTMANAGER-9128`。R2 的 `--task-dir` 按 `public/manifest.jsonl` 中该案的 `task_path` 取，部分目录名带后缀（如 `RW-ARGO-ROLLOUTS-4604-public-assets-v1`），不能按案例名拼接。R3 使用相应的公开增量，R4/R5 按有效版本选择增量或重建包。普通目录传给 `--task-dir`，已登记的分离增量同时传 `--overlay-dir`，重建专用依赖用 `--rebuilt-dependencies`。历史整包由管理员在独立区域处理，生成侧只读实际公开白名单。 [发行资产索引](DEVELOP_ASSET_INDEX_ZH.md)
- 管理员按 [内置案例锁](../system/release/cases.json) 或 [新增评分锁](../system/release/main140_score_locks.json) 装配受控 `evaluation`、评分工具与镜像。R1/R2 的评分交接包已公开发布（[Release r1r2-score-20261210](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r1r2-score-20261210)），取用方式与镜像见 [R1/R2 评分登记](R1R2_SCORE_LOCKS_ZH.md)。用 `bind_score_assets.py` 登记到私有目录。对应资产缺失时仍可做无付费公开资格。正式配对准备会拒绝。 [评分交接合同](SCORE_HANDOFF_ZH.md)

管理员资产装配后可准备普通和研究双组。以下命令只冻结、预检和描述资产。

```bash
CASE=RW-OTEL-COLLECTOR-10795
BATCH="$CE_WORK/pair-01"
"$P" system/release/bind_score_assets.py --case "$CASE" \
  --evaluation "$CE_WORK/restricted/R5/evaluation" --tools "$CE_WORK/restricted/R5/tools" \
  --admin "$CE_WORK/admin"
"$P" system/release/live.py prepare --root "$CE_WORK" --batch "$BATCH" \
  --admin "$CE_WORK/admin" --seed 1 --mode pairs --case "$CASE"
FREEZE="$(sha256sum "$BATCH/freeze.json" | cut -d' ' -f1)"
SLOT="$("$P" -c 'import json,sys; print(json.load(open(sys.argv[1]))["order"][0])' "$BATCH/freeze.json")"
"$P" system/release/live.py preflight --batch "$BATCH" --freeze "$FREEZE" --slot "$SLOT"
"$P" system/release/score_admin.py --describe --batch "$BATCH" --freeze "$FREEZE" --slot "$SLOT"
```

维护能力的缺省配置、研究组可选设置、Kubebuilder 开发配对和 50 案建议见[维护机制与配置示例](MAINTENANCE_MECHANISMS_ZH.md)。

正式模型凭据放入用户所有的 0600 文件。运营者按 [provider 示例](../system/release/provider.example.json) 和 [账本示例](../system/release/history.example.json) 登记私有配置，并针对实际冻结取得授权。配对每臂最多 24 次真实请求，研究 M1 计入，每次预约最多 ¥0.30、每臂 ¥7.20。封存后正式评分独立授权且每臂最多一次，后继臂等待真实前序完成。 [正式操作与授权步骤](DEPLOY_ZH.md)

## 拉取更新

```bash
git switch develop-system
git pull --ff-only
sha256sum --strict --quiet -c system/release/DEVELOP_SYSTEM_SHA256SUMS
```

依赖锁发生变化时重建虚拟环境。用新工作根或新资格目录重复无付费冒烟。
