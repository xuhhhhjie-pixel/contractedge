# RW-CAND-166：新增案例的公开任务文件

本目录其他案例的 `environment.changes.json` 记录的是“相对 v1 公开输入的变更字段”。`RW-CAND-166` 是 v4.3 新增的案例，没有 v1 公开输入，不存在“变更”，写成 `environment.changes.json` 会误导读者去找一个不存在的 v1 基线。所以这里改放两份完整的公开文件：

| 文件 | 内容 | 与完整包的关系 |
|---|---|---|
| `task.yaml` | 公开任务（需求、期望产物、cell 说明） | 与完整包 `public/R1/tasks/RW-CAND-166/task.yaml` 逐字节相同，sha256 `1559c1ba79e5d30983142ab2a8760e3beac1737f3abe68b877b7afb4102de994` |
| `environment.json` | 公开执行配置（镜像、命令、可编辑范围、资源） | 与完整包同名文件逐字节相同，sha256 `3dab42a5e2e5f0f730861c6e62a7a51e19f1945f1bb13cad3c7d9d9485bacd7e` |

这两份文件本来就是模型可见的公开输入，不含评估侧的隐藏输入、判据或 GT。公开 cell 的 values 文件（`trigger-values.yaml`、`control-values.yaml`）、源码归档与任务清单在完整包里；任务清单摘要见上级 `manifest.jsonl`。

完整包尚未上传。上级目录的 `RELEASE-NOTES-v4.3.md` 说明了这个案例的来源核实、复核与剩余风险。
