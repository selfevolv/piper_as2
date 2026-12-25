# 网页巡检部署与使用

故障恢复与服务边界见[机载导航与巡检生命周期](../architecture/0003-navigation-lifecycle.md)。

本机入口为[自主导航 · 真机](http://127.0.0.1:8765/real#patrol)。连接 AS2 后，在自主导航面板选择已保存的真实地图。网页会通过现有 WebRTC uSLAM 通道上传同坐标系的二维栅格、定位 PCD 和配准元数据，然后请求机载加载。支持单点、多点、暂停继续、停止、人工接管及按启动位姿返航。

机载导航就绪后，在真机巡检地图放下第二个点即可看到相邻站点间的 Nav2 全局路径。首站未指定朝向时，预览以机器人当前朝向起算，后续自由朝向站点沿用上一段规划的到达朝向。未规划成功的路段留空，可点击「重新规划点位间路径」刷新。预览不会启动任务，执行时 Nav2 会按实际位姿和环境重新规划。

切换到仿真会切换地图、编辑草稿和执行器，机载任务仍可继续运行。回到真机后以机载回报为准。新建 FAST-LIO 地图使用与栅格同坐标系的 map.pcd，并核对栅格版本、点云、轨迹和配准摘要。原始 fastlio.pcd 保留采集坐标，供下载复核。旧配对缺少这些凭据时需要重新建图。

初次加载地图、定位丢失或手动全局重定位时，机载定位器按时间戳配对去畸变点云和里程计，将最近 10 帧变换到最新一帧的水平坐标系。FFT 在子图上生成全图候选位姿，small_gicp 对各候选执行三维 GICP 精配准。持续跟踪以里程计预测位姿为初值，用 GICP 将最新一帧直接匹配到地图。工作台状态中的 `runtime.localization.globalMatch` 保留最近一次全图搜索的帧数与候选得分，`score` 是最近一次匹配的得分。

若地图位置明显错误，停止任务后点击「全局重定位」。该操作保留已加载地图、里程计和 EKF，清除旧定位先验、子图缓存与返航点，重新收集 10 帧，不发起行走。环境重复时，静止多帧仍可能匹配到相似位置。

## 当前部署

机载 Lyrical Python 3.14 使用 [small_gicp 1.0.1](https://pypi.org/project/small-gicp/1.0.1/) 的 ARM64 官方 wheel。新设备将对应 wheel 放入下列目录后安装，导航发布时检查该依赖。

```bash
cd ~/as2_platform/packages/small-gicp-1.0.1
source ../../config/navigation.env
"$AS2_NAV_PREFIX/bin/python" -m pip install --no-index --no-deps --target ./lib small_gicp-1.0.1-cp314-cp314-*aarch64.whl
```

机载用户服务为 as2-lifecycle.service（监督器）和 as2-navigation.service（任务桥），源码由 navigation-current 指向不可变发布目录。沿用已有固定 SSH 别名与有线源地址。发布前校验全部文件 SHA256、冻结导航参数及官方运动原语，激活时保存实际已安装 unit、旧链接和服务状态，失败自动恢复。原建图服务保持独立。

部署入口为 scripts/deployment/deploy-navigation.py 的 --prepare、--deploy、--rollback。原始地图和发布目录不会被直接覆盖。现有 config/navigation.env 保留。AS2_NAV_PREFIX 使用既有 Lyrical 1.5.2 安装。AS2_NAV_PARAMETERS 默认取发布目录的 navigation.yaml，并校验 navigation.yaml.sha256。

### 导航故障恢复（实验）

监督器独立运行。任务桥停止时释放所属地图实例，监督器仍可查询。建图由原系统服务托管。机载同一用户可用以下只读命令查询监督器、任务桥、建图、地图组件和最近故障，查询不会加载地图或触发重建。

```bash
systemctl --user status as2-lifecycle.service as2-navigation.service
python3 ~/as2_platform/navigation-current/lifecycle_client.py
journalctl --user -u as2-lifecycle.service -u as2-navigation.service -b
```


用现有设备对应的完整发布清单准备版本。在原有 `--prepare --inputs` 命令中加入 `--lifecycle`，以工作区的任务桥、运行栈、驱动、定位、感知和服务单元替换清单中的旧副本。SCAN 版本更新 nav_scan_transport.py，保留清单中与二进制配套的 nav_scan.py 和原厂参数。Nav2 和两个 SCAN 节点共用私有域的 Lyrical 环境，按实际融合数据、fused 与 tracking 发布端判断就绪。原厂设备接口保留在 Foxy。该选项只控制打包。机载只读日志清单属于独立的 as2-inspect 服务，也需按原发布流程更新，才能在网页查看两个 SCAN 进程的独立日志。

经真机部署授权后，在机载 config/navigation.env 中设置 `AS2_NAV_RECOVERY=1` 并通过发布流程一起更新监督器和任务桥。未设置或设为 0 时不启用自动重建和跨进程进度恢复。回退时先停止任务，移除该变量并按原流程恢复上一发布。切换版本或主动停止服务会结束本次运行，重新加载地图后才能使用。

在真机工作台顶部点击脉搏图标打开「机载诊断」，切换到「系统与日志」可查询机载地图和日志。「导航」页显示运行实例、组件、初始故障和最近退出原因。服务等待雷达输入时检查数据源。重建期间再次退出会显示「重试恢复」，核查原因后可用已提交地图重建。重试不会自动出发。进度待核对时，先确认当前位置与当前站点，点「继续」会重试未确认的站点。「停止」结束任务并保留地图，「卸载机载地图」释放运行实例，不删除地图文件。

同一系统启动期间，桥异常退出可读取用户服务运行目录中的地图意图和巡检检查点。驱动授权和速度不会保存。任务暂停或终止与机身停车分开显示。机载导航桥和驱动需同步更新，工作台仅在本次停止标识匹配且驱动收到对应 StopMove 请求的成功回复时在「停止指令」一栏显示「设备已接受」。继续任务后旧回执失效。操作按钮上方的「机身实测」显示平面速度和转向角速度，数据缺失或过期时显示「暂无实时数据」。

### AS2 原厂高度基准

原厂位姿模式下，机载启动器将 EKF 目标频率设为 50 Hz，FAST-LIO 仍使用 `ekf.yaml` 的 20 Hz。实际发布频率受输入时序和调度影响。原厂地形感知收到 `body` 或 `base_footprint` 的动态变换后会唤醒待处理点云，仍按采样时间检查 TF 和关节数据。

在 robot_pose 模式下，`/utlidar/robot_pose` 的 Z 用于把同一 odom 坐标系的去畸变点云还原到雷达相对高度。机身离地高度取 `/odommodestate.body_height`（米），按原厂时间戳与位姿精确配对，再插值到点云时刻。缺失、非正或非有限的高度不作为位姿样本。不要用 `/sportmodestate.body_height` 替代，本机该字段实测为零。

雷达离地高度等于机身高度加上 `base_link_from_factory_body.json` 的安装平移经实时姿态旋转后的垂直分量。固定的 odom 到 lidar_odom 变换只提供参考高度，动态 TF 抵消这项参考值。地形图和 SCAN 点云共享同一个雷达高度。此变换保留单帧内的地形起伏，不能据此推断跨楼层绝对高程。发布时同步打包 nav_deskew.py、nav_factory.py、nav_perception.py 和标定文件，原厂位姿管道现含八个双精度值。

### 真机 SCAN 局部规划

原厂感知的 SCAN 配置保留 Smac 全局路线，使用参考路径模式 3。SCAN 负责局部避障和闭环跟踪。打包时一并更新 `nav_scan.py`、`nav_terrain.py` 和重新编译的 `libas2_scan.so`。只更新 Python 文件会让旧插件继续限制速度。

机载适配在参考路径模式下沿最近接收的路线推进，局部重规划保留中间点。即使终点在规划范围内，初始样条也从参考曲线取样，再由 SCAN 优化和检查碰撞。进入急停时，规划器立即发布静止样条并清除显示轨迹，跟踪器输出零速度。停车期间的碰撞回调不能绕过原有停稳判断恢复跟踪。升级这两项行为需同时重建并发布 `scan_planner_node` 和 `closed_loop_controller`。

离线验收时，保持起终点不变，在跟踪中将中间点从障碍左侧换到右侧，核对新路线编号及最终样条的绕行方向。再用近障触发急停，持续输入未停稳的里程计并移动机身位置，检查 `/as2_scan/tracking` 的平移和角速度均为零、`/as2_scan/spline` 已清空。停稳后按原有恢复逻辑处理。零速指令不能证明底盘已停稳。

巡检局部窗口默认显示「实时点云」，保留本帧移动物体。「累计点云」显示当前里程计会话中观测到的三维环境，按 5 cm 体素用 DUFOMap 和 SOR 清理。新观测穿过原位置后才能识别动态残影，遮挡区可能暂时保留。累计层只供查看，不回写实时点云、SCAN 占用栅格或已有地图。切换显示不会中断积累，重新加载导航栈会清空历史。占用、膨胀和轨迹始终反映规划器数据，查看累计层时也可独立开关。

累计进程 `nav_accumulated.py` 依赖机载 `mapping/current` 的建图运行时和 `static_cloud.py`。机载独立积累，工作台按需拉取快照。不可用时检查地图运行目录的 `nav_accumulated.log`。发布时同步更新导航栈、机载通信、工作台与前端，冻结输入清单也需包含新文件。

AS2 将点云和射线原点都换算到 `odom`，保持 `cloud_is_world=true` 和 `need_extrinsic=false`。机载规划器和闭环控制器使用同一套 Lyrical 消息库，随导航版本一起打包。适配器按采样时间戳精确配对 `/as2_scan/cloud` 与 `/as2_scan/sensor_pose`，配齐后在同一回调中立即更新占用地图。射线更新完成后才发布一次 `/as2_scan/fused`，保留采样时间。占用和膨胀显示从同一份快照异步生成。排查时对照输入与融合时间戳、`controller_server.log` 和运行目录的 `nav2.yaml`，不要用界面刷新率推断融合频率。

#### SCAN 输入延迟

在已加载地图、使用原厂位姿及 SCAN 的 Orin 上，从未加载 ROS 环境的终端运行 [scan_latency.py](../../scripts/verification/scan_latency.py)。脚本只订阅消息，采样不需要启动巡检。采样期间避免调整系统时钟。

```bash
python3 scan_latency.py ~/scan-trace --seconds 15
python3 scan_latency.py ~/scan-trace
```

首条命令新建目录，保存两个 ROS 域的时间戳，第二条命令只用 Python 标准库重算。在 Orin 上同时运行其他 NumPy 分析时，用 `OPENBLAS_NUM_THREADS=1` 启动分析进程，避免初始化线程池时挤占感知进程的 CPU。按 `deskew_time` 关联原厂与 Orin 时钟，`source_to_cloud` 是映射采样时间到 SCAN 输入的帧龄。逐帧分解为原厂点云到达前、等待位姿与机身高度、跨域桥接、感知处理和转发，对应 `source_to_vendor`、`pose_wait`、`bridge`、`perception`、`scan_to_cloud`。其中 `tf_wait` 和 `after_tf` 细分感知阶段，`scan_to_sensor` 和 `sensor_to_cloud` 细分转发阶段。

统计基于旁路订阅回调到达时间，包含调度与传输，跨话题乱序可能出现负差值。各段分位数不可直接相加。用 `cloud_to_fused` 检查点云到融合回报的耗时，用 `source_to_fused` 检查融合时的总帧龄。融合统计只计收到同帧回报的样本，需同时核对各段帧数。

#### SCAN 射线清除隔离实验

在 AS2-ROS2 的 Lyrical 环境用独立的 `AS2_SCAN_TRANSPORT=1` 构建目录。将 `AS2_SCAN_ROOT` 指向该目录，`NAV_RELEASE` 指向含真机参数的本地发布目录，PCL 装在非系统目录时指定 `PCL_ROOT`。从仓库根目录执行：

```bash
params=$(mktemp)
PYTHONPATH=onboard/perception/lidar "$HOME/.local/share/as2-ros/lyrical/current/ros/bin/python" -B -c \
  'from pathlib import Path; import sys,yaml,nav_scan; print(yaml.safe_dump(nav_scan.profile(Path(sys.argv[1]))))' \
  "$NAV_RELEASE" > "$params"
unshare -Urn bash -ec 'ip link set lo up; bash simulation/experiments/scan/run-rays.sh "$@"' rays "$AS2_SCAN_ROOT" "$params"
```

脚本只在临时目录编译独立的 GridMap 回放程序，不生成导航插件。两组用原版融合相同的 12 帧，再输入 20 帧。对照组在射线遇到本帧已遍历的体素时结束，实验组继续至原点，保留上游逐射线计票。读取障碍中央 8×10 个体素及固定机身位姿的双圆柱碰撞结果。计时只含一次占用更新，不含 DDS 等待、显示或控制。用遮挡修正后的墙面及稀疏细柱检验误清，不能只看移走障碍后的清空速度。实验未接入默认构建。

加载地图时，`nav_scan.profile` 和 `nav_scan.configure_nav2` 读取发布包的 `controllers.yaml`。跟踪器速度同步到 FollowPath 和速度平滑器。SCAN 规划器的 `manager.finish_dist`、跟踪器的 `finish_dist` 和 Nav2 两个目标检查器的平面容差共用同一个距离，当前为 0.15 m。检查运行目录生成的 `nav2.yaml`，冻结的通用配置仍保留非 SCAN 控制器的默认值。显式任务限速、倒车上限、加减速约束、断流和取消停车仍有效。

「双圆柱」显示当前里程计姿态下的原版 self_inflation 轮廓。选择「侧视」和「膨胀」可以对照高度。球心标出前后实际查询位置，绿色未命中，红色命中，橙色越界。结果由 `/as2_scan/cylinders` 在机载内部膨胀缓存中分别查询，保留地图和位姿两个时间戳中较早的一个。膨胀已包含圆柱半径，不能再把外壳与膨胀层的交叠算作碰撞。姿态查询只说明当前位置，轨迹采样还会按路径切向重新检查。模型不表示逐腿接触。

巡检页的三维窗口可分别切换占用、膨胀、A* 搜索与候选。占用与膨胀来自 SCAN 的 `/as2_scan/grid_map/occupancy` 和 `occupancy_inflate`，范围遵循原版显示高度裁剪。地面也可能有占用，颜色表示高度。默认关闭膨胀显示。红格为 Nav2 二维投影，白线为 SCAN 最终样条。显示点云每个 5 cm 体素保留一个实测点，使用厘米坐标，无固定点数截断。

`/as2_scan/attempts` 使用 PointCloud 的 stage 通道。0 是 A* 出队节点，1 是初始路径，2 是反弹优化通过的候选，3 是优化失败的候选，4 起分别标识成功的 A* 子路径。绿色候选仍可能无法通过后续优化。只将 `/as2_scan/spline` 作为最终轨迹。诊断最多每秒采样 10 轮，每轮保留前 512 个出队节点、前 8 条子路径，显示两秒内、当前路径之后最近 6 轮。计数包含重复扩展，不代表全部搜索规模。这些采样界限不限制规划器。

离线构建带真机通信适配的版本时，设置 `AS2_SCAN_TRANSPORT=1` 和独立的 `AS2_SCAN_ROOT` 后运行 `bash simulation/build/build-scan.sh`。在隔离域使用 `nav_scan.profile` 和 `/as2_scan` 命名空间，只启动规划节点，向 body_pose、sensor_pose、cloud 和 initial_path 输入同步离线数据。检查平地直行、矮墙绕行和封路重试三组输出。状态走 AS2NAV，SCAN 图层与点云各自通过 AS2VIEW 压缩分片传输。工作台按需拉取最新点云，各标签页共享在途请求。点云先以小端 uint16 记录采样年龄（毫秒），后接厘米级 XYZ 差分数据，整体压缩后再做 Base64 编码。机载桥、工作台后端和前端需配套更新，分片不刷新任务时效。

带有 `libas2_scan.so` 的宇树原厂感知版本在运行时将 FollowPath 注册为 `as2::ScanController`，全局仍由 Smac 规划。用当前地图目录的 `nav2.yaml` 与 `controller_server.log` 核对加载结果。私有导航域的 `/as2_scan/fused` 为最近融合点云的时间戳，`/as2_scan/spline` 为原版 B 样条采样，`/as2_scan/tracking` 为带路线编号的跟踪反馈。只有 Nav2 控制器向后续速度链发布。空闲时 SCAN 等待目标。诊断时检查实际消息时效、路线编号和控制器日志。

启用 SCAN 时，Nav2 全局和局部代价地图共用前后双圆柱的水平投影。启动时从 `planner.yaml` 读取 `grid_map.double_cylinder_radius` 和 `grid_map.double_cylinder_offset`，沿两圆并集的外边界生成外切多边形，保留两圆相交处的收窄部分。核对运行目录 `nav2.yaml` 中两份 `footprint`。未启用 SCAN 时沿用原有轮廓。Nav2 仍使用自身的障碍层和碰撞检查，双圆柱未覆盖原矩形四角，转向时需留意腿部扫掠范围。

到站由 Nav2 判定。控制器使用 Nav2 每周期转换到 odom 的最新终点。定位修正使已发终点偏移超过当前平面容差，或 SCAN 报告 `scan_route_<编号>/finished` 但位置仍未达标时，适配器根据 Nav2 的路径进度重新发送剩余路线。普通零速和急停不带完成标记。位置达标、朝向未达标时，适配器复用 Nav2 的原地转向速度计算，角速度及角加速度分别取自 SCAN 和速度平滑器。起点已在站内时可直接转向。自由朝向站点只检查位置。巡检仍等待 Nav2 成功回执后再发下一站。

途中原地转向和到站转向共用 Nav2 Regulated Pure Pursuit 的碰撞预测。它按指令角速度在局部代价地图上投影机身轮廓，范围受 Nav2 时间窗口限制。预测到碰撞时，FollowPath 适配器向 Nav2 报告 `NoValidControl`。SCAN 仍按自身地图和轨迹检查触发重规划，无法直接获知这次转向被拒的原因。边走边转仍由 SCAN 检查。

参考路径模式保留完整的全局多项式。临时目标过近时，等待新融合帧再重新检查原始终点。执行完临时轨迹后继续规划。占用必须由观测清除，Nav2 的进展检查、任务取消和全局规划失败逻辑仍然有效。

机载构建使用 SCAN 上游归档和与插件配套的通信适配脚本。复现从 `nav-56260ca1381a6fe2` 迁移的算法时，从本仓库用 `git show dae26cf:simulation/build/scan_transport.py` 提取适配脚本，保留该版插件、nav_scan.py、planner.yaml 和 controllers.yaml。上游源码用 `git -C <SCAN仓库> archive -o scan.tar d0b921c9b05a6d291d144d60882b2e0e88d2c0e0 src/planner LICENSE NOTICE` 导出。

在 Orin 上加载 `source ~/as2_platform/navigation-current/lyrical-env.sh`，执行 `nice -n 15 bash simulation/build/build-scan-lyrical.sh <scan.tar> <配套的scan_transport.py> <新工作区> <cv_bridge.conda>`。使用 [RoboStack Lyrical ARM64 的 cv_bridge 4.1.0](https://conda.anaconda.org/robostack-lyrical/linux-aarch64/ros2-cv-bridge-4.1.0-np2py314h11489a0_30.conda)。脚本校验包摘要，提取 C++ 头文件和动态库，依赖系统 PCL 1.10 和机载 Lyrical 前缀。保留 SCAN 深度图分支，实机配置继续使用雷达。把 `artifacts/` 下两个节点、三份消息库和 `libcv_bridge.so` 全部加入发布清单，用 `--lifecycle` 更新启动和检查脚本。切换版本前自动检查动态库和未解析符号。

在 Lyrical 环境中安装与 Nav2 同版本的 `nav2_regulated_pure_pursuit_controller`，用 `build-scan-controller.sh` 指定输出目录构建 libas2_scan.so。如果机载前缀中没有该库，可将同版本同架构的 RPP 包解压目录作为构建脚本第二个参数，并将输出的 `libnav2_regulated_pure_pursuit_controller.so` 一起加入发布清单。插件从同目录加载依赖，发布时校验加载结果。将 `closed_loop_controller`、`libas2_scan.so` 和 `nav_scan.py` 配套更新。代价地图仍需单独打包 libas2_layer.so。SCAN 使用自身的双圆柱模型避障，适配器校验路线、数据时效和数值，执行速度限制及原地转向碰撞预测，不再按 AS2 关节碰撞体逐腿否决速度。低矮物可能进入腿部扫掠范围。用无底盘桥的隔离域验证 FollowPath 换路、断流和取消。真机重启后核对定位再试走。

仅在已确认静止且复用同一地图时，可向用户运行目录写入一次性 `<发布目录名>-<地图ID>.sensor-seed`，JSON 中 created 为机载单调时钟秒数，sensorPose 为地图坐标下的水平雷达位姿 [x, y, yaw]。启动读取后删除，60 秒内有效，仅供首次 GICP 求解使用。手动全局重定位会丢弃初值。

导航配置由当前 tracking.configure 与普通导航行为树生成器冻结。机载规划轮廓与独立停障区分别配置，尺寸见[导航执行链](navigation-architecture.md)。FAST-LIO 采用现有前端配置覆盖值，完整配置和来源摘要保存在 fastlio.yaml、configuration.json。CMU 使用原始源码在 ARM 编译，与 x64 使用同一批真实点云做过分类一致性检查。

## 接入流程

- 机载启动原传感器时基适配与 FAST-LIO，依次接入实测重力参考、现有 Locator 和 CMU。
- 原始点数据不改写，共用固定 header 时间偏移。逐点时间保持原始精度。
- 地图传输校验 SHA256、原点和分辨率，底向上像素转换为标准 PGM。三维地图保留原始字节，定位高度转换只作用于内存副本。
- Locator 使用当前测量的重力方向，沿用原有全局搜索、跟踪和失效处理。历史地图转换矩阵仅作为来源依据，不用作冷启动位姿初值。
- 得到当前地图的定位与实际 map→base_footprint 后自动启动原生 Nav2。原生生命周期和动作服务均就绪才显示可巡检。
- 底盘接口启动时只监听。用户开始的任务被 Nav2 接受后，才允许平滑器的 /cmd_vel 速度转到原厂 API。没有用户任务时不发送零速、停车或其他动作请求。

机身至 JT128 IMU 的安装外参需按实际设备核验。AS2_NAV_BASE_FROM_BODY 对应 base_footprint→FAST-LIO body 的 xyz+xyzw；不得以仿真值或其他机型参数代填。缺失时仍能加载地图、接收传感器和运行点云匹配，但不会声称已得到机身位姿或启动依赖该位姿的 Nav2。

巡检页只显示机载反馈，不需要操作员手填安装参数。机载优先读取 config/navigation-frames.json，其次读取 AS2_NAV_BASE_FROM_BODY。该变换将 FAST-LIO 的 body 坐标转换到 base_footprint，与 FAST-LIO 内部雷达到 IMU 的外参不同。

## 地图与位姿

同一地图版本的栅格、PCD 与配准元数据需成套保留。先核对机载定位和实时障碍，再规划路线。仿真数据链路见[仿真导航](../simulation/simulation-navigation.md)。

## 无线速度诊断

更新机载导航包并重启新版工作台后，通过 Wi-Fi 连接 AS2，在「机载诊断 → 运动」查看。面板复用现有 WebRTC 导航状态和运动反馈，无需 SSH。打开面板不会下发运动指令。旧机载包无法补录此前任务。

按控制器、平滑器、底盘请求、机身实测的顺序对照速度。若平滑器有速度而底盘请求为零，请检查驱动授权和请求记录。Move 请求记录只证明发布调用已返回，不能证明底盘已执行。

各层独立采样。非零数和总数只统计收到的样本，开始或继续任务时重新计数。无线延迟或采样丢失可能造成缺数，未收到或过期不能当作零速。暂停、停止、失败或到达后可查看「上次快照」，仅保留最近一次结束时的机载数据，不含工作台单独接收的机身实测。重新加载地图或重启机载导航会清空快照。

## AS2 自动避障与固定回波标定

自动巡检由 MPPI 按局部代价地图避障，平滑器直接输出速度。未进入代价地图的近场障碍不会触发独立停车。后方没有回波不能证明后方无障碍。手动遥控仍使用扫描和 CBF。

在工作站使用主站环境中的 NumPy 和 PyYAML。为同一台 JT128 提供至少四个不同场景的独立原始点云片段，保存为一个 NPZ，每个键对应一个 N×3 米制 XYZ 数组。采样时需排除贴在设备上的外物。要求雷达至 FAST-LIO body 为单位变换。更换设备、安装方式或标定后应重新采集。

```powershell
.venvs/webrtc/Scripts/python.exe -B scripts/verification/standing-checkbase.py reference.npz .cache/standing-profile
python scripts/deployment/deploy-navigation.py --prepare --inputs .cache/standing-profile/inputs.json
```

已有冻结输入时向第一条命令追加 `--inputs` 和原清单路径。核对生成版本的 SHA256SUMS 后，按导航版本流程部署或回退。仅此版本包含 `fixed_echoes.npz`。过滤器在二维投影前对距雷达 165 mm 内、在各片段均出现的体素做匹配，分辨率 2 mm，每段容差为 3 个体素半径。与固定回波重合的真实近障也可能被滤掉。所有订阅 `/scan` 的模块共用结果，包括手动 CBFKit。原始点云、FAST-LIO 和 CMU 地形处理保留原输入。未启用关节动态模型过滤。

## 局域网手动 CBFKit

工作台需 Python 3.12，使用 `uv pip install --python .venvs/webrtc/Scripts/python.exe -r dependencies/python/cbfkit.txt` 安装可选依赖。也可将独立环境的 site-packages 挂接到本地 `.cache/cbfkit-site`。用 `python scripts/deployment/deploy-as2.py install-cbf-preview` 安装只读扫描服务。该服务只订阅扫描和查询请求，只向 uSLAM 日志通道回传结果。它不发布运动指令。

在本机私有 `.env` 设置 `AS2_MANUAL_CBF_IP` 为目标局域网地址。连接对应 IP 后，检查运动遥控区的 CBFKit 状态。导航地图加载后才有机载扫描。首次使用需等待求解器预热。工作台首次查询缓存，机载服务支持时改为请求下一帧，扫描一到就回传。计算扫描年龄时只扣除机载等待下一帧的时间，保留双向传输和处理耗时。旧服务仍按 10 Hz 查询缓存。超过 300 ms 不接受新的移动；求解超出一个 50 ms 发送周期或数据失效时撤销本次输入。扫描缺失或安装不完整时不会回退到未经处理的移动。四轴原生摇杆与游戏手柄直接传轴值，启用该配置后不提供这两个入口。

只在指定局域网 IP 的工作台方向键速度上生效。热点、云端连接、原厂遥控器和姿态或特技指令不受此过滤器保护。扫描无回波不代表方向安全。尤其要核对后方盲区、机体反射、传感器外参和真实制动距离。
