# AS2 独立工具

## Orin 开机校时

这台 Orin 的 Tegra 时钟断电后从零计时，电源管理芯片的 `nvvrs-pseq-rtc` 保留 UTC 时间。先在 Orin 上用 `cat /sys/class/rtc/rtc*/name` 核对驱动，对相应设备执行 `date -u -d "@$(cat /sys/class/rtc/rtc0/since_epoch)"` 核对日期。设备编号可能不同。

将 [as2-rtc.service](../../onboard/deployment/common/as2-rtc.service) 复制到 Orin，执行以下命令。下次开机在系统初始化完成前按驱动名读取硬件时间，仅向前校时，保留 NTP。不要在导航、录包或建图期间手动启动该服务。

```bash
sudo install -m 0644 as2-rtc.service /etc/systemd/system/
sudo systemctl enable as2-rtc.service
```

重启后用 `journalctl -b -u as2-rtc.service` 和 `date -Is` 核对。用 `sudo systemctl disable as2-rtc.service` 取消后续开机校时。若断电后电源管理时钟也丢失日期，需要检查 RTC 供电或接入可用的网络时间源。

## 机载诊断、地图与日志

在 Orin 上安装导航和域桥后，把 `onboard/navigation/mission/` 下的 `inspect_nav.py`、`as2-inspect.service`、`install-inspect.sh` 放在同一目录，以运行导航的用户执行 `bash install-inspect.sh`。安装器只重启查询服务。可用 `systemctl --user disable --now as2-inspect` 停用。日志来源按所选地图目录中的实际文件列出。

工作台通过局域网连接 AS2，在「真机巡检」中展开「机载诊断、地图与日志」。刷新可查看机载时间、负载、内存、磁盘和地图文件清单。选中同 ID 的本地地图会清空未提交的巡检点，实际加载仍需单独操作。日志按地图和模块读取，最多显示最近 12 行、1200 字符，可能包含上次运行的记录。

查询经 uSLAM 的 `as2inspect/` 与 `AS2INSPECT` 消息传递。已接入同一消息通道的客户端可能看到回包，日志仅限固定导航模块。Python 单连接工具在握手阶段限定本机和对端地址，共用一个 ICE 传输；网页连接独立使用浏览器 WebRTC。

## AS2 WebRTC 客户端扩展

[扩展包](../../workstation/communication/webrtc/) 继承 `unitree-webrtc-sdk==1.3.1`。从仓库根目录运行脚本可按下面的写法复用现有连接。在 `workstation/` 内运行脚本时改用 `from communication.webrtc.sdk import ...`。不会改写虚拟环境或替换第三方模块。

```python
from workstation.communication.webrtc.sdk import SportClient, AsyncSportClient, AudioClient, AsyncAudioClient

def read_state(connection):
    sport = SportClient(connection=connection)
    sport.SetTimeout(2)
    sport.Init()
    return sport.GetState()  # (code, state)

async def read_state_async(connection):
    sport = AsyncSportClient(connection=connection)
    sport.Init()
    return await sport.GetState()
```

