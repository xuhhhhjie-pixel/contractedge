# 评分包使用的外部材料

## 来源与版本

- 仓库和公共任务由 [ContractEdge](https://github.com/xuhhhhjie-pixel/contractedge) 发布。本文随 `r3r5-score-20261215` 分发。各案例的上游提交和 Git 树在 [CASES.csv](CASES.csv) 中按行列出。对应任务包保留上游项目、初始源码、项目许可和来源说明。
- 第 61–100 案来自 [baseline100-public-20261214](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/baseline100-public-20261214)，登记提交 `cbe0ba71b31b63b0e128909c9790afdb9b1a7dfc`。
- 第 101–150 案来自 [baseline-batch3-public-20261215](https://github.com/xuhhhhjie-pixel/contractedge/releases/tag/baseline-batch3-public-20261215)，登记提交 `ca8a1c8b9e79364ee659679e60f670c18aa29a2a`。
- 发行包复用了 ContractEdge 的提交格式、补丁工具和评分结果解释器。每案的 `entry` 是对应版本的评分入口。`manifest.json` 中的 `files`、`images`、`sources` 和 `objects` 分别标明装配路径、镜像、下载归档和公共文件的身份。`payload/` 以内容摘要去重，不采用上游的目录名。

## 环境和依赖

- 启动程序使用 Python 标准库。系统另外需要 Git 及本机 Docker。任务运行依赖的镜像由各案选择。发行包附带的 [Python 官方镜像](https://hub.docker.com/_/python) 为 `python:3.11-slim-bookworm@sha256:bab1b7ef4b450c81002278d035eff85ebe394ae94df904f7a3ba14f7e16e487b`。其余镜像沿用上述两次公开发行内容。
- 发行包按任务复用的 Python、Go、数据库运行库、镜像和其他组件沿用其来源项目的许可及声明。查看对应源码、镜像或分发目录中的 `LICENSE`、`COPYING`、`NOTICE` 和 `/usr/share/doc/*/copyright`。镜像归档文件的 SHA-256 与镜像内部 OCI 身份属于不同的校验对象。
- Dapr 的 Go 依赖取自原任务公开归档及 Go 模块代理。补充布局索引包含版本、归档和文件摘要，安装器从 `proxy.golang.org` 或 `goproxy.cn` 取回相应的固定模块，核验后重建离线树。模块源码和各自的许可可在 `$CE90_HOME/gomod` 下查阅。

如需复核某个组件，请同时记录案例编号、`case_version`、`score_release` 与对应内容摘要。上游的署名和许可说明应随相应材料保留。
