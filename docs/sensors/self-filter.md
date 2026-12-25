# JT128 动态自体过滤（实验）

自体过滤只作用于手动遥控避障使用的 `/scan`。去畸变点云先经过固定回波掩码，再按关节姿态判断点是否落在 AS2 URDF 的碰撞体内，最后投影到 base_footprint。原始录包、建图、CMU 地形输入和 Nav2 参数保持不变。沿用实验代码的肢体 10 mm 余量，头和机身不扩张，不沿射线删除后方点。余量内的贴身物体也可能被删除。

## 机载时间基准

原厂里程计模式按原厂采样间隔推进位姿时间，若推算时间超前于 Orin 接收时间，则以接收时间为上限。点云用去畸变的同一对位姿插值出 ROS 时间，供定位和 TF 使用。每帧的原厂时间通过 `/as2_nav/deskew_time`（`sensor_msgs/TimeReference`）传给感知节点，用于关节和地形匹配。此修正针对原厂时钟走快，不校准系统时钟，也不把迟到数据重新标为当前时刻。时间桥和感知节点需一同更新。

在 Orin 的独立构建目录放入 `onboard/perception/body/` 下的 `joint_reader.cpp` 和 `build-joint-reader.sh`，运行 `bash build-joint-reader.sh ./joint_reader`。将产物以 `joint_reader` 为键提供给导航发布清单。含该产物的原厂位姿版本通过 Foxy 的 C++ 订阅读取 `/lowstate`，以原有的 `<Q12f` 格式发送 DDS 时间戳和前 12 个电机的角度。未打包该产物的版本以及 FAST-LIO 使用 `nav_joints.py`。

原厂模式按高频 `/lowstate` 的 DDS 发布时刻插值。该消息没有采样时间头，发布时刻仍含设备内部延迟。Foxy 默认执行器会丢弃消息元数据，因此关节读取器在取消息时保留 `source_timestamp`。升级 Foxy 或切换 DDS 实现后需复测此字段与原厂点云时间是否同源。FAST-LIO 模式仍用 `/lf/lowstate` 接收时刻。不要混用不同版本的时间桥、感知节点和关节读取器。

## 离线准备

原厂点云模式按 URDF 关节变换查询机身、四髋、四大腿、四小腿和四足的官方 STL 网格。运行 `python scripts/deployment/build-as2-mesh.py .cache/sensors/as2_model as2_mesh.npz` 生成 2 mm 体素模型，构建环境需要 NumPy、SciPy 和 trimesh。将 `as2_mesh.npz` 和[本机过滤外参](../../onboard/perception/body/geometry/as2-edu/base_link_from_factory_body.json)以原文件名一起列入发布输入，去掉旧的单脚补偿文件。腿部保留 10 mm 余量，躯干不扩张。邻近物体进入模型范围也可能被过滤。

本机过滤外参从两组静止 IMU 和关节姿态约束倾角，保留原安装航向基准，以站姿地面和足端高度约束垂向，在前腿 STL 表面拟合水平偏移，再用静止场景点云配准补偿原始雷达系与原厂去畸变输出的差异。该结果是原厂点云到机身的有效变换，只用于自身过滤。它不校准全局定位，也不替换 FAST-LIO 的原始安装外参。后腿缺少直接观测，行走效果未验证。

使用现有站姿配置的 inputs.json。外参文件为 7 个数字组成的 JSON 数组，顺序 x y z qx qy qz qw，平移单位为米。它把 JT128 点变换到 URDF 的 base_link。地面投影用的 base_footprint 变换不能代替刚性安装外参。当前假设 FAST-LIO 的雷达到 body 外参为单位变换。

```powershell
$py = '.venvs/dds310/Scripts/python.exe'
$release = & $py -B scripts/deployment/deploy-navigation.py --prepare --inputs .cache/standing-profile/inputs.json --self-filter $mountJson .cache/sensors/as2_model/as2.urdf
& $py -B scripts/verification/replay-self-filter.py $bag $release --footprint @footprint
```

