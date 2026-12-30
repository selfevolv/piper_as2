# 本机 RTAB-Map 建图与 Explore Lite 探索

本实验仅在 Ubuntu 24.04 x86-64 的 AS2-ROS2 隔离环境运行。默认网页、机器人部署和原地图不启用实验模式。没有设置环境变量时，原有单点和多站任务保持原有流程。所有场景共用 Nav2 Route Server 的 DistanceScorer 和 FollowWaypoints。

## 数据流和坐标

- FAST-LIO2 提供同一消息时间的里程计与去畸变三维点云。保留原扫描和控制频率。只在定位匹配通过的时刻将调平点云及平面里程计交给后台。每次采集用第一个可信匹配确定会话到当前地图的变换，后续保留会话内里程计增量。
- 点云定位器按配准得分选解，重复场景可能误定位，独占 map 到 odom 的发布权。长期库不订阅 ROS，不发布 TF，不向定位或控制回灌真值。首轮建图使用本地里程计。日常续建只有地图定位有效且当前帧通过配准才接收观测。地图修订号包含栅格与原始点云校验信息。
- 每个版本一个 SQLite 库。RTAB-Map 使用三维激光 ICP、平面位姿图、空间近邻回环和 g2o。重载后新建会话，先用独立定位筛选重叠节点，再用存档点云做 ICP。通过复核才添加跨会话约束。没有匹配时保留独立子图，不能据此推断已经连通。纯激光近邻回环不能承诺在相似隧道盲定位。
- 优化结果仅用于长期图。已发布的导航底图和道路共用冻结版本。切换底图时，旧道路文件会被拒绝。未实现将图优化的非刚性形变自动应用于导航栅格和站点，不能直接拿优化后的坐标替换现网坐标。
- 导航记忆队列上限 8，满时丢弃长期库采样并计数，不延迟控制。独立建图队列上限 128，若有丢弃则拒绝发布本轮地图。工作记忆目标 64，短时记忆 5。这是节点预算，不是进程内存硬上限。重访覆盖区时暂存最后一个重叠观测，遇到新位姿才打开数据库写入。此后为保持轨迹连续，写入该会话后续关键帧。库中保留压缩激光关键帧，不开启原始录包。磁盘可用空间不足 512 MiB 时中止长期写入，不清理任务、地图或返航数据。长期库没有自动归档或磁盘总量硬上限。

## 构建与运行

将 Ubuntu Noble 依赖包和 ROS Jazzy 的 ros-jazzy-rtabmap 0.23.14、ros-jazzy-libg2o、ros-jazzy-gtsam 用 dpkg-deb -x 解到一个专用目录。需要 C++17、PCL 1.14、Eigen3、OpenCV 4 的头文件和对应运行库。只链接 RTAB-Map Core，Jazzy 的 ROS 节点和中间件不进入 Lyrical 进程。构建器会将专用目录内的运行库复制到被忽略的本地缓存。未提供跨平台预编译文件。

```bash
export RTAB_ROOT=/tmp/as2-rt
bash simulation/build/build-memory.sh -I/usr/include/pcl-1.14 -I/usr/include/eigen3
export AS2_RTAB_SURVEY=1
export AS2_MEMORY_DIR="$HOME/.local/share/as2-ros/memory-lab"
bash simulation/bench/run-offline.sh --lyrical nav-bench T01 T02 T01

```

检查每个用例工作目录的 memory.json。导航成功与记忆写入状态独立，必须单独检查 error、dropped、nodesAfter、joins、proximity。每个版本只保留最近写入会话的 session.txt、worker.log，最近运行的 status.json 和用于去重的 coverage.json。

## 从优化图建图

在隔离仿真中对比二维栅格时，重新编译上面的 worker，保留 `AS2_RTAB_SURVEY=1`，额外设置 `AS2_RTAB_NATIVE_GRID=1`。机载新建图和补扫使用原生栅格。在隔离仿真中取消设置后恢复原有最近射线投影。两次使用独立的空输出目录和相同的关键帧流，避免将旧图或另一组的数据库带入结果。

机载建图将已调平的传感器系 XYZ 和安装高度传给 RTAB-Map 0.23 的 `LocalGridMaker::createLocalMap`。历史关键帧、预览和最终输出共用该入口。局部栅格以地面为高度原点，ICP 和 PCD 保留原传感器系。激光输入投影为 5 cm 二维栅格，障碍高度上限为 0.62 m。地面分割、聚类和去噪沿用 RTAB-Map 默认值，0.23.14 默认使用 `Grid/NormalK=20`，关闭半径去噪。全局栅格由 `OccupancyGrid` 按关键帧位姿清障，`GridGlobal/FootprintRadius=0.075` m。该参数针对 5 cm 栅格选取，改变分辨率时需复核 RTAB-Map 的 1.5 格启用条件。验证时应对照多帧回波核查遗漏和误占，单独检查低矮障碍、细腿和悬空物体。空闲面积不代表通行能力。

AS2_RTAB_SURVEY=1 为隔离仿真选择 RTAB-Map 全局后端。该模式只启动一个建图器，不并行运行旧 Survey。为避免覆盖正式工作地图，评测用独立的 -rtab-lattice 缓存。重建使用未降精度的三维去畸变点云。栅格适配器保留原有高度区间和最近观测，调用 RTAB-Map occupancy2DFromLaserScan、LocalGridCache 和 OccupancyGrid。最终按全图优化位姿重新组装栅格，RTAB-Map transformLaserScan 把三维扫描转换到同一参考系，按原 6.5 cm 体素规格导出 PCD。原点用奇数个栅格宽度抵消库中半格边距，不平移观测。保存兼容性字段 algorithm=FAST-LIO2，并用 backend=RTAB-Map 区分图来源。

