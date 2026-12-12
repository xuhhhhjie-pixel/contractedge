# develop-system 资产入口

| 资产 | 固定来源与核验 |
| --- | --- |
| 方法、配置、公开执行器、工具、测试和评分交接代码 | [开发分支摘要](../system/release/DEVELOP_SYSTEM_SHA256SUMS) 与 [版本和方法摘要](../system/release/VERSION.json)。 |
| 150 案有效身份及资格 | [案例登记](../system/release/main140_cases.json)、[资格表](../system/release/CASE_QUALIFICATION.json)、[专用公开 runner](../system/release/main140_dedicated_tools.json)、[重建发布](../system/release/main140_rebuilt_public.json)。 |
| R1 v4.2 公开任务 | [公开任务 ZIP](../system/release/public-assets/r1-v4.2-public-tasks.zip) 包含 29 个当前任务 manifest 的白名单成员，ZIP 受两份发布摘要约束。逐案通过 [stage_benchmark.py](../system/release/stage_benchmark.py) 复核。原始公开来源为 v1 的同字节 Broken 与 [固定公开增量](../benchmark/R1/RELEASE-NOTES-v4.2.md)。上游源码和许可随归档保留。 |
| R2 v2.1 公开输入 | [R2 冻结说明](../benchmark/R2/RELEASE-NOTES-v2.1.md)、[9128 公开增量](../system/release/public-assets/r2-v2.1-overlay/RW-CERTMANAGER-9128) 和 [v1 上游 Release](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/benchmark-v1-20261019)。管理员单独安装历史整包，向运行侧提供指定公开任务目录。 |
| R3 v3.3 | [公开增量、链接和摘要](../benchmark/R3/CURRENT_ASSETS.json)。 |
| R4/R5 v3.3/v3.4 | 按有效版本选择 [R4 增量](../benchmark/R4/CURRENT_QUALIFIED_SUBSET.json)、[R5 增量](../benchmark/R5/CURRENT_QUALIFIED_SUBSET.json)、[R4 重建](../benchmark/R4/CURRENT_ASSETS.json) 或 [R5 重建](../benchmark/R5/CURRENT_ASSETS.json)。重建路径与依赖以对应包为准。 |
| 五个原发布案例、Go parser、5940 Helm/Krusty 依赖 | [固定资产索引](../system/release/assets.json) 提供下载 URL、字节数和文件及树摘要。 |
| Python | [Linux amd64 CPython 3.10 wheel 锁](../system/release/requirements-linux-amd64-py310.lock)，从 PyPI 获取。 |
| Docker 镜像和 Go | 方法及早期场景镜像见 [内置案例锁](../system/release/cases.json)。新增案例使用任务发布的 execution contract 或环境文件中的镜像和资源，按登记的 Docker 仓库及 digest 获取。 |
| R2 v2.2 公开输入 | [R2 v2.2 发布说明](../benchmark/R2/RELEASE-NOTES-v2.2.md)：追加 `RW-SOURCE-CONTROLLER-1904`，30 个任务的公开文件与 v2.1 逐字节相同，没有新增公开归档。1904 的公开任务目录（含约 250 MB 的 Go 模块包）随 R2 完整包的 `public/` 树提供，不进入本仓库，装配方式同其他 R2 案例。 |
| R1 v4.3 新增公开任务 | [公开任务 ZIP](../system/release/public-assets/r1-v4.3-added-public-tasks.zip) 只含 `RW-CAND-166` 的 7 个公开文件，与 v4.2 ZIP 并用，其余 29 案的公开输入与 v4.2 逐字节相同。其中 `task.yaml` 与 `environment.json` 同 [公开增量](../benchmark/R1/public-changes/RW-CAND-166/README.md) 逐字节一致，任务清单摘要与 [发布说明](../benchmark/R1/RELEASE-NOTES-v4.3.md) 一致。 |
| 特定 R1 Helm 镜像 | [逐案资格表](../system/release/CASE_QUALIFICATION.json) 给出公开镜像。自制镜像 `contractedge/r1-helm-cli@sha256:280008a67a8ad92f613e06954e76ec6ccd63f00ff344d01119591375d6f9af45` 不在 Docker Hub，其 OCI 归档随 [v1 R1 完整包](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/benchmark-v1-20261019) 和 R1 冻结包的 `runtime/image-280008a67a8ad92f.tar` 提供，用包内 `tools/load_images.py` 在 containerd 镜像库下载入后镜像 ID 与锁一致。协作者冒烟使用已登记的 alpine/helm 路线。 |
| R1/R2 公开 Release | [R1 v4.3](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r1-v4.3-20261210)：30 案完整公开任务包，与本分支两份 R1 ZIP 逐字节相同。[R2 v2.2](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r2-v2.2-20261210)：应用于 v1 R2 包的 3 文件覆盖层，合并后与“v1 加 9128 增量”只差 `public/manifest.jsonl` 索引，装配结果相同。这两个 Release 不含评分材料，评分包单独发布，见下行。 |
| 管理员评分 | [内置评分锁](../system/release/cases.json) 和 [新增评分锁](../system/release/main140_score_locks.json) 包含版本、摘要、相对路径及资源。R1 v4.3 的 30 案与 R2 的 30 案已登记评分锁（`RW-ARGO-ROLLOUTS-4604` 用原生结果合同，见 [评分交接合同](SCORE_HANDOFF_ZH.md)），评分交接包作为 [Release r1r2-score-20261210](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/r1r2-score-20261210) 公开发布，取用与核对见 [R1/R2 评分登记](R1R2_SCORE_LOCKS_ZH.md)。其他类别的评分包和镜像由管理员独立提供。 |
| 模型凭据、正式运行授权 | 私有本机配置。仓库提供 [模型示例](../system/release/provider.example.json)、[账本示例](../system/release/history.example.json) 与办理逻辑。 |

带有评估资料的历史完整包由管理员保管，生成侧只装配与当期任务 manifest 匹配的公开文件。
