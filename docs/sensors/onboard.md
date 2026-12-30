# AS2 EDU 机载采集和实时建图

机载 Orin Nano 通过系统级 `as2-onboard.service` 以普通用户 `unitree` 开机待命，按任务启动采集和建图。工作目录为 `~/as2_platform`，权限 0700。Windows 使用已核对主机密钥的 `as2-edu` SSH 别名。机载 eth0 的 `as2-internal` 固定为 `192.168.123.18/24`，不接管默认路由。

## 使用

在 Windows 仓库根目录运行。机器已部署，日常不需要重新安装。

```powershell
$python = '.\.venvs\webrtc\Scripts\python.exe'
$tool = 'scripts/deployment/deploy-as2.py'
& $python $tool status
& $python $tool pair --seconds 20
& $python $tool record --seconds 30
& $python $tool logs
```

录制结束后输出目录和消息数。需要生成地图时，在工作台的「采集建图」开启实时建图。

- `idle` 测系统基线，`imu` 仅收 IMU，`pair` 同收点云和 IMU，`record` 使用 Foxy rosbag2，`lio-idle` 仅初始化 FAST-LIO。计时范围 5 至 120 秒。机载端有互斥锁，避免本工具同时启用多份读端。
- 原有双流模式只读取域 0 下的 `/utlidar/cloud_livox_mid360` 和 `/utlidar/imu_livox_mid360`。IMU 订阅队列深度 256，点云 5。脚本会校验 CycloneDDS 0.10.2。录制按收到时间写入原始 CDR，定时发送 SIGINT 停止录制，检查 SQLite 和元数据计数是否一致。
- FAST-LIO 在独立域 74 运行，CycloneDDS 绑定 `lo`，关闭组播，发现地址仅 127.0.0.1。建图进程增量读取已写入 SQLite 的传感器消息，校验消息类型、帧名、点云字段、线号、逐点时间和 IMU 数值。只处理首尾均有 IMU 覆盖的扫描。
- 点云间隔超过 150 ms、IMU 间隔超过 20 ms 或时间戳不递增时，实时建图失败。录制独立继续，结束后可同步原包。
- 机载 `logs/<标签>.json` 保留采样和汇总，`logs/<标签>.log` 保留程序输出及里程计数。原包保存在 `recordings/`，不会自动上传。录制前检查空间，运行时若系统可用内存低于 1.5 GiB 或可用磁盘低于 3 GiB，终止本次测试。没有自动清理原包的任务。

## 部署维护

### Orin 接收缓冲