同时设置 AS2_MEMORY_DIR 时，按新版本号首次安装数据库，不覆盖已有数据库。未设置长期目录时，建图库只留在实验工作目录。初次建图请使用新的隔离目录并保留同一长期目录。旧缓存的 PCD 不提供历史位姿图。导航新增关键帧不会直接改变发布中的地图。下面命令以数据库快照导出未批准的独立候选版本。它拒绝未连通的图、旧版本、已有输出目录和导出不完整的地图。仍要单独检验重定位、路线一致性和通行性。

```bash
bash simulation/bench/run-offline.sh --lyrical nav-bench --export-candidate \
  /absolute/base-map "$AS2_MEMORY_DIR" /absolute/new-candidate
```

## Explore Lite

取 [m-explore-ros2](https://github.com/robo-friends/m-explore-ros2/tree/326cf8a0b487c34246bb8f3326afbcd69576dc60/explore) 指定版本的 explore 目录。构建脚本校验三个源文件摘要，离线编译原始 FrontierSearch，源码和二进制均不提交。

```bash
export EXPLORE_SRC=/absolute/m-explore-ros2/explore
bash simulation/build/build-frontiers.sh
bash simulation/bench/run-offline.sh --lyrical nav-bench --frontier T01
bash simulation/bench/run-offline.sh --lyrical nav-bench --resume-exploration T12
bash simulation/bench/run-offline.sh --lyrical nav-bench --loss T01
bash simulation/bench/run-offline.sh --lyrical nav-bench --candidate-map /absolute/new-candidate T01
```

探索只产生候选目标，Mission 拥有导航句柄。一次 explore 请求只选择一个可预览的边界目标，仍需通过既有规划、净空和执行检查。不启动独立探索节点，不取消其他任务。已暂停的巡检可以暂存，探索到达后恢复到待确认状态。没有自动无限循环探索或网页控制入口。

## 真机实验入口 · 原厂去畸变点云续建

工作台真机环境打开带地面参考、PCD 和无旋转三值栅格的已保存地图，在「原厂点云 + RTAB-Map」选择继续建图或局部补扫。选择 5 到 120 秒，开始采集。此操作只读传感器，不包含移动、导航或切换底图。停止会放弃本轮结果。预览中核对首帧坐标、墙体、轨迹与备选配准分数，再另存新版本。原有 FAST-LIO2 建图入口和服务保持不变。

- 继续建图只填未知格，可扩展栅格边界。局部补扫只更新首帧雷达位置为圆心、指定半径内有重复观测的格子。只有复测为自由的列才移除旧点云中 0.10 到 1.20 m 的障碍回波。未观测区域与圈外保留。
- 自动定位沿用机载 Locator。相似布局下可能选错位置，得分不是概率。已知雷达位置时可手动输入地图 X、Y 和朝向角。若从上次结束位置和朝向开始，可在原厂点云版本上选用上次末帧作为 ICP 初值。两种有初值的方式只做局部匹配。请勿把同位重复精度当成绝对定位精度。
- 旧 PCD 首次用于地图配准，历史位姿图不会凭空恢复。新版在自身目录保留 memory.db、配准信息、本次轨迹、合成 PCD 和栅格。下次复制数据库后调用机载 worker，必须完成跨会话关联。应从含重叠观测的区域开始。图优化只用于投影本次观测，保留父图坐标。局部裁剪限制发布的栅格和 PCD，数据库仍保存完整关键帧。临时帧在机载处理后清理，不生成原始 rosbag。
- 机载部署依赖已配置的 as2-edu SSH、Foxy、CycloneDDS、navigation-current、config/navigation-frames.json 和 lyrical-rtab 的 Locator、floor-fit、worker。用下面命令部署独立适配器。无需替换已有服务。通过 SSH 传入只读几何副本与可选数据库副本，输出回传工作台。域 0、eth0 仅订阅 /utlidar/cloud_deskewed 和 /utlidar/robot_pose，按 header.stamp 插值平移与展开后的航向。假定 robot_pose 对应机身参考点，使用现有安装参数的水平偏移和首次地面拟合。点云已在 odom 下，保留重力方向，不再应用裸雷达轴向旋转。

```powershell
ssh as2-edu 'mkdir -p ~/as2_platform/survey-v1'
scp onboard/mapping/survey/run.sh onboard/mapping/survey/survey.py as2-edu:as2_platform/survey-v1/
```

静态复核使用办公室原始配对地图 c471878be932450596e91e3b591428ba 的隔离副本。首次自动匹配在多轮静止采集间出现米级位置差，也出现第二次无法关联。选用上次结束位姿的两轮 6 秒样本各收到 60 帧，各保留 3 个静止关键帧。续建填充 612 个未知格，已知格变化 0。半径 3 m 补扫有 2373 格达到观测条件，1032 格改变，最远变化格中心距圆心 2.9894 m 以内。SQLite 完整性检查通过，包含两个会话和跨会话约束。未验证首次绝对定位、行走时的坐标和时序、跨房间扩展或导航通行性。

另一次从隔离工作台浏览器操作的静态复测中，续建填充 611 格，已知格变化 0。选用上次结束位姿补扫，2307 格达到观测条件，972 格改变，最远变化格中心距圆心约 2.998 m。两次共 6 个节点分属两个会话。原图 7 份文件与试验前副本逐字节一致。
