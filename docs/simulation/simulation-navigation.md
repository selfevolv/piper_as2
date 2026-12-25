# AS2 本地仿真导航

在仓库根目录运行 `.\scripts\launch\start-as2.ps1`，打开[仿真导航](http://127.0.0.1:8765/simulation#nav)。在「操作」「采集建图」「自主导航」顶部的仿真场景菜单中选择室内实验场或已安装的矿井。打开页面不会连接设备。机载和仿真共用路线编辑器，仿真路径与状态由独立的仿真执行器返回。

默认 `AS2_NAV_PROFILE=onboard`，共用[机载冻结配置](../../onboard/navigation/config/configuration.json)、两棵行为树、FAST-LIO 和 EKF。代价地图轮廓 0.961 × 0.612 m，CheckBase 独立配置方向性停车区。Unitree 需预先安装 `simulation/build/install-cmu-stream.sh` 的点云适配器。缺少依赖时启动报错。

工作台普通新建地图默认使用 FAST-LIO2 + RTAB-Map。结束采集后，DUFOMap（d_p=1）和 SOR 清理三维点云，二维占据图由 RTAB-Map 单独生成。示教、历史地图和指定实验算法分别保留其原有路径。

在 AS2-ROS2 的仓库根目录准备 x86_64 依赖。RTAB_ROOT 指向解包的 Noble RTAB-Map 0.23、OpenCV 依赖根目录。编译时需有 PCL 和 Eigen 头文件。升级旧工作进程时需要重新构建，以导出每个关键帧的射线原点。

```bash
RTAB_ROOT="${RTAB_ROOT:?}" bash simulation/build/build-memory.sh $(pkg-config --cflags pcl_common)
/usr/bin/python3 -m pip install --only-binary=:all: --target "$HOME/.local/share/as2-static/pkgs" dufomap==1.1.1 numpy==1.26.4 scipy==1.15.3
```

如需路网、SCAN、RTAB-Map 续建、FootprintApproach 或站姿试验，在启动工作台前设置 `$env:AS2_NAV_PROFILE='experimental'` 并按实验选择对应选项。恢复默认时移除该变量并重启工作台。配置和[离线评测](../navigation/navigation-bench.md)均不写回机载端。

## 共用仿真与巡检任务

「操作」「实时采集」「自主导航」共用一个本机仿真实例。场景菜单决定物理环境，地图菜单只列出当前场景兼容的 SLAM 地图。切页释放手动控制并暂停运动，保留当前实例、位姿、地图和已完成站点。回到导航后检查状态并明确继续。重置场景会重启实例，只有需要回到起始位置时才使用。

「启动仿真」载入物理场景。有兼容地图时加载 FAST-LIO2 点云地图并配准，无图时原地待命，仅使用里程计和激光，可直接启用仿真控制。需要校正定位时先暂停并等待停稳，再点「重新定位」。重新进行全局点云匹配，保留原任务并等待确认。真机尚未接入此功能。

选择「多点巡检」后，在二维地图点选站点或从巡检点中添加，单击让 Smac 选择到站方向，拖动指定朝向。用上下箭头排序，设置 1–8 圈，为路线命名并保存。「预览路径」只规划，执行需要再点击开始。Nav2 每站固定停留 250 ms，下一圈从当前位姿重新规划。人工接管先暂停任务，待新一帧同时确认已暂停和线速度、角速度均接近零才开放遥控。返回任务时需再次确认，保留已完成的站点。

巡检点、路线与结果按地图类型、标识、SHA-256 和 map 坐标系绑定。场景地图摘要包含场景版本与地图 YAML、PGM 摘要。本地栅格使用其地图文件摘要。地图版本或坐标系改变时旧任务仍可复查，不能直接回填到当前地图。路线引用命名巡检点，删除前需解除引用。任务结果在「数据 → 运行记录」复查，轨迹按定位坐标采样，至多 4096 点，独立于可选的完整仿真录制。单独导出的 HTML 不写入巡检库。

### 仿真遥控

在操作、实时采集或导航人工接管中启用仿真控制，站立并停稳后可切换步态（6、7、8）和设备速度（9、0）。工作台复用真机的命令映射，按宇树 [AS2 SportClient](https://github.com/unitreerobotics/unitree_sdk2_python/blob/master/unitree_sdk2py/as2/sport/sport_client.py) 和[状态读取示例](https://github.com/unitreerobotics/unitree_sdk2_python/blob/master/example/as2/sport/as2_sport_client.py) 分开处理 SwitchGait、SpeedLevel 和 Move。按钮高亮来自仿真进程返回的 fsm_id 和 speed_level。切档不触发移动，不改 Move 设定，也不改 Nav2 巡检速度。

平面仿真默认普通行走、高速档。三种步态对应慢步、对角小跑、高抬腿动画，不能据此评估真机步态、爬坡或越障。两档上限采用工作台现有 MOVE_DEFAULTS 和 MOVE_LIMITS，前后、横移、转向分别为低速 0.12 m/s、0.08 m/s、0.25 rad/s 和高速 0.48 m/s、0.24 m/s、0.85 rad/s。平移按椭圆约束保留方向，转向独立限幅。限值内的同一指令在两档中相同。以上为本机仿真参数，宇树公开 SDK 未给出固件的分档曲线。

## 矿井场景

切换时先结束正在运行的仿真。待机时即可查看三维模型，未建图时二维窗展示连通地面。启动后仅在已观测的 SLAM 地图上选点。「重置场景」让机器人回到起点，有兼容地图时重新定位。旧场景的目标、控制权和巡检草稿不会带到新场景。

在「采集建图」勾选「SLAM 建图」，选好采集方式后点「开始采集」。仅勾选「保存原始数据」可单独录制，供后续回放分析。

- **手动遥控**。等首张栅格出现后启用仿真控制，沿需要探索的巷道移动。空格停车。
- **自动扫描**。机器人按场景预设路线扫描，按空格、切页或失焦会请求暂停，点「继续扫描」恢复。
- **保存地图**。点击「结束采集」后等待停稳并生成工作地图。底盘保留当前位置，系统使用当前位置新采集的点云重新定位。输入名称并点「保存地图」，在当前页确认「已保存」。工作台在重建前按指纹归档已验证的旧地图，稍后可在「自主导航」顶部选择兼容版本，换图后需重新定位。命令行重建前请自行备份。
- **导航和录制**。选「巷道目标」或「双站示例」，预览后执行。实录和数据页里的录制记录按场景版本匹配，缺少对应版本时数据页保留二维回放。仿真场景目录和导航地图缓存与真机数据目录分离。

### 安装与来源

使用项目已有的 Python 3.12 仿真环境。导入依赖单独安装，ROS 进程不加载这些包。在仓库根目录运行以下命令。下载只在主动运行安装脚本时发生，已有原件校验通过时复用。

```powershell
python scripts/setup/setup_as2.py scenes
.\.venvs\sim\Scripts\python.exe -X utf8 scripts/setup/setup-mines.py
.\.venvs\sim\Scripts\python.exe -X utf8 scripts/setup/setup-mines.py --offline niosh-ex
```

默认按下表顺序安装。可用数据集名或场景编号选择子集，`--fetch-only` 仅取原件，`--offline` 仅重建本地派生物。重新运行安装脚本可补下载缺失或损坏的文件。每个数据集在 `.cache/sim-scenes/raw/<数据集>/source.json` 记录固定版本、上游链接和摘要。模型与许可保留在同目录或原始压缩包中。大型资源、编译缓存和运行结果均由 Git 忽略。

| 数据集 | 工作台场景 | 资源版本和来源 |
| --- | --- | --- |
| minexplore | 智利铜矿 | [MineXplore](https://github.com/Buildmachineslab/MineXplore/tree/5dd035ae8cdd240ba17b871168c9e74282b4cef8)，MIT。使用原生 MJCF 的 1,186 块岩体、地面、5° 倾斜变换和原始贴图。入口位于原坐标 (82, 79.4)，上游训练锚点 (82, 92) 在岩体内。 |
| persephone | 标准、狭窄、落石、变形、变形与落石 | [PERSEPHONE Koutzi](https://github.com/LTU-RAI/PERSEPHONE-WORLDS/tree/e19f36f687ea1561bbb274582c43b4ed00ca495c)，Frantzis、Patel、Viswanathan 与 Grecian Magnesite，CC BY 4.0。保留 SDF、OBJ 和纹理，应用模型位姿并从原贴图采样顶点色。 |
| niosh | EX、SR | [SubT NIOSH](https://github.com/osrf/subt/tree/083c6a8acb0c25aa1a35e34517e628cd3b52ae77/subt_ign/worlds) 的 A/B 原始配置、路网和 31 个 Fuel 模型。运行 A 配置的静态几何，按 SDF 与 COLLADA 变换组装，保留 B 原件。Apache-2.0、CC BY 4.0、CC0 的归属逐项见清单。 |

### 几何和物理范围

[MuJoCo 碰撞模型](https://mujoco.readthedocs.io/en/stable/computation/index.html#collision-detection)会对整块非凸网格取凸包。导入器从出生点跟踪连续地面，处理交叠地皮，检查坡度和 56 cm 净高，将障碍边界合并为一组矩形碰撞体。三维模型与地面栅格共用以出生点为原点的米制坐标。底盘碰撞和三维雷达查询同一组 MuJoCo 几何体，地图由 FAST-LIO2 配准后的观测生成。地形真值只供仿真、显示和选取示例路径。

导航采用单层地面的 2.5D 近似。智利、希腊、NIOSH 的边界采样间距分别为 11、5、7 cm，ROS 地图分辨率为 5 cm。机身显示跟随局部坡面，平面速度按坡度投影。激光量程为水平投影距离。窄缝、同一位置的多层巷道、摩擦变化、动态落石和完整三维激光遮挡均超出此模型范围。没有执行 Gazebo 插件。

派生物在 `.cache/sim-scenes/built/<场景编号>/`。清单包含坐标变换、分辨率、示例路线、模型与地形摘要。版本变化后旧地图无法直接复用。扩展数据集时，在 `scripts/mines/` 提供场景编号、校验下载和米制三角网格导入，在 `scripts/setup/setup-mines.py` 注册来源，工作台自动读取安装目录。

### 矿井验收记录

每个场景执行一次入口往返建图、一次约 6 m 的单点任务，再关闭并重载地图，短距离遥控后执行同一巷道的双站任务。下表是 2026-12-16 调整未知栅格阈值和矿井扫描匹配前的基线。重载耗时从发起启动到地图、AMCL、两张代价地图和规划服务就绪。定位误差是地图估计位置与仿真真值的平面距离，终点误差是真值与目标点的平面距离。每行两次任务均完成，运动过程中底盘接触计数均为 0。

| 场景编号 | 重载至就绪 s | 重定位初始误差 cm | 单点 / 巡检末帧定位误差 cm | 单点 / 巡检终点误差 cm |
| --- | ---: | ---: | ---: | ---: |
| minexplore | 6.75 | 1.87 | 3.79 / 8.23 | 8.35 / 1.58 |
| persephone | 6.38 | 1.64 | 11.69 / 15.48 | 3.71 / 10.76 |
| persephone-narrow | 5.41 | 1.77 | 26.02 / 24.77 | 16.11 / 18.08 |
| persephone-rockfall | 6.73 | 1.32 | 4.76 / 8.09 | 10.40 / 4.99 |
| persephone-deformed | 6.14 | 0.75 | 20.32 / 21.09 | 11.21 / 16.40 |
| persephone-combined | 5.31 | 1.55 | 6.76 / 9.16 | 3.55 / 2.94 |
| niosh-ex | 6.88 | 0.75 | 8.66 / 1.15 | 3.53 / 4.60 |
| niosh-sr | 5.69 | 3.01 | 21.20 / 18.10 | 12.49 / 11.14 |

短路线单点 8/8，双站 8/8。额外在 `persephone-combined` 载入已存地图，从原点向 (14.00, 0.65) m、朝向 0° 发起单点导航。正前方激光在 11.23 m 处遇阻，Nav2 从落石北侧绕行，实际行程 14.86 m，最大 Y 坐标 2.20 m，终点误差 5.95 cm，接触 0 次。以上均为指定路线，不能推断全矿成功率。

更新后在隔离环境重建 MineXplore、PERSEPHONE 基础场景和 NIOSH-SR，重载耗时分别为 4.66、5.16、5.78 秒，首次定位误差分别为 1.27、1.45、1.62 cm。三次单点、三次双站巡检均完成，底盘接触数为 0。这轮使用平面底盘，未复测全部变体。

另用 AS2 的 12 关节 MuJoCo 模型，在每个原点的实际高程片区做 3 秒固定姿态站立。8 次末帧均有四足支撑，全程无其他机身部位触地。尚未做四足行走、爬坡巡航或真机验证。

矿井与普通场景共用建图、定位、单点导航和多点巡检流程。已有地图仍保存在 `.cache/ros-lab/lyrical/runtime/mines/<场景编号>/`。

## 单点导航和多点巡检

1. **单点导航**可选择东侧工位 (5, 0) m，朝向 90°，也可以在二维地图空闲处点选目标，按住拖动设置朝向。点「预览路径」检查后再点「开始导航」。
2. **多点巡检**可点「双站示例」，或在地图上依次点选至少 2 站。单击时采用自动朝向，预览后显示 Smac 选定的角度。按住拖动可固定该站朝向，向右拖动表示明确指定 0°。列表支持上移、下移、删除和清空。修改后点「预览路径」，确认顺序、朝向和整条可行路径后点「开始巡检」。
3. 巡检期间高亮当前站，显示已完成站数和当前段的规划路径。到站后等待 250 毫秒再前往下一站。点「人工接管」会先请求暂停，收到新的静止状态后才可移动。点「返回任务」核对剩余站点，确认后从当前位置重新规划。点「取消」结束当前任务，编辑列表仍可复用。
4. 执行页面通过状态轮询维持控制心跳。超过 1.2 秒未收到心跳时仿真暂停，其他页面仅查看状态不会延续任务。刷新页面后可检查已完成站数再继续。点「结束仿真」退出本次 ROS 实例。

## 查看地图和实录

本地有同一张地图的实录时，点击「实录回放」播放定位和绕障。含建图段的实录可在进度条左边选「扫描建图」，随后自动切换到定位导航。行程和仿真时钟在定位阶段重新计数。回放无需启动 ROS。

- 点击「3D」查看实验场，拖动旋转，滚轮缩放，双击复位。切回「2D」可看定位、全局路径、MPPI 预测轨迹和已走轨迹。「图层」可单独切换激光、计划路径与实际轨迹。全局和局部代价地图与运行指标收在「高级设置」。
- 导航中可以暂停，继续时会重新规划。用地图工具栏的方箱在前方空地放置临时障碍，观察激光和路径变化。每次可放一个，过近会被拒绝。无可用路线或控制器中断时会停止跟踪。
- 点击「结束仿真」退出 ROS 实例。重新采集请到「实时采集」选择手动遥控或自动扫描。旧地图的实录不会叠加到新地图上。重新生成完整实录请使用下方 `--demo --rebuild`，完成后重启控制台。

## 实际数据链路

1. MuJoCo 以 5 ms 步长模拟底盘，每 100 ms 完成一帧带逐点时间的三维扫描，并同步输出 IMU。FAST-LIO2 估计运动，去畸变点云投影成 180 束平面扫描。
2. [FAST-LIO2 建图](../sensors/fastlio-build.md)经 RTAB-Map 优化后保存清理过的三维点云及关联的 5 cm 栅格，地形真值不参与建图。
3. 交互建图结束后停止建图节点，保留同一底盘、轨迹和时钟。新地图先进行点云全局定位，成功后才启动 Map Server 与 Nav2。仅有栅格的历史地图不能导航，需重新采集。目标不在已知空闲区时请重新选点或补采。二维显示使用 map → odom → base_footprint，三维机身使用 MuJoCo 真值，二者会有小幅差异。
4. 单点预览调用 `ComputePathToPose`，多点预览通过 `ComputePathThroughPoses` 核对剩余站点。实验配置载入路网后可额外调用 Route Server。
5. 当前单点和多点执行均使用 BT Navigator 的 `NavigateToPose`。多点由 `mission.py` 与 `patrol.py` 逐站提交，并由 Mission 保存站点与圈数；尚未替换为整条路线的 Waypoint Follower。暂停取消当前导航，恢复沿用应用层保留的站点进度。官方接口的覆盖范围、自由朝向及循环反馈缺口见[执行链核对](../navigation/navigation-architecture.md)。此前关于 `WaitAtWaypoint`、错误码 603 和 `goal_index` 的描述不代表当前执行链。
6. 行为树按 1 Hz 重规划，Smac 使用随包提供的全向运动基元。MPPI 全向控制器输出 `/cmd_vel_nav`，Velocity Smoother 输出 `/cmd_vel_smoothed`，Collision Monitor 监听激光并输出 `/cmd_vel`。自动导航只使用最后一级速度。默认按 Nav2 动作结果推进站点，到达回执不能替代底盘停稳确认。手动遥操作保留独立的平面仿真控制。

## 机身参数与全向运动

[宇树 As2 EDU 规格表](https://www.unitree.com/cn/As2/)给出的站立长宽高为 720 × 378 × 457 mm，含电池约 20 kg，运动速度范围为 0–3.7 m/s。平面仿真采用站立盒体及[活动足端扫掠圆柱](../architecture/as2-envelope.md)，半径 467 mm。地图上白框表示机身，外圈表示半对角线再加 8 cm 规划余量。碰撞监控半径再增加 7 cm。两项余量均为仿真配置，规划圆超出采样足端的实际余量约 20 mm。

巡检速度与[设备的 Move 和 SpeedLevel 接口](https://github.com/unitreerobotics/unitree_sdk2_python/blob/814556d15970dd2ecf1c9984e845ca02ab07e206/unitree_sdk2py/as2/sport/sport_client.py)分别管理。厂家规格、室内仿真设定见 [as2.py](../../shared/as2.py)。当前 Nav2 前进上限为 0.50 m/s、转向上限为 1.40 rad/s。MPPI 全程可采样横移（±0.25 m/s）、后退（至 −0.35 m/s）和组合运动。速度平滑与碰撞监控始终位于控制器下游。高级图层可独立查看规划、局部预测、候选轨迹、扫掠圆和停车区。勾选候选轨迹后重新预览，下一次执行时按需发布，取消勾选后再预览可关闭。对比计时时关闭此选项。

单击普通目标时采用 Smac State Lattice 的 ALL_DIRECTION 搜索。在预览阶段为当前站选择终点角，之后由 NavigateToPose 调用含精确终点校验的行为树，按选定角重规划。恢复与新一圈会重新选择未完成自动站点的角度。定向点始终保留输入值，包括 0°。仿真只执行 WaitAtWaypoint 的等待动作。详见[基线、评测与限制](../navigation/navigation-bench.md)。


自动朝向使用每段 Smac 路径最后约一个机身外接半径的行进方向，忽略原地旋转。修改站序、恢复或放置临时障碍触发重新预览时，重新计算剩余自动站点的朝向，保留手动指定的角度。

厂家发布的[关节模型](https://github.com/unitreerobotics/unitree_ros/blob/42af0795621533717003885bdcbe1c88266a1ce4/robots/as2_description/as2.xml)用于独立物理实验，其连杆质量之和为 17.64 kg。导航使用含电池整机规格，三维 AS2 根据底盘速度和逆运动学计算 12 个关节角。这里不能验证四足步态、平衡、台阶通过性或真机导航精度。


## 估计与数据边界

- 按本地[机载记录](../sensors/onboard.md)锁定 Hesai 27838824 和 ikd-Tree e2e3f4e9。没有读取当前设备。参考 [FAST-LIO2](https://github.com/hku-mars/FAST_LIO)、[Go2 仿真与实机](https://github.com/qw-ren/go2-navigation-experiments)、[FAST-LIO 和 ICP](https://github.com/max-niuniu/go2-mid360-navigation)、[Go2W 的 NDT/GICP](https://github.com/zhuaoyuRobo/Go2W-navigate-project)。本机使用已锁定的 JT128 PointCloud2 接口，不假定 Livox 字段或安装外参。
- [运动扫描](../sensors/lidar3d.md)与 IMU 分别发布至 /lidar_points 和 /lidar_imu。仅隔离回放启用可靠订阅。0.08 m 盲距与原仿真扫描下限一致，角速度显式使用 rad/s，仿真传感器同轴同位，禁用在线外参估计。使用 0.14 m 面体素和 0.12 m 地图体素以保留近距离几何，未证明最优。保留机载配置中的每六点抽样、迭代数与 IMU 噪声参数。
- 用同一帧末时间戳配对 /Odometry 和 /cloud_registered_body。FAST-LIO2 负责 camera_init → body。提取水平运动并通过相邻估计差分得到机体系速度，发布 odom → base_footprint 和 /odom。导航时钟对齐实际帧末，避免 TF 等待未来数据。去畸变点云经过姿态补偿和高度过滤，投影成 180 束 /scan，交给 Nav2 障碍图层与碰撞监控。保留 Smac Omni、MPPI Omni、速度平滑、巡检与接管逻辑。
- 自动采集按 FAST-LIO2 的估计运动。建图时 map 与本次里程计系重合。相邻关键帧至少平移 8 cm 或转动 0.12 rad，点云水平变换后保存为 6.5 cm 体素去重的二进制 XYZ PCD。z 相对初始传感器高度。5 cm 栅格只更新可见射线及首个障碍端点，其他格保持未知。没有向建图器提供场景墙体、MuJoCo 根位姿、平面速度计积分或真实地图。
- room.yaml 中包含 fastlio.pcd 的 SHA-256，原地图版本公式继续覆盖 YAML 和 PGM。survey.json 最后发布。资源库按同一版本归档、激活、预览及导出点云和栅格。恢复时按[重力对齐配准](../sensors/lio-registration.md)全局搜索，再用三维最近邻 ICP 得到 map → odom。平移与航向为自由变量。局部校正按 5 帧一次检查，超过 20 帧未通过检查时阻止继续导航。启动时先匹配，再启动 Nav2。
- 底盘仍沿平面运动，竖墙与水平地面模型无法检验真实洞顶、斜坡俯仰、多层结构、机械臂遮挡和运动标定。不同楼层、长期漂移与回环优化没有验证。实机需要实际标定与设备时间验证。本轮没有部署、连接或控制设备。


环境准备与验收入口见[离线验证](../development/testing.md)。
