# AS2 开发索引

## 机器狗长期目标与交接

保持六个业务模块和公共通信。沿入口、调用方、数据归属和部署关系去重。每种能力尽量只保留一套正式算法、一份默认配置、一个操作界面和一个可信结果来源。调整目录时同步更新[首页源码导航](../../README.md#源码导航)和本文链接。离线验收、真机操作和版本交付遵循[开发约定](../../AGENTS.md)。

- **执行基准**　[机载冻结清单](../../onboard/navigation/config/configuration.json)决定默认配置。仿真保留时钟、路径、标定、模拟传感器、执行器及环境隔离，其他控制器和路网等走显式实验入口。T01、T12 离线实跑均无接触，最大到站误差分别为 1.87、3.19 cm。[评测位置线](../navigation/navigation-bench.md)为 4 cm，Nav2 到站参数仍为 3.2 cm。规划轮廓与独立停障区保持各自配置。
- **界面与状态**　自主导航共用[二维地图](../../frontend/shared/renderers/map.js)、[站点与路线](../../frontend/navigation/patrol/NavigationPanel.vue)和[任务按钮](../../frontend/navigation/mission/NavigationActions.vue)。只展示执行端回传。草稿和地图版本分环境管理，切页不代表机载任务停止。[切换回归](../../tests/browser/browser-navigation-environments.cjs)使用本地模拟响应。
- **建图证据**　[实时建图](../sensors/onboard.md)同步同次 FAST-LIO 点云、轨迹和 RTAB-Map 原生二维栅格。[工作台](../../workstation/mapping/registration/lio_projection.py)校验录包扫描结束时间、轨迹和坐标变换。旧任务缺少原生栅格时保留已有文件，不从点云重算。
- **实录复核**　办公室 record-c1cb0fde19f1 有 1196 帧点云、23923 条 IMU，1195 帧完整覆盖，1192 个位姿匹配，333555 点。两次完整回放的点云摘要及位姿逐条一致。导入、打包和本地解包后，栅格与轨迹一致，点云变换最大数值差小于 0.000001 m。独立 ICP 在第 312 帧中断。该样本有 964 个雷达轨迹采样点位于占据格，不能据此认定可通行。后续优先检查地面分类、自体回波和标定，保留原始阈值。

## 目录约定

- 页面和服务按运行端、业务、功能组织。运行端和业务分类层只放目录，具体功能目录放置实现、样式和配置。跨页面复用的组件、渲染器与基础样式放在 [frontend/shared](../../frontend/shared/)，跨端共用算法放在 [shared](../../shared/)。
- [前端入口](../../frontend/app/)负责页面路由和工作区切换。[工作站运行配置与进程](../../workstation/runtime/)和 [AS2 模型资源](../../workstation/assets/as2/)独立于业务接口。
- [脚本](../../scripts/)按用途提供启动、部署、验证等入口。[巡检样机](../../hardware/README.md#巡检样机)从 [compact_power.py](../../hardware/cad/compact_power.py) 直接装配。[检测舱](../../hardware/cad/inspection_pod.py)、[外罩](../../hardware/cad/inspection_shell.py)和[电池仓](../../hardware/cad/battery.py)各自维护几何定义。
- 工具清单与 ROS 包元数据保留固定位置。机载发布由[打包清单](../../scripts/deployment/artifacts.py)选取源文件，发布目录仍使用平铺文件名。

## AS2 机器狗代码地图

先按运行位置选 [页面](../../frontend/)、[电脑端](../../workstation/) 或 [机载端](../../onboard/)，再找同名业务目录。六块业务分别是 `control`、`perception`、`mapping`、`navigation`、`data`、`simulation`。仿真只在电脑端和 [ROS 工作区](../../simulation/) 运行。跨业务的设备连接和消息传输统一找 `communication`。

| 功能 | 页面与服务入口 | 关键实现 |
| --- | --- | --- |
| ① 遥操作与反馈 | [驾驶页](../../frontend/control/drive/Drive.vue) → [输入绑定](../../frontend/control/drive/useControls.js) → [控制接口](../../workstation/control/teleop/control_api.py) → [实时会话](../../workstation/control/teleop/as2_live.py) | [运动 SDK 扩展](../../workstation/control/sport/sport_client.py) · [姿态反馈](../../workstation/control/sport/as2_motion.py) · [手动避障](../../workstation/control/safety/manual_cbf.py) |
| ② 雷达与机体过滤 | [点云页](../../frontend/perception/cloud/PointCloud.vue) · [离线光心校正](../../workstation/perception/lidar/jt128.py) | [JT128 数据包](../../onboard/perception/lidar/nav_jt128.py) · [感知与固定掩码](../../onboard/perception/lidar/nav_perception.py) · [动态过滤实验](../../onboard/perception/body/nav_self_filter.py) |
| ③ 建图与定位 | [建图页](../../frontend/mapping/workspace/Mapping.vue) → [建图任务](../../workstation/mapping/jobs/map_jobs.py) · [栅格生成](../../workstation/mapping/registration/builder.py) | [录制与建图作业](../../onboard/mapping/fastlio/slam.py) → [FAST-LIO 实时建图](../../onboard/mapping/fastlio/live_mapping.py) · [FAST-LIO 配置](../../onboard/mapping/fastlio/fastlio.yaml) · [点云地图定位](../../onboard/mapping/localization/nav_localization.py) |
| ④ 自主导航与巡检 | [机载巡检页](../../frontend/navigation/mission/LiveNavigation.vue) → [会话协议](../../workstation/navigation/mission/navigation_live.py) | [站点与任务进度](../../onboard/navigation/mission/navigation.py) · [启动导航栈](../../onboard/navigation/stack/nav_stack.py) · [规划、控制和防碰撞配置](../../onboard/navigation/config/navigation.yaml) · [运动请求](../../onboard/control/nav_drive.py) |
| ⑤ 录包、回放与资源 | [数据页](../../frontend/data/library/Data.vue) · [传感器服务入口](../../scripts/launch/as2-sensors.py) · [录包](../../workstation/data/capture/record.py) · [回放](../../workstation/data/replay/replay.py) | [机载回传](../../workstation/mapping/capture/as2_slam.py) · [资源目录](../../workstation/data/library/assets.py) · [存储位置](../../workstation/data/library/resource_store.py) |
| ⑥ 机器狗仿真 | [导航页](../../frontend/simulation/session/Navigation.vue) → [仿真接口](../../workstation/simulation/navigation/navigation.py) → [会话与进程](../../workstation/simulation/navigation/mission.py) | [ROS 任务执行](../../simulation/src/as2_localization/as2_localization/mission.py) · [四足步态](../../workstation/simulation/runtime/locomotion.py) · [AS2 物理模型](../../workstation/simulation/scenes/assets.py) |

### 工作台入口与接口

[工作台入口](../../workstation/app/dashboard/dashboard.py)负责组装路由、启动服务和管理会话。页面样式随功能放置，[样式加载器](../../frontend/app/workspaceStyles.js)统一控制生效顺序和主题切换。

| 任务 | 前端 | 工作站端 |
| --- | --- | --- |
| 设备连接与 SSH 配对 | [连接表单](../../frontend/communication/device/) | [地址、配对和 SSH 通道](../../workstation/communication/device/device_api.py) |
| Orin 运维 | [服务与发布状态](../../frontend/communication/orin/) | [状态接口](../../workstation/communication/orin/orin_api.py) · [与存储共用的会话](../../workstation/communication/orin/session.py) |
| Quest 遥操作 | [电脑端](../../frontend/control/quest/desktop/) · [头显端](../../frontend/control/quest/headset/) · [共用点云格式](../../frontend/control/quest/cloud.js) | [本机配对](../../workstation/communication/quest/pairing.py) · [无线安装与配对](../../workstation/communication/quest/wireless.py) · [页面资源清单](../../workstation/communication/quest/assets.py) |
| 采集与建图预览 | [采集工作区](../../frontend/data/capture/) | [真彩帧、正射图和点云接口](../../workstation/mapping/capture/capture_api.py) · [头显点云投影](../../workstation/mapping/capture/quest_cloud.py) |

### 公共通信与部署

- **设备连接与 WebRTC**　[设备状态](../../frontend/communication/device/device.js)负责连接表单，[浏览器会话](../../frontend/communication/webrtc/rtc.js)持有 PeerConnection。[信令](../../workstation/communication/webrtc/browser_rtc.py)和 [DataChannel 消息适配](../../workstation/communication/webrtc/browser_driver.py)在电脑端，运动授权仍在 `control`。
- **DDS**　[地址发现和读取](../../workstation/communication/dds/transport.py)、[无线转发](../../workstation/communication/dds/wireless.py)和[消息类型](../../workstation/communication/dds/schema.py)供隔离的 DDS 服务使用。[采集会话](../../workstation/data/capture/console.py)选择数据源并管理录制，消息格式不依赖采集任务。
- **ROS 2 跨域**　[nav_boundary.uslam](../../onboard/communication/nav_boundary.py) 在两个 ROS 上下文之间转发 `/uslam/client_command` 和 `/uslam/server_log`。电脑端用[对应的 WebRTC 主题](../../workstation/communication/webrtc/topics.py)。这是共用字符串通道，建图由 FAST-LIO 处理。下表列出同一通道上的业务，是否跨域取决于服务所在的 ROS 域。

| 请求前缀 | 工作台请求方 | 机载处理方与状态 |
| --- | --- | --- |
| `as2map/` | [地图会话](../../workstation/mapping/capture/as2_slam.py) | [slam.py](../../onboard/mapping/fastlio/slam.py) 管录制、回放作业和地图分块 |
| `as2nav/` | [巡检会话](../../workstation/navigation/mission/navigation_live.py) | [机载导航](../../onboard/navigation/mission/navigation.py) 中 `Route` 管站点和圈数，`Patrol` 管任务与运动授权，`RosTransport` 管 Nav2 回调 |
| `as2inspect/` | 同一巡检会话的只读查询 | [本机草稿](../../onboard/navigation/mission/inspect_nav.py)返回只读诊断信息 |
| `as2storage/` | [录包传输](../../workstation/data/library/storage_link.py) | [存储服务](../../onboard/data/storage_service.py) |
| `as2ssh/`、`as2kcp/` | [SSH 代理](../../scripts/communication/ssh_proxy.py) · [KCP 数据流](../../scripts/data/ssh_kcp.py) | [SSH 服务](../../onboard/deployment/common/ssh_service.py)与存储服务共用[消息格式](../../scripts/data/storage_wire.py) |
| `as2cbf/` | [手动避障](../../workstation/control/safety/manual_cbf.py) | [cbf_preview.py](../../onboard/control/cbf_preview.py) 只读返回扫描或预览 |

切图从 [MapRuntime](../../onboard/navigation/stack/nav_runtime.py) 开始。分块上传和校验在临时目录完成，失败保留原运行栈。提交成功后，切图和外参重载共用先停后启的流程。[Stack](../../onboard/navigation/stack/nav_stack.py) 启动定位与感知，确认定位地图匹配且 `map → base_footprint` 可用后再启动 [Nav2](../../onboard/navigation/stack/nav_launch.py)。上传完成不代表可导航，仍需满足安装要求、节点生命周期和动作服务就绪条件。

[导航打包](../../scripts/deployment/deploy-navigation.py)和[机载采集打包](../../scripts/deployment/deploy-as2.py)从各业务目录取文件，发布目录仍平铺。机载文件内相邻模块的导入按发布目录解释。部署脚本与服务入口见 [deployment](../../onboard/deployment/)，域桥服务跟随通信代码。修改源路径时同步核对打包清单，保留发布文件名。

### 只读检查 Orin

连接 AS2 后，工作台自动查询 Orin。局域网和热点连接有可用设备档案时按 AES 密钥匹配配对记录，由独立 SDK 连接承载无线 SSH。配置不匹配或重复时停止连接。未配置设备档案时，手动输入 AES 连接机身后，工作台与远程模式一样，复用浏览器当前 WebRTC 会话收发 uSLAM 消息。工作台用已配对的 `ssh.key` 验证机载隧道响应，再由 OpenSSH 校验主机身份。此方式要求设备固件能双向转发这对话题。会话断开时隧道失效，重连后重新验证。

切到左侧 **机载管理**（`/orin`）时复用该会话，显示设备名、IP 或序列号和快照时间。未连接时显示连接入口。切换或断开机身会清除本标签页的旧会话和快照，不影响独立终端。点击「刷新」更新状态，无后台轮询。

### 多台 AS2 的配对

默认设备继续使用项目 `.env`、`~/.config/as2/` 和已有 SSH 主机校验。新增设备以 `lab2` 为例，每台只需单独配对一次。

1. 在本机 `~/.config/as2/devices/lab2/device.env` 配置该设备的 `UNITREE_ROBOT_IP` 和 `UNITREE_AES_KEY`。文件仅限本人读取，不提交到 Git。
2. 通过可信渠道核对该机载电脑的 SSH 主机公钥，并在 `as2-edu` 使用的 known_hosts 中将该公钥绑定到别名 `as2-lab2`。复用原 SSH 登录身份，保留默认设备的主机记录。
3. 直连这台设备的网线后运行 `.\.venvs\webrtc\Scripts\python.exe scripts/deployment/deploy-as2.py install-deployer --device lab2`。该设备的 `ssh.key` 和 `deploy.key` 单独保存在它的目录里。
4. 在工作台输入这台 AS2 的地址及对应密钥。即使两台设备的热点地址相同，也会分别校验配对、SSH 主机身份和代理目标。无匹配、重复密钥或云端连接时不自动切到默认设备。

### Codex 只读查询

Codex 在仓库根目录使用同一套查询。默认有线，`--wireless` 使用已配对的本地无线通道。无需切换已有终端或工作台连接。

```powershell
$py = '.\.venvs\webrtc\Scripts\python.exe'
& $py scripts/deployment/orin.py status
& $py scripts/deployment/orin.py status --wireless --json
& $py scripts/deployment/orin.py diff nav --wireless --json
& $py scripts/deployment/orin.py logs slam --wireless
```

`status` 可追加模块名。支持差异的模块有 `nav`、`slam`、`cbf`、`ssh`、`storage` 和 `install`。采集脚本 `install` 按需运行，其日志入口显示所有模块最近一次发布记录。`bridge`、`inspect`、`rtab` 提供服务状态与日志。服务日志按当前用户权限读取最近 30 条，过滤敏感行并截断。SSH 查询未完成时命令退出码为 1，可继续查看本地结果。退出码 0 仅表示读到了 Orin 快照，仍需核对各模块的 `error`、`state` 和版本证据。

判断改动是否生效时，先看 `diff` 中实际参与打包的文件。摘要包含磁盘上尚未提交的改动。导航优先使用 `.cache/standing-profile/inputs.json`，不存在时采用默认清单，命令行可用 `--inputs 路径` 指定本次发布的输入。清单可能固定使用历史文件，页面会标出与工作区默认源码不同的覆盖项。输入缺失时不推断本地版本。摘要不代表编译或运行验证。

`match` 比较本地发布输入和安装链接下的实际文件，导航额外核对 SHA256SUMS。其他包按发布文件清单比较，不包含编译产物和外部依赖。`active_match` 单独比较服务主进程的固定路径与安装目录。若进程参数只指向可变链接、权限不足或进程已退出，运行版本保持未知。路径证据不能证明内存中的每个模块都已重新加载。

工作台通过本地同源 WebSocket `/api/orin` 串行提交只读查询，独立工具也可以用 `POST /api/orin` 查询，例如 `{"transport":"wireless","view":"diff","module":"nav"}`。只允许预定义模块和查询，不接受命令或自定义文件路径。

### 部署与回退记录

在原有命令中发起发布和回退，工作台只读。任务在 Orin 的 `~/as2_platform/logs/deploy-任务号.json` 和同名 `.log` 中留存。进入上传或回退准备阶段后，命令行打印任务号。历史每页最多 20 条。旧版仅保留了最近一次任务及部分日志，缺失的历史不能还原。

```powershell
& $py scripts/deployment/orin.py history --wireless --json
& $py scripts/deployment/orin.py history --offset 20 --wireless
& $py scripts/deployment/orin.py task $token --wireless --json
```

`task` 接受命令行打印的 32 位任务号。关注 `task.events`、`task.reason` 和 `task.log_path`。阶段表示最后实际执行到的位置，`pending` 表示结果仍未确认。上传中断且 SSH 不通时，记录可能停在上传阶段。命令未连到机载或本地校验提前终止时不会产生机载记录。`code` 是文件清单的 SHA-256 标识，`hashes` 是输入文件摘要，`changes` 是与原安装目录有差异的文件名。脚本执行成功后仍需检查 `installed_match`、`state` 和 `active_match`。记录只反映当时的观测，当前进程看 `status`。

- 导航用 `& $py scripts/deployment/deploy-navigation.py --rollback --wireless`。依赖原导航快照、原服务配置和旧文件，回退脚本会重新校验。恢复后服务可能按原状态保持停止。
- 采集脚本用 `& $py scripts/deployment/deploy-as2.py rollback --wireless`。需要独立的 `previous` 目录和空闲采集锁，下一次执行才使用恢复的脚本。
- CBF、SSH、存储没有独立回退命令。系统级 SLAM 保留原有 sudo 激活和失败恢复，终端失联时无法保证最终回执。重新查询状态后再作判断。

省略 `--wireless` 走有线。导航、采集和 CBF 发布提交后由用户级 systemd 执行。SSH 服务首次安装和存储配对仍使用有线。新电脑可通过[管理员授权](../guides/workbench.md#在新电脑配置机载-ssh)配对默认设备的无线 SSH。不得用提交成功推断进程已经切换。

### 无线机载部署

有线和无线发布共用 OpenSSH、SCP 和[发布流程](../../scripts/deployment/releases.py)。无线方式通过独立的 SSH 隧道连接 Orin，不占用工作台的浏览器连接。核对项目 `.env` 的 `UNITREE_ROBOT_IP` 与 `UNITREE_AES_KEY`。首次使用时，通过已核验的有线 `as2-edu` 登录执行配对。

```powershell
$py = ".\.venvs\webrtc\Scripts\python.exe"
& $py scripts/deployment/deploy-as2.py install-deployer
```

该入口配对部署密钥、配置 SSH 隧道，并复用已运行的隧道服务。两端已经同时配对 SSH 和部署密钥的电脑无需重复安装。无线发布需要有效的 SSH 登录身份和隧道配对，并核对电脑 `~/.config/as2/deploy.key` 与 Orin `~/as2_platform/config/deploy.key`。只有旧部署密钥的电脑需要补齐 SSH 登录和隧道配对。系统级建图继续使用下节的独立 sudo 流程。

升级前确认旧服务没有正在执行的任务。新命令不再通过 `as2-deploy.service` 发布，不会自动停止旧服务。迁移完成且不再有旧客户端时，可在 Orin 执行 `systemctl --user disable --now as2-deploy.service`。既有日志和版本目录仍保留。

先结束受更新影响的任务，再按需执行。导航沿用现有输入或已校验的 `--release` 目录。

```powershell
& $py scripts/deployment/deploy-as2.py status --wireless
& $py scripts/deployment/deploy-navigation.py --deploy --wireless --inputs .cache/standing-profile/inputs.json
& $py scripts/deployment/deploy-as2.py install --wireless
& $py scripts/deployment/deploy-as2.py install-cbf-preview --wireless
```

导航、独立采集和避障预览发布时，机载端从当前版本复制 SHA-256 一致的文件，SCP 只上传其余文件。切换前检查完整清单。上传阶段断线可重新执行。无线安装或回退交给机载用户级 systemd 临时服务，提交后断线仍可继续。重连先执行 `status --wireless` 核对最近的任务编号、退出码、当前链接和日志末尾。完整日志位于机载 `~/as2_platform/logs/deploy-<任务编号>.log`。导航用 `deploy-navigation.py --rollback --wireless` 恢复上次快照，独立采集工具用 `deploy-as2.py rollback --wireless` 恢复上一版。

### 无线 SSH 和系统级建图

首次通过有线 SSH 执行 `& $py scripts/deployment/deploy-as2.py install-ssh`，安装独立的 `as2-ssh.service`。传输配对密钥在电脑的 `~/.config/as2/ssh.key` 和 Orin 的 `~/as2_platform/config/ssh.key`，与 SSH 登录私钥分离。服务仅连接 Orin 的 `127.0.0.1:22`。OpenSSH 仍核对 `as2-edu` 的主机密钥，使用原有用户身份和 sudo 权限。

工作台和无线 SSH 可以任意顺序连接。工作台使用浏览器原生 WebRTC。首个 `ssh as2-wifi`、`scp` 或 `sftp` 客户端启动独立的 SDK 连接，同一设备的其他终端可共享它。默认设备使用回环端口 8771，其他目标按设备分开并核对身份。每个终端独立登录。最后一个终端退出后，临时进程自动释放 SDK 连接。刷新或关闭工作台不会关闭 SSH，退出 SSH 也不会关闭工作台。

独立命令行的默认 SSH 别名和发布脚本读取项目 `.env` 的 `UNITREE_ROBOT_IP` 和 `UNITREE_AES_KEY`，不跟随工作台的设备选择。操作前确认两端指向同一台机器人。多个 WebRTC 客户端不会自动协调指令，运动控制仍由工作台管理。

交互登录用 `.\scripts\communication\as2-ssh.ps1 -Wireless`，单条命令可追加 `-Command 'hostname'`。脚本自动定位仓库，无需配置额外别名。

如需直接使用 `ssh as2-wifi`、SCP 或 SFTP，在本机 SSH 配置中为 `Host as2-wifi` 复用 `as2-edu` 的 HostName、User、IdentityFile 和 UserKnownHostsFile，去掉 BindAddress，保留严格主机校验。在仓库根目录运行以下 PowerShell 命令，将输出粘贴到该主机配置内。移动仓库后重新生成 ProxyCommand。

```powershell
$repo = (Resolve-Path .).Path.Replace('\', '/')
@"
    HostKeyAlias 192.168.123.18
    ConnectTimeout 40
    ProxyCommand "$repo/.venvs/webrtc/Scripts/python.exe" "$repo/scripts/communication/ssh_proxy.py"
"@
```

系统级建图使用 `& $py scripts/deployment/deploy-as2.py verify-slam --wireless` 检查。更新用 `install-slam --wireless`，会编译并重启建图服务，先结束采集。两者直接指定 SSH 代理，无需额外别名。无线断开会中断 SSH，更新时若断线，重连后先核实当前版本和服务状态。

### 跨模块代码去哪改

- **共享算法**　[shared](../../shared/) 保留一份源码。ROS 按包导入，[导航发布](../../scripts/deployment/deploy-navigation.py)按 `SHARED_FILES` 平铺配准 `lio_registration.py`、障碍提取 `recorded_obstacles.py`、雷达投影 `scan_projection.py` 和机体参数 `as2.py`。手动避障单独复用 [cbf.py](../../shared/cbf.py)，电脑直接导入，[机载预览](../../scripts/deployment/deploy-as2.py)随预览服务打包。建图发布从同一目录打包 RTAB-Map、点云地图和 C++ 工作进程，见[建图清单](../../scripts/deployment/artifacts.py)。
- **地图目录**　[建图列表](../../workstation/mapping/jobs/map_jobs.py)和[资源库](../../workstation/data/library/assets.py)共用 [local_map](../../workstation/mapping/registration/local_map.py) 的地图文件、点云枚举和原件校验规则。损坏的栅格在建图页显示原因，资源库跳过无法核验的原件。两页保留各自的时间格式和回收站规则。
- **地图版本**　[栅格生成](../../workstation/mapping/grid/grid.py)后，[grid_io](../../workstation/mapping/grid/grid_io.py) 按 YAML 和图片原始字节顺序计算版本，和独立运行的 [ROS revision](../../shared/lio_map.py) 保持一致。[仿真归档](../../workstation/simulation/navigation/map_archive.py)另绑定场景版本，历史栅格可查看，定位还要求匹配的场景和点云。
- **地图选择**　[地图详情](../../frontend/mapping/workspace/Mapping.vue)通过 `mapId` 打开[机载巡检](../../frontend/navigation/mission/LiveNavigation.vue)。[仿真地图](../../frontend/simulation/scenes/NavigationMap.vue)按场景和版本匹配，仿真数据不进入机载加载流程。
- **通信和采集**　[连接诊断](../../frontend/communication/diagnostics/ConnectionDiagnostics.vue)检查 WebRTC 会话，[话题诊断](../../frontend/perception/diagnostics/TopicDiagnostics.vue)显示采集频率和时间戳。机载雷达与 IMU [时间对齐](../../onboard/perception/lidar/nav_clock.py)属于感知，[机身录包类型](../../workstation/data/capture/body_record.py)由录包端生成。[音频传输](../../workstation/communication/audio/)按会话管理音轨，独立脚本仍可从 `communication.webrtc.sdk` 导入客户端。

### 机载巡检和仿真共用哪些代码

- **机载导航**从 [livePatrol.js](../../frontend/navigation/patrol/livePatrol.js) 组装任务，朝向从度转弧度，留空表示自由朝向。机载 [Patrol.replace_route](../../onboard/navigation/mission/navigation.py) 校验整条路线后接管任务，圈数要求为正整数。暂停后要等旧目标被拒绝或返回终态才能继续。恢复到同一站也会发起新请求，旧回调不能推进进度。改路径规划看 `navigation.yaml` 的 `planner_server`（Smac Lattice），跟踪看 `controller_server`（MPPI），轮廓碰撞检查看 MPPI 的 `CostCritic` 和 `TrajectoryValidator`。机载独立发布依赖[打包清单](../../scripts/deployment/deploy-navigation.py)。
- **操作和显示**　[机载巡检](../../frontend/navigation/mission/LiveNavigation.vue)只绘制当前地图的机载路径和位姿。机载 `RosTransport` 订阅 `/plan`，按消息时间接受当前目标的重规划结果，浏览器按快照替换路径。断连或地图失效时清空叠加信息。机载与仿真共用[站点顺序编辑](../../frontend/navigation/patrol/PatrolStops.vue)、[航点换算与进度计算](../../frontend/navigation/patrol/patrol.js)和[执行路线展示](../../frontend/navigation/mission/NavigationExecution.js)。编辑操作保留原始站点和自由朝向，执行进度只取执行器快照。仿真直接报告当前圈与站点，机载用累计完成数和末次返航标记表示进度。
- **巡检存档**　[路线编辑器](../../frontend/navigation/patrol/NavigationPanel.vue)与[巡检资源库](../../workstation/navigation/patrol/patrol_store.py)按地图类型、编号、版本和坐标系匹配，改名不影响引用。保存路线至少需要 2 站，圈数为 1 至 8 圈。
- **ROS 仿真导航**从 `Navigation.vue` 进入。编辑看 [useSimulationDraft](../../frontend/simulation/session/useSimulationDraft.js)，历史回放看 [useSimulationPlayback](../../frontend/simulation/evaluation/useSimulationPlayback.js)。网页会话和 ROS 执行器各有一个 `mission.py`。工作台启动入口不变。独立仿真工具在 `workstation/` 下用主站解释器运行 `python -m simulation.navigation.navigation`。

### 机械臂代码边界

只开发机器狗时，可以跳过 [Piper 面板](../../frontend/simulation/session/PiperPanel.vue)、[机械臂模型](../../workstation/simulation/scenes/piper_model.py)、[协同搬运](../../workstation/simulation/runtime/mobile.py)、[抓取编排](../../workstation/simulation/runtime/manipulation.py) 和 [全身 QP](../../workstation/simulation/runtime/whole_body.py)。

[物理页](../../frontend/simulation/session/Physics.vue)、[进程管理](../../workstation/simulation/runtime/manager.py) 和 [仿真入口](../../workstation/simulation/runtime/worker.py) 是共用代码。`start` 进入 AS2 落体实验，`start_piper` 才进入协同搬运。另一个容易误读的文件是 [onboard/data/arm.py](../../onboard/data/arm.py)，它负责有线连接断开后的录包触发，属于数据采集。

## 从任务找代码

| 要查的问题 | 从哪里读起 | 当前边界 |
| --- | --- | --- |
| 雷达为什么把机体当成障碍 | [固定掩码和扫描投影](../../onboard/perception/lidar/nav_perception.py) → [关节插值与碰撞体](../../onboard/perception/body/nav_self_filter.py) → [回放对照](../sensors/self-filter.md) | 固定掩码和站姿配置见 `b4f0f23`，动态过滤见 `da7382c`。动态过滤需显式打包。现有历史点云缺同步关节，无法据此确认行走误删率。 |
| 机器人为什么停车 | [自动导航与手动遥控](../navigation/navigation-architecture.md#自动导航与手动遥控) → [源配置](../../onboard/navigation/config/navigation.yaml) | `f3e4098` 区分自动 MPPI 与手动 CBF。先核对实际发布包的 YAML 和摘要，站姿覆盖、仓库默认值和仿真配置可能不同。 |
| 算法改动有没有收益 | [离线对照方案](../navigation/navigation-bench.md#离线对照方案) → [用例与判定](../../simulation/bench/nav_bench.py) | 先看批次是否完整，再分场景比较。当前没有针对本版本的新批量仿真结论。 |

## 修改前先找状态的所有者

| 要改的行为 | 修改位置与验证边界 |
| --- | --- |
| 选点、朝向、循环和恢复 | [草稿](../../frontend/simulation/session/useSimulationDraft.js)保存编辑值，按场景重置。点位 ID 留给编辑器，提交时传数值位姿。执行器可能已为自由朝向求解角度，恢复时按 `auto_yaw` 还原。见 [草稿测试](../../tests/frontend/simulation-draft.test.mjs)。 |
| 仿真地图和路线 | [会话](../../workstation/simulation/navigation/mission.py)在锁内校验实例与版本，`manage` 编辑资源，切图仍由 `change_map` 协调进程。[SceneMap](../../workstation/simulation/navigation/map_archive.py)读取版本和预览、编辑路线。地图保存检查去空白后的名称，改名检查原输入的可打印性。见 [资源测试](../../tests/workstation/test_sim_resources.py)。 |
| 定位到到站 | [地图标识与栅格编码](../../shared/lio_map.py) → [配准](../../simulation/src/as2_localization/as2_localization/lio_bridge.py) → [任务执行](../../simulation/src/as2_localization/as2_localization/mission.py) → [站点判定测试](../../tests/simulation/test_navigation_stations.py)。评测从 [nav_bench.py](../../simulation/bench/nav_bench.py) 启动，按地图、场景、配置摘要和提交版本对齐结果。 |
| 录包回放、建图与归档 | [分片与完整性](../../workstation/data/library/bags.py)供本地导入和机载回传复用。[回放](../../workstation/data/replay/replay.py)读取原始数据。机载地图生成栅格时校验同次录包和配准轨迹。只选录包时跳过地图，全库才关联地图来源。[Library](../../workstation/data/library/assets.py)管占用、取消和清理，[归档格式](../../workstation/data/library/resource_archive.py)管暂存校验与导出。见 [往返测试](../../tests/workstation/test_resource_library.py)。 |
| 姿态显示 | [LowStateFeedback](../../workstation/control/sport/as2_motion.py)在实时会话锁内更新，按连接和数据年龄生成快照。授权、看门狗和停止顺序仍由控制链负责。 |

配置从 [runtime_config.py](../../workstation/runtime/config/runtime_config.py) 查端口与路径默认值。[资源库](../../workstation/data/library/resource_store.py)从 `AS2_RESOURCE_HOME` 读取目录数据库，优先使用已配置的活动目录，仍会枚举旧录包目录（可设 `AS2_RECORDINGS`）和 `sensor-maps`。机载点云与续传文件默认放在 `AS2_RESOURCE_HOME` 下的 `pointclouds/`，旧版 `sensor-maps/` 有 `pcd-*` 时仍在原处续传。可用 `AS2_MAPS` 显式指定路径。离线测试用临时目录，注意旧数据仍可见。独立相机也安装 `dependencies/python/http.txt`，向其中移动依赖前需核对机载环境。

## 后续优先级

1. 给切图、接管、重新进入页面补一条跨进程回归，核对旧实例响应和新草稿，再评估简化会话分支。页面轮询、画面刷新和控制租约的停止条件各异，分别保留。
2. 用同步关节、点云和实测外参评估动态过滤的机体残留与环境误删。当前录包可检查解码、时间覆盖和固定掩码。保留显式实验开关。
3. `nav_drive.py` 作为驱动入口才加载 `nav_boundary.run`，后者按需加载驱动适配。更改前需覆盖独立发布包和自定义驱动入口。

## 本机未发布草稿（历史清单）

以下路径只用于核对原工作区草稿，不属于仓库源码索引。分支 `qkdawn/as2-local-development` 在 `2de5136` 时的本机快照。未提交文件不随 Git 提交同步。盘点时有 10 个已跟踪文件修改、9 个新增文件未跟踪。下面按可独立验证和回退的功能分组。路径从仓库根目录算起。先收尾前两组，再拆分连接文档，最后决定是否保留 C++ 实验。

### 1. JT128 启动重力复核 · 4 个文件

- `onboard/mapping/localization/nav_reference.py` 在启动阶段统计 IMU 质量。`scripts/verification/check-jt128-frames.py` 复核历史录包。重力对齐、雷达到机体的刚性外参、站姿地面高度是三个不同量。
- `tests/onboard/test_nav_sensors.py` 覆盖参考冻结和异常样本。复现参数及历史结果见 `docs/sensors/jt128-frames.md`。收尾时核对静止段与运动段的输出，保留没有轨迹真值的限制。

### 2. 机载只读诊断 · 9 个独占文件

- 页面 `frontend/navigation/mission/LiveNavigation.vue` → `frontend/navigation/mission/OnboardInspection.vue` → 接口 `workstation/control/teleop/control_api.py` → 会话 `workstation/navigation/mission/navigation_live.py` → 查询端 `onboard/navigation/mission/inspect_nav.py`。
- 服务文件为 `onboard/navigation/mission/as2-inspect.service` 和 `onboard/navigation/mission/install-inspect.sh`。离线检查只读代码，不执行安装器。
- `tests/workstation/test_live_navigation.py` 检查查询与任务命令隔离、日志边界。`tests/browser/browser-live-navigation.cjs` 使用模拟响应检查页面。收尾时保留断连、无响应和查询不提交导航任务的证据。服务运行状态未经本轮验证。

### 3. 局域网 WebRTC 连接 · 3 个独占文件

- 浏览器走 `frontend/communication/webrtc/rtc.js` 的 ICE 候选收集逻辑。命令行走 `scripts/communication/as2-smoke.py` → `workstation/communication/webrtc/local_peer.py`。两条路径单独核对。命令行脚本会连接设备，本轮不执行。
- 收尾前用模拟事件分别验证选中网卡候选出现、提前断开和超时清理。现有 Python 协议测试不能证明浏览器多网卡表现。

**第 2、3 组共用 1 个文件**。`docs/guides/standalone-tools.md` 同时写了诊断通道和 Python 握手。整理提交时按段分开，避免回退一项时带走另一项的说明。

### 4. C++ 碰撞体实验 · 2 个文件

机载动态过滤可选用 [robot_self_filter 碰撞体库](../sensors/self-filter.md)。离线 NumPy 实现用于逐点对照与按部件统计。

## 复核与更新

在仓库根目录运行以下离线测试，覆盖自体过滤、传感器、导航会话和 WebRTC 协议。浏览器模拟与 ROS 批量仿真另见[离线验证](testing.md)。

```powershell
.venvs/webrtc/Scripts/python.exe -B -X utf8 -m unittest tests.onboard.test_nav_self_filter tests.onboard.test_nav_sensors tests.workstation.test_live_navigation tests.workstation.test_as2_webrtc
```

每项开发只在这里保留入口、验证边界和下一步。独立提交后移除对应的待整理文件清单，把长期需要的结论放进专题文档，提交历史由 Git 保存。
