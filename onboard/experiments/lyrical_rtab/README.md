# AS2 Lyrical 机载建图

适配机载已安装的 `~/.local/as2-rtab/0.23.14-01a28892/survey`。保留该目录及同级 `install/lib`，原生 `worker` 通过 RUNPATH 加载其中的 RTAB-Map 0.23 库。该进程使用标准输入和文件，不参与 DDS。采集、预览、回放、FAST-LIO2 和网页适配器的 ROS 接口使用 Lyrical。

- 94 域的两个适配器复用 `/uslam/client_command` 和 `/uslam/server_log`。与原厂 0 域之间的字符串转发由外部桥负责。
- 启动建图时，193 域独立读取 JT128 广播。Lyrical 前缀缺少 rosbag2，`record.py` 将两路原始 CDR 写入 SQLite 和 v3 metadata。包内沿用旧版话题别名，实际订阅为 `/as2_nav/lidar_points`、`/as2_nav/lidar_imu`。
- 预览和离线回放依次使用 195 域。两个服务共用原有 `logs/acquire.lock` 和 `maps`、`recordings`、`logs`。新 RTAB 版本保存在 `lyrical-rtab/versions`。首次生成时若原有版本目录存在，则复制到此处。

## 准备与部署

将本目录的脚本上传至 `~/as2_platform/lyrical-rtab/`，仅在该目录未被服务使用时执行。生成器先校验五份上游源码的固定摘要、每处补丁目标的唯一性和生成脚本的语法，再写入目标目录。其余九个机载程序和辅助文件逐一校验复制前后的摘要，未固定它们的发行版摘要。原始发行版保持原状。

```bash
cd ~/as2_platform/lyrical-rtab
python3 prepare.py
bash run.sh --check
```

依赖同级 `lyrical-env.sh`、`lyrical-lio/fastlio_mapping` 及 `navigation-current` 内的 JT128 驱动、标定表和 FAST-LIO 配置。为系统服务 `as2-onboard.service` 和用户服务 `as2-rtab-capture.service` 分别添加以下覆盖，保留后者已有的 `AS2_RTAB_CAPTURE=1`。

```ini
[Service]
ExecStartPre=
ExecStartPre=/bin/bash /home/unitree/as2_platform/lyrical-rtab/run.sh --check
ExecStart=
ExecStart=/bin/bash /home/unitree/as2_platform/lyrical-rtab/run.sh
```

验证时检查两项服务的 READY 和看门狗，分别查询 `as2map/status` 和 `as2rtab/status`，验证预览、采集、回放、PCD 与栅格的读取。静止测试只能验证单节点建图，闭环和补采融合需独立验证。

回退时先结束建图，备份当前地图指针与新增版本，仅撤销本次覆盖，分别重新加载 systemd 系统和用户配置，恢复原先启用和运行状态。旧服务仍按原路径枚举版本，新增版本需另行迁入才能用于旧服务补采。

## 统一的 AS2MAP 建图发布

本节用于部署带 DUFOMap 的雷达建图服务，替代上文系统服务的启动覆盖。AS2SUR 补采仍使用原有的用户服务。ROS 和 FAST-LIO 使用机载 Lyrical 环境。动态点清理、栅格处理、墙线检测和地图导出共用同一套 Python 3.8 环境。墙线不足时保持原方向。RTAB-Map 与 DUFOMap 仍通过原生工作进程运行。

`~/as2_platform/mapping/` 下的 `current` 指向生效的 `releases/<版本>`，`previous` 指向上一版。每个发布目录同时包含入口、代码、原生程序和 runtime。wheels 是各版本共享的离线安装缓存。地图和录包仍保存在原来的 maps 和 recordings 中。

### 准备版本

