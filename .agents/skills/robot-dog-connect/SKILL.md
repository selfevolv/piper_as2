---
name: robot-dog-connect
description: 通过网线直连或有线路由器，用 SSH 连接 piper_as2 项目的 Unitree 机械狗（192.168.123.18）。用于机械狗登录、SSH 连通性排查及 macOS 直连网口配置。
---

# 机械狗连接skill

目标为 `unitree@192.168.123.18`。本项目的 [连接说明](../../../readme.md) 记录了 SSH 密码，仅在 SSH 终端的密码提示中输入。保留 SSH 主机密钥校验。首次出现确认提示时先核对可信指纹。若已记录的主机密钥发生变化，先核实设备身份。

## 选择连接方式

1. 先运行 `ping -c 3 192.168.123.18`。有应答就先尝试方式一。无应答且电脑接在路由器上时用方式二。若已知网线直连机械狗，先检查直连链路和本机网口配置，再重新探测。
2. Ping 只验证 ICMP 可达性。若 Ping 有应答但 SSH 失败，保留 SSH 错误，根据下方步骤定位。

## 方式一 网线直连

电脑的有线网口直接接机械狗，确认接线与网卡链路后运行 SSH。

```bash
ssh -o ConnectTimeout=5 unitree@192.168.123.18
```

macOS 上用 `networksetup -listallhardwareports` 查找实际使用的有线设备名（如 `en5`），用 `ifconfig "$iface"` 检查该网口的标志、链路和 IPv4，其中 `iface` 为查到的设备名。

- 确认网口为关闭状态时，获得用户授权后执行 `sudo ifconfig "$iface" up`。网口已启用但显示链路未连通时，检查网线、转接器和机械狗电源。
- 网口没有可用的同网段地址时，获得用户授权后，从 `192.168.123.0/24` 选择一个已确认未被占用的本机地址，避开机械狗地址 `.18`、网络地址 `.0` 和广播地址 `.255`。如手动配置专用直连网口，子网掩码填 `255.255.255.0`，网关留空，然后重新 Ping 并运行上面的 SSH 命令。
- 也可在终端从项目根目录运行 `./script/connect-as2.sh "$iface" "$local_ip"`，其中 `local_ip` 为确认可用的本机地址。[现有脚本](../../../script/connect-as2.sh) 检查直连路由并使用固定的机械狗主机公钥，成功后直接进入 SSH。退出时清理由脚本添加的临时地址。若脚本报告清理失败，记录待移除的地址和网口。

## 方式二 通过路由器

确认电脑与机械狗都接入对应的路由网络，找到电脑实际连接该路由器的有线网口及其 IPv4。macOS 可用 `networksetup -listallhardwareports` 和 `ifconfig "$iface"`，Linux 可用 `ip -brief -4 addr show`。将 `local_ip` 设为实际地址，再运行 SSH。

```bash
ssh -o ConnectTimeout=5 -b "$local_ip" unitree@192.168.123.18
```

`192.168.123.99` 是本项目已有记录里的示例地址。SSH 的 `-b` 绑定本机源 IPv4。如果绑定失败，检查选定的 IPv4 是否配置在该有线网口，并核对到目标的路由。macOS 用 `route -n get 192.168.123.18`，Linux 用 `ip -4 route get 192.168.123.18 from "$local_ip"`。

## 验证登录

进入远端 shell 后，可运行 `id -un` 和 `hostname`，确认远端用户为 `unitree` 并记录设备主机名。超时或无路由时检查链路、地址和路由。出现 `Connection refused` 时检查设备的 SSH 服务。出现 `Permission denied` 时核对账户和项目记录里的密码。报告用到的连接方式和实际登录结果。
