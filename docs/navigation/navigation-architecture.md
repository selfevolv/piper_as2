# 导航巡检执行链与官方接口核对

机载与仿真分别维护执行进度。现有导航方案对照见 [navigation-bench.md](navigation-bench.md)。

## 当前执行链

| 入口 | 执行与状态所有者 | 当前导航动作 |
| --- | --- | --- |
| 真机网页 `LiveNavigation.vue` | `workstation/navigation/mission/navigation_live.py` 经既有 uSLAM String 通道提交；`onboard/navigation/mission/navigation.py:Patrol` 保存任务、索引、返航点和动作句柄，周期上报 | `RosTransport.start` 每站调用 `NavigateToPose`；成功后 `Patrol.finished` 自行递增并提交下一站 |
| 隔离仿真导航 | `mission.py` 保存站点、圈数、暂停和评测状态；`patrol.py:Navigator` 适配 Nav2 | `Navigator.execute` 每站调用 `NavigateToPose`；`Mission.finish_station` 推进站点与圈数 |

这两条链目前都不是整条路线的 `FollowWaypoints`。`onboard/navigation/config/navigation.yaml` 的 lifecycle 列表也没有 waypoint_follower。`patrol.py` 中 Route Server 用于可选路网预览与引导，不负责巡检进度。

关闭真机网页会停止轮询，关闭后端会话会取消订阅。机载任务独立继续执行。重新打开页面时，`NavigationExecution.js` 从机载快照恢复进度，编辑草稿单独维护。仿真切页规则见 [仿真导航](../simulation/simulation-navigation.md)。

- 机载状态的 `waypoints` 保存一圈的站点。若 `returnHome` 为真，列表末尾另有一个返航点，仅在全部圈数完成后执行一次。`loops` 是巡检圈数，`completed` 和 `total` 按整项任务计数，包含最后的返航。旧机载版本未提供 `total` 时，网页按已展开的站点列表显示。
- 返航点使用巡检开始时的机载位姿。切换到另一张地图后清除旧任务与返航点。执行新站点时清空旧路径，只显示当前地图、当前目标运行期间的规划结果。
- 开始和返航请求通过校验后才分配驱动任务编号。暂停、停止使用当前编号撤销授权。页面显示的任务状态来自导航执行端，不能替代底盘停车回执。

## Nav2 1.5.2 的覆盖与缺口

