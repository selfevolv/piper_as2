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

生成并核对包含脚本、依赖清单和原生程序的 SHA256SUMS。将新目录上传至 releases 下，按 requirements-arm64.txt 将对应的 aarch64 wheel 放入 wheels。以 unitree 身份执行 `bash releases/<版本>/install-runtime.sh`。安装器离线核验依赖摘要，创建该版本专属的 runtime 并运行启动检查。不要在 current 中就地安装或修改系统 Python。

### 切换与回退

首次迁移时在采集空闲并持有 logs/acquire.lock 的条件下，备份旧的启动覆盖到生效目录之外或子目录中。将 current 指向已核验的新发布，previous 指向原发布。系统服务只保留一份 mapping.conf，安装为 /etc/systemd/system/as2-onboard.service.d/90-mapping.conf。重新加载 systemd 并重启 as2-onboard.service。旧版依赖保留到不再需要回退为止。

后续在 mapping 目录下运行本目录的 switch-mapping.sh。确认没有采集、补采或巡检任务后执行 `bash switch-mapping.sh <版本>`，需要恢复上一版时执行 `bash switch-mapping.sh --rollback`。脚本检查采集锁、文件摘要和运行环境，原子切换 current，核对进程路径与看门狗心跳。启动失败时恢复原入口。切换后通过 as2map/status 核对 liveMapping 和 cleanupOptions。机载管理页若只读取 onboard-current，可能显示旧版本号，应以 mapping/current 和实际进程为准。
