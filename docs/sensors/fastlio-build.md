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

## FAST-LIVO2 离线回放与 RTAB-Map 建图

[离线回放工具](../../simulation/fastlivo2/)在 ROS 1 Noetic 下单独构建，用官方 FAST-LIVO2 复算已关闭的 AS2 录包。机载实时真彩复用其中的曝光切分、整圈雷达组装和建图代码，部署步骤见[机载说明](../../onboard/experiments/lyrical_rtab/README.md#fast-livo2-实时真彩)。离线回放不会修改机载服务或当前地图。

准备同名录包目录（单个 db3）和相邻的 `.camera.sqlite`，以及[机载相机标定](onboard.md)要求的配置和 OpenVINS 最终结果或固定偏移。只录标定图像时先补齐 `.camera.json`。

在仓库根目录准备全新工作区。转换环境使用 Python 3.11+、NumPy、OpenCV 和 `rosbags==0.11.11`。中间 bag 包含未压缩的去畸变 BGR 图像，720p 15 Hz 每分钟仅图像约 2.5 GB。录包原件只读。

```bash
bash simulation/fastlivo2/prepare.sh /tmp/as2-livo
python simulation/fastlivo2/convert.py /data/recordings/record-001 /tmp/as2-livo/input
```

将该工作区挂载到仅启用回环网络的 Ubuntu 20.04 Noetic 开发环境（catkin、rosbag、PCL、pcl_ros、cv_bridge、image_transport、eigen_conversions、tf、OpenCV、liblz4-dev、zlib1g-dev）。构建和运行使用相同的挂载路径，从工作区根目录执行。重复运行使用新的输入目录。

```bash
bash build.sh
bash run.sh input
```

要在工作台回放原生真彩累计点云，运行时改用 `bash run.sh input --rgb`。可在 `--rgb` 后追加原有的 `--stream` 参数。适配器将 FAST-LIVO2 在相机视野内发布的非空 `/cloud_registered` 消息原样写到 `result/rgb.bag`，保留消息头的系统时间，使用对应曝光时间作为 bag 记录时间。用于 RTAB-Map 的整圈点云仍单独输出。

回到仓库根目录，用转换环境导出到工作台资源目录，文件名只用英文字母、数字、下划线和短横线。已有文件不会被覆盖。

```bash
python simulation/fastlivo2/rgb.py /tmp/as2-livo/input data/indexes/fastlivo2/office.rgb
```

构建前端并启动工作台后打开 [累计点云回放](http://127.0.0.1:8765/sensors/?rgb=office)，根据实际端口、`AS2_RESOURCE_HOME` 和文件名调整地址与导出路径。加上 `&scan=0` 可关闭当前扫描的红色标记。该页面按曝光时间累计原始观测，保留已加载帧供拖动回看，适合短录包。普通采集页仍使用实时数据。

`.rgb` 首行为 `AS2-XYZRGB-1` 格式的 JSON 元数据，其后逐帧存放小端曝光纳秒数（uint64）、点数（uint32）和逐点 XYZ（3 个 float32）、RGB（3 个 uint8）。每点 15 字节，只去除 PCL 对齐与未使用的字节，保持点序、坐标位模式和颜色。

[机载实时采集](../../onboard/experiments/lyrical_rtab/README.md#fast-livo2-实时真彩)使用独立的 `RGB1` 帧。40 字节小端头 `<4sIQI3fII` 依次为魔数、从 1 开始的帧号、曝光纳秒、点数、机体 XYZ、压缩长度、CRC32。先对前 36 字节和原始逐点 15 字节序列计算 CRC32，再按字节位置分成 15 个平面，以原点序拼成一个 LZ4 原始块。接收端逆重排后核对 CRC32，浏览器收到同一帧头和解压后的逐点数据，再校验一次。结束清单核对最后帧号、曝光时间和总点数。显示延迟依据机载最新帧年龄与曝光时间差估算，不包含状态消息本身在途的时间。

构建固定上游源码版本，沿用官方 avia.yaml 的估计参数。AS2 使用 Pandar128 处理器，适配 float32 强度、秒级绝对点时间、128 线和现有近盲区。雷达与 IMU 同系，传给前端的是 `body_from_optical` 的逆变换。图像时间为 PTS 加录包偏移，已去畸变，前端不重复校时。

`prepare.sh` 在构建副本应用[曝光切分补丁](../../simulation/fastlivo2/exposure.patch)。更新已有环境时需重新准备并构建。JT128 各消息内和跨消息的点时间须非递减。前端将过滤后各点的绝对时间转为整数纳秒，每次只取 `[上次曝光, 本次曝光)` 内的点，再换算成去畸变所需的相对毫秒。首段从扫描起点开始。单圈跨多次曝光时，未到时间的点留在原扫描中，下一次继续切分。最后一次曝光及其后的点没有下一段可用，不能提前并入末帧。切分以输入时间戳为准，实际曝光时刻的精度仍取决于相机校时。

适配器按每条 JT128 消息预处理后的点数恢复扫描边界，用各段视觉更新后的位姿将去畸变点统一到整圈结束后的首个可用曝光坐标系。一次曝光覆盖多圈时一起交付。初始化缺点的扫描和结束时未收齐的扫描不进入 RTAB-Map。升级上游时应复核去畸变是否保留点序和点数。

回到仓库根目录读取结果。仅正常退出才有 `result/complete`。`poses.txt` 每行依次为整数纳秒、xyz 米、四元数 xyzw 和点数。`body.f32` 按行顺序连续存放小端 float32 的 body 系 XYZ 米。点数为零的曝光仅保留轨迹，不占用点云字节，也不参与关键帧选择。旧版结果中的切片缺少原始扫描边界，需从 bag 重新运行前端。

```bash
python simulation/fastlivo2/survey.py /tmp/as2-livo/input
```

单独使用 `--map` 时复用 RegisteredSurvey 和纯激光 RTAB-Map 后端，视觉只在前端融合。需使用已有离线 RTAB-Map worker、静态点云环境和实测的 `$AS2_HOME/config/navigation-frames.json`。输出目录必须尚不存在。为兼容工作台保留 `fastlio.pcd` 文件名，前端来源见 `poses.json`。

```bash
export AS2_STATIC_SCRIPT="$PWD/scripts/mapping/static_cloud.py"
export AS2_STATIC_PACKAGES="$HOME/.local/share/as2-static/pkgs"
python simulation/fastlivo2/survey.py /tmp/as2-livo/input --map /tmp/as2-livo-map
```

### 前后端同时使用视觉

在隔离的 Noetic 工作区运行前端，在仓库环境运行后端。两端使用同一个输入目录和同一个命名管道。后端需设置上面的环境变量和 `AS2_RTAB_WORKER`，使用支持 `--visual` 的建图程序，并安装 OpenCV、NumPy、SciPy 和 Pillow。每次实验准备新目录。先在仓库根目录启动后端，等待前端打开管道。

```bash
mkfifo /tmp/as2-livo/input/frames
python simulation/fastlivo2/survey.py /tmp/as2-livo/input \
  --stream /tmp/as2-livo/input/frames --map /tmp/as2-visual-map
```

在 Noetic 工作区另外运行 `bash run.sh input --stream input/frames` 回放。要接收实时 ROS 话题，改用 `bash run.sh input --live --stream input/frames`。两种模式都使用同一份标定生成的 `as2.yaml` 和 `source.json`。实时输入必须和转换后的 bag 一致，向隔离的 ROS master 发布 `/lidar_points`、`/lidar_imu` 和 `/front/image`。图像须为去畸变的 1280×720 BGR，时间戳已按同一标定偏移校正至雷达时钟，不重复加偏移。按原速验证时可在同一 ROS 环境执行 `rosbag play input/as2.bag`。上游停止后，等前端处理完已覆盖的帧，再用 `rosnode kill /laserMapping` 正常结束，等待后端导出。

前端在 `/as2/livo/pose` 发布视觉更新后的位姿，参考系为 camera_init。管道与文件使用同一组扫描。点数为零时管道只传位姿头，其他曝光同时传递机体系点云和未绘制特征的图像。前端和后端需同步更新。后端按原有关键帧规则提取视觉特征，使用 VisIcp 验证约束，二维栅格继续使用激光。管道和后端队列会产生背压，需在目标硬件评估延迟。若管道中断，后端拒绝将残缺数据作为完整地图导出。

核对 `status.json` 中的 `loopClosures` 和 `proximity`，并检查 `memory.db` 的 Link 约束。相同曝光帧的配对残差为零只说明软件使用了同一帧，无法证明传感器物理同步准确。此入口不切换机载 ROS 2 服务，也不向导航发布控制指令。
