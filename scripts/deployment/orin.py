"""Read the Orin snapshot used by both the workbench and the command line."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.deployment import releases, ssh
from scripts.deployment.artifacts import ROOT, package_files

from scripts.deployment.releases import MODULES

PROFILE = ROOT/".cache/standing-profile/inputs.json"


def manifest_digest(hashes):
    raw = "".join(f"{digest}  {name}\n" for name, digest in sorted(hashes.items()))
    return hashlib.sha256(raw.encode()).hexdigest()


def local_files(key, row, inputs):
    defaults = {}
    if key == "nav":
        paths = runpy.run_path(str(Path(__file__).with_name("deploy-navigation.py")))["source_paths"]
        defaults = paths()
        if inputs is None and PROFILE.is_file():
            inputs = PROFILE
        row["profile"] = str(inputs) if inputs else "默认导航清单"
        files = paths(inputs)
    else:
        files = {p.name: p for p in package_files(key)}
    hashes = {}
    for name, path in files.items():
        try:
            data = path.read_bytes()
        except OSError:
            row["issues"][name] = "本地输入缺失或不可读"
            continue
        source = defaults.get(name)
        if source and source != path and source.is_file() and source.read_bytes() != data:
            row["issues"][name] = "发布清单覆盖了不同的工作区文件"
        if key in ("install", "slam") and (name.endswith(".sh") or name == "as2-onboard.service"):
            data = data.replace(b"\r\n", b"\n")
        hashes[name] = hashlib.sha256(data).hexdigest()
    if len(hashes) == len(files):
        row["local"] = ("nav-" if key == "nav" else "sha256-") + manifest_digest(hashes)[:16]
    return hashes, list(files)


def clean(text):
    return "\n".join(line[:500] for line in text.splitlines() if not re.search(
        r"(?i)password|token|secret|authorization|aes.key|private.key|deploy.key|ssh.key", line))


def read_remote(transport, items, log_id, task, offset, session=None):
    wireless = transport == "wireless"
    opts = ssh.tunnel_options() if wireless else ssh.wired_bind()
    source = Path(__file__).with_name("orin_probe.py").read_text(encoding="utf8")
    # Only application-owned names enter the probe. No paths, shell text or
    # unit names can be supplied by an HTTP client.
    script = f"python3 -IB - <<'PY'\n{source}\nprobe({items!r}, {log_id!r})\nPY\n"
    try:
        auth = releases.credentials(session.target.folder if session else None) if wireless else ""
        status = releases.status_script(offset=offset)
        if task:
            status += "\n" + releases.status_script(task)
        script += f"(cd ~/as2_platform || exit 1\n{auth}\n{status}\n) || true\n"
        warning = "发布记录不可用或部署配对未通过"
    except SystemExit:
        warning = "未配对部署密钥，无法读取发布记录"
    if session is not None:
        try:
            lines = session.run(script)
        except ConnectionError as exc:
            raise RuntimeError(clean(str(exc))) from exc
    else:
        p = subprocess.run([ssh.SSH[0], *opts, *ssh.SSH[1:], "bash -se"],
                           input=script.encode(), capture_output=True, timeout=50)
        if p.returncode:
            message = clean(p.stderr.decode(errors="replace"))[-400:] or f"SSH exit {p.returncode}"
            if not wireless and re.search(r"(?im)^ssh: connect to host .+ port \d+: ", message):
                raise ssh.WiredUnavailable(message)
            raise RuntimeError(message)
        lines = p.stdout.decode().splitlines()
    if not lines:
        raise ValueError("SSH 未返回快照")
    result = json.loads(lines[0])
    if len(lines) > 1:
        try:
            result["release"] = json.loads(lines[1])
        except ValueError:
            result["error"] = warning
            return result
        latest = result["release"]
        if offset is not None:
            result["history"] = latest.pop("history", [])
            result["more"] = latest.pop("more", False)
        if task:
            try:
                result["task"] = json.loads(lines[2]) if len(lines) > 2 else {}
            except ValueError:
                result["task"] = {}
            if not result["task"]:
                result["error"] = "找不到该发布任务或记录不可读"
        for job in [latest, result.get("task", {}), *result.get("history", [])]:
            for name in ("log", "reason"):
                if name in job:
                    job[name] = clean(job[name])
    else:
        result["error"] = " · ".join(filter(None, [result.get("error"), warning]))
    return result


def compare(row, hashes, remote, detail):
    actual = remote.pop("hashes", None)
    errors = remote.pop("errors", [])
    row.update(remote)
    if row["running"] and row["installed"]:
        row["active_match"] = row["running"] == row["installed"]
    issues = row.pop("issues")
    if issues:
        errors.append("；".join(f"{kind} × {count}" for kind, count in Counter(issues.values()).items()))
    digest = row.pop("digest", None)
    if digest and row["local"]:
        row["match"] = digest == manifest_digest(hashes)
    if actual is not None and row["local"]:
        row["match"] = hashes == actual
    if detail:
        changes = []
        for name in sorted(set(issues) | set(hashes) | set(actual or {})):
            kinds = [issues[name]] if name in issues else []
            if actual is not None and name in hashes and actual.get(name) != hashes[name]:
                kinds.append("内容不同" if name in actual else "机载缺失")
            elif row["local"] and name not in hashes:
                kinds.append("仅机载")
            if kinds:
                changes.append(dict(path=name, kind=" · ".join(kinds), local=hashes.get(name),
                                    installed=(actual or {}).get(name)))
        row["changes"] = changes
    if errors:
        row["error"] = " · ".join(errors)
    if "logs" in row:
        row["logs"] = clean(row["logs"])


def query(transport, view="status", module=None, *, inputs=None, task=None, offset=0, session=None):
    if session is not None and transport != "wireless":
        raise ValueError("Only wireless queries can use a persistent session")
    if transport not in ("auto", "wired", "wireless") or view not in ("status", "diff", "logs", "task", "history"):
        raise ValueError("无效连接或查询")
    if type(offset) is not int or offset < 0 or (offset and view != "history"):
        raise ValueError("Invalid history offset")
    if (view == "task" and not re.fullmatch("[a-f0-9]{32}", task or "")) or (view != "task" and task is not None):
        raise ValueError("Invalid task id")
    if module not in MODULES and (module is not None or view in ("diff", "logs")):
        raise ValueError("请选择有效模块")
    if view == "diff" and not MODULES[module][2]:
        raise ValueError("该模块没有独立发布清单")
    rows, items, local = [], [], {}
    for key, (label, stem, link, entry) in MODULES.items():
        if session and view != "status" and key != module:
            continue
        unit = f"as2-{stem}.service" if stem else ""
        row = dict(id=key, label=label, unit=unit, versioned=bool(link), state="unknown", local=None,
                   installed=None, running=None, match=None, active_match=None, issues={})
        rows.append(row)
        local[key], names = {}, []
        if link:
            try:
                local[key], names = local_files(key, row, inputs)
            except (OSError, ValueError, TypeError, RuntimeError) as exc:
                row["issues"]["清单"] = str(exc)
        items.append(dict(id=key, link=link, entry=entry, unit=unit, names=names,
                          summary=session is not None and view == "logs",
                          compact=session is not None and view == "status"))
    auto = transport == "auto"
    if auto:
        transport = "wired"
    args = (items, module if view == "logs" else None, task, offset if view == "history" else None)
    if session is not None:
        args += (session,)
    try:
        try:
            result = read_remote(transport, *args)
        except ssh.WiredUnavailable:
            if not auto:
                raise
            transport = "wireless"
            result = read_remote(transport, *args)
        result["reachable"] = True
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        result = dict(reachable=False, error=str(exc), modules={})
    for row in rows:
        key = row["id"]
        compare(row, local[key], result["modules"].get(key, {}), view == "diff" and key == module)
        if key == module == "install" and view == "logs":
            row["logs"] = "最近一次发布（所有模块）\n" + result.get("release", {}).get("log", "暂无记录")
    result.update(transport=transport, at=datetime.now(timezone.utc).isoformat(), modules=rows)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("view", nargs="?", default="status", choices=["status", "diff", "logs", "history", "task"])
    parser.add_argument("module", nargs="?", help="Module (" + ", ".join(MODULES) + ") or task id")
    parser.add_argument("--offset", type=int, default=0, help="History offset")
    parser.add_argument("--inputs", type=Path, help="Navigation release inputs.json")
    parser.add_argument("--wireless", action="store_true", help="Use paired SSH over local WebRTC")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    task = args.module if args.view == "task" else None
    if task:
        args.module = None
    try:
        result = query("wireless" if args.wireless else "wired", args.view, args.module,
                       inputs=args.inputs, task=task, offset=args.offset)
    except ValueError as exc:
        parser.error(str(exc))
    if args.module:
        result["modules"] = [m for m in result["modules"] if m["id"] == args.module]
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(result["at"], result["transport"], result.get("host", ""), "SSH 可达" if result["reachable"] else "未确认", result.get("error", ""))
        if result.get("resources"):
            print("负载 / 可用内存 / 剩余磁盘", *result["resources"].values())
        if result.get("release"):
            print("最近发布", json.dumps(result["release"], ensure_ascii=False))
        if args.view == "history":
            for job in result.get("history", []):
                print(*(job.get(k, "-") for k in ("started", "token", "action", "phase", "result", "reason")))
        if args.view == "task":
            print(json.dumps(result.get("task"), ensure_ascii=False, indent=2))
        matches = {True: "一致", False: "不同", None: "未确认"}
        for m in result["modules"]:
            print(m["id"], m["label"], m["unit"], m["state"] if m["unit"] else "按需运行")
            if m["versioned"]:
                print("  本地", m["local"] or "未知", matches[m["match"]], "安装", m["installed"] or "未知",
                      "运行", m["running"] or "未知", matches[m["active_match"]])
            for name in ("profile", "evidence", "previous", "rollback", "error", "logs"):
                if m.get(name):
                    print(" ", m[name])
            for change in m.get("changes", []):
                print(" ", change["kind"], change["path"])
    if not result["reachable"] or (task and not result.get("task")):
        return 1
    return int(args.view == "history" and "history" not in result)


if __name__ == "__main__":
    sys.exit(main())
