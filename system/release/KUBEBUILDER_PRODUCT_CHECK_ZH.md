# Kubebuilder 5708 公开产物检查候选

默认关闭。只支持已登记 Kubebuilder 5708 冻结任务、Broken、安装清单、Go/Helm 环境与离线归档。新配置在现有 post-edit-public-pair 包装中显式使用 public_product_check 值 kubebuilder-helm-product-v1。该配对没有开启一次自动 bridge、旧提醒或依赖位置说明。

CONTROL 与 TREATMENT 均以完整研究方法执行，原动作调度继续在候选变化后运行公开检查，两臂都保留显式 ce-public。CONTROL 保留原公开生产包编译。TREATMENT 只有在当次 M1 经过核验的公开引文覆盖两档时才延伸到脚手架和离线渲染。若弃权，仍运行编译并登记原因。两臂保持原独立预算、封存和评分入口。本检查不阻止合法候选封存。配对使用现有串行停止保护；若一臂技术停止或独立 BUILD_FAIL，另一臂可能缺失。

场景引用公开 requirement.md 第 3 行，以及已没有 NetworkPolicy 的冻结安装输入。调用真实生产 NewChartScaffolder 一次，对所得 Chart 运行两档 Helm。检查关闭时无策略、开启时有策略和 controller Deployment。目标 Deployment 取自该项目 fixture 的应用和 manager 名，采用该冻结 chart 的固定发布名。策略没有公开固定名，按该 fixture 新增的 networking.k8s.io NetworkPolicy 及其命名空间识别。不约束策略端口、选择器、默认值或集群收敛。独立评分信息不进入检查器。

public_execution.json 保留编译、脚手架、渲染和公共内容观察状态。候选身份由既有公共 runner 绑定；同一动作生成一次 Chart，两档共享它，跨动作无结果或编译缓存复用。编译用同一容器内的已有 Go 缓存再编译诊断入口。候选变化使旧验证过期。检查没有提供标准输出时不能推断策略不存在。

CONTROL 的 profile 保留 published-build、框架角色与冻结身份，省去产物比较标记及产物选项。TREATMENT 绑定已登记的检查。评分交接和后继同时核对冻结场景、M4 选择、候选动作、runner 启停、原始结果与收据摘要。无变化和合法弃权可以交付空补丁。已闭合的候选诊断保留其原始状态，较早快照的反馈仍只覆盖被检查的快照。超时、执行基础设施异常、未闭合过程和身份错绑继续阻断。

准备入口为 release/prepare_round.py，资源、授权、评分与供应商接线要求见协作者说明。使用本案 CONTROL → TREATMENT 的预登记单元。任何新的付费运行都需要明确授权并通过现场核验。公开验收只说明可以发现公开产物差异。本案已接触，只用来开发筛查。
