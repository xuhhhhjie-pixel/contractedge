# R2 · Kubernetes控制器调和

控制器在事件过滤、入队、状态比较、调和决策、Kubernetes对象动作或反馈中出现缺陷。

正式成员：**30条**。分类依据生产故障边界；verifier观察终点另行记录。case_id中的历史前缀不自动决定当前类别。

本目录是成员索引，完整实验包位于本仓库Releases，包含源码、公开任务、私有评分材料、离线依赖和固定镜像。

```bash
python3 tools/download_benchmark.py --class R2 --dest ./datasets --extract
```

上面的下载工具取的是 v1 完整包（`benchmark-v1-20261019`，5 个分卷，含历史评分材料与 `runtime/` 镜像归档）。v2.2 的公开任务是在 v1 包的新副本上应用 [Release r2-v2.2-20261210](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r2-v2.2-20261210) 的 3 文件覆盖层，按覆盖层 `ASSETS.json` 先核对原摘要再替换；该 Release 没有 `BENCHMARK_ASSETS.json`，不能用 `--tag` 交给下载工具。装配时 `--task-dir` 按 `public/manifest.jsonl` 的 `task_path` 取。镜像归档用 v1 包内 `tools/load_images.py` 载入，要求 Docker 启用 containerd 镜像库。v4.3 与 v2.2 各 30 案的评分材料（评估归档、隐藏判据、GT 与评分工具）已于 2026-12-12 作为 [Release r1r2-score-20261210](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r1r2-score-20261210) 公开发布，R1、R2 共用一个分卷包；按 Release 的 `SHA256SUMS` 核对分卷，拼接解包后再用包内 `SHA256SUMS` 逐文件核对。

模型仅可见公开白名单任务与Broken工作区，不能读取完整包中的evaluation/、GT和历史修复。支持Linux/amd64；各案例实际观察边界和资源要求见包内README、task.yaml及运行契约。

## 冻结版本 v2.2（2026-12-10）

`frozen_case_ids.txt` 现在是 R2 冻结版 `R2-quality30-full-20261019-v2.2-frozen-20261210` 的 30 条冻结名单：v2.1 的 29 条不变，追加 `RW-SOURCE-CONTROLLER-1904`，不再有候选案例。**没有公开输入变更**：公开任务文件与 v2.1 逐文件相同，本目录的 `manifest.jsonl` 与 `case_ids.txt` 保持不变；变化只在评估侧（私有判据与场景，不在本仓库）：该案新增一个隐藏的生产环境观察场景，使原先离线不可观察的一类错误实现可以被区分。该案新增场景由未参与构建的复核方完成复核，未做人工逐条复核；其余 29 案与 v2.1 逐字节相同。说明见 `RELEASE-NOTES-v2.2.md`，摘要见 `RELEASE-DIGESTS.json`。**冻结不等于授予资格**；公开任务资产已发布为 [Release r2-v2.2-20261210](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r2-v2.2-20261210)：应用于 v1 R2 包新副本的公开覆盖层 `r2-v2.2-frozen-20261210-public-overlay.tar.gz`（替换 3 个公开文件），用法与摘要见 `ASSETS.json`。评分材料不公开，由实验管理者另行提供。`../RELEASE_INDEX.json` 仍描述 v1 资产。

## 冻结版本 v2.1（2026-12-04，已被 v2.2 取代）

`frozen_case_ids.txt` 曾是 R2 冻结版 `R2-quality30-full-20261019-v2.1-frozen-20261204` 的 29 条冻结名单（v2 的 21 条加追加的 8 条）；当时仅 `RW-SOURCE-CONTROLLER-1904` 仍是候选。**公开输入变更 1 处**：`RW-CERTMANAGER-9128` 的任务文本增加一句，本目录 `manifest.jsonl` 仅该案一行变化，使用原任务文本得到的 9128 结果不能与本版本比较。说明见 `RELEASE-NOTES-v2.1.md`，摘要见 `RELEASE-DIGESTS.json`。**冻结不等于授予资格**；完整实验包尚未上传，`../RELEASE_INDEX.json` 仍描述 v1 资产。

## 冻结版本 v2（2026-11-26，已被 v2.1 及后续版本取代）

`frozen_case_ids.txt` 是 R2 冻结版 `R2-quality30-full-20261019-v2-frozen-20261126` 的 21 条冻结名单；其余 9 条仍是候选，不进论文主表，原因见 `RELEASE-NOTES-v2.md`。本版本**没有公开输入变更**：公开任务文件与原发布包逐文件相同，本目录的 `manifest.jsonl` 与 `case_ids.txt` 保持不变；变化只在评估侧（私有判据与场景，不在本仓库）。摘要见 `RELEASE-DIGESTS.json`。**冻结不等于授予资格**；完整实验包尚未上传，`../RELEASE_INDEX.json` 仍描述 v1 资产。