在仓库根目录执行 `python onboard/experiments/lyrical_rtab/prepare_dufo.py <新目录>`。在 Linux 上用 GCC 13、ARM64 静态运行库及 liblzf、LZ4 头文件运行 `bash onboard/experiments/lyrical_rtab/build-dufo.sh <DUFOMap源码目录> <新目录>`。脚本核对 [DUFOMap 源码版本](https://github.com/Kin-Zhang/dufomap/tree/11325364c886e68d5e63de5c6ebfe40eec26e74d)。保留上游许可证。用 shared/memory_worker.cpp 针对设备已有的 RTAB-Map 0.23.14 构建 worker，沿用同机的 libpreview.so。

在原生程序构建完成后生成并核对包含脚本、依赖清单、原生程序、livo/SOURCES、livo/config/avia.yaml 和 livo/config/HILTI22.yaml 的 SHA256SUMS。将新目录上传至 releases 下，按 requirements-arm64.txt 将对应的 aarch64 wheel 放入 wheels。以 unitree 身份执行 `bash releases/<版本>/install-runtime.sh`。安装器离线核验依赖摘要，创建该版本专属的 runtime 并运行启动检查。不要在 current 中就地安装或修改系统 Python。

### FAST-LIVO2 实时真彩

新版本的 `run-dufo.sh` 使用 FAST-LIVO2 处理雷达、IMU 和前置相机。工作台「采集建图」沿用原有开始、结束和遥控入口。累计点云读取原生 `/cloud_registered`。手动建图持续到用户结束或设备保护介入，定时录制按选定时长结束。仅录制时保留原来的雷达预览。

AS2 试用版以 avia.yaml 为底，仅从同版本 HILTI22.yaml 引用 `imu.gyr_cov`、`vio.img_point_cov`、`vio.outlier_threshold`、`lio.min_eigen_value`、`lio.voxel_size` 和 `lio.max_points_num`。保留 JT128 采样与本机标定，关闭会跳过相机帧的 HILTI 数据集模式。雷达体素参数只用于内部位姿估计。每次采集的 as2.yaml 记录实际生效的配置，可与上一发布版对照。

原生程序使用 Boost.Asio 线程池分开执行输入预读和真彩写盘。融合线程按传感器原序消费，写盘线程依次提交每帧的 rosbag2 消息和 LZ4 副本，结束时等待末帧完成。队列满时等待，未处理的输入仍保留在录包中。雷达匹配时每个并行迭代独占一个标记字节及对应结果，循环结束后按输入索引收集匹配项。

在安装 runtime 之前，补齐以下内容。

1. 使用 [Stars-Js/FAST-LIVO2-Lyrical 的 ac791c2 版本](https://github.com/Stars-Js/FAST-LIVO2-Lyrical/tree/ac791c26017921c24925c567696b49e717a3d3c7)。在 Linux 仓库根目录运行 `bash onboard/experiments/lyrical_rtab/fastlivo2/prepare.sh <新目录>/livo`。上传后，在 Orin 的 `mapping/releases/<版本>/livo` 运行 `bash build.sh`。脚本使用机载独立 Lyrical 前缀、系统 PCL 1.10、OpenCV 4、Eigen、SQLite、LZ4 和 zlib 开发库。在此机上无需安装系统级 Lyrical。JT128、IMU 和相机由现有录制进程通过管道输入，数据按曝光时间对齐。AS2 适配用原生 ROS 2 消息和 vikit 针孔模型，省去 Livox 驱动和图像传输插件。域 195 仅使用回环网络。系统 Python 需能导入 OpenCV、NumPy、GStreamer 和 GI。
2. 使用同一台机器、同一相机安装和视频链路上已核验的标定。在包含已准备脚本的版本目录运行 `/usr/bin/python3 -B livo_camera.py --export <转换目录>/source.json <新文件>`，核对后将新文件作为 `~/as2_platform/config/fastlivo2-camera.json`。导出只新建文件。使用 `convert.py` 写到最外层的 `offset_ns`，曝光时间取相机 PTS 加该偏移，单位为纳秒。内层初值和仓库的估计内参不能直接用于实时着色。改变相机安装、解码路径或时钟关系后应重新核验。此文件和已测的 `config/navigation-frames.json` 分别描述相机到机体、机体到机座的变换。
   如经明确授权使用试用参数，只将注明几何估计和时钟来源的 `trial-camera.json` 放在该发布目录并纳入 SHA256SUMS。它在该版本内优先于正式配置。试用结果可能出现重影与位姿偏差，不作为已标定的导航输入。
3. 更新工作台的 webrtc 依赖及前端。真彩按原生帧通过 OpenSSH 回传，两种连接均校验已配对主机公钥并使用个人登录身份。有线模式直连 Orin，必要时可在项目 `.env` 用 `AS2_ORIN_STREAM_IP` 指定有线地址。无线模式通过当前浏览器已配对的 AS2 WebRTC 会话和机载 SSH 转接服务传输，无需 Orin 单独接入 Wi-Fi。更换连接方式后，在工作台重新连接同一台 AS2 并打开采集页，工作台会从上一个完整帧继续。无线转接与遥控共享链路，实际吞吐不足时帧会积压，机载仍按序存档。

雷达和 IMU 原包、相机 SQLite 存于 `recordings/`。机载 `maps/<任务>-<版本>/result/rgb/` 以 rosbag2 SQLite 格式保留非空原生消息，记录时间为曝光时间，消息头保留原值，`maps/<任务>.rgb/` 保存每一非空帧的无损传输副本。独立读进程只发送完整文件，网络背压不进入建图和遥控回调。工作台在 `AS2_RESOURCE_HOME/fastlivo2/<任务>/` 按顺序校验并存档，可在「本机真彩地图」重新打开。导航 PCD、RTAB-Map 数据库及栅格单独存放。`poses.json` 中的 `nativeRgb.poses` 和 `poses` 按同一曝光时间对应前端原始位姿与优化位姿。闭环修正和静态清理只用于导航结果。

### 切换与回退

首次迁移时在采集空闲并持有 logs/acquire.lock 的条件下，备份旧的启动覆盖到生效目录之外或子目录中。将 current 指向已核验的新发布，previous 指向原发布。系统服务只保留一份 mapping.conf，安装为 /etc/systemd/system/as2-onboard.service.d/90-mapping.conf。重新加载 systemd 并重启 as2-onboard.service。旧版依赖保留到不再需要回退为止。

后续在 mapping 目录下运行本目录的 switch-mapping.sh。确认没有采集、补采或巡检任务后执行 `bash switch-mapping.sh <版本>`，需要恢复上一版时执行 `bash switch-mapping.sh --rollback`。脚本检查采集锁、文件摘要和运行环境，原子切换 current，核对进程路径与看门狗心跳。启动失败时恢复原入口。切换后通过 as2map/status 核对 liveMapping、rgbMapping 和 manualStop。机载管理页若只读取 onboard-current，可能显示旧版本号，应以 mapping/current 和实际进程为准。
