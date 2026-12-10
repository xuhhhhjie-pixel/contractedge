# 发版资产及权限边界

当前 150 案及增量发布见 [develop-system 资产入口](DEVELOP_ASSET_INDEX_ZH.md)。下文保留早期五个便携下载案例的发布范围及受控评分条件。

- **仓库交付**包含当前系统源码、普通和研究模板、公开执行脚本、Python wheel 锁、研究注册夹具、公开资料、部署入口、目标回归与证据索引。模板绑定测试目录中的 [Live 模板](../system/tests/graph_repair/livesweagent.fixture.yaml)，它也是正式入口实际使用的版本。
- **可下载的公开资产**见 [资产锁](../system/release/assets.json) 和 [案例锁](../system/release/cases.json)。五案分别包含原始公共成员清单、该案任务清单中的公有文件、Broken 和当前公开环境声明。归档从任务白名单逐项提取，逐文件摘要不变。归档覆盖限定为所选案例，成员索引仍保留原始字节。全部数据集成员仍以主分支固定提交及各类 Release 为准。对照发布附带的五个接线案例不等于 148 案全面支持。
- **PyPI** 按完整 [CPython 3.10 Linux/amd64 wheel 锁](../system/release/requirements-linux-amd64-py310.lock) 获取。测试安装选择有摘要的二进制 wheel，禁用未锁源码编译。部署方需要能访问 PyPI 或持有匹配摘要的镜像缓存。
- **Docker** 从 Docker Hub 按 digest 获取登记的 linux/amd64 Go 镜像。方法、公开构建与研究 Krusty 使用 [案例锁](../system/release/cases.json) 记录的相应镜像。镜像不可达或 ID 不符会拒绝预检。评分专用镜像如不可公开获取，由评估管理员在受控根中安装。
- **研究工具**有 Linux/amd64 已固定 Go AST 二进制及对应 Go 源码；5940 另提供 Helm 3.12.3、Krusty 所需 Go 模块树与公开 fixture。模块树由对照时发布的离线缓存加四个按公开 Broken `go.sum` 核验的模块组成，树哈希同时覆盖路径、权限和字节。Helm 和 module-cache 来源与版本独立于候选。见 [第三方许可](../THIRD_PARTY_NOTICES.md)。
- **本地凭据**由操作者配置。正式入口需要项目登记的官方 DeepSeek Flash 权限、用户所有的 (0600) key 文件、当地运营者的账本与真实批准。GitHub 下载或拉取公开内容无需模型密钥。
- **受控评分**由 benchmark 管理员发放当前发布版本的 `evaluation/`、匹配的原始评分工具目录及锁定镜像，只向评估操作者开放。向项目维护者提供案例 ID、关联发布标签和 [案例锁](../system/release/cases.json) 中的 `score_admin_lock`；即可明确双方要匹配的相对文件、摘要和运行镜像。适配器、原工具及 Broken 按字节重绑。每次评分另需实际终版和本地新批准。未授权协作者可以拉取公开文件、捕获请求和运行资格，完整串行评分依赖这个受控发放流程。

本发行不附原始历史请求和响应、历史授权、账本、领取标记、失败暂存或参考修复。只附 [证据索引和结果摘要](EVIDENCE_ZH.md)。历史试验配置和旧开发文档按档案阅读，入口以 [本版部署](DEPLOY_ZH.md) 为准。