依据固定版本的 [FollowWaypoints.action](https://github.com/ros-navigation/navigation2/blob/1.5.2/nav2_msgs/action/FollowWaypoints.action) 和 [waypoint_follower.cpp](https://github.com/ros-navigation/navigation2/blob/1.5.2/nav2_waypoint_follower/src/waypoint_follower.cpp)，不是依据 README 判断。已在 AS2-ROS2 的 `$HOME/.local/share/as2-ros/lyrical/current/ros` 读取安装后的 action 文件和 `nav2_waypoint_follower/package.xml`：版本为 1.5.2，包含 number_of_loops、goal_index、poses，反馈仅 current_waypoint。此为本机安装证据。机载安装的实际接口仍需通过所用 ROS prefix 核对；环境变量 AS2_NAV_PREFIX 本身不能证明版本。

| 需求 | 官方能力与迁移注意 |
| --- | --- |
| 按用户顺序逐站执行 | poses 列表，内部逐站调用 NavigateToPose，可替代应用层逐站提交 |
| 循环 | number_of_loops 表示额外重复次数：0 执行一遍；网页总圈数需要减一映射 |
| 恢复站点 | goal_index 指定起始站；没有持久任务或暂停动作。取消终态后保留原请求和进度再提交属于必要适配 |
| 进度 | feedback 只有 current_waypoint，没有圈数。不能只累加回绕反馈推断绝对完成数，漏帧或重连会使结果不可靠。可评估将有限圈数展开为一次 poses 列表，沿用官方站点索引；实际性能与兼容性待测 |
| 到点任务 | WaypointTaskExecutor 插件，官方 WaitAtWaypoint 可执行停留。自定义设备动作需先确认实际需求 |
| 结果 | 同时处理 action status、error_code、error_msg、missed_waypoints。动作终态成功不等于所有站点成功 |
| 每站自由/指定朝向 | FollowWaypoints 请求没有 behavior_tree，内部子目标只设置 pose。当前实现逐站切换自由朝向行为树，直接改为 FollowWaypoints 会丢失该语义；需先验证兼容的官方配置或最小适配，不能偷偷将空朝向固定为当前航向 |
| 连续经过点与路径跟踪 | 分别使用 NavigateThroughPoses、FollowPath；不能用它们替代要求到站停留的巡检 |

保留 AS2 速度输出适配、定位、MPPI 碰撞检查与既有控制权交接。迁移不增加目标筛选、验收阈值、自动降级或新决策状态机。


## 机载 EKF

机载导航独立使用 [ekf.yaml](../../onboard/mapping/localization/ekf.yaml)，不读取仿真开关。加载地图且具备机身安装标定时，nav_sensors 将调平并换算至底盘的 FAST-LIO 位姿与协方差发到 /as2_nav/lio_odom。robot_localization 只取 x、y、yaw，独占 /odom 和 odom → base_footprint。未重复融合差分速度、IMU 或 SportModeState。Locator 继续使用原始同戳点云和位姿做地图配准。传感器超时后 EKF 可以继续预测，不能以 /odom 有输出判断雷达仍有新数据。

## 机身轮廓与保护区

机载全局与局部代价地图共享 0.961 m × 0.612 m 规划轮廓。相对 `base_footprint` 前伸 485 mm、后伸 476 mm、左右各 306 mm，`footprint_padding` 为零。

从本机 AS2 的两段 `lowstate` 记录提取前 12 个电机关节角，按同帧 IMU 横滚和俯仰将机身投影到水平面。按 AS2 URDF 正向运动学计算 31 个碰撞体与 17 个可视网格的四向极值，计入足端。下表单位为毫米。

| 机载采集 | 帧数 | 前 | 后 | 左 | 右 |
|---|---:|---:|---:|---:|---:|
| `capture-7cbe9jYH` | 189357 | 468.44 | 475.80 | 293.61 | 305.69 |
| `capture-jE5pAnwa` | 15788 | 484.84 | 451.68 | 253.28 | 260.67 |

四向极值向外取整至毫米，左右共用较大半宽。该矩形仅覆盖已记录的运动姿态，未额外补偿定位误差或未采样步态，不包含外加机械臂、负载。规划可达也可能触发独立停车保护。

### AS2 局部三维轨迹检查

机载原厂双路地形模式下，感知端以原厂地图的采样时刻插值关节、对齐姿态，做网格自身过滤和地面判断。私有话题 `/as2_nav/collision_scene` 使用 UInt8MultiArray。AS31 小端载荷依次为 4 字节标识、8 字节 ROS 纳秒时间、128 × 128 有符号单字节局部地形、31 组 URDF 碰撞体和剩余障碍体素中心。每组为 3 × 4 行优先刚体变换及三个尺寸值，体素中心为 XYZ，均用 float32、米。局部图层按消息时间查询 TF，一次激活整帧。全局层仍订阅 `/as2_nav/blockers`。

MPPI 的 AS2VolumeCritic 使用 CostCritic 的碰撞代价，对候选轨迹各采样位姿做三维相交检测。VolumeValidator 复核最终轨迹，再调用 Nav2 原生足迹校验。日志中的 `AS2 URDF collision` 表示三维相交，`Nav2 footprint rejected` 表示三维通过后二维检查未通过。过期或缺失的场景不能用于放行。构建时将 as2_volume.hpp 与 as2_layer.cpp 放在一起，按原有 build-layer.sh 流程构建，插件与两个感知 Python 文件须同版更新。

每个控制周期使用最近有效关节姿态沿平面轨迹平移和旋转，5 cm 体素用外接球保守覆盖。该方法不预测未来摆腿、地形引起的机身俯仰或采样点之间的连续运动。二维矩形仍可能否决三维通过的轨迹。验证时在独立 ROS 域中只启动控制器和测试输入，速度输出重映射到无人订阅的话题，分别验证平地、碰撞体接触、高处空间及实测场景。不要用真机行走替代隔离验证。

### 自动导航与手动遥控

机载自动导航使用 MPPI 的 CostCritic 和 TrajectoryValidator 按机身轮廓检查局部代价地图。路径跟踪与恢复行为分别向 /cmd_vel_nav 发速度，velocity_smoother 平滑后直接发布 /cmd_vel。恢复行为沿用 Nav2 自身检查，不经过 MPPI。自动导航不再通过 Collision Monitor 按 /scan 区域或扫描超时停车。

局域网手动方向键走工作台的速度接口。Orin 只读服务提供机身坐标系的扫描，工作台按[胶囊形约束](../architecture/as2-envelope.md)构建二次规划，使用 CBFKit 的 PDIPM 求解器。求解前后检查手动授权，过期、已松手或转向前的结果不能发送。急停不经过求解器。单独运行的原厂 App 和外部物理手柄不经过工作台。

### 侧向间距离线对照

历史对照试验同时使用 CheckBase 和 FootprintApproach，半宽均为 456 mm。离线试验同时把两个多边形的半宽改为 446 mm 或 436 mm，前后缘、2 点阈值、1.2 秒接近保护和规划轮廓保持不变。用隔离的 Nav2 Collision Monitor 输入三个模拟扫描点，分别在侧向中心角及左右约 2°，让三点到机身纵轴的垂距相同。沿机身前向输入 0.20 m/s 时，三个半宽对应的结果如下。

| 侧向垂距 | 456 mm 基线 | 446 mm 试验 | 436 mm 试验 |
| --- | --- | --- | --- |
| 450 mm | 停车 | 通过 | 通过 |
| 440 mm | 停车 | 停车 | 通过 |
| 430 mm | 停车 | 停车 | 停车 |

446 mm 方案下，朝 450 mm 处的侧向障碍横移时，接近保护输出零速。该试验只覆盖合成扫描，没有测量实际腿部扫掠范围、定位误差或制动距离。真机调参前需核对触发时刻的扫描点、机身外廓和安装外参。

完整任务通过机载状态回读。人工接管前确认任务暂停，解除人工控制后再决定是否恢复。切页、重新连接与重新启动任务是不同操作。详见[使用与回退](navigation-use.md)。