本机已将 [99-as2-dds.conf](../../onboard/communication/99-as2-dds.conf) 安装到 `/etc/sysctl.d/`，由 `systemd-sysctl` 在开机时加载。参数沿用 [AS2 现场修复记录](https://github.com/yaochenseu/unitree_dog/blob/29934eafa6d83ee510874ac9080263d627bf60e4/as2_nav/docs/b_mode_fixes_2026-12-04.md#L9-L15)。接收缓冲上限为 25 MiB，新建套接字默认值为 8 MiB，IPv4 分片重组高水位为 64 MiB。作用范围为整台 Orin，已有套接字的缓冲大小不会随默认值更新。

重装系统时单独部署这份主机配置。将文件传到 Orin 的 `~/as2_platform/`，在 Orin 上执行以下命令。日常升级建图服务不需要重复安装。

```bash
sudo install -o root -g root -m 0644 ~/as2_platform/99-as2-dds.conf /etc/sysctl.d/99-as2-dds.conf
sudo sysctl -p /etc/sysctl.d/99-as2-dds.conf
sysctl net.core.rmem_max net.core.rmem_default net.ipv4.ipfrag_high_thresh
```

新建采集进程后，比较采集前后 `/proc/net/snmp` 的 UDP `RcvbufErrors` 增量和点云时间戳间隔。2026-12-15 在 Orin Nano 8 GB 上静止验证，三次独立订阅合计 1,206 帧，约 10 Hz，接收缓冲错误增量为零。此前百兆链路导致的持续积压在重新插紧短网线后已经消失。两类问题应分开排查。

### 建图服务

```powershell
& $python $tool install
# 仅在新板没有 fast_lio 源码时
& $python $tool stage-lio
& $python $tool build-lio
```

`install` 仅更新独立命令行工具，核对允许列表中的脚本和配置的 SHA-256、语法，再切换 `current`。`rollback` 只将该指针切回上一版。依赖现有 Foxy、PCL、Eigen、rosbag2、NumPy、colcon、宇树工作区和 CycloneDDS。

工作台使用的常驻服务由 `& $python $tool install-slam` 单独更新，指向 `onboard-current`。仅在确认设备空闲后部署。运行 `& $python $tool verify-slam` 可检查固定地址、自启配置、主进程与持续心跳。现用 Orin 已移除 Docker 和旧 Zenoh 用户服务。录包与地图独立保存在 `recordings/` 和 `maps/`，更新服务不会替换这些目录。

两种安装命令均在 Orin 上用 C++17、pkg-config、PCL 1.10 和 Eigen 编译 `preview.cpp`，先试编码再切换版本。仅录制时，预览进程在隔离域接收 FAST-LIO 的 `/cloud_registered`，以固定原点累积体素中心。每次发送一幅无颜色的 [PCL 八叉树独立帧](https://pointclouds.org/documentation/tutorials/compression.html)，携带分辨率和坐标边界。传输清单的 `encoding` 为 `pcl-octree`，`size` 是压缩字节数，`points` 是解码后的体素数。两条链路均校验 SHA-256，浏览器直接解码。预览采用有损量化，录包和最终 PCD 不经过预览编码器。

**实时清理动态点** 在「采集建图」的「实时建图」下默认开启，可在开始前关闭，采集中锁定。关闭后预览累积配准点云，最终建图仍执行完整清理。旧机载服务未提供此选项时隐藏开关。开启后，独立进程从同一份临时文件读取 FAST-LIO 去畸变的 `/cloud_registered_body`。每帧和 `/Odometry` 严格同戳，按固定位姿外参换算雷达原点。DUFOMap 逐帧更新，按原预览节奏重新分类历史体素并对静态格心做 SOR。每次发送完整的 PCL 快照，接收端直接替换，允许历史点消失。预览与最终精修分开，预览以里程计为准，最终地图使用 RTAB-Map 优化后的观测重新清理。若预览提示异常，检查机载服务日志。原始录包和精修输入独立保留。

`stage-lio` 从 Windows 上的 Git 对象导出锁定的 [Hesai FAST-LIO ROS2](https://github.com/HesaiTechnology-Spatial-Perception/FAST_LIO_Hesai/tree/2783882405484c0c852eaffc3b07b26d1fff2556) 和 [ikd-Tree](https://github.com/hku-mars/ikd-Tree/tree/e2e3f4e9d3b95a9e66b1ba83dc98d4a05ed8a3c4)，包含原始许可声明。不会覆盖现有源码。根据本机 Foxy 环境调整 tf2_ros、PCL filters、Trigger 回调和隔离回放的订阅可靠性。单线程低优先级构建，限制编译进程虚拟地址空间。首次部署先手工上传同版本源码，之后补充了自动打包命令，已在电脑上验证归档生成。

### 累计地图预览延迟

FAST-LIO 预览约每 1.5 秒生成一张快照。建图服务每 45 ms 检查本地文件变化并通知工作台。收到读取请求时，服务立即返回一个窗口的数据，不等待下一次文件检查。工作台按清单中的分块长度连续请求后续窗口，缺块时从缺口重试，整张快照通过 SHA-256 校验后才替换画面。完整 PCD 和轨迹也使用这个传输流程。FAST-LIVO2 原生真彩单独走[逐帧 SSH 传输](../../onboard/experiments/lyrical_rtab/README.md#fast-livo2-实时真彩)。

测量时用快照 SHA-256 匹配生成、通知、请求与校验事件，再关联浏览器显示。2026-12-15 静止有线测试中，两轮各生成 19 张快照，页面显示数由 14 增至 19，生成至显示的中位耗时从 1.90 秒降至 0.25 秒，显示更新间隔中位数从 2.37 秒降至 1.52 秒。测试通过 SSH 转接机载 uSLAM 消息，未覆盖无线链路。该耗时从累计快照生成后开始计量，不含此前的扫描、建图和编码。


## 机体状态联合录制（本地开发版，尚未部署）

先用 `scripts/deployment/deploy-as2.py inspect-sensors` 只读检查固定 SSH 别名对应的 Orin。只列出指定 ROS 工作空间和配置目录内的候选路径及消息接口，未找到不能排除其他位置。核对配置时要确认父子帧和变换方向，FAST-LIO 的雷达与 IMU 参数不能直接当作 base_link 安装外参。

在新版本部署后，`body --seconds 20` 用于静止试录，`arm-body` 沿用原有拔线触发逻辑，固定 120 秒，SSH 中断也可能触发。两者均不控制运动。原 paced 和 arm 继续只录双流。body 在域 0 订阅以下内容。

| 话题 | 记录内容 |
| --- | --- |
| /utlidar/cloud_livox_mid360、/utlidar/imu_livox_mid360 | 必需，沿用 paced 的完整扫描选取、连续雷达 IMU 和时序统计 |
| /lf/lowstate | 必需，unitree_hg/msg/LowState，机体 IMU、四元数、电机槽位的角度和速度、tick |
| /lf/sportmodestate | 必需，unitree_go/msg/SportModeState，位置、速度、足端位置和力等原始字段 |
| /tf、/tf_static、/joint_states | 有发布且 QoS 匹配时保存，静态 TF 订阅使用 transient local |

采用本机历史实测约 20 Hz 的两路低频状态控制负载，能否支持运动标定还需实测。四个必需流任一路不足两条则报错，非空部分包留存诊断。录制时间是接收时刻，原始 CDR 不变。tick 没有假定单位，运动状态历史上存在零时间戳。足端力字段不等于已验证的接触状态，机体位置也不等于地图真值。

网页 DDS 和桥接录制可勾选已订阅且有样本的上述状态及对应高频话题，WebRTC 不生成原始 CDR。低层消息也带遥控器原始字段，录包留在本机。网页预览仍以雷达为主。新版服务需重新加载 Python 代码后生效。

在 Windows 端使用 `.\.venvs\dds310\Scripts\python.exe -B scripts/data/body_inventory.py <录包.db3>` 检查接收频率、缺流、异常四元数、tick 变化、零时间戳、足端力非零样本以及 TF 帧对。报告不会假定两个时钟已对齐。再用 scripts/verification/onboard_timing.py 对比双流基线。

## 前置单目与激光联合建图（实验）

适用于 Orin 上的工作台新建地图。默认保持原激光流程。按宇树 [As2 机身参数](https://doc-cdn.unitree.com/33/1393/zh/33_1393_zh) 和 [多媒体接口](https://doc-cdn.unitree.com/33/1410/zh/33_1410_zh)，相机传感器输出 1920×1080，实际从 eth0 订阅的 RTP/H.264 流为 1280×720、15 Hz，组播地址 230.1.1.1，端口 1720。两种分辨率不能混用内参。机身页中的相机安装系也不同于 OpenCV 光学系。

Orin 系统 Python 需能导入 cv2、gi 和 Gst 1.0，GStreamer 需提供 udpsrc、rtph264depay、h264parse、avdec_h264、videoconvert、jpegenc 和 appsink。由 install-slam 一同部署新版 Python 与 C++ 工作进程。每次开始任务时读取 ~/as2_platform/config/visual-survey.json，移走文件后新采集恢复激光模式。

### 取得标定

将配置设为 {"capture_only":true} 并使用机载仅录制模式。让棋盘在画面中央、边缘和四角以不同倾角出现。录包旁的 recordings/record-<任务号>.camera.sqlite 保存解码后重新编码的 JPEG、展示时间及配置快照。视频库留在机载盘，地图同步不含原视频。用支持 findChessboardCornersSB 的 OpenCV 在电脑上运行以下命令，列数和行数均指内角点。

~~~text
python scripts/mapping/calibrate_front.py <列数> <行数> <录制文件.camera.sqlite 或多张原始图片>
~~~

检查逐视角重投影误差，并用留出的图像核对边缘。只有内参的结果还缺少相机到雷达的刚体变换及时间标定。完整 JSON 使用以下字段，复算单次录包时可用同目录的 record-<任务号>.camera.json 覆盖快照。

| 字段 | 含义 |
| --- | --- |
| size | [1280,720] |
| model、intrinsics、distortion | OpenCV fisheye 或 plumb_bob，依次为 [fx,fy,cx,cy]（像素）和相应模型的畸变系数 |
| body_from_optical | 从光学系（右、下、前）到 FAST-LIO body 的 [x,y,z,qx,qy,qz,qw]，平移用米。需核对本机雷达轴向、安装和 FAST-LIO 外参 |
| time_sync | `openvins` 启用在线时间标定和运动补偿。省略或设为 `fixed` 保留原有固定偏移配对 |
| calibrate_camera | 默认关闭。在 `openvins` 和 `fisheye` 模式下设为 `true`，同时估计内参、四项畸变和相机到 IMU 的外参 |
| offset_ns | 雷达 IMU 时间减去视频展示时间，单位 ns。固定模式必填，OpenVINS 模式作为初值，省略时从零开始。展示时间由 GStreamer PTS 换算到 Orin 系统时钟，未直接测量曝光时刻 |
| max_skew_ns | 本次同步标定允许的配对残差，单位 ns。最近帧超过该误差时任务报错并保留录包 |

### OpenVINS 在线标定

用 [OpenVINS 独立库](https://github.com/rpng/open_vins/tree/69488123ed9362dd44b6f28e7f4680abbff1442b) 的单目惯性估计器。Orin 需 OpenCV 4、Eigen3、Boost 和 Ceres 开发包。将上述版本的源码放在 `~/as2_platform/open_vins`，在该目录构建库。安装器检测到库后随 `install-slam` 编译独立的 `camera_clock` 进程。

~~~bash
cmake -S ov_msckf -B ov_msckf/build -DENABLE_ROS=OFF -DENABLE_ARUCO_TAGS=OFF -DCMAKE_BUILD_TYPE=Release
cmake --build ov_msckf/build --target ov_msckf_lib
~~~

在已有相机配置里加入 `"time_sync": "openvins"`。需校准的相机内外参和共享时钟的雷达、IMU，沿用 FAST-LIO 的雷达与 IMU 同轴同原点配置。采集时读取同一录包已写入的 IMU 和相机灰度帧，仅标定时间时使用去畸变图像，沿用 OpenVINS 初始化和噪声默认值。建议起步前保持静止，随后正常移动并转向。采集页显示初始化状态及当前估计。录包旁的 `record-<任务号>.clock.jsonl` 按帧记录估计及滤波标准差，末行保存最终值和配置。初始化成功不代表已收敛。静止、纹理不足或初值偏差过大都可能使估计无效。

录制结束后用同一任务的最终偏移校正整段视频时间，再在相邻 FAST-LIO 位姿之间插值平移和旋转（SLERP），将相机光心和朝向变换到扫描时刻。深度投影、上色和 RTAB-Map 相机模型共用此变换。只选位姿覆盖范围内的图像，不外推。该模型估计一次录制的共同偏移，无法分离每帧的网络抖动和滚动快门效应。配置与记录不符或未初始化时不能按在线模式出图，保留原始录包。

### 鱼眼相机联合标定（实验）

在机载 `config/visual-survey.json` 中设置 `"time_sync": "openvins"` 和 `"calibrate_camera": true`，保留本机的 `max_skew_ns`。同时省略 `intrinsics` 和 `distortion` 即使用随 `install-slam` 发布的 [AS2 720p 初值](../../onboard/mapping/fastlio/as2-front-720p.json)。安装器不改写设备配置。显式配置的内外参和畸变优先，旧录包按各自的快照回放。OpenVINS 使用 CamEqui 模型读取未去畸变的灰度帧。

- 720p 内参初值为 [400, 400, 640, 360]。假设焦距 1.5 mm、像元 2.5 μm、1080p 全幅等比缩放且主点居中。像元尺寸来自候选芯片，未确认。
- 配套的鱼眼畸变初值为 [0.2606, 0, 0, 0]，根据水平 135° 和垂直 89° 视场角估算。四项均参与优化。使用其他焦距时需同时提供对应的畸变系数。
- 外参初值使用[宇树机身几何](https://doc-cdn.unitree.com/33/1393/zh/33_1393_zh)的相机和雷达标称位置、相机安装方向及 navigation-frames.json 中的 body 方向。假设机身与站立参考系轴向对齐、雷达和 IMU 原点重合，光学系右、下、前分别沿安装系 +Y、+X、−Z。若设备不满足这些假设，请提供实测变换。

逐帧估计保存在 `.clock.jsonl`，回放用当次最终参数重建去畸变映射，供 RTAB-Map、深度投影和点云上色共用。`poses.json` 的 `visual.initial` 和 `visual.calibration` 分别保留初值和使用值，不回写设备配置。OpenVINS 默认先验约束较强，初始化偏差大或运动激励不足时，估计可能偏离真值。应使用独立观测复核投影误差。

### 结果核对

机载新建图在 RTAB-Map 最终优化和静态点云清理完成后，用 OpenCV LSD 估计墙体方向。导出时统一旋转栅格、静态点云和整条轨迹。没有明确主方向时保留原方向。实时预览、原始 FAST-LIO 文件、RTAB-Map 数据库和 rays.txt 保留原坐标。安装前的 slam-check 会在机载 Python 环境检查线段检测和栅格重采样能力。

结果目录的 map.yaml 和 map.pgm 是转正后的 5 cm 栅格。poses.json 中 alignment.rotationDegrees 表示绕竖轴逆时针旋转的角度，未识别到方向时为 null。fastlio.pcd 和 poses 仍按雷达原生轴约定存储，左乘 alignment.levelFromCameraInit 可得到与栅格一致的水平坐标。机载建图使用 RTAB-Map LocalGridMaker 和 OccupancyGrid。poses.json 的 rtabGrid 携带同步的 YAML 文本和经 zlib 压缩、Base64 编码的 PGM，alignment.lidarHeight 给出地面参考高度。工作台核对同源录包时间并直接读取该栅格，跳过重复自动旋转。旧版机载任务未携带原图时不会重新投影，已保存地图仍可读取。机载端需同步更新 Python 和 worker。手动调角仍可用。

实时预览继续使用 FAST-LIO2。回放按关键帧时间取去畸变图像，按当帧姿态调整光学系，雷达投影保留每像素最近的光轴深度。RTAB-Map 使用 VisIcp，平面位姿图和激光栅格保持原有坐标约定。相机不提供稠密深度，运动时仍有帧间时间差。

查看机载结果目录的 camera-pairs.json 核对配对残差，status.json 中的 loopClosures 为 RTAB-Map 报告的回环次数，proximity 单独计数。poses.json 保存视觉配置和统计。DUFOMap 与 SOR 清理后，每个静态体素使用最后一次有效观测的颜色，未被相机观察到的体素为灰色。同步后的原始 PCD 使用打包 RGB，工作台以实色显示。栅格与定位仍使用 XYZ。尚未验证运动下的回环质量或真机通行。