对照范围为宇树 [Python SportClient](https://github.com/unitreerobotics/unitree_sdk2_python/blob/814556d15970dd2ecf1c9984e845ca02ab07e206/unitree_sdk2py/as2/sport/sport_client.py)、[C++ SportClient](https://github.com/unitreerobotics/unitree_sdk2/blob/b7fec6020eb93d4c059a6edf19905e12a75a8d3d/include/unitree/robot/as2/sport/sport_client.hpp) 和 [C++ AudioClient](https://github.com/unitreerobotics/unitree_sdk2/blob/b7fec6020eb93d4c059a6edf19905e12a75a8d3d/include/unitree/robot/as2/audio/audio_client.hpp) 的公开业务方法。保留 WebRTC 调用约定，写操作返回整数码，查询返回二元组，异步客户端的 `Move` 仍为同步入队。

| 服务 | API ID | 扩展或兼容处理 | 真机限制 |
| --- | --- | --- | --- |
| sport | 1009 | `BodyPosition(x, y, z, yaw)` | 仅回执，无法确认位移 |
| sport | 1020 / 1021 | `FrontFlip()` / `BackFlip()` | 组合键逐次确认，WebRTC 支持待验证 |
| sport | 1027 | `Handshake()` 和 `HandShake()` 共用实现 | 沿用原接口 |
| sport | 1040 | `SetAutoRecovery(enabled)` 和 `SetAutoRecover(enabled)` 共用实现 | 避免同步别名重复进入事件循环 |
| voice | 1003 | `PlayStream(app_name, stream_id, pcm_data)` | 仅保留方法登记编号，音频统一走 WebRTC 发送音轨 |

[运动文档](https://legion1581.github.io/unitree_webrtc_sdk/as2/sport/) 把 POSE、FRONT_FLIP 和 BACK_FLIP 列为 API 无法进入的状态。客户端会按 SDK2 协议发出请求并返回实际状态码。注册、离线测试通过或返回 0 均不能证明固件执行了动作。[桥接限制](https://legion1581.github.io/unitree_webrtc_sdk/as2/#not-available-over-webrtc) 还包括低层电机指令、全速状态流和语音识别。voice 1002 在官方头文件中只有编号，没有公开调用方法。

### 实时音频播放

沿用[宇树 AS2 示例](https://github.com/unitreerobotics/unitree_sdk2/blob/b7fec6020eb93d4c059a6edf19905e12a75a8d3d/example/as2/audio/as2_audio_client_example.cpp)的输入格式，传入 16 kHz 单声道有符号 16 位小端 PCM 字节，不含 WAV 文件头。同一次播放的所有分块使用相同的应用名和流 ID。

```python
# 仅独立音频工具使用此扩展。工作台由浏览器发送音频。
from workstation.communication.audio.audio_client import AudioClient, AsyncAudioClient
audio = AudioClient(connection=connection)
audio.Init()
code = audio.PlayStream("assistant", "reply-1", pcm_chunk)
# 需要打断时再调用 audio.PlayStop("assistant")
```

`AsyncAudioClient` 的 `Init()` 仍同步执行，播放和停止分别用 `await audio.PlayStream(...)` 和 `await audio.PlayStop(...)`。无需选择传输方式。客户端直接复用 [AudioPlayer](https://legion1581.github.io/unitree_webrtc_sdk/go2/media/#audioplayer) 的底层音轨类，将音频转换为 48 kHz 双声道并按 20 ms 帧发送。方法不会发送 voice 1003 请求，也不会保存临时文件。

- 每条连接第一次播放默认先发送 9 秒静音，可在构造客户端时用 `warmup` 调整。首次创建音轨的客户端决定预热时长。缩短预热可能截掉开头，AS2 实际需要的时长待真机确认。
- 返回 `0` 代表已入队。未初始化返回 `3103`，连接或发送音轨不可用返回 `3102`。音频格式错误、另一条流占用或待播放输入超过 30 秒返回 `100`。客户端不会自动重发。
- `PlayStop(app_name)` 丢弃该应用尚未发送的音频，已发出的声音可能短暂延续。省略应用名会停止当前流。没有活动流时沿用 SDK 的原生停止接口。重连使用新音轨，旧队列不会补播。

统一平台启动时不需要手动运行以下工具。

- `scripts/data/segment-as2-bag.py` 拆分和校验录包，`scripts/data/check-as2-bag.py` 检查完整性和传感器时序。
- `scripts/data/export-demo.py` 将已有仿真轨迹导出为训练数据，`scripts/mapping/export-map-viewer.py` 将地图和轨迹打包为本地查看器。
- `scripts/simulation/models/build-as2-twin.py` 从模型源文件重新生成三维资源。仓库已包含显示所需的资源。

## macOS 独立点云页

这个工具支持自定义 DDS 话题、单播地址和 SSH 相机转发。默认端口与工作台相同，同时运行时请在下面的启动命令末尾加 `--port 8781`，并访问 `http://127.0.0.1:8781/pointcloud`。

准备 uv、CMake、Git 和 C 编译工具链。连接有线网络后，在仓库根目录运行以下命令，先确认到设备的路由确实经过有线网口。若设备地址不同，请替换示例地址。

```bash
./scripts/setup/setup-pointcloud.sh
iface=$(route -n get 192.168.123.18 | awk '/interface:/{print $2}')
UV_CACHE_DIR="$PWD/.cache/uv" uv run --project dependencies/python --locked --no-sync python scripts/launch/as2-pointcloud.py --interface "$iface" --list-topics
UV_CACHE_DIR="$PWD/.cache/uv" uv run --project dependencies/python --locked --no-sync python scripts/launch/as2-pointcloud.py --interface "$iface"
```

打开[本地点云页](http://127.0.0.1:8765/pointcloud)。默认话题为 `rt/utlidar/cloud_livox_mid360`，可用 `--topic` 和 `--domain` 调整。若发现不到雷达，在机载端运行 `scripts/communication/inspect-as2-ros.sh`，从 `lidar_driver` 的发现记录中读取当前单播地址，通过 `--peer IP:端口` 指定。设备重启后端口可能变化。

点云可独立使用。动作控制和前置相机另需通过 SSH 将本机回环端口 8766、8767 分别转发到机载同名端口。在机载 SDK 的 Python 3.10 或更高版本环境中先运行 `python3 -m pip install -r dependencies/python/http.txt`。机载相机服务用 `python3 workstation/app/standalone/server.py --camera-only --interface eth0` 启动，网口按设备实际配置选择。
