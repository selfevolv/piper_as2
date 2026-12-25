# 核心离线验证

在 Windows 的仓库根目录用 PowerShell 执行。主测试入口会调用不同的 Python 环境和 Node.js。设备录包、运行环境和下载的模型需要另备。

## 准备环境

先按[工作台安装说明](../../README.md#windows-安装)准备主站、DDS 和前端。下列步骤为完整离线回归补齐 PCL 与 MuJoCo 环境。已经装好的环境可跳过安装。

```powershell
python scripts/setup/setup-pcl.py
python scripts/setup/setup_as2.py sim
.\.venvs\sim\Scripts\python.exe -B -X utf8 scripts/setup/setup-as2-sim.py --fetch
```

- Windows 编译 PCL 扩展需要 MSVC C++17 工具链和支持 AVX 的处理器。脚本在项目缓存中准备 PCL 1.15.1。其他平台先安装 PCL 开发包和 pkg-config。
- 模型来自[宇树 AS2](https://github.com/unitreerobotics/unitree_ros/tree/42af0795621533717003885bdcbe1c88266a1ce4/robots/as2_description)，保留原始 LICENSE。仅显式指定 `--fetch` 时补齐缺失文件，不覆盖校验失败的文件。
- 浏览器检查需要本地 Chrome。单独更新 Playwright Core 和前端资源时运行 `python scripts/setup/setup_as2.py ui`。ROS 检查另需配置 [AS2-ROS2](../simulation/ros2-offline.md)。

以下命令执行离线自检与单元测试。

```powershell
.\.venvs\sim\Scripts\python.exe -B -X utf8 scripts/setup/setup-as2-sim.py
.\.venvs\sim\Scripts\python.exe -B -X utf8 -m unittest discover -s tests/simulation
```

## 运行回归

在根目录执行 `python scripts/verification/verify-offline.py`。脚本按顺序构建前端，运行 WebRTC 和机载协议测试、DDS 数据与行走测试（四组共用一个 DDS 解释器）、MuJoCo 回归与 Node 测试。若旧环境缺少读取机载冻结配置所需的 PyYAML，运行 `python scripts/setup/setup_as2.py webrtc`。

- `--browser` 追加隔离浏览器检查，需要本地 Chrome 和回放所需的样本。测试覆盖控制、地图传输、存储确认、回放及传感器页面。
- `--ros` 在 WSL 中补跑站点行为、Nav2 路由树、点云配准与 Linux 只读诊断，构建隔离 ROS 包，检查 CDR 并运行 T01。可加 `--bags` 指定本地样本。准备过程见 [ROS 2 环境](../simulation/ros2-offline.md)。
- 使用有足够空间的临时目录。录包会保留至少 1 GiB 可用空间。可在当前 PowerShell 会话把 TEMP 和 TMP 设置为同一个空闲目录，测试会在其中创建独立子目录。

在已配置的 Lyrical 环境下执行 `python -B -m unittest discover -s tests/simulation -p test_navigation_stations.py`，单独检查站点、暂停恢复和到站判定。该套件不启动 DDS 节点。

## 回归边界

| 变化 | 必查行为 |
|---|---|
| 遥操作 | 失联、旧输入、急停、接管与并发会话 |
| 机载导航 | 发布摘要、标定、位姿歧义、速度授权、地图分块重试、任务暂停与终止 |
| 存储与采集 | 原始字节、备份校验、越界清理、录制中断恢复 |
| 仿真与地图 | 坐标变换、地面识别、足端轮廓、遮挡与未知区、机械臂停止 |

Piper 搬运测试使用实际墙钟测量 [QP 求解周期](../../workstation/simulation/runtime/whole_body.py)。出现“QP 控制周期超时”时保留首轮结果，停止并行负载后用 `.venvs/sim/Scripts/python.exe -B -m unittest tests.simulation.test_whole_body` 同时复核搬运和超时保护，再跑整套。单次复测通过无法证明实时性稳定。

离线通过只覆盖相应的模拟或录制输入。设备部署、现场定位与实机运动需要分别验证。长测、专项性能对照与历史输入保存在独立研究资料中。

## 地图导出与定位复核

`scripts/mapping/assemble.py` 从原生 FAST-LIO 点云导出。仅有逐帧配准 NPY 时使用 `scripts/mapping/assemble-lio.py`，后者支持时间截断。不要对已配准点重复变换。

- `scripts/mapping/refine_walk.py` 复核重力对齐和地图融合，`walk_grid.py` 从地面证据生成栅格。
- `scripts/mapping/relocalize_walk.py` 使用静止扫描做冷启动复核。用 `walk_extrinsics.py` 检查独立标定点。
- 扫掠范围见[轮廓核验](../architecture/as2-envelope.md)。上述工具不下发运动指令。
