# AS2 EDU 数据采集中心

## 环境感知长期目标

- 让机器人看清周围的环境
- 让机器人识别可通行区域和可操作物体
- 让机器人及时发现环境变化

日常使用从[工作台](http://127.0.0.1:8765/sensors/)进入。主站负责浏览器 WebRTC 会话，独立的 Python 3.10 服务负责 DDS、数据管理和回放。启动工作台不会自动连接设备。

- [JT128 广播、光心和坐标约定](jt128-udp.md)
- [Orin 机载部署与录包](onboard.md)

## 通信边界

工作台把设备连接、只读传感器订阅和运动控制分开管理。保留原始消息时间戳、坐标系、话题、类型和录包来源。转发或回放时隔离设备域，避免把测试消息发布到真机。诊断丢帧时分别核对源时间、接收间隔和队列积压。发现设备话题不能证明控制链路已通过验收。

## 采集来源

| 页面选项 | 适用范围 |
|---|---|
| 本地 DDS 桥 | 同一采集进程内按只读话题清单订阅。无线模式未指定话题子集时，可勾选「仅连接机身」 |
| CycloneDDS 无线 | 使用指定无线接口和已配置的发现信息 |
| CycloneDDS 有线 | 使用直连接口和组播发现 |
| WebRTC | 在主站使用已有浏览器连接预览状态和视频 |

历史实测资料中的 Zenoh、7447 端口和旧媒体进程属于早期方案。当前 `bridge` 参数选择本地 DDS 采集配置，无需安装外部桥。旧的实测结果不能作为新版真机验收记录。

## Windows

按[安装说明](../../README.md)准备环境。日常启动使用 `.\scripts\launch\start-as2.ps1`。如需单独检查数据服务，可在主站停止后执行以下命令。

```powershell
Set-Location D:\EmbodiedAI\piper_as2
.\scripts\launch\start-as2-sensors.ps1 -Mode idle
```

仅在需要连接设备时选择采集来源。使用 `-Source` 指定无线接口，`-Wired` 指定直连接口，`-Domain` 指定 DDS 域。主站运行时不要重复启动独立服务。

### 无线网络与冷启动

1. 实测 Wi-Fi 为 192.168.1.89/24，AS2 STA 为 192.168.1.96，域 0 的发布者在 192.168.123.161。只在确认仍属于这台设备后沿用。`Get-NetAdapter -Physical`、`Get-NetIPAddress -AddressFamily IPv4` 和 `Get-NetRoute -DestinationPrefix 192.168.123.161/32` 可复核。
2. 本机现有临时 ActiveStore 主机路由经 .1.96 到 .123.161，仅针对这一个地址。重启电脑或 Wi-Fi 重新拨号后可能需要重建。启动脚本只检查，**不会自动提权**。经操作者批准后，才可用 `.\scripts\communication\as2-wifi-route.ps1 -Source 192.168.1.89 -Robot 192.168.1.96` 单独添加，追加 `-Remove` 撤销。两者会请求本机管理员权限，均不修改机器人、默认路由或防火墙。
3. 机器人重启、进程变化或首次搭建时，旧的单播端口可能失效。若缺少话题，先停采集，临时接回直连网线，确认 `ssh as2-edu` 可通过已核验的公钥访问 Jetson，必要时用现有 `scripts/communication/as2-ssh.ps1` 准备直连地址。`.\scripts\launch\start-as2-sensors.ps1 -Mode idle -RefreshPeers` 通过 SSH 执行只读 `inspect-as2-ros.sh`，验证关键发布者后更新本地 `.cache/sensors/jetson-current.txt`。断开 idle 服务、拔线，重启 bridge。这个封装尚未在拔线后重新接线复测，原始调查脚本已在机载机执行。不要把密码或私钥写入项目。
4. 当前无线 DDS 方案需要当次启动的发现信息。路由只验证了 .123.161 的 RTPS 数据，不能据此认定 .123.18 的 SSH 可以经 Wi-Fi 访问。仅用 WLAN 组播、只指定标准发现端口均不足以完整发现。机载网卡状况见选型报告。

### 录制、完整性、回放与回滚

先订阅并选择正在接收的 ROS 标准话题，再开始录制。后台原样保存收到的 CDR。显示颜色、浏览器点数限制不会影响录包，网络缺帧或排队丢弃会影响完整性。默认保存到 `data/recordings`，历史目录 `sensor-recordings` 继续可读。分片、存储目录及原件导出见[数据中心](../guides/data-center.md)。

```powershell
$bag = Get-ChildItem data/recordings -Directory | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($bag) { .\.venvs\dds310\Scripts\python.exe scripts/data/check-as2-bag.py $bag.FullName }
```

### 故障速查

| 现象 | 检查 |
|---|---|
| 话题可见无消息 | 依次检查发布者、接口、发现信息和有效帧计数 |
| 画面停顿、间隔变大 | 先减少全速订阅。查看积压、主动暂停、队列溢出和中断。WebGL 不可用时检查浏览器图形支持 |
| WebRTC 无视频 | 核对主站连接状态、设备地址和浏览器视频订阅 |
| 录制拒绝启动 | 核对剩余空间与已勾选标准话题。避免在接收速率很高时同时做大规模构建 |

### AS2 姿态数字孪生

右侧三维视图使用 [Unitree 官方 AS2 描述文件](https://github.com/unitreerobotics/unitree_ros/tree/42af0795621533717003885bdcbe1c88266a1ce4/robots/as2_description)。项目内的 `workstation/assets/as2/` 包含索引化网格、关节树和原始 BSD 3-Clause 许可证。原模型以米为单位，网页为区分连杆使用分色材质。可用 `.venvs/dds310/Scripts/python.exe scripts/simulation/models/build-as2-twin.py` 重建。

模型按同版本 MJCF 的 jointpos 顺序将 LowState 前 12 路 motor_state.q 映射到右前、左前、右后、左后，每腿依次为髋、大腿、小腿。角度以弧度表示。优先用 LowState 自带的 wxyz 四元数，缺失时使用有效的 SportModeState 姿态。实时页面沿用约 350 ms 的查询周期。缺少完整有效角度时隐藏腿部，缺少有效姿态时提示朝向未知，两者都不可用时隐藏模型。显示用地面以最低足端估算，模型以机身为中心，不表示全局位置、实际地形或接触力。

回放只读取所选录包。工作台的数字孪生和感知采集页的主画面放大后可以按 Esc 收起。启用关节点后悬停可查看关节名与角度。所有交互仅作用于本机画面。
