---
name: robot-dog-connect
description: 用 SSH 连接 piper_as2 项目的 Unitree 机械狗（192.168.123.18）。适用于网线直连、经路由器连接，以及 macOS 上同时通过 Wi-Fi 上网和 USB 有线口连接机械狗的检查与配置。
---

# 机械狗连接skill

SSH 目标为 `unitree@192.168.123.18`。参见[项目连接说明](../../../docs/guides/workbench.md)，仅在 SSH 终端的密码提示中输入设备密码。保留主机密钥校验，首次提示或已记录的密钥变化时先核实设备身份。

## 选择连接方式

先运行 `ping -c 3 192.168.123.18`，同时检查目标路由和本机实际有线地址。Ping 测 ICMP，以 TCP 22 判断 SSH 端口是否可达。目标路由显示机械狗在有线口所在子网时，用直连方式。若无直连路由且机械狗位于路由器后面，确认网关确实能转发到目标后用路由器方式。两项均未确认时先检查接线、网口和地址。

## macOS 通过 Wi-Fi 上网并连接机械狗

本项目 Mac 已验证的配置是 Wi-Fi `en0` 优先并负责上网，`USB 10/100/1000 LAN`（`en8`）使用手动地址 `192.168.123.123/24`，无 IPv4/IPv6 默认网关和 DNS，IPv6 仅链路本地。USB 重插或换机器后用 `networksetup -listallhardwareports`、`networksetup -listnetworkserviceorder` 和 `ifconfig` 重新识别 Wi-Fi、有线口及 IPv4。示例地址仅用于已配置并确认无冲突的设备。

1. SSH 前检查 `route -n get 192.168.123.18`。应显示选定的 USB 有线口，flags 中无 `GATEWAY`，且该网口已有可用的同网段地址。同时用 `route -n get 1.1.1.1` 检查公网路径走 Wi-Fi，用 `scutil --dns` 核对默认 DNS，再实测 HTTPS。分别保留下面示例中绑定 Wi-Fi 和省去 `--interface "$wifi_iface"` 两次请求的结果，两次源地址都应是 Wi-Fi 的 IPv4。机器上存在正常使用的代理或 VPN 时先核对当前上网路径，发现差异先报告。
2. 从项目根目录用实际有线网口和**已经配置**的地址启动 [现有脚本](../../../scripts/communication/connect-as2.sh)，使用可交互的终端，在 SSH 提示时输入密码。复用已有地址时无需 sudo，脚本会检查机械狗直达路由并用固定的机械狗主机密钥验证身份。如果地址缺失或意外出现管理员提示，停止该次连接，检查配置。
3. 已通过 SSH 认证且仅验证连通性时，如果远端登录 Shell 停在 `ros:foxy(1) noetic(2) ?`，可在这个明确提示处按 Ctrl-C 进入命令提示符。运行 `id -un`、`hostname`，核对远端用户为 `unitree`。保留 SSH 会话时在另一个本机终端复查公网路由、默认 DNS 和实际 HTTPS，或退出 SSH 后立即复查。两个链路都通过才报告成功。该配置曾实测 Wi-Fi HTTPS 成功，机械狗返回 `unitree@ubuntu`。下次连接重新实测。

```bash
curl -4 --noproxy '*' --interface "$wifi_iface" --fail --head \
  --connect-timeout 5 --max-time 8 --silent --show-error --output /dev/null \
  --write-out 'HTTP %{http_code} source %{local_ip}\n' https://www.apple.com/
./scripts/communication/connect-as2.sh "$iface" "$local_ip"
```

如果 Wi-Fi 基线有问题或 USB 配置缺失，先描述差异。具体网络调整须先获得授权，默认保留正在工作的 Wi-Fi，避免自动启用 USB 服务、改变路由、服务顺序或 DNS。获准配置时，先记录原网口启停、地址模式、IPv6、网关、DNS、服务顺序及 HTTPS 基线。优先保留 Wi-Fi 的上网配置，在启用 USB 前将 USB 设为已确认空闲的 `192.168.123.x/24`，留空网关和 DNS，确保 USB 无 IPv6 默认路由，再启用并同时验收。任一项失败，恢复本次改动前的配置并复测 Wi-Fi。需要 macOS 管理员认证时由用户在本机授权界面操作。

## 普通网线直连

电脑与机械狗直连或接入同一交换网络后，核对链路和同网段 IPv4。已知目标走当前网口时可执行 `ssh -o ConnectTimeout=5 unitree@192.168.123.18`。网口未启用或无地址时，确认接线及网卡，再按授权使用未占用的 `192.168.123.x/24`，避开机械狗地址 `.18`。有线口专供机械狗时网关留空。

也可用项目脚本连接确认存在的直连网口。授权使用临时地址时，脚本退出会清理它添加的地址。出现清理失败时，记录网口和本次新增地址并核对恢复。

## 通过路由器

在已确认能转发到机械狗的网络中，重新读取实际有线网口的 IPv4。macOS 用 `ifconfig "$iface"` 和 `route -n get 192.168.123.18`，Linux 用 `ip -brief -4 addr show` 和 `ip -4 route get 192.168.123.18 from "$local_ip"`。将 `local_ip` 设为实际地址后执行：

```bash
ssh -o ConnectTimeout=5 -b "$local_ip" unitree@192.168.123.18
```

`192.168.123.99` 是旧示例。SSH 的 `-b` 绑定本机源地址，目标路由需要由系统或实际网络提供。

## 判断连接结果

所有方式都以进入远端 Shell 并核对 `id -un`、`hostname` 为准。超时或无路由时检查链路、地址和目标路由。遇到 `Connection refused` 检查 SSH 服务。遇到 `Permission denied` 核对账户和项目 SSH 凭证。报告使用的接口、连接结果，以及适用时的 Wi-Fi 外网实测结果。
