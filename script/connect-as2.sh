#!/bin/bash

robot_ip=192.168.123.18
iface=${1:-}
local_ip=${2:-}
added=0

usage() {
  printf '%s\n' "用法：$(basename "$0") [网口 [本机IPv4]]" \
    '不带参数时优先复用现有直连地址，否则在终端提示输入。' \
    '手动输入时请选用 192.168.123.0/24 中未被其他设备占用的地址。'
}

if [[ $iface == --help ]]; then
  usage
  exit 0
fi
if (( $# > 2 )); then
  usage >&2
  exit 2
fi

os=$(uname -s) || exit 1
case "$os" in
  Linux) command -v ip >/dev/null || { printf 'Linux 上需要 iproute2 的 ip 命令。\n' >&2; exit 1; } ;;
  Darwin) ;;
  *) printf '仅支持 macOS 和 Linux。\n' >&2; exit 1 ;;
esac

valid_ip() {
  [[ $1 =~ ^192\.168\.123\.([1-9][0-9]{0,2})$ ]] &&
    (( BASH_REMATCH[1] < 255 )) && [[ $1 != "$robot_ip" ]]
}

# 两个系统统一输出「网口 地址」，用于挑选已有地址及检查本机冲突。
ipv4_addresses() {
  case "$os" in
    Linux)
      ip -o -4 addr show | awk '{sub(/@.*/, "", $2); sub(/\/.*/, "", $4); print $2, $4}'
      ;;
    Darwin)
      ifconfig -a | awk '/^[^[:space:]]/ {iface=$1; sub(/:$/, "", iface)} $1=="inet" {print iface, $2}'
      ;;
  esac
}

ethernet_iface() {
  [[ $1 =~ ^[[:alnum:]][[:alnum:]_.:-]*$ ]] || return 1
  case "$os" in
    Linux)
      ip -d -o link show dev "$1" 2>/dev/null | awk '
        /link\/ether/ && !/POINTOPOINT|[[:space:]](tun|wireguard|vxlan|geneve|gretap|erspan)[[:space:]]/ { found=1 }
        END { exit !found }'
      ;;
    Darwin)
      ifconfig "$1" 2>/dev/null | awk '/POINTOPOINT/ {p2p=1} $1=="ether" {ether=1} END {exit (!ether || p2p)}'
      ;;
  esac
}

# 只接受直连路由。macOS 的 MAC/link# 是链路层信息，用 GATEWAY 标志判断三层网关。
direct_route() {
  case "$os" in
    Linux)
      local from=()
      [[ -z ${1:-} ]] || from=(from "$1")
      ip -4 route get "$robot_ip" "${from[@]}" 2>/dev/null | awk '
        NR==1 {
          for (i=1; i<=NF; i++) {
            if ($i=="via") exit
            if ($i=="dev") dev=$(i+1)
            if ($i=="src") src=$(i+1)
          }
          if (dev!="") print dev, src
        }'
      ;;
    Darwin)
      route -n get "$robot_ip" 2>/dev/null | awk '
        $1=="interface:" {dev=$2}
        $1=="flags:" && /[<,]GATEWAY[,>]/ {gateway=1}
        END {if (dev!="" && !gateway) print dev}'
      ;;
  esac
}

addresses=$(ipv4_addresses) || exit 1
read -r route_iface route_ip <<< "$(direct_route)"

# 优先使用现有直连地址，保留网口原有 DHCP 或手动配置。
if [[ -n $route_iface && ( -z $iface || $iface == "$route_iface" ) && -z $local_ip ]] && ethernet_iface "$route_iface"; then
  if [[ $os == Darwin ]]; then
    while read -r address_iface address_ip; do
      if [[ $address_iface == "$route_iface" ]] && valid_ip "$address_ip"; then
        route_ip=$address_ip
        break
      fi
    done <<< "$addresses"
  fi
  if valid_ip "$route_ip" &&
    awk -v iface="$route_iface" -v ip="$route_ip" '$1==iface && $2==ip { found=1 } END { exit !found }' <<< "$addresses"; then
    iface=$route_iface
    local_ip=$route_ip
  fi
