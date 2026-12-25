#!/usr/bin/env bash
# Run as unitree after the one-time installation of mapping.conf.
set -euo pipefail
cd "$HOME/as2_platform/mapping"
unit=as2-onboard.service
exec 8<>../logs/acquire.lock
flock -n 8 || { echo 'Acquisition in progress' >&2; exit 1; }
old=$(readlink -e current)
if [[ ${1:-} == --rollback ]]; then
    next=$(readlink -e previous)
else
    [[ ${1:-} =~ ^[A-Za-z0-9_-]+$ ]]
    next=$(readlink -e "releases/$1")
    [[ $next == "$PWD/releases/"* ]]
fi
[[ $old != "$next" ]]
(cd "$next"; sha256sum --quiet -c SHA256SUMS)
bash "$next/run-dufo.sh" --check
sudo -v
point() {
    ln -s "$1" "$2.$$" && mv -Tf "$2.$$" "$2"
}
restart() {
    sudo -n systemctl restart "$unit" || return 1
    local pid stamp
    pid=$(systemctl show "$unit" -p MainPID --value)
    grep -aFq "$1/slam.py" "/proc/$pid/cmdline" || return 1
    stamp=$(systemctl show "$unit" -p WatchdogTimestampMonotonic --value)
    sleep 7
    [[ $pid == "$(systemctl show "$unit" -p MainPID --value)" &&
       $(systemctl show "$unit" -p WatchdogTimestampMonotonic --value) -gt $stamp ]]
}
point "$next" current
if ! restart "$next"; then
    point "$old" current
    restart "$old"
    exit 1
fi
point "$old" previous
