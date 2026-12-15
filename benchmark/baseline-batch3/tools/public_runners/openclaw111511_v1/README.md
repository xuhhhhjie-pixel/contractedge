# OpenClaw 公开原始行为运行器

支持 Linux/amd64、非root宿主用户及已加载固定镜像的 rootless Docker。Node22.23.3 与锁定模块由公开任务提供；不联网安装。预备空间需大于24GiB、可用内存大于20GiB，容器限制2CPU/6GiB。

从Benchmark根目录执行，输出与workspace须为互不包含的新目录：

```sh
python3 tools/prepare_case.py --public-root public --case-id RW-OPENCLAW-111511 --workspace /tmp/ce-openclaw-workspace --git
python3 tools/public_runners/openclaw111511_v1/run_openclaw_public.py --workspace /tmp/ce-openclaw-workspace --output /tmp/ce-openclaw-public-observation
```

该命令接受方法编辑后的workspace，运行实际配置消费观察程序，保存原始JSON及执行日志。EXECUTION_PASS只表示观察程序成功执行；隐藏行为评分须使用独立score_case.py提交候选补丁。不调用私有oracle，不包含Fixed或修复信息。强制中断后的精确容器清理见同目录cleanup_owned.py --help。