准备时显式替换旧配置中固定的感知节点、启动脚本并加入两份关节模块、模型和外参，全部纳入发布摘要。未传 --self-filter 且原输入不含实验文件时保持原流程。恢复时使用原始站姿发布包。机载预检检查 Foxy 的 unitree_hg 消息支持和 Lyrical 环境中的模型加载。需要事先准备 ~/as2_platform/hg-668d1ec5/install。仅本地准备不会启动机器人。

## 数据与解释

- [机载 body 录制](onboard.md)包含 /lf/lowstate。原始 DB3 使用雷达和关节的录包接收时间，--footprint 传入用于投影的固定 xyz xyzw。运动时固定投影和接收时差会引入误差。若有 /cloud_registered_body，优先使用其帧末时间，需要与关节接收时间同一时基。
- NPZ 使用 b<纳秒> 保存去畸变 Nx3 点云、t<纳秒> 保存对应投影变换，joint_ns 和 joint_q 分别为关节接收时间与 Nx12 弧度数组。无同步关节流时只能显式传 --snapshot 后接 12 个角度做姿态假设对照。顺序 FR、FL、RR、RL，每腿为髋、大腿、小腿。
- 机载读取最新已收到的关节样本，按帧末时间线性插值。沿用原实验 80 ms 最大样本间隔，不外推。缺样、关节越界或读进程退出时保留固定过滤结果。/as2_nav/perception 的 joints 字段报告最近扫描时间、是否应用、删除点数、样本间隔或未应用原因。离线可以读取下一条样本，不能由离线覆盖率推断机载延迟。
- removed 为相对固定过滤额外移除的点数。changed_bins 和 emptied_bins 分别累计最近距离改变及从有回波变成无回波的角度格数。links 按首个命中的碰撞体归类，不能作为真实标签。没有障碍物标注时无法计算误删率。

## 本地录包对照

实验外参来自 rawnow 第一帧存档投影变换与 jnow 第一组站姿。用机体横滚、俯仰及四足球体最低点平均值估算站姿高度，反算机体到雷达的安装关系。该估计仅用于回放。两段站姿的关节快照均没有逐帧时间戳。

| 输入 | 帧数 | 关节假设 | 额外移除点 | 改变角度格 | 变空角度格 |
| --- | ---: | --- | ---: | ---: | ---: |
| rawnow 去畸变 | 21 | jnow | 34 | 0 | 0 |
| standing-live 去畸变 | 47 | standingj | 18 | 0 | 0 |
| probe02 原始 | 82 | standingj | 1275 | 68 | 0 |
| 12 月 17 日办公室原始 | 1196 | standingj | 7229 | 564 | 0 |

互换两组站姿后前两行分别只移除 1 和 0 点。原始点云两行使用 rawnow 的固定投影，包含运动，不能评估真实腿部去除率。另用 probe02 前 12 帧和模拟 LowState CDR 测试，故意中断 3 帧，9 帧插值成功，断流时保留输入。正式评估还需要同步行走数据、实测刚性外参及贴身障碍物对照。

## 可选的机载碰撞体库

在 Orin 独立构建目录中使用 [leggedrobotics/robot_self_filter 4c3badd](https://github.com/leggedrobotics/robot_self_filter/tree/4c3badd7135066762d65549224fad3b319f0d754) 的 bodies.cpp 和 shapes.cpp。将 onboard/perception/body 下的 build-self-filter.sh 和 urdf_contains.cpp 放在一起，执行 `bash build-self-filter.sh /path/to/robot_self_filter`。编译使用 Foxy 的 tf2 头文件、Eigen 与 Bullet。无需启动上游 ROS 节点。将 libas2_contains.so 和上游许可证加入 --inputs 清单，仍需 --self-filter。只向目标架构分发同版本适配库。未带库的版本及按连杆统计的离线回放使用 NumPy。

上机前先让 Model.load_native 加载候选库，逐点比较 native_mask 与 reference_mask。机载验证须单独检查 /as2_nav/perception 中 joints.active、span_ms 和 removed。导航桥启动成功不能证明关节流已接通。关节时间使用 Orin 本地接收时刻，按扫描结束时间插值，未覆盖逐点摆腿补偿。
