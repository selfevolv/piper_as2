# 宇树 AS2 C++ 隔离仿真

仅用于本机 WSL 试验。网页仿真任务通过 `simulation/bench/run-unitree.sh mission` 使用 C++ 底座。平面底座仍可用于对照。运行入口 `simulation/bench/run-unitree.sh` 为 ROS 2 和 SDK2 创建只有 lo 的独立网络命名空间。网页 ROS 2 使用域 75，评测使用域 76，C++ SDK2 使用域 102。SDK2 的 libddsc 与 ROS 2 分属两个进程。不需要网卡、真实设备、机器人地址或机载服务。

## 构建

在 AS2-ROS2 发行版内，从项目根目录执行。使用已有 Lyrical 环境、MuJoCo 4.1.0、x86-64 Linux、支持 C++17 的编译器和本机缓存。构建脚本从以下两个仓库提取指定版本，无需修改上游工作树。

| 本地缓存 | 上游 | 提交 |
|---|---|---|
| .cache/unitree-mujoco-official | [unitree_mujoco](https://github.com/unitreerobotics/unitree_mujoco/tree/1eb6642e3f3fdfb7fb13a9794fd6a2dd93ea0e7d/simulate) | 1eb6642e3f3fdfb7fb13a9794fd6a2dd93ea0e7d |
| .cache/unitree-sdk2-cpp | [unitree_sdk2](https://github.com/unitreerobotics/unitree_sdk2/tree/b7fec6020eb93d4c059a6edf19905e12a75a8d3d) | b7fec6020eb93d4c059a6edf19905e12a75a8d3d |

本机需要已有 [Walk 策略适配器](../../simulation/src/as2_localization/as2_localization/as2_walk.py)、本地策略包 `.cache/as2-offline-policy/walk.zip`。权重不随仓库分发。将 ONNX Runtime 的 CPU 版本装在独立目录，避免替换 ROS 的 NumPy。临时目录清理后需重建。此机的编译器及 sysroot 在 /tmp/as2-timing-check/sys。

```bash
export AS2_UNITREE_PREFIX=/tmp/as2-unitree-cpp
p=$HOME/.local/share/as2-ros/lyrical/current/ros
"$p/bin/python" -m pip install --no-deps --target "$AS2_UNITREE_PREFIX/python" onnxruntime==1.32.0
sys=/tmp/as2-timing-check/sys
CXX="$sys/usr/bin/x86_64-linux-gnu-g++-13" LD_LIBRARY_PATH="$sys/usr/lib/x86_64-linux-gnu" \
  bash simulation/build/build-unitree.sh --sysroot="$sys" -Wl,-rpath-link,/usr/lib/x86_64-linux-gnu
bash simulation/bench/run-unitree.sh response
unset AS2_MEMORY_DIR AS2_SAM_SURVEY AS2_EKF
bash simulation/bench/run-unitree.sh T01 T12
# 以下为独立实验
export AS2_NAV_PROFILE=experimental AS2_RTAB_SURVEY=1 AS2_MPPI_TIMING=1
bash simulation/bench/run-unitree.sh --handoff T09
bash simulation/bench/run-unitree.sh T01
AS2_EKF=lio bash simulation/bench/run-unitree.sh T01
AS2_EKF=fusion bash simulation/bench/run-unitree.sh T01
```

## 数据链路与验证边界

- 从官方 simulate/src/main.cc 提取 PhysicsLoop，去掉图形窗口、拖放、弹力带、墙钟休眠，使用单步分支。每个物理步之前同步调用官方 G1Bridge::run，AS2 由官方 ResolveIdlType 选择 unitree_hg。用已收到的低层指令驱动 12 个关节。1 kHz 动力学，50 Hz 策略，10 Hz 导航。初始站姿之后不写根关节位姿。
- 策略从 SDK2 LowState 取关节角、角速度、IMU 四元数及角速度。关节目标及 PD 增益经 LowCmd 返回官方桥。HighState 的 frame_pos 和 frame_vel 为仿真状态，未订阅。机身速度来自 MuJoCo 在 IMU 位置的 velocimeter，融合测试另加噪声与采样延迟。不能据此推断实机运动状态与 LIO 的独立性。
- JT128 每帧 360×128 束，按 5 ms 采样段记录逐点时间戳，同步采集 IMU。使用机身 IMU 处的虚拟共址雷达，用启动静止段加速度对齐重力。投影使用站立点云测得的名义高度 0.342 m，忽略步态升沉，未校准真机安装外参。大型静态场景将原盒壁面合并为 MuJoCo 三角网格加速求交，碰撞仍用原盒体。保留活动箱体。场景地面是平面，不验证真实坡道、碎石或负载。
- SDK2 的状态和命令都在同一隔离进程内收发，不模拟无线传输。已知的站立晃动会使要求累计行程严格为零的旧用例失败。传感器和评分使用不同数据，评测不会给定位器发送真实位姿。
- 选用其他实验模式见[仿真导航](simulation-navigation.md)。选择底座不会替换网页、部署入口或已有地图。新建图缓存按底座分开。


权重来自[社区项目](https://github.com/legion1581/unitree-mujoco-web/blob/d0dc356b9f2e216577eba19049fdf71ec0c9a3c4/docs/AS2_FIRMWARE_POLICIES.md)，仅本地使用，加载时校验 PACK_SHA。未确认原厂再分发许可，勿随仓库分发。