fi

if [[ -z $iface || -z $local_ip ]]; then
  if [[ ! -t 0 ]]; then
    usage >&2
    exit 2
  fi
  if [[ -z $iface ]]; then
    printf '可选网口：\n' >&2
    case "$os" in
      Linux) ip -brief link show >&2 ;;
      Darwin) ifconfig -l >&2 ;;
    esac
    read -r -p '请输入连接机械狗的网口：' iface || exit 2
  fi
  if [[ -z $local_ip ]]; then
    read -r -p '请输入 192.168.123.0/24 内确认未占用的本机 IPv4：' local_ip || exit 2
  fi
fi

if ! ethernet_iface "$iface"; then
  printf '无法使用网口 %s，请指定接有机械狗的以太网口。\n' "$iface" >&2
  exit 2
fi
if ! valid_ip "$local_ip"; then
  printf '本机 IPv4 无效，请使用 192.168.123.1–254 且避开 %s。\n' "$robot_ip" >&2
  exit 2
fi

existing_iface=$(awk -v ip="$local_ip" '$2==ip { print $1 }' <<< "$addresses" | sort -u)
if [[ -n $existing_iface && $existing_iface != "$iface" ]]; then
  printf '本机地址 %s 已分配给其他网口，未修改配置。\n' "$local_ip" >&2
  exit 2
fi

run_admin() {
  if (( EUID == 0 )); then
    "$@"
  else
    sudo -- "$@"
  fi
}

# 临时地址与既有配置共存，只清理由本次脚本添加的地址。
change_address() {
  case "$os:$1" in
    Linux:add) run_admin ip -4 addr add "$local_ip/24" dev "$iface" ;;
    Linux:remove) run_admin ip -4 addr del "$local_ip/24" dev "$iface" ;;
    Darwin:add) run_admin ifconfig "$iface" inet "$local_ip" netmask 255.255.255.0 alias ;;
    Darwin:remove) run_admin ifconfig "$iface" inet "$local_ip" -alias ;;
  esac
}

cleanup() {
  local result=$1
  if (( added )) && ! change_address remove; then
    printf '清理失败，请手动移除 %s 上的临时地址 %s。\n' "$iface" "$local_ip" >&2
    if (( result == 0 )); then result=1; fi
  fi
  if ! rm -f "$known_hosts" && (( result == 0 )); then result=1; fi
  exit "$result"
}

known_hosts=$(mktemp /tmp/as2-known-hosts.XXXXXXXX) || exit 1
trap 'cleanup "$?"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if [[ -z "$existing_iface" ]]; then
  change_address add || exit 1
  added=1
fi

read -r route_iface _ <<< "$(direct_route "$local_ip")"
if [[ $route_iface != "$iface" ]]; then
  printf '到 %s 的路由未通过 %s 直连，已停止连接。\n' "$robot_ip" "$iface" >&2
  exit 1
fi

# 锁定这台机械狗实测的 ED25519 主机密钥，密码仍在终端交互输入。
printf '%s %s\n' "$robot_ip" 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMHDZppE6cz99JIiplpwXm3oKZ7aAm3HPNoN+I0Jz303' > "$known_hosts" || exit 1
ssh -t -F /dev/null -b "$local_ip" -o ConnectTimeout=5 \
  -o StrictHostKeyChecking=yes -o UpdateHostKeys=no -o HostKeyAlgorithms=ssh-ed25519 \
  -o UserKnownHostsFile="$known_hosts" -o GlobalKnownHostsFile=/dev/null \
  -o PreferredAuthentications=keyboard-interactive,password "unitree@$robot_ip" \
  'grep "^PRETTY_NAME=" /etc/os-release; uname -r; exec "${SHELL:-/bin/bash}" -l'
exit $?
