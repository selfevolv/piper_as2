## AS2 机械狗测试 · 8503 平台集成

进入「真机设备 → 设备测试 → 机械狗测试」。[集成源码](AS2-8503/) · [安装和联调说明](AS2-8503/交接说明.txt)

# 直连机械狗
直接用网线把机械狗接到电脑上
```
ssh unitree@192.168.123.18
```

# 路由器方式连接
```
ssh -b 192.168.123.99 unitree@192.168.123.18
```
“192.168.123.99”是我的有线网口
在 SSH 提示时输入设备密码。

## AS2 实时点云网页（macOS）

在项目根目录安装依赖。需要 Mac 上已有 `uv`、CMake、Git 和 C 编译工具链。脚本把 Cyclone DDS 及下载缓存放在项目的 `.cache/`，由 uv 把 Python 依赖安装到项目的 `.venv/`。

```bash
./script/setup-pointcloud.sh
```

用网线连接 AS2，通过 `route -n get 192.168.123.18` 查看实际有线网口。当前 Mac 使用 `en8`。

```bash
UV_CACHE_DIR="$PWD/.cache/uv" uv run --locked --no-sync python script/as2-pointcloud.py \
  --interface en8 --peer 192.168.123.161:60361
```

打开 <http://127.0.0.1:8765>，在「机械狗测试」右侧点击「机械狗点云测试」。拖动旋转，滚轮缩放。点云通过 DDS 读取，网页与数据接口只监听 Mac 的回环地址。按 `Ctrl+C` 结束。

首页的动作控制沿用机载控制服务，需要通过 SSH 将 Mac 的 `127.0.0.1:8766` 转发到机载电脑的 `127.0.0.1:8766`。点云可独立于控制隧道使用。

「机械狗相机测试」显示前置相机实时画面。使用机载 SDK 的 Python 在机载电脑启动只读相机服务，将 Mac 的 `127.0.0.1:8767` 通过 SSH 转发到机载电脑的 `127.0.0.1:8767`。

```bash
python3 web/server.py --camera-only --interface eth0
```

默认订阅 `rt/utlidar/cloud_livox_mid360`。这台 AS2 的 ROS 2 对应话题为 `/utlidar/cloud_livox_mid360`、类型为 `sensor_msgs/msg/PointCloud2`。真机收到的坐标系名称为 `hesai_lidar`。页面显示点数、坐标系和接收帧号。断流超过 2 秒时清除旧点云并提示。

如果地址或话题有变化，可以扫描当前 DDS 发布者，再用 `--topic` 指定完整 DDS 话题。`--domain` 指定 DDS 域，`--port` 指定本地网页端口。

```bash
UV_CACHE_DIR="$PWD/.cache/uv" uv run --locked --no-sync python script/as2-pointcloud.py --interface en8 --list-topics
```

### 重新查询雷达发现地址

`192.168.123.161:60361` 是本次联调查到的运行期 DDS 地址，雷达服务或整机重启后，UDP 端口可能变化。若网页一直显示「等待点云」，先用上面的命令尝试普通发现。若仍未显示点云话题，通过本项目现有方式登录 `192.168.123.18`，在 SSH 会话中执行：

```bash
source /opt/ros/foxy/setup.bash
source ~/unitree_ros2/cyclonedds_ws/install/setup.bash
RMW_IMPLEMENTATION=rmw_cyclonedds_cpp \
CYCLONEDDS_URI='<CycloneDDS><Domain><Tracing><Verbosity>finest</Verbosity><OutputFile>stderr</OutputFile></Tracing></Domain></CycloneDDS>' \
timeout 8 ros2 topic list --no-daemon -t 2>&1 | grep -m1 'SPDP ST0.*"lidar_driver"'
```

找到日志中 `meta` 后的单播地址，例如 `udp/192.168.123.161:60361@3`。取其中的 `192.168.123.161:60361` 替换 Mac 启动命令里的 `--peer` 值。该查询仅用于发现地址，网页点云由 Mac 直接通过 DDS 接收。
