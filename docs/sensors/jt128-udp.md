# AS2 导航使用 JT128 广播

FAST-LIO2 对照配置在 ~/as2_platform/config/navigation.env 使用 `AS2_NAV_SENSOR_SOURCE=jt128_udp`。加载地图时由 navigation_frontend.sh 启动 nav_jt128.py，直接接收 192.168.123.161 发往 192.168.123.255 的 UDP 2368 广播，向 FAST-LIO 提供 /as2_nav/lidar_points 和 /as2_nav/lidar_imu。机载建图也通过同一驱动接入，详见 [Lyrical 域隔离和回退](../deployment/lyrical-isolation.md)。

## 原厂导航里程计

本机在 ~/as2_platform/config/navigation.env 显式设置 `AS2_NAV_ODOMETRY=robot_pose`，障碍物来源为 utlidar。此时导航不启动 UDP 解码、FAST-LIO2 和重力参考节点。普通建图不受该设置影响。删除这一行或设为 `fastlio` 后重启导航服务并重载地图，可恢复 FAST-LIO2 定位与原厂避障。两种里程计不会并行提供 TF。未配置的设备仍使用 FAST-LIO2。

- Foxy 读取 /utlidar/robot_pose 与 /utlidar/cloud_deskewed。按原厂时间插值，导航域按[原厂位姿与 Orin 时钟的对应关系](self-filter.md#机载时间基准)插值点云时间。nav_factory 将首次平面位姿设为局部原点，以首次高度为竖向基准，使用已有雷达安装参数。/as2_nav/factory_odom 仅向原有二维 EKF 输入位置与航向，PoseStamped 没有给出协方差和速度。/odom、速度和 odom 到 base_footprint 的 TF 由 EKF 发布。
- /as2_nav/deskew_pose 和 /as2_nav/deskew_body 供地图匹配与避障共用。全局定位沿用 Locator，独占 map 到 odom 的 TF。原厂里程计不提供办公室地图绝对坐标。未验证原厂坐标重置、搬动恢复、行走速度与漂移。
- nav-4f2cab28dbfd70f3 沿用机载旧版进程启动器，单独适配了与仓库相同的里程计选项。办公室地图静态观测 15 秒，原厂位姿 772 条，/odom 301 条，/scan 151 条，扫描从机载收帧到发布的延迟中位约 83 ms。CBF 查询 141 次均有效，其中 137 个不同时间戳。不能据此推断动态避障性能。

## 复现与判断

- 原先配置的两个 livox_mid360 话题在本次设备状态下无发布者。直接同时订阅 /utlidar/cloud 和 /utlidar/imu，22 秒仅收到 15 帧点云。网卡协商千兆，接收错误和丢弃计数为零，但进入 Orin 的点云 UDP 报文存在缺少尾部 IP 分片的情况。
- 无额外 DDS 点云订阅时，4 秒收到 18,000 个连续的雷达广播包。增加该订阅后，同长窗口只收到 17,765 个包且序号跳变。接收总流量从约 61 增至约 96 Mbps。观察支持重复传输引起链路拥塞，未定位到特定线缆或交换端口。其他客户端订阅大点云仍可能重现问题。
- 不改变网络、雷达固件、原厂控制或碰撞保护。当前输入依赖该设备发出上述广播。避免同时在其他程序中请求同一设备的整帧 DDS 点云。

## 数据转换与验证

解析本机 1100 字节、双块、128 线报文，布局参考[禾赛 UDP 1.4 定义](https://github.com/HesaiTechnology/HesaiLidar_SDK_2.0/blob/master/libhesai/UdpProtocol/udp_protocol_v1_4.h)。[通道表](../../onboard/perception/lidar/jt128.csv)的仰角与相对方位来自本机六组历史点云。以本机原始包和 DDS 中同块同通道点对齐，得到 ring 0 相对编码器的公共方位偏移约 89.01645°。发射时序来自[禾赛 JT128 发射时间表](https://github.com/HesaiTechnology/HesaiLidar_SDK_2.0/blob/master/correction/firetime_correction/JT128_Firetime%20Correction%20File.csv)，源文件 SHA256 为 ffaa1d2c6bd2f6f2cfaf2011020a4db755b83fa7344ac28951246e4efbf8ce5d。换机或更换雷达需要重新校核。

四个可完整配对的扫描中，ring 和强度一致，各坐标轴最大差小于 0.09 mm。首帧 27,200 点的相对时间最大差小于 0.5 微秒。该批样本没有覆盖全部通道。IMU 将传感器计数按报文单位转换后取 (y, -x, z)，连续重复六轴值只发布一次，时间取包内出现新值的时刻。一次配对中 995 条原厂 IMU 六轴读数均能匹配，未证明绝对时间逐条相同。原始包和扫描使用同一固定时间偏移。按编码器回绕分圈，跳号后丢弃残圈，完整圈不限定为恰好 450 包。

机载使用仅回环网卡的隔离域联测，未启动底盘驱动。趴姿 619 帧、站姿最终复测 314 帧，均约 10 Hz。站姿最终复测点云最大间隔 100.05 ms，FAST-LIO 输出 311 帧。Foxy 与 Lyrical 共同发现时日志有 CDR 反序列化告警，后续通过跟踪定位到 ros_discovery_info。运行中曾观察到约 200 ms 点云间隔，修正固定包数条件后做了静态复测，动态场景仍需单独验证。

## 设备回退

当前 Lyrical 版只支持 JT128 UDP。先按上述域隔离文档回退整套服务。若还要将旧版导航切回 DDS，确认导航无任务，保留现有其他环境变量，将 navigation.env 中 AS2_NAV_SENSOR_SOURCE 改为 dds 或移除此项，然后重启用户服务 as2-navigation.service。原 DDS 入口要求 /utlidar/cloud_livox_mid360 和 /utlidar/imu_livox_mid360 恢复发布。切换前的环境文件保存在机载 logs/ekf-audit/navigation.env.before。发布脚本的 --rollback 只回退上一版程序和 unit，不恢复独立配置。

## 离线光心补偿

保留原始录包。对独立输出目录，使用 `scripts/mapping/prepare-lio.py` 的 `--jt128-optical-csv` 参数传入已核对的本机通道表。CSV 的 Channel 1 至 128 对应点云 ring 0 至 127，角度单位为度。实现见 [jt128.py](../../workstation/perception/lidar/jt128.py)。

相对 ring 0 推算的角度表、标准型号的几何尺寸和实际的机身安装外参各有用途。不能将相对角度表作为机载绝对标定，或从单次重力方向推断完整安装位姿。使用前先确认输入是否已经做过光心补偿，避免重复修正。

## 原厂去畸变点云用于导航感知与手动避障

当地图运行时，nav_perception 默认使用 AS2_OBSTACLE_SOURCE=utlidar。独立 Foxy 读端在域 0 配对 /utlidar/cloud_deskewed 与 /utlidar/robot_pose，在原厂时间轴插值位置与航向。调平后用进程私有管道交给 Lyrical。两套系统的时钟不同，原厂里程计模式按插值后的 ROS 时间查询导航 TF，按原厂扫描时间匹配关节。基于本机静态观测，水平原点取 robot_pose，竖直参考取 pose.z 加上地面参考换算所需的安装高度。运动下的时差与姿态影响仍需验证。

- CMU 产生 /measured_hits、/measured_ground，供 Nav2 全局和局部代价地图使用。机身过滤和扫描投影并行产生 /scan，供碰撞监控和手动 CBF 共用。手动查询返回的年龄包含从机载收帧到扫描发布的耗时。工作台仍按原 300 ms 新鲜度要求检查数据。
- FAST-LIO2 继续提供定位与 TF。切换感知输入不会启动独立于地图的常驻扫描。检查 /as2_nav/perception 的 source、factoryStamp、frames 和 joints，以及扫描时间、驱动状态和地图定位。要复现旧感知，在 navigation.env 设置 AS2_OBSTACLE_SOURCE=fastlio，导航服务下次启动并加载地图后生效。不会自动切源。
- AS2 静止部署 nav-d8f53309b0ff87fb 仅相对 nav-69bb331dd4562bfe 更新了 nav_deskew.py、nav_perception.py 和 navigation_frontend.sh。CBF 查询端 cbf-preview-deskew-1 保留原机求解器。10 秒观测三路约 10 Hz，机载收帧到 /scan 中位 169 ms，90 次机载扫描查询有效，未包含 WebRTC 往返。未进行运动试验。重载同一地图后全局估计与重载前相差约 4.6 m，未验证实际位置，不能依据 localized 标志判断已正确定位。
