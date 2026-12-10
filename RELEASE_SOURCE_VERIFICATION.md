# develop-system 发布源确认

## 2026-12-03 原发布来源

目标为 GitHub 仓库 `xuhhhhjie-pixel/contractedge` 的 `develop-system`。源工作树为服务器上的 `contractedge-main140-pr38-final-20261203`，分支 `integration/main140-pr38-final-20261203`，HEAD 为 `7861701e80b694bb3e1f47ff6af953765e4310fa`。相对于该提交的唯一运行登记变化是四案当前评分锁，已从源工作树按单文件差分纳入。四案均有双组公开执行、监督退出、封存重放、评分权限探针和正式无传输预检收据。冻结摘要与案例名见 [逐案资格](system/release/CASE_QUALIFICATION.json)。

数据集固定为 `c23f3baab3e1e59371912b6f783ddbbc37e969e4`。历史接入提交 `810b4bfe111226a5812a0491257d7544da081923` 是当前发布源的祖先。PR #38 的适用改动由 `5981fef` 接入，随后 `b922e0e` 修正资格记录的实际运行路径，`7861701` 按同一合同补齐测试夹具。当前 R1 的 29 个冻结任务 manifest 已取得实测的双组公开执行、反馈、封存及重放。原布局三案的两组静态模型正文字节一致，并另有旧布局实际双组复验。 [PR #38](https://github.com/xuhhhhjie-pixel/contractedge/pull/38) · [公开执行路线](system/src/contractedge/execution/published_helm.py) · [正式公共追加加载](system/release/benchmark_index.py)

正式入口为 [live.py](system/release/live.py) 和 [run_pair.py](system/release/run_pair.py)。实际控制器从本次安装的 `system/src/contractedge` 导入，[VERSION.json](system/release/VERSION.json) 的实现摘要与生产代码绑定，`adopted_system_commit` 保留早期方法出处。公开构建、专用 runner、公开输入准备和反馈使用本提交中 [public-tools](system/release/public-tools/) 及 [实际控制器](system/src/contractedge/graph_repair/harness/common_entry.py)。评分交接使用 [score_admin.py](system/release/score_admin.py) 和原一次性启动器。

## 方法与覆盖

普通组采用原生 Bash。研究组采用 M1 机械核验坐标、完整 M2 和严格 literal-C，沿用共同公开执行、M4 注册或弃权、M6 reducer、计量、监督、封存与重放。5940 C2 限于原案例。Bash 6,144 字节裁剪和 M2 零命中说明未采用。6237 四断言与范围绑定只在显式冻结的开发对照中启用。发布装配保持原模型、提示、预算、评分合同和实验开关。

150 案都完成双组配置加载，92 案有双组公开执行及重放，50 案具备完整双组资格，100 案部分接入。R1 v4.3 的 30 案（沿用 29 案加新增的 `RW-CAND-166`）与 R2 的 29 案（除 `RW-ARGO-ROLLOUTS-4604` 外，含 v2.2 追加的 `RW-SOURCE-CONTROLLER-1904` 与 runner 型的 `RW-CLUSTER-API-13937`、`RW-KYVERNO-17395`）已登记评分锁，待管理员权限探针；`RW-ARGO-ROLLOUTS-4604` 的原生评分结果格式与评分交接合同不一致，待原生评分交接；R2 v2.1 追加的 8 案、R1 v4.3 新增的 166 与 R2 v2.2 追加的 1904 待双组公开执行。 [R1/R2 评分登记](docs/R1R2_SCORE_LOCKS_ZH.md)其余未完成项按案例记录为公开执行、资源关卡、专用评分交接或权限。公开执行和独立行为结果分开统计。 [逐案状态](system/release/CASE_QUALIFICATION.json)

## 文件、排除项与验证范围

发布副本从同一个源提交建立，新增文件为安装文档、发布摘要、公开筛选后的资格与版本清单，以及按实际 manifest 装配的 R1 公共包。完整源码、正式脚本、公开适配、配置、依赖锁、固定响应及相关测试在正常 Git 文件树中。五个原发布案例、M2 parser 和其他大型公开包的固定来源见 [资产入口](docs/DEVELOP_ASSET_INDEX_ZH.md)。评分镜像和受控资产从独立位置装配。

排除服务器的测试空锁文件、虚拟环境、缓存、真实轨迹、付费授权、执行领取记录、候选目录及私有评分载荷。公开评分登记只包含已核验的相对文件名、摘要、版本和资源约束。历史试验代码按现有入口范围保留。当前源码树和相对于已发布系统的新增 Git 对象做了敏感路径、凭据模式及外部链接检查。合成测试中的保留域名示例继续保留。

方法源码经 Portable 完整运行，3,901 通过、30 跳过、90 个子检查通过。Portable 沿用脚本既定六项历史模块排除；此次发布复用该同身份方法结果。安装、双组固定响应和真实公开执行的干净克隆复验另行登记。完整全新主机、真实模型及独立评分不在本次发布验收范围内。 [协作者安装与无付费验证](docs/COLLABORATOR_SETUP_ZH.md)
## 2026-12-04 交付修复与维护分支

原始实验版本为 `590b4380b3bbcd9c854ece66f7a018119cc9473a`，标签为 `contractedge-experiment-590b438-20261204`，运行实现 SHA-256 为 `eeb1b2b4706921f27b947973cfb61fd930094a80fc84d9ae009e69ef078cbb01`。该提交包含独立 scratch、跨单元核验、构建残留处置、两组 Python 缓存抑制、局部异常隔离、离线副本恢复及旧封存接口兼容修复。原始标签保留当时的文件，随附两个发布摘要表在部分修复提交之前生成。原始实验代码可通过下方的运行实现校验核对。当前协作版两份摘要表已对最终 Git 树重算。

协作版保留原始修复链，并纳入维护分支已有的 R1/R2 评分锁和新版案例登记。原实验数据身份仍为 `c23f3baab3e1e59371912b6f783ddbbc37e969e4`。代码内容一致时，正式实验仍要求匹配的提交、原始资产和单独批准。原冻结的授权、执行锁和运行证据独立保存在服务器。

```bash
# 按协作者指引安装后，在仓库根目录执行
"$P" -c 'import sys; sys.path.insert(0,"system/release"); from live import source_id; print(source_id())'
```

该原始实验版本的 Portable 验收为 3,931 项通过、36 项跳过及 90 个子测试通过，定向验收累计 81 项通过。模型调用与正式评分在该工程验收中为零。 [协作者安装](docs/COLLABORATOR_SETUP_ZH.md) · [交付及恢复合同](docs/EXPERIMENT_STORAGE_ROUND_ZH.md)
