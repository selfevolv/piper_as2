# AS2 × PiPER 工作台

AS2 × PiPER 工作台面向 AS2 四足机器人的遥操作、环境感知、实时建图与自主巡检，支持真机操作、数据回放和仿真验证。

[Windows 安装](#windows-安装) · [硬件设计与装配](hardware/README.md) · [工作台启动](#启动) · [机载部署](#机载部署) · [运行维护](#运行维护与故障排查) · [源码导航](#源码导航) · [操作指南](docs/guides/workbench.md) · [工程手册](docs/development/AS2-development-handbook.md)

## 系统组成

| 运行环境 | 主要职责 | 部署方式 |
|---|---|---|
| Windows 工作站 | 提供浏览器操作界面，管理设备连接、遥控指令、巡检路线和本地数据 | 通过[安装脚本](scripts/setup/setup_as2.py)配置主站、前端和 DDS 数据服务 |
| 机载计算机（Jetson Orin） | 录制传感器数据，执行实时建图、定位、障碍物感知和巡检任务 | 按[机载服务](#机载服务与发布范围)分别部署和更新 |
| 本地仿真环境 | 使用 MuJoCo 进行动力学仿真，使用 ROS 2 和 Nav2 验证导航功能 | 按需配置[仿真环境](#仿真与可选组件)，无需连接真机 |

工作站与机载计算机独立部署。仅更新前端或工作站服务时，无需重新部署机载服务。涉及多端共享的算法或配置时，应根据各模块的发布清单确定更新范围。

## Windows 安装

完整安装需要 Python、[uv](https://docs.astral.sh/uv/)、Git、Node.js 24（含 npm）和 MinGW-w64 GCC。首次安装需要联网。除非另有说明，本文命令均在 Windows 工作站的仓库根目录下使用 PowerShell 执行。

安装 WebRTC 主站时会编译无线 SSH 使用的 KCP 动态库。请将与主站 Python 架构一致的 `gcc.exe` 加入 PATH，或用 `$env:CC` 指定兼容 GCC 的 C 编译器路径。单独安装前端、DDS 或仿真组件无需 GCC。

```powershell
python scripts/setup/setup_as2.py --check
python scripts/setup/setup_as2.py
```

`--check` 只检查所选组件需要的命令是否可用，不下载或安装依赖。下表的各条命令也可以追加这个选项。默认安装 WebRTC 主站、Vue 前端和 DDS 数据服务。主站与 DDS 数据服务依赖不同版本的 Python 和 NumPy，安装脚本为二者分别配置虚拟环境。

| 组件 | 独立安装或更新命令 | 运行环境 |
|---|---|---|
| 主站、WebRTC 与部署工具 | `python scripts/setup/setup_as2.py webrtc` | Python 3.12 · `.venvs/webrtc` · [KCP](scripts/setup/setup_kcp.py) |
| DDS 数据服务与录包回放 | `python scripts/setup/setup_as2.py dds` | Python 3.10 · `.venvs/dds310` |
| 前端与浏览器测试工具 | `python scripts/setup/setup_as2.py ui` | Node.js 24 · [依赖锁定文件](dependencies/node/package-lock.json) |

前端安装脚本在仓库根目录创建指向 `dependencies/node/node_modules` 的目录链接。若根目录已存在独立的 `node_modules` 目录，安装前应将其移至仓库外备份。

设备连接参数保存在仓库根目录的 `.env` 文件中，配置项见[环境变量模板](dependencies/environment/.env.example)。请勿将设备密钥、密码或私钥提交至版本库。

## 启动

```powershell
.\scripts\launch\start-as2.ps1
```

[启动脚本](scripts/launch/start-as2.ps1)依次构建前端、启动主站和 DDS 数据服务。服务启动后，访问[本地工作台](http://127.0.0.1:8765/)。在[服务状态](http://127.0.0.1:8765/health/services)中，`services.dds.available` 为 `true` 表示数据服务已就绪。

启动工作台不会自动连接设备、采集数据或发送运动指令。未连接真机时，可使用本地数据管理、回放和仿真功能。

### Quest 3 无线遥操作

首次使用先按[头显连接和验收](docs/guides/teleoperation.md#quest-3-驾驶与验收)通过 USB 安装。完成配对后，在两个终端分别运行 `.\scripts\launch\start-as2.ps1 -VR` 和 `.\scripts\launch\start-quest-link.ps1`。头显打开 `http://127.0.0.1:8792/`，电脑「运动控制」选择「VR 控制」。连接异常时，用 `.\scripts\launch\start-quest-link.ps1 -CheckOnly` 检查本机配置。

### 真机操作流程

1. **设备连接**　在工作台选择真机环境，点击「连接 AS2」，核对设备身份、任务状态和控制权。运动控制需单独授权。
2. **数据采集与实时建图**　在[采集建图](http://127.0.0.1:8765/sensors/)页面启用「实时建图」。Orin 在保存原始录包的同时，通过 FAST-LIO2 完成点云配准。采集结束后，机载服务执行轨迹优化和点云清理，并将结果同步至工作站。若建图中断而录制仍在继续，可手动结束录制并同步原始录包。
3. **地图核验**　工作站可直接查看和导出 PCD 点云。生成导航栅格还需具备同一任务的原始录包、对应轨迹及有效的配准信息，并通过完整性和时序校验。仅录制模式下保存的数据可在[数据管理](http://127.0.0.1:8765/sensors/?replay=latest#library)页面回放分析，不支持事后从录包新建地图。
4. **定位与巡检**　在[自主导航](http://127.0.0.1:8765/real#patrol)页面选择地图，核对地图版本、定位结果和巡检站点朝向。加载路线后，需单独启动巡检任务。详见[巡检操作指南](docs/navigation/navigation-use.md)。

**机载任务的停止与确认**　关闭网页、切换至仿真环境或按 Ctrl+C 停止工作站服务，均不会自动终止独立运行的机载任务。离场前应在对应页面停止任务，确认机载服务已返回停止状态，并结束运动控制。

## 机载部署

本节适用于配备 Jetson Orin 的 AS2 EDU。机载工作目录为 `unitree` 用户的 `~/as2_platform/`。安装、重启或回退服务前，应核对目标设备，确认设备空闲且相关任务已结束。

### 服务状态与版本核对

工作台的「机载管理」页面提供服务状态、版本差异和部署记录查询。以下命令提供相同的只读查询功能。后续部署示例使用本节定义的 PowerShell 变量。

```powershell
$py = '.\.venvs\webrtc\Scripts\python.exe'
$orin = 'scripts/deployment/orin.py'
$as2 = 'scripts/deployment/deploy-as2.py'
$nav = 'scripts/deployment/deploy-navigation.py'

& $py $orin status
& $py $orin diff slam
& $py $orin diff nav
```

默认通过有线 SSH 连接。工作站需配置 `as2-edu` 别名并核验目标主机密钥。完成无线配对后，可在上述查询命令末尾添加 `--wireless`。新设备的网络与运行环境要求见[首次部署条件](#首次部署条件)。

### 机载服务与发布范围

| 模块 | systemd 服务 | 版本链接 | 发布命令 |
|---|---|---|---|
| 实时采集、预览与建图 | `as2-onboard.service`（系统级） | `onboard-current` | `& $py $as2 install-slam` |
| 定位、障碍物感知与巡检 | `as2-navigation.service`（用户级） | `navigation-current` | `& $py $nav --deploy --release $release` |
| 无线 SSH 隧道 | `as2-ssh.service`（用户级） | `ssh-current` | `& $py $as2 install-ssh` |
| WebRTC 数据传输 | `as2-storage.service`（用户级） | `storage-current` | `& $py $as2 install-storage` |
| 独立采样与诊断工具 | 按需运行，无常驻服务 | `current` | `& $py $as2 install` |

[建图发布清单](scripts/deployment/artifacts.py)与[导航发布清单](scripts/deployment/deploy-navigation.py)均包含 `fastlio.yaml`。导航发布包还包含 `shared` 中的共享算法。导航发布目录 `$release` 由[导航服务更新](#导航服务更新)中的打包命令生成。

版本比对以工作区实际文件为准，包含尚未提交的修改。`match` 表示本地发布文件与机载安装目录中的文件是否一致，`active_match` 表示服务主进程的路径是否与当前安装版本一致。若无法确认运行版本，应结合服务日志进一步核实。

### 首次部署条件

发布脚本依赖机载计算机上已有的运行环境。首次部署前，应按所需功能完成以下配置。

- **网络与身份认证**　核对 SSH 登录身份、主机密钥和直连网卡。本项目的机内专网使用 Orin 的 `eth0` 接口，地址为 `192.168.123.18/24`。`prepare-slam` 会修改网络配置，可能导致 SSH 连接中断。执行前应确认网络拓扑与[配置说明](docs/guides/workbench.md#as2-机载建图)一致。
- **采集与建图**　配置 JT128 雷达、ROS 2 Foxy、CycloneDDS、rosbag2 SQLite 插件、FAST-LIO、PCL、RTAB-Map 和独立的 DUFOMap 运行环境。将目标设备的标定参数保存至 `config/navigation-frames.json`。源码传输、编译和依赖安装见[机载采集与建图](docs/sensors/onboard.md#建图服务)和[建图环境配置](docs/guides/workbench.md#as2-机载建图)。
- **定位与导航**　配置 ROS 2 Lyrical、Nav2、ARM64 版 small_gicp 和 `config/navigation.env`。传感器外参应以目标设备的实际标定结果为准。详见[导航运行环境](docs/navigation/navigation-use.md#当前部署)与 [ROS 域隔离](docs/deployment/lyrical-isolation.md)。
- **无线管理（可选）**　首次配对需通过有线连接执行 `& $py $as2 install-deployer`。如需启用 WebRTC 数据传输服务，另行执行 `& $py $as2 install-storage`。详见[无线部署与配对](docs/development/development.md#无线机载部署)和[机载存储](docs/guides/workbench.md#机载存储)。

### 实时建图服务更新

```powershell
& $py $as2 install-slam
```

安装脚本上传并校验发布文件，在新版本目录中编译工作进程，完成依赖与标定检查后切换系统服务。服务切换需要 `sudo` 权限。

[激活脚本](onboard/deployment/mapping/activate-slam.sh)在切换后执行健康检查。若激活失败，脚本将尝试恢复原有服务。**`deploy-as2.py rollback` 仅用于回退独立采样与诊断工具，不适用于实时建图服务。**

可通过以下命令复核服务状态并查看日志。

```powershell
& $py $as2 verify-slam
& $py $orin logs slam
```

`verify-slam` 检查网络配置、开机自启状态和主进程，并在约 40 秒内持续核验看门狗心跳。返回 `Healthy` 表示上述检查通过。传感器输入、录包完整性和地图同步结果需另行验证。

### 导航服务更新

**准备发布包**　以下示例使用已有的设备输入清单。清单中的文件路径可覆盖仓库默认路径。使用默认输入时，省略 `--inputs` 及其路径。打包前需确认 `cmu_live` 等目标平台的编译产物已就绪。

```powershell
$release = & $py $nav --prepare --inputs .cache/standing-profile/inputs.json
if ($LASTEXITCODE -ne 0) { throw '导航打包失败' }
Get-Content (Join-Path $release 'SHA256SUMS')
```

**发布与核验**　核对 `SHA256SUMS` 后，使用 `--release` 指定已核验的发布目录。部署脚本在切换用户服务前[校验运行依赖与冻结参数](onboard/deployment/navigation/verify-navigation.sh)。部署过程不会下发巡检目标。

```powershell
& $py $nav --deploy --release $release
& $py $orin status nav
& $py $orin logs nav
```

**版本回退**　确认导航任务已结束后，执行 `& $py $nav --rollback` 恢复上一版本。回退后应再次核对服务状态与运行版本。使用 `& $py $orin history` 查看各模块的发布记录。按任务编号查询详情的方法见[部署与回退记录](docs/development/development.md#部署与回退记录)。

## 运行维护与故障排查

| 故障现象 | 排查方法 |
|---|---|
| 无法访问工作台 | 核对启动日志中的前端构建结果和监听端口，检查[主站运行状态](http://127.0.0.1:8765/health/live)与[就绪状态](http://127.0.0.1:8765/health/ready)。 |
| 工作台可访问，数据服务不可用 | 检查[服务状态](http://127.0.0.1:8765/health/services)中的 `services.dds`。若主站托管的 DDS 进程异常退出，可从同源页面向 `POST /health/services/dds/start` 提交 `{}`，将服务恢复至空闲状态。 |
| 设备已连接，页面未显示「实时建图」选项 | 核对机载建图服务版本和 `verify-slam` 检查结果。支持录制选项的旧版服务仅可录制原始数据，更早的版本需升级后方可采集。 |
| 点云已同步，未生成导航栅格 | 核对同一任务的原始录包、文件校验结果、配准轨迹和时间戳连续性。详见[建图与导航规划](docs/guides/workbench.md#建图与导航规划)。 |
| 导航服务运行正常，巡检任务无法启动 | 核对定位点云与栅格地图的坐标系、机载定位结果和 Nav2 就绪状态。详见[导航执行流程](docs/navigation/navigation-architecture.md)。 |

### 数据存储与运行配置

| 存储位置 | 用途 |
|---|---|
| 工作站 `data/` | 默认资源目录。升级旧工作区时，先停止服务，将原有的 `as2-data` 重命名为 `data`，或设置 `AS2_RESOURCE_HOME` 指向原目录。切换存储目录时，已有文件保留在原位置。 |
| 工作站 `data/recordings/`、`data/maps/` | 分别存放原始录包和建图成果。 |
| 工作站 `data/pointclouds/` | 机载同步的原始点云、配套轨迹和续传文件。 |
| Orin `~/as2_platform/recordings/`、`maps/`、`logs/` | 分别存放原始录包、地图和日志，独立于服务发布目录。 |

主站与 DDS 数据服务的默认端口分别为 `8765` 和 `8780`。端口、WSL 发行版及地图路径见[运行配置](workstation/runtime/config/runtime_config.py)。资源目录设置见[存储配置](workstation/data/library/resource_store.py)，数据导入、同步与备份见[数据管理指南](docs/guides/data-center.md)。

## 仿真与可选组件

[仿真长期目标](docs/simulation/README.md)

| 组件 | 安装与配置 |
|---|---|
| 工作站点云处理与地面估计 | 执行 `python scripts/setup/setup-pcl.py`。编译条件见[验证环境](docs/development/testing.md)。 |
| MuJoCo 与 PiPER | 执行 `python scripts/setup/setup_as2.py sim` 安装依赖，再执行 `.\.venvs\sim\Scripts\python.exe scripts/setup/setup-as2-sim.py --fetch` 获取模型。详见[全身仿真](docs/simulation/whole-body.md)。 |
| 仿真导航与矿井场景 | 按 [ROS 2 环境配置](docs/simulation/ros2-offline.md)准备 WSL2。矿井场景导入还需执行 `python scripts/setup/setup_as2.py scenes`。详见[仿真导航](docs/simulation/simulation-navigation.md)。 |
| macOS 独立点云工具 | 安装与使用方法见[独立工具指南](docs/guides/standalone-tools.md)。 |

## 本地开发与验证

| 开发任务 | 命令 | 说明 |
|---|---|---|
| 前端热更新 | `npm --prefix dependencies/node run dev` | 启动工作台后执行，访问 [Vite 开发页面](http://127.0.0.1:5173/)。开发代理会转发控制请求，调试界面时应断开真机连接。 |
| 前端构建 | `npm --prefix dependencies/node run build` | 生成工作台静态资源和独立导出查看器。 |
| 前端测试 | `npm --prefix dependencies/node test` | 执行[前端测试用例](tests/frontend/)。 |
| 离线回归 | `python scripts/verification/verify-offline.py` | 环境要求及 `--ros`、`--bags`、`--browser` 选项见[离线验证](docs/development/testing.md)。 |

## 源码导航

[开发索引](docs/development/development.md) · [术语表](docs/development/GLOSSARY.md) · [分布式遥操作](docs/architecture/0001-distributed-teleoperation.md) · [控制与地图](docs/architecture/0002-control-and-maps.md)

| 模块 | 前端 | 工作站端 | 机载端 |
|---|---|---|---|
| 公共通信 | [frontend/communication](frontend/communication/) | [workstation/communication](workstation/communication/) | [onboard/communication](onboard/communication/) |
| 运动控制 | [frontend/control](frontend/control/) | [workstation/control](workstation/control/) | [onboard/control](onboard/control/) |
| Quest 3 遥操作 | [头显页面](frontend/control/quest/headset/) · [电脑端输入](frontend/control/quest/desktop/useVrDrive.js) | [本机配对](workstation/communication/quest/pairing.py) · [无线配对](workstation/communication/quest/wireless.py) · [点云投影](workstation/mapping/capture/quest_cloud.py) | 复用 AS2 运动控制和雷达数据 |
| 环境感知 | [frontend/perception](frontend/perception/) | [workstation/perception](workstation/perception/) | [onboard/perception](onboard/perception/) |
| 建图定位 | [frontend/mapping](frontend/mapping/) | [workstation/mapping](workstation/mapping/) | [onboard/mapping](onboard/mapping/) |
| 自主导航 | [frontend/navigation](frontend/navigation/) | [workstation/navigation](workstation/navigation/) | [onboard/navigation](onboard/navigation/) |
| 数据管理 | [frontend/data](frontend/data/) | [workstation/data](workstation/data/) | [onboard/data](onboard/data/) |
| 仿真系统 | [frontend/simulation](frontend/simulation/) | [workstation/simulation](workstation/simulation/) | — |

自主导航共用地图、选点、巡检编辑和进度显示。真机与仿真分别管理授权和执行状态。跨端共用的[定位、感知与控制算法](shared/)由共享模块维护，调用关系见[开发索引](docs/development/development.md)。

<details>
<summary>模块目录与工程资源</summary>

| 模块 | [前端](frontend/) | [工作站端](workstation/) | [机载端](onboard/) |
|---|---|---|---|
| 公共通信 | [device](frontend/communication/device/) · [diagnostics](frontend/communication/diagnostics/) · [orin](frontend/communication/orin/) · [webrtc](frontend/communication/webrtc/) | [audio](workstation/communication/audio/) · [dds](workstation/communication/dds/) · [device](workstation/communication/device/) · [http](workstation/communication/http/) · [orin](workstation/communication/orin/) · [quest](workstation/communication/quest/) · [ros](workstation/communication/ros/) · [webrtc](workstation/communication/webrtc/) | [直接查看源码](onboard/communication/) |
| 运动控制 | [drive](frontend/control/drive/) · [input](frontend/control/input/) · [quest](frontend/control/quest/) | [safety](workstation/control/safety/) · [sport](workstation/control/sport/) · [teleop](workstation/control/teleop/) | [直接查看源码](onboard/control/) |
| 环境感知 | [camera](frontend/perception/camera/) · [cloud](frontend/perception/cloud/) · [diagnostics](frontend/perception/diagnostics/) · [state](frontend/perception/state/) | [camera](workstation/perception/camera/) · [lidar](workstation/perception/lidar/) · [state](workstation/perception/state/) | [body](onboard/perception/body/) · [lidar](onboard/perception/lidar/) |
| 建图定位 | [viewer](frontend/mapping/viewer/) · [workspace](frontend/mapping/workspace/) | [capture](workstation/mapping/capture/) · [grid](workstation/mapping/grid/) · [jobs](workstation/mapping/jobs/) · [registration](workstation/mapping/registration/) | [fastlio](onboard/mapping/fastlio/) · [localization](onboard/mapping/localization/) · [preview](onboard/mapping/preview/) |
| 自主导航 | [map](frontend/navigation/map/) · [mission](frontend/navigation/mission/) · [patrol](frontend/navigation/patrol/) | [mission](workstation/navigation/mission/) · [patrol](workstation/navigation/patrol/) | [config](onboard/navigation/config/) · [mission](onboard/navigation/mission/) · [stack](onboard/navigation/stack/) |
| 数据管理 | [capture](frontend/data/capture/) · [library](frontend/data/library/) · [replay](frontend/data/replay/) | [capture](workstation/data/capture/) · [library](workstation/data/library/) · [quality](workstation/data/quality/) · [replay](workstation/data/replay/) | [直接查看源码](onboard/data/) |
| 仿真系统 | [evaluation](frontend/simulation/evaluation/) · [scenes](frontend/simulation/scenes/) · [session](frontend/simulation/session/) | [evaluation](workstation/simulation/evaluation/) · [navigation](workstation/simulation/navigation/) · [runtime](workstation/simulation/runtime/) · [scenes](workstation/simulation/scenes/) | — |

WebRTC 信令与 SDK 在 [communication/webrtc](workstation/communication/webrtc/)，运动指令在 [control/sport](workstation/control/sport/)。

| 其他目录 | 用途与入口 |
|---|---|
| 前端应用 | [应用入口](frontend/app/) · [页面](frontend/entries/) · [构建](frontend/build/) · [测试](tests/frontend/) · [共用组件、渲染与样式](frontend/shared/) |
| 工作站端服务 | [服务入口](workstation/app/) · [运行配置与子进程](workstation/runtime/) · [静态资源](workstation/assets/) |
| 机载支持 | [部署](onboard/deployment/) · [实验](onboard/experiments/) |
| [shared/](shared/) | 机体参数、定位、雷达投影、避障和建图的共用实现 |
| [hardware/](hardware/README.md) | [巡检样机](hardware/README.md#巡检样机) · [生成整机](hardware/cad/compact_power.py) · [零件源码](hardware/cad/) · [原厂资料](hardware/references/README.md) |
| [simulation/](simulation/) | [bench](simulation/bench/) · [build](simulation/build/) · [experiments](simulation/experiments/) · [fastlivo2](simulation/fastlivo2/) · [include](simulation/include/) · [src](simulation/src/) |
| [scripts/](scripts/) | [communication](scripts/communication/) · [data](scripts/data/) · [deployment](scripts/deployment/) · [launch](scripts/launch/) · [mapping](scripts/mapping/) · [setup](scripts/setup/) · [simulation](scripts/simulation/) · [verification](scripts/verification/) |
| [tests/](tests/) | [workstation](tests/workstation/) · [browser](tests/browser/) · [fixtures](tests/fixtures/) · [frontend](tests/frontend/) · [onboard](tests/onboard/) · [simulation](tests/simulation/) |
| [docs/](docs/) | [architecture](docs/architecture/) · [deployment](docs/deployment/) · [development](docs/development/) · [guides](docs/guides/) · [navigation](docs/navigation/) · [sensors](docs/sensors/) · [simulation](docs/simulation/) |
| [dependencies/](dependencies/) | [Python](dependencies/python/) · [Node.js](dependencies/node/) · [环境模板](dependencies/environment/) |

</details>
