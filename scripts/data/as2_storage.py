"""AS2 recording inventory, verified backup and single-recording cleanup."""
import argparse
from functools import lru_cache
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

if __package__:
    from . import as2_storage_remote as agent
else:
    import as2_storage_remote as agent

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "data" / "orin-backups"


@lru_cache(maxsize=1)
def ssh():
    address = subprocess.check_output([
        shutil.which("pwsh.exe") or "powershell.exe", "-NoProfile", "-File",
        str(ROOT / "scripts/communication/as2-ssh.ps1"), "-ResolveOnly"], text=True).strip()
    agent.require(address, "未找到 AS2 有线接口，不会自动修改网络")
    return ["ssh.exe", "-T", "-b", str(IPv4Address(address)), "-o", "StrictHostKeyChecking=yes",
            "-o", "BatchMode=yes", "-o", "UpdateHostKeys=no", "-o", "ForwardAgent=no",
            "-o", "ClearAllForwardings=yes", "-o", "ConnectTimeout=6", "as2-edu",
            "nice -n 19 ionice -c3 python3 -B -"]


def remote(op, key="", output=None, *, command=None, **kwargs):
    # Pass data as a literal, never as shell arguments.
    args = dict(op=op, key=key, **kwargs)
    source = Path(agent.__file__).read_text(encoding="utf-8")
    source += f'\nresult = worker(Path.home() / "as2_platform", **{args!r})\n'
    source += 'if result is not None: print(json.dumps(result))\n'
    reply = subprocess.run(command or ssh(), input=source.encode(), check=True, timeout=30 if op == "overview" else None,
                           stdout=output if output is not None else subprocess.PIPE)
    if output is None:
        return json.loads(reply.stdout)


def copies(base):
    home = Path(os.environ.get("AS2_RESOURCE_HOME", ROOT / "data"))
    for folder in [home / "recordings", Path(os.environ.get("AS2_RECORDINGS", ROOT / "sensor-recordings"))]:
        for marker in folder.glob("*/transfer.json"):
            try:
                info = json.loads(marker.read_text(encoding="utf-8"))
                if isinstance(info, dict) and isinstance(info.get("remote"), str):
                    yield info["remote"], marker.parent
            except (OSError, ValueError):
                continue
    if base.is_dir():
        for child in base.iterdir():
            if child.is_dir():
                yield child.name, child


def report(base):
    data = remote("list")
    found = dict(copies(base))
    gib = 1024**3
    print(f"磁盘可用 {data['free']/gib:.1f} / {data['total']/gib:.1f} GiB")
    print("   MiB  状态         机载编号                    电脑副本（未校验）")
    for size, key, state in data["rows"]:
        print(f"{size/1024**2:6.1f}  {state:11}  {key:26}  {found.get(key, '-')}")
    print(f"共 {len(data['rows'])} 组，顶层文件占用 {sum(r[0] for r in data['rows'])/gib:.2f} GiB")


def local_file(folder, name):
    reserved = os.path.isreserved(name) if hasattr(os.path, "isreserved") else Path(name).is_reserved()
    agent.require(Path(name).name == name and ":" not in name and name not in ("", ".", "..")
                  and not reserved, "无效文件名")
    return folder / name


def verify(folder, hashes):
    agent.directory(folder)
    agent.require(hashes, "空清单")
    for name, expected in hashes.items():
        agent.require(agent.digest(local_file(folder, name)) == expected, "副本校验失败 " + name)


def backup(key, target, hashes, *, fetch=None, receipt=False):
    agent.require(not target.exists(), "已有同名目录，请用 verify 核对")
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp) / "incoming"
        stage.mkdir()
        for name in hashes:
            print("备份", name, flush=True)
            with local_file(stage, name).open("xb") as out:
                (fetch or remote)("fetch", key, name=name, output=out)
        verify(stage, hashes)
        if receipt:
            with (stage / "transfer.json").open("x", encoding="utf8") as out:
                json.dump(dict(remote=key, sha256=hashes), out)
        stage.rename(target)


def main():
    parser = argparse.ArgumentParser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        description="AS2 机载录包管理。默认只读，按编号操作，不按时间删除。",
        epilog="""使用顺序
  list                查看机载占用和本机副本线索，SKIP 表示暂不支持处理
  backup 编号         下载至电脑并逐文件校验，已有副本可跳过
  verify 编号         只读检查两端 SHA-256，非默认目录可加 --copy 路径
  clean 编号          预览并校验，只有追加 --apply 才会删除机载原件

请在采集和部署结束后清理。若执行时断线，保留电脑副本并重新盘点。""")
    parser.add_argument("action", nargs="?", default="list", choices=["list", "backup", "verify", "clean"])
    parser.add_argument("key", nargs="?", help="单个机载录包编号")
    parser.add_argument("--archive", type=Path, default=ARCHIVE, help="备份根目录，默认 data/orin-backups")
    parser.add_argument("--copy", type=Path, help="指定已有的电脑录包目录用于校验")
    parser.add_argument("--apply", action="store_true", help="仅 clean 可用，校验后永久删除指定机载录包")
    args = parser.parse_args()
    if args.apply and args.action != "clean" or args.copy and args.action not in ("verify", "clean"):
        parser.error("操作与参数不匹配")
    if args.action == "list":
        if args.key:
            parser.error("list 不接受编号")
        return report(args.archive)
    if not args.key:
        parser.error("请指定单个机载编号")
    key = args.key
    hashes = remote("manifest", key)
    target = args.archive / key
    if args.action == "backup":
        backup(key, target, hashes)
    else:
        target = args.copy or dict(copies(args.archive)).get(key, target)
        verify(target, hashes)
    print(f"{key} 的 {len(hashes)} 个文件 SHA-256 一致，副本位于 {target}")
    if args.action == "clean":
        if args.apply:
            remote("remove", key, expected=hashes)
            print("已清理机载录包", key)
        else:
            print("仅预览，没有删除。确认需要释放机载空间后，使用相同命令加 --apply。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"操作未完成，请核对两端文件后重试。{exc}")
