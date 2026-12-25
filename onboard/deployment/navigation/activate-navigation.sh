#!/usr/bin/env bash
# User-service activation snapshots the installed unit independently of releases.
set -euo pipefail
release_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
root=$(dirname "$release_dir")
release=$(basename "$release_dir")
[[ $release =~ ^nav-[0-9a-f]{16}$ ]]
unit=as2-navigation.service
supervisor=as2-lifecycle.service
unit_dir="$HOME/.config/systemd/user"
mkdir -p "$unit_dir" "$root/logs"
exec 8>"$root/logs/navigation-release.lock"
flock -n 8
valid_release() { [[ $1 =~ ^nav-[0-9a-f]{16}$ || $1 =~ ^nav-web-[0-9a-f]{12}$ ]]; }
atomic_link() {
    local target=$1 link=$2
    ln -s "$target" "$link.new.$$"
    mv -Tf "$link.new.$$" "$link"
}
restore() {
    local snapshot=$1 previous
    (cd "$snapshot" && sha256sum -c SHA256SUMS)
    previous=$(cat "$snapshot/previous-link")
    if [[ -n $previous ]]; then
        valid_release "$previous" && test -d "$root/$previous"
        (cd "$root/$previous" && sha256sum -c "$snapshot/release.SHA256SUMS")
    fi
    if [[ -e $unit_dir/$unit || -L $unit_dir/$unit ]]; then
        systemctl --user stop "$unit"
        systemctl --user disable "$unit" || true
    fi
    if [[ -e $unit_dir/$supervisor || -L $unit_dir/$supervisor ]]; then
        systemctl --user stop "$supervisor"
        systemctl --user disable "$supervisor" || true
    fi
    if [[ -n $previous ]]; then
        atomic_link "$previous" "$root/navigation-current"
    elif [[ -L $root/navigation-current ]]; then
        unlink "$root/navigation-current"
    fi
    local service
    for service in "$supervisor" "$unit"; do
        if [[ -f $snapshot/$service ]]; then
            cp "$snapshot/$service" "$unit_dir/$service.restore.$$"
            mv -Tf "$unit_dir/$service.restore.$$" "$unit_dir/$service"
        elif [[ -e $unit_dir/$service || -L $unit_dir/$service ]]; then
            unlink "$unit_dir/$service"
        fi
    done
    systemctl --user daemon-reload
    for service in "$supervisor" "$unit"; do
        if [[ $(cat "$snapshot/$service.enabled") == true ]]; then systemctl --user enable "$service"; fi
        if [[ $(cat "$snapshot/$service.active") == true ]]; then systemctl --user start "$service"; fi
    done
}
if [[ ${1:-} == --rollback ]]; then
    saved=$(readlink "$root/logs/navigation-previous-snapshot")
    [[ $saved =~ ^navigation-snapshot-nav-[0-9a-f]{16}-[A-Za-z0-9]{8}$ ]]
    restore "$root/logs/$saved"
    echo 'Restored previous release and exact installed unit; no patrol task submitted'
    exit 0
fi
cd "$release_dir"
AS2_PLATFORM_ROOT="$root" bash verify-navigation.sh
previous=$(readlink "$root/navigation-current" || true)
[[ -z $previous ]] || { valid_release "$previous" && test -d "$root/$previous"; }
snapshot=$(mktemp -d "$root/logs/navigation-snapshot-$release-XXXXXXXX")
printf '%s\n' "$previous" >"$snapshot/previous-link"
for service in "$unit" "$supervisor"; do
    if systemctl --user is-active --quiet "$service"; then echo true; else echo false; fi >"$snapshot/$service.active"
    if systemctl --user is-enabled --quiet "$service"; then echo true; else echo false; fi >"$snapshot/$service.enabled"
    if [[ -e $unit_dir/$service ]]; then cp -L "$unit_dir/$service" "$snapshot/$service"; fi
done
if [[ -n $previous ]]; then
    (cd "$root/$previous" && find . -maxdepth 1 -type f -print0 | sort -z | xargs -0 -r sha256sum) >"$snapshot/release.SHA256SUMS"
else
    : >"$snapshot/release.SHA256SUMS"
fi
(cd "$snapshot" && sha256sum previous-link as2-*.service* release.SHA256SUMS >SHA256SUMS)
trap 'trap - ERR; restore "$snapshot"; exit 1' ERR
for service in "$unit" "$supervisor"; do
    if [[ $(cat "$snapshot/$service.active") == true ]]; then systemctl --user stop "$service"; fi
done
atomic_link "$release" "$root/navigation-current"
for service in "$supervisor" "$unit"; do
    atomic_link "$release_dir/$service" "$unit_dir/$service"
done
systemctl --user daemon-reload
systemctl --user enable --now "$supervisor" "$unit"
systemctl --user is-active --quiet "$supervisor"
systemctl --user is-active --quiet "$unit"
if [[ -n $previous && $previous != "$release" ]]; then atomic_link "$previous" "$root/navigation-previous"; fi
atomic_link "$(basename "$snapshot")" "$root/logs/navigation-previous-snapshot"
trap - ERR
printf 'Navigation bridge active: %s; no patrol task submitted\n' "$release"
