# R1 · Helm chart 生成

具体chart的values、模板或helper生成Kubernetes对象时破坏声明意图。

正式成员：**30条**。分类依据生产故障边界；verifier观察终点另行记录。case_id中的历史前缀不自动决定当前类别。

本目录是成员索引，完整实验包位于本仓库Releases，包含源码、公开任务、私有评分材料、离线依赖和固定镜像。

```bash
python3 tools/download_benchmark.py --class R1 --dest ./datasets --extract
```

上面的下载工具取的是 v1 完整包（`benchmark-v1-20261019`，含历史评分材料与 `runtime/` 镜像归档），不含 v4.3 新增的 `RW-CAND-166`。v4.3 的 30 案公开任务请下载 [Release r1-v4.3-20261210](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r1-v4.3-20261210) 的完整公开任务包，按包内 `ASSETS.json` 核对后使用 `public/`；该 Release 没有 `BENCHMARK_ASSETS.json`，不能用 `--tag` 交给下载工具。镜像归档用 v1 包内 `tools/load_images.py` 载入，要求 Docker 启用 containerd 镜像库。v4.3 与 v2.2 各 30 案的评分材料（评估归档、隐藏判据、GT 与评分工具）已于 2026-12-12 作为 [Release r1r2-score-20261210](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r1r2-score-20261210) 公开发布，R1、R2 共用一个分卷包；按 Release 的 `SHA256SUMS` 核对分卷，拼接解包后再用包内 `SHA256SUMS` 逐文件核对。

模型仅可见公开白名单任务与Broken工作区，不能读取完整包中的evaluation/、GT和历史修复。支持Linux/amd64；各案例实际观察边界和资源要求见包内README、task.yaml及运行契约。

## 冻结版本 v4.3（2026-12-10）

本目录的 `manifest.jsonl` 已更新为 R1 冻结版 `R1-quality30-full-20261019-v4.3-frozen-20261210` 的公开清单：新增 `RW-CAND-166`，顶替来源不可核的 `RW-CAND-134`；其余 29 条的公开输入与 v4.2 逐字节相同。`frozen_case_ids.txt` 与 `case_ids.txt` 现为同一份 30 条名单（GT 文件数分层 16/13/1）。166 是新案例，没有 v1 公开输入，其完整公开任务文件见 `public-changes/RW-CAND-166/`。变更说明见 `RELEASE-NOTES-v4.3.md`，摘要见 `RELEASE-DIGESTS.json`；v4.2 的说明 `RELEASE-NOTES-v4.2.md` 与 `public-changes/` 的历史记录保留（其中 134 已不在名单内）。**冻结不等于授予资格**；公开任务资产已发布为 [Release r1-v4.3-20261210](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r1-v4.3-20261210)：完整公开任务包 `r1-v4.3-frozen-20261210-public.tar.gz`（不含 134，其 `public/manifest.jsonl` 相应去掉 134 一行），逐文件摘要见 `ASSETS.json`。评分材料不公开，由实验管理者另行提供。`../RELEASE_INDEX.json` 仍描述 v1 资产。
