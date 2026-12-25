# Lyrical 导航验证入口

只在 AS2-ROS2 的本机 Cyclone DDS 回环运行。批量进程使用域 76 和独立工作目录，并同时锁定域 75，避免与网页仿真或原有检查并发。以仓库根目录为起点，先准备[锁定的 Lyrical 依赖](../simulation/ros2-offline.md)和室内场 SLAM 地图。批量测试不接入设备或网页控制权。

## 机载基准与评测

默认使用仓库冻结配置。运行 `wsl.exe -d AS2-ROS2 --exec bash simulation/bench/run-unitree.sh T01 T12` 对比单点与自由朝向巡检。Unitree 使用 CMU 障碍和地面点云，平面入口只提供 LaserScan。仿真适配地图路径、时钟、ROS 话题、传感器共址标定和执行器。FAST-LIO 保留墙钟定时器，测量时间取仿真时间。未读取现场配置，不能复现安装外参、硬件时延或实际制动距离。

Nav2 成功回执决定站点推进。默认评测另查回执时的定位误差，`maxStationErrorM` 不超过 0.04 m，指定朝向时检查 `maxStationYawRad`。报告记录两条上限。该位置线独立于 Nav2 的 0.032 m 到站参数，也独立于最终真值误差 `error`。碰撞、预期拒绝和动力学评测另计。旧报告保留当时的结果。

## 复现

```powershell
$launch = @('-d','AS2-ROS2','--exec','bash','simulation/bench/run-offline.sh','--lyrical','nav-bench')
wsl.exe @launch --repeat 2 T02 T04
wsl.exe @launch --handoff T09 T10
wsl.exe @launch T01 T02 T03 T04 T05 T06 T07 T08 T08-medium T08-narrow T11 T12 T13 T14
wsl.exe @launch --candidates T03
wsl.exe -d AS2-ROS2 --exec env AS2_NAV_PROFILE=experimental bash simulation/bench/run-offline.sh nav-bench --scaling 3 --reason "Test inflation gradient in constrained corridor" --repeat 2 T08-narrow
```

每次打印批次目录。结果位于 `.cache/ros-lab/lyrical/bench/runtime/<批次名>`。批次内保存启动选项、Git 版本、依赖锁和源文件摘要、每次启动的 YAML、地图原件与指纹、预览代价图、日志、轨迹和报告。单例异常不会跳过后续用例，存在未通过项时批次退出码为 1。使用 `wsl.exe @launch --restore <批次名>` 在源码及锁摘要一致时重跑选项，输出新批次。需同时核对地图 id，切换地图后不能直接比较。当前只支持配置 C。新批次省略 `--scaling` 和 `--local-resolution` 即可使用基线参数，工作台不会读取实验覆盖。MPPI 采样和 WSL 调度仍可能有波动。

## 判断结果

记录起点、终点、朝向、地图版本和传感器快照。分别统计定位、规划、控制和到站结果。对比规划参数时保持其余输入不变。仿真与真实硬件的轮廓与坐标约定见[轮廓核验](../architecture/as2-envelope.md)和[机载导航](navigation-architecture.md)。

## 离线对照方案

目标是判断改动影响了哪一步，以及收益是否伴随新的失败。以下为验证计划。现有 [批量程序](../../simulation/bench/nav_bench.py)负责运行与逐次记录。所有判断仅用于离线评测，不改变运行时导航策略、保护区或原有通过条件。

### 先核对批次完整性

[报告模块](../../simulation/bench/bench_report.py)在每次尝试后更新 `report.json` 和 `summary.json`。新批次先看 `planned`（计划次数）、`trials`（已有结果数）和 `complete`（次数是否相等）。`complete` 不表示全部通过。`passRate` 仍以已有结果数为分母。先从 `version.json` 读取 `options.cases` 和 `options.repeat`，按执行顺序展开，逐项核对 `report.json` 中的 `case`。重复用例保留次数。缺文件、顺序不符或缺结果须单列，不能用已完成部分代表整批。进程异常已写入报告时计为失败，保留 `failure` 和 `processCrashes`。

例如本机历史批次 `C-fnzbi7pv` 计划 9 次，只写入 2 次且两次通过。应记为“计划 9，已记录 2，通过 2，缺 7”，其余结果未知。本机盘点的 168 个目录中，156 个用例序列与计划一致，1 个只有部分结果，1 个有版本记录但缺报告，10 个缺版本记录。目录来自不同版本，不能混算成当前导航成功率。

### 分层复现

| 顺序 | 要回答的问题 | 已有入口和证据 |
| --- | --- | --- |
| 1. 基本运动 | 直行、侧移、原地转向和带终点朝向的目标能否分别完成 | T01、T02、T05、T11。检查 `phase`、`error`、`yaw`、`contacts`，无朝向目标不计角度误差。 |
| 2. 空间约束 | 通道收窄后，首次异常出现在规划、跟踪还是停障 | T08、T08-medium、T08-narrow 分别为 1.60、1.35、1.15 m。对齐规划路径、代价图、速度命令与停障日志。T14 单列，预期拒绝不可达目标且没有位移或接触。 |
| 3. 扰动恢复 | 已存在的障碍与途中出现后移走的障碍有何差异 | T09、T10。核对障碍出现和移除时刻、首次停驶、恢复运动和最终到站。监控器停驶次数不能直接当作误停次数。 |
| 4. 定位与任务连续性 | 定位丢失、重复巡检和人工接管是否破坏任务状态 | 单跑 `--loss T01` 核对丢失期间位移及 `recoveredS`。T12 检查完成站点与圈次，T13 检查暂停、接管、恢复的顺序。 |

先跑小组定位问题，再对受影响场景做重复对照。下列命令沿用上文的 `$launch`。每组 3 次用于观察波动，样本少时逐次列出，不能据此估计罕见失败概率。

```powershell
wsl.exe @launch --repeat 3 T01 T02 T05 T11
wsl.exe @launch --repeat 3 T08 T08-medium T08-narrow T14
wsl.exe @launch --repeat 3 T09 T10
wsl.exe @launch --loss --repeat 3 T01
wsl.exe @launch --repeat 3 T12 T13
```

### 比较与归因

1. 对照组使用当前未覆盖配置。每轮只改变一个因素，记录假设、代码及依赖摘要、模式、地图和场景指纹、起终点、参数差异和批次名。交替运行两组，保留首次失败。重新建图的 `--handoff` 批次单独分析。
2. 按场景列出计划数、记录数、通过数、接触次数及失败原因。对两组都成功的可比任务，再比较 `distance`、`motionS` 和终点误差的中位数与范围。单列 `invalidSourceStops` 和 `missedRateWarnings`，无数据写“未记录”。动力学模式保留 `scoreVersion`、`physical` 和原始判定，分开比较不同评分版本。
3. 从首个异常时刻回查 `trace.json`、`costmaps.json`、`cadence.json` 和节点日志。区分输入缺失、定位漂移、无路径、控制停滞和任务状态错误。仅在有独立障碍物真值或标注时统计误停和最小净距。缺少证据时保留未知原因。
4. [动态自体过滤](../sensors/self-filter.md)先在同一录包上比较固定过滤与关节过滤，记录关节覆盖率、变化角度格和已标注外物的误删。上述仿真用例不会自动加载机载实验包。未核对扫描输入和过滤状态前，不把导航成功率变化归因于该模块。
