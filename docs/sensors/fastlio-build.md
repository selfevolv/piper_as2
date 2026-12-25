# Lyrical 仿真用 FAST-LIO2

在 AS2-ROS2 的 Ubuntu 24.04 x86_64 中，从与[机载流程](onboard.md)相同的 Git 对象构建 ROS 2 节点。脚本使用 `git archive`，本地源码修改不会进入构建。只在仿真回环环境运行，不部署至机载设备。

## 构建

从仓库根目录执行。先按[离线验证](../development/testing.md)准备 Lyrical 前缀。已有 `.cache/fast-lio-as2` 和对应子模块时跳过源码下载。首次拉取使用以下命令。

```bash
git clone --no-checkout https://github.com/HesaiTechnology-Spatial-Perception/FAST_LIO_Hesai.git .cache/fast-lio-as2
git -C .cache/fast-lio-as2 checkout --detach 2783882405484c0c852eaffc3b07b26d1fff2556
git -C .cache/fast-lio-as2 submodule update --init include/ikd-Tree
```

已有 GCC 13、binutils、PCL 1.14、Eigen、Boost 和 FLANN 开发包时运行 `bash simulation/build/build-fastlio.sh`。仅有 binutils 的精简环境可在临时目录解包编译依赖。下面的命令需要访问 Ubuntu 软件源，不安装系统包。

```bash
set -e
ws="$PWD/simulation/build"
cache="$(mktemp -d)"
(
  cd "$cache"
  mkdir -p lists/partial pcl
  echo 'deb http://archive.ubuntu.com/ubuntu noble main universe' > local.list
  opts=(-o Dir::Etc::sourcelist="$PWD/local.list" -o Dir::Etc::sourceparts=-
        -o Dir::State::lists="$PWD/lists" -o Dir::Cache="$PWD" -o Acquire::Languages=none)
  apt-get "${opts[@]}" update
  apt-get "${opts[@]}" download {g++,gcc}-13-x86-64-linux-gnu libc6-dev linux-libc-dev \
    libgcc-13-dev libstdc++-13-dev libisl23 libmpc3 libmpfr6
  for deb in *.deb; do dpkg-deb -x "$deb" sys; done
  cd pcl
  apt-get "${opts[@]}" download libpcl-dev libeigen3-dev libflann-dev libboost1.83-dev \
    libpcl-{common,filters,kdtree,sample-consensus,search,octree}1.14
  for deb in *.deb; do dpkg-deb -x "$deb" dest; done
  export CXX="$cache/sys/usr/bin/x86_64-linux-gnu-g++-13"
  export LD_LIBRARY_PATH="$cache/sys/usr/lib/x86_64-linux-gnu"
  export PCL_ROOT="$PWD/dest/usr"
  bash "$ws/build-fastlio.sh" --sysroot="$cache/sys" -Wl,-rpath-link,/usr/lib/x86_64-linux-gnu
)
```

输出位于 `.cache/ros-lab/lyrical/fastlio/`，保留 `fastlio_mapping` 与同级 `lib/`。运行时使用离线入口提供的 ROS 库及回环 DDS，编译临时目录不再需要。

## 接口与限制

- 直接编译上游 laserMapping、preprocess 和 ikd-Tree。仿真仍用 `/cloud_registered_body` 导出点云，默认关闭 PCD 保存。
- 与 `onboard/mapping/fastlio/build-lio.sh` 一致，节点进程设置 `AS2_REPLAY_ONLY=1` 后，`/lidar_points` 和 `/lidar_imu` 订阅使用可靠传输，深度分别为 5 和 256。未设置时保留上游 SensorDataQoS。发布端也需采用可靠传输。
- JT128 输入的 x、y、z、intensity 为 float32，ring 为 uint16，timestamp 为 float64 秒，仿真紧排每点 26 字节。角速度单位 rad/s，帧头采用首点时间，IMU 须覆盖帧末。输出 `/Odometry` 为 camera_init 到 body，不能将未填写的 twist 当作实测速度。

## 仿真队列

