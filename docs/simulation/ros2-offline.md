# ROS 2 离线定位与路径实验

从 Windows 仓库根目录执行。工作台与独立导航页共用专用 WSL2 发行版 `AS2-ROS2`，无需切换默认 Ubuntu。Ubuntu 24.04 x86-64、[RoboStack](https://robostack.github.io/GettingStarted.html) Lyrical 和 MuJoCo 保存在该发行版的虚拟磁盘中，与 Windows Python 和机载系统分开。

## 安装和复现

已有 `AS2-ROS2` 的电脑可直接在[自主导航](http://127.0.0.1:8765/simulation#nav)选择单点导航或多点巡检。网页使用 [Lyrical](#lyrical-双站巡检)，可用 `--lyrical check` 检查环境。请勿注销此发行版，注销会移除虚拟磁盘中的环境。

### 新电脑首次部署

先启用 WSL2。示例将虚拟磁盘放在仓库上一级的 `WSL\AS2-ROS2` 目录，可按需调整 `$target`，建议目标磁盘至少留出 12 GiB。下面使用 [Ubuntu 24.04 WSL 镜像校验值](https://cloud-images.ubuntu.com/wsl/releases/24.04/20240423/SHA256SUMS) 和 [WSL 导入命令](https://learn.microsoft.com/en-us/windows/wsl/use-custom-distro)。仅适用于没有同名实例的新机器。

```powershell
$target = Join-Path (Split-Path -Parent $PWD.Path) 'WSL\AS2-ROS2'
$image = "$PWD\.cache\ros-lab\noble-amd64.tar.gz"
$distros = wsl.exe -l -q | ForEach-Object { ($_ -replace '\x00','').Trim() }
if ($distros -contains 'AS2-ROS2' -or (Test-Path -LiteralPath $target)) { throw '实例或目录已存在，请先检查' }
New-Item -ItemType Directory -Force -Path .cache\ros-lab | Out-Null
if (!(Test-Path -LiteralPath $image)) {
    curl.exe -fL 'https://cloud-images.ubuntu.com/wsl/releases/24.04/20240423/ubuntu-noble-wsl-amd64-24.04lts.rootfs.tar.gz' -o $image
    if ($LASTEXITCODE) { throw '下载失败' }
}
if ((Get-FileHash -LiteralPath $image -Algorithm SHA256).Hash -ne '2a790896740b14d637dbdc583cce1ba081ac53b9e9cdb46dc09a2f73abbd9934') { throw '镜像校验失败' }
New-Item -ItemType Directory -Path $target -ErrorAction Stop | Out-Null
wsl.exe --import AS2-ROS2 $target $image --version 2
if ($LASTEXITCODE) { throw '导入失败' }
wsl.exe -d AS2-ROS2 -u root --exec python3 -c "from pathlib import Path; p=Path('/etc/wsl.conf'); assert p.read_text().strip()=='[boot]\nsystemd=true'; p.write_text('[boot]\nsystemd=false\n[user]\ndefault=ubuntu\n')"
if ($LASTEXITCODE) { throw '请检查新实例的 wsl.conf' }
wsl.exe --terminate AS2-ROS2
```

### 准备依赖与离线核验

使用同一 Linux 用户 ubuntu。当前只维护 Lyrical 离线环境。`--lyrical` 可省略。首次安装需要预留 6 GiB，下载归档位于 `.cache/ros-lab/flat`。依赖由 [Lyrical 锁文件](../../simulation/build/lyrical-linux-64.lock) 校验，安装通过检查后再切换环境。工作台使用域 75，批量评测使用域 76，均绑定 IPv6 回环接口并禁用组播。

```powershell
wsl.exe -d AS2-ROS2 --exec python3 simulation/build/prepare.py --fetch
wsl.exe -d AS2-ROS2 --exec bash simulation/bench/run-offline.sh check
wsl.exe -d AS2-ROS2 --exec bash simulation/bench/run-offline.sh build
wsl.exe -d AS2-ROS2 --exec bash simulation/bench/run-offline.sh cdr
```

### Lyrical 双站巡检

先按[构建说明](../sensors/fastlio-build.md)准备 FAST-LIO2 节点。安装目录为 `~/.local/share/as2-ros/lyrical/current/ros`，实验目录为 `.cache/ros-lab/lyrical/runtime`。以下重建命令会更新当前场景的工作地图和实录，已有数据请先归档。

```powershell
# 首次生成仿真地图，或场景变化后重建。此命令会更新 Lyrical 的实录
wsl.exe -d AS2-ROS2 --exec bash simulation/bench/run-offline.sh --lyrical mission --demo --rebuild > $null
if ($LASTEXITCODE -ne 0) { throw 'Lyrical 仿真未通过' }

# 已有对应地图时可以直接运行
wsl.exe -d AS2-ROS2 --exec bash simulation/bench/run-offline.sh --lyrical check-patrol
```

[巡检检查](../../simulation/bench/check_patrol.py)和[网页仿真](simulation-navigation.md)共用任务状态机与 Nav2 参数。检查从原点开始，先验证 Route Server 返回三节点路线且预览时底盘静止，再让 Waypoint Follower 按序执行两站。BT Navigator 调用 Smac State Lattice 和全向 MPPI，速度经过 Velocity Smoother 与 Collision Monitor 后驱动 MuJoCo。两处均显式设置横向速度和加减速范围。

成功后查看 `patrol/result.json`，其中包含路线、入站朝向、到站反馈、漏站数、接触次数、终点误差和三段速度峰值。自动朝向由 Smac 选择。前进占比仅供比较，验收检查每段速度链有平移响应、无漏站、无接触和终点误差。批量对照使用独立的[回环域 76](../navigation/navigation-bench.md)。测试使用随包附带的全向运动基元和到站等待任务，仅验证仿真链路。真机运动基元、避障停止距离和拍照任务需另行验证。

### AS2 与 PiPER 跨工位抓放

完成上述 ROS 与 FAST-LIO2 部署后，在 Windows 仓库根目录准备 [PiPER 模型](piper-model.md) 和 AS2 缓存。以下命令将 Mink 装在工作区缓存，复用 Lyrical 的 NumPy 和 MuJoCo Core。传入存有 `fastlio.pcd`、`room.yaml`、`room.pgm`、`survey.json` 的 arena 地图目录。省略 `--map` 使用实验目录下的 `arena`。有交互会话占用域 75 时请勿同时启动。

```powershell
wsl.exe -d AS2-ROS2 -- bash -lc '~/.local/share/as2-ros/lyrical/current/ros/bin/python -m pip install --target .cache/ros-lab/mink --no-deps --only-binary=:all: mink==1.4.0 qpsolvers==4.13.0 daqp==0.12.1 scipy==1.18.1 typing_extensions==4.16.0'
$map = '/mnt/d/path/to/arena'
foreach ($variant in 'A','B','C') {
    wsl.exe -d AS2-ROS2 --exec bash simulation/bench/run-offline.sh check-manipulation $variant --map $map
}
```

[跨工位检查](../../simulation/bench/check_manipulation.py)使用同一物理实例执行两段导航和操作。所有组都从原点定位，已知物体中心为 (0.55, 0.80, 0.46) 米，目的工位为 (0.55, 1.65, 0.46) 米。A 全程固定底盘指令，预期因首站超出工作空间失败。B 与 C 分别在 Nav2 到站后运行固定底盘和联合 IK。底盘为平面速度伺服，固定指令下仍可有微小受力位移。全向导航只接收当前 Mission 的最终监控速度。丢失定位、命令过期、接触墙体或导航时包络越界会停车或中止。两段共用 0.65 米导航半径和 0.72 米停车半径。每 20 毫秒检查机器人各碰撞几何包围盒的水平投影，第二段纳入实际负载。该保守包络仅用于此试验。

导航沿用 arena 的 10 Hz 滚动扫描和虚拟雷达高度，按 2 毫秒物理步长采集 IMU，400 列 × 128 线。射线排除机器人本体，采用原场景的等高墙体近似，不能完整感知悬空桌面。导航依赖 FAST-LIO2，操作使用仿真世界中的已知目标、关节反馈及接触与物体真值。双指接触持续至少 0.1 秒并提起超过 4 厘米才允许搬运。放开后需物体中心距目标小于 2 厘米、无双指夹持并成功撤回。此实验不验证视觉识别或真实雷达外参。

TF 校验复用 Mission 的广播器，不重复发布 `map → odom → base_footprint` 和 `virtual_scan`。静态树补入 `base_link`、`camera_link`、`lidar_link`、`piper_base_link`、`gripper_base` 和 `end_effector`。各连杆与两指依照 PiPER URDF 原点、轴和关节读数计算，右指按 URDF 符号取反。每个扫描末束时刻通过 tf2 订阅并回查 14 个坐标系，对照同一时刻 MuJoCo 相对 `base_footprint` 的位姿，平移或旋转误差超过 1e-7 米或弧度即失败。同时检查 `map → end_effector` 连通性。`result.tf` 中的最大误差仅表示局部运动学一致性，不包含定位误差。模型传感器外参与虚拟扫描高度各自独立，均未经真机标定。

结果写入 `.cache/ros-lab/lyrical/runtime/manipulation/{A,B,C}.json`，同组重跑会覆盖。失败也写结果并返回非零退出码。每帧保留定位与基座真值、全模型关节位置、控制量和接触状态。时间为模拟秒，`task_s` 不含启动定位。距离以米、角度以弧度计。`contacts` 为墙体接触采样计数，`min_clearance_m` 仅统计 IK 约束对。QP 耗时以主机毫秒计，帧中展示上次求解值，汇总按求解周期计。ROS 服务调度和 MPPI 采样会导致不同运行间的到站误差和耗时变化。

#### 浮动基座步行实验

```powershell
wsl.exe -d AS2-ROS2 --exec bash simulation/bench/run-offline.sh check-manipulation C --walking --map $map
```

`--walking` 选用十二个腿部电机驱动的自由基座，静置 1 秒后才接入定位。站立高度假设为 0.349 米。虚拟雷达与 IMU 同轴，低于机身原点 0.1205 米，与既有平面地图的扫描高度一致。每束单独做三维射线检测，包含桌面与负载。IMU 计入角加速度及向心加速度产生的偏置。TF 动态发布 `base_footprint → base_link` 的高度、横滚与俯仰，并补充虚拟扫描传感器 `base_link → hesai_lidar`。建模外参仅供本试验使用。

扫描到桌面后，默认平面实验的交接点会落入障碍膨胀区。步行实验指定首个交接点在取件工位前方 0.89 米，第二个交接点位于两个工作台之间的开口，距放置工位前方 0.83 米、侧方 0.425 米。这样避免把停车点放在净宽仅 1.46 米的狭道中。导航限速 0.16 米/秒、0.35 弧度/秒。到站后由联合控制器完成接近，抓起后先按定位反馈以不超过 0.10 米/秒退回交接点，期间监测退离方向的障碍，再请求第二段导航。上述试验针对平地固定工位，未覆盖任意工位的自动交接点搜索。运行结果单独写入 `.cache/ros-lab/lyrical/runtime/manipulation/walking/C.json`。轨迹的 `base` 仍为平面 x、y、偏航，`qpos` 的前 7 项改为 xyz、wxyz，`rpy` 单位为弧度，`foot_contact`、`foot_clearance_m` 按左前、右前、左后、右后排列。

## 建图和重载验证

使用 `bash simulation/bench/run-offline.sh nav-bench T01` 检查基于点云的定位和导航。更多用例见[导航评测](../navigation/navigation-bench.md)。

## 原生消息适配与本地录包核验

`cdr` 执行两项原生消息测试，不创建 ROS 节点。附加已完成的单文件 SQLite 录包目录时，读取 PointCloud2 和 Imu，按设备时基计算覆盖并统计有限坐标。使用只读 SQLite 连接，仅读取静止文件，不支持正在写入的录包。下列命令仅在两份本地样本存在时使用。

```powershell
wsl.exe -d AS2-ROS2 --exec bash simulation/bench/run-offline.sh cdr data/recordings/as2-20261212T140115-180748Z data/recordings/as2-20261212T140421-856784Z
```

[原生转换](../../simulation/src/as2_localization/as2_localization/messages.py)接收 camera_init → body 里程计与同时间、已去畸变的传感器坐标点云。调用方必须提供 T_body_base、T_base_lidar、雷达坐标系名、投影参数与扫描周期。矩阵把子坐标映射到父坐标。时刻不匹配时拒绝转换，首帧或上一帧间隔超过 250 ms 时仅返回水平 TF 和扫描，速度未知时省略里程计。虚拟扫描与 base_footprint 重合。测试输入来自构造的 ROS 消息，不向历史录包填入模拟外参，也未估算硬件协方差。

## 尚未满足的真机条件

[禾赛 FAST-LIO 输入检查](../../scripts/mapping/prepare-lio.py)只准备独立文件。独立起点重定位、安装外参与速度校验仍需现场验证。