更换轮询周期后需重新构建仿真节点。仅在设置 `AS2_REPLAY_ONLY` 时，输入队列每 1 ms 检查一次。其余情况保留 10 ms。

## 回环检查

在独立域 77 验证过大帧可靠传输和运动方向。使用 `config/jt128.yaml`、`common.imu_gyr_unit:=rad`、`mapping.extrinsic_est_en:=false`。构造三个相互垂直的平面，每面 128 × 128 点，间距 5 cm，各固定轴坐标为 3.5 m。每帧 49,152 点，共 1,277,952 字节。点时间均匀覆盖 0.1 秒，IMU 每 5 ms 提供重力 9.81 m/s² 和零角速度。前 10 帧静止，随后 14 帧点云沿 x 负方向逐帧平移 2 cm。

前三帧完成首扫、IMU 初始化和建树。实测其余 21 帧均收到时间戳相同的 `/Odometry` 与 `/cloud_registered_body`，末帧 x 为 0.27486 m，设定值为 0.28 m。该检查只验证接口、初始化和方向，瞬时起步和帧内静态点云不用于评价真实运动精度。

## FAST-LIVO2 离线前端

[实验入口](../../simulation/fastlivo2/)用官方 FAST-LIVO2 复算已关闭的 AS2 录包。它单独构建在 ROS 1 Noetic 下，不改 ROS 2 实时前端、机载服务或当前地图。需要同名录包目录（单个 db3）和相邻的 `.camera.sqlite`，以及[机载相机标定](onboard.md)要求的配置和 OpenVINS 最终结果或固定偏移。只录标定图像时先补齐 `.camera.json`。

在仓库根目录准备全新工作区。转换环境使用 Python 3.11+、NumPy、OpenCV 和 `rosbags==0.11.11`。中间 bag 包含未压缩的去畸变 BGR 图像，720p 15 Hz 每分钟仅图像约 2.5 GB。录包原件只读。

```bash
bash simulation/fastlivo2/prepare.sh /tmp/as2-livo
python simulation/fastlivo2/convert.py /data/recordings/record-001 /tmp/as2-livo/input
```

将该工作区挂载到仅启用回环网络的 Ubuntu 20.04 Noetic 开发环境（catkin、rosbag、PCL、pcl_ros、cv_bridge、image_transport、eigen_conversions、tf、OpenCV）。构建和运行使用相同的挂载路径，从工作区根目录执行。重复运行使用新的输入目录。

```bash
bash build.sh
bash run.sh input
```

构建固定上游源码版本，沿用官方 avia.yaml 的估计参数。AS2 使用 Pandar128 处理器，适配 float32 强度、秒级绝对点时间、128 线和现有近盲区。雷达与 IMU 同系，传给前端的是 `body_from_optical` 的逆变换。图像时间为 PTS 加录包偏移，已去畸变，前端不重复校时。按上游同步器在图像时刻切分扫描，输出视觉更新后的位姿和同一时刻的完整去畸变点云。初始化和末尾未获传感器覆盖的图像可能没有输出。

回到仓库根目录读取结果。仅正常退出才有 `result/complete`。`poses.txt` 每行依次为整数纳秒、xyz 米、四元数 xyzw 和点数。`body.f32` 按行顺序连续存放小端 float32 的 body 系 XYZ 米。

```bash
python simulation/fastlivo2/survey.py /tmp/as2-livo/input
```

可选的 `--map` 复用 RegisteredSurvey 和纯激光 RTAB-Map 后端，视觉只在前端融合。需使用已有离线 RTAB-Map worker、静态点云环境和实测的 `$AS2_HOME/config/navigation-frames.json`。输出目录必须尚不存在。为兼容工作台保留 `fastlio.pcd` 文件名，前端来源见 `poses.json`。

```bash
export AS2_STATIC_SCRIPT="$PWD/scripts/mapping/static_cloud.py"
export AS2_STATIC_PACKAGES="$HOME/.local/share/as2-static/pkgs"
python simulation/fastlivo2/survey.py /tmp/as2-livo/input --map /tmp/as2-livo-map
```
