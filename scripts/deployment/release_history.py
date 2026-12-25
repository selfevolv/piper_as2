"""Task records in the existing Orin logs directory. Also runs on Python 3.8."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

if __package__:
    from scripts.deployment.orin_probe import service, recovery


def save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as out:
        json.dump(data, out)
    os.replace(out.name, path)


def read(path):
    if path.is_symlink() or not path.is_file():
        return {}
    return json.loads(path.read_bytes())


def tail(path, size):
    if path.is_symlink() or not path.is_file():
        return ""
    with path.open("rb") as stream:
        stream.seek(max(0, os.fstat(stream.fileno()).st_size - size))
        return stream.read(size).decode(errors="replace")


def task_record(root, token, detail=False, summary=False):
    if not re.fullmatch("[0-9a-f]{32}", token):
        raise ValueError("Invalid task id")
    base = root/"logs"/("deploy-" + token)
    job = read(base.with_suffix(".json"))
    if not job:
        latest = read(root/"logs/.deploy-latest.json")
        if latest.get("token") != token:
            return {}
        job = latest
    log = base.with_suffix(".log")
    job.pop("service", None)
    code = tail(base.with_suffix(".exit"), 16).strip()
    if code.isdecimal() and job.get("exit") is None:
        job.update(exit=int(code), result="failed" if int(code) else "succeeded")
    job.setdefault("exit", None)
    job.setdefault("result", "pending")
    job.setdefault("log_path", str(log.relative_to(root)))
    if not summary:
        job["log"] = tail(log, 8192 if detail else 900)
    if not detail:
        for key in ("hashes", "changes", "events"):
            job.pop(key, None)
    return job


def report(root, links, token=None, offset=None):
    latest = read(root/"logs/.deploy-latest.json")
    key = token or latest.get("token")
    result = task_record(root, key, detail=bool(token)) if key else {}
    if token and not result:
        return {}
    result["links"] = {k: os.readlink(root/v) for k, v in links.items() if (root/v).is_symlink()}
    if offset is not None:
        # Only read detailed manifests for the selected page. A legacy latest
        # record may predate per-task JSON files.
        paths = [p for p in (root/"logs").glob("deploy-*.json")
                 if re.fullmatch("deploy-[0-9a-f]{32}", p.stem) and not p.is_symlink()]
        paths.sort(key=lambda p: p.stat().st_mtime_ns, reverse=True)
        result["history"] = []
        for path in paths[offset:offset+20]:
            try:
                result["history"].append(task_record(root, path.stem[7:], summary=True))
            except (ValueError, OSError):
                result["history"].append(dict(token=path.stem[7:], reason="记录不可读"))
        result["more"] = len(paths) > offset + 20
    return result


def digests(root, version, names):
    if not version or not re.fullmatch(r"(?:releases/)?[a-zA-Z0-9][a-zA-Z0-9_.-]*", version):
        return {}
    folder = root/version
    if folder.resolve() != folder or not folder.is_dir():
        return {}
    files = {}
    for name in names:
        path = folder/name
        if path.is_file() and not path.is_symlink():
            files[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return files


def record(root, token, phase, job=None, status=None, reason=""):
    base = root/"logs"/("deploy-" + token)
    path = base.with_suffix(".json")
    now = datetime.now(timezone.utc).isoformat()
    if job:
        # Keep the last pre-history task queryable when upgrading in place.
        try:
            legacy = read(root/"logs/.deploy-latest.json")
        except ValueError:
            legacy = {}
        if legacy.get("action") and re.fullmatch("[a-f0-9]{32}", legacy.get("token", "")):
            old = root/"logs"/("deploy-" + legacy["token"] + ".json")
            if not old.exists():
                save(old, legacy)
        base.with_suffix(".log").touch(exist_ok=False)
        if job["action"] in ("rollback", "nav-rollback"):
            phase = "prepare"
        job.update(token=token, result="pending", started=now, events=[],
                   log_path=str(base.with_suffix(".log").relative_to(root)))
    else:
        job = read(path)
        if job["result"] != "pending":
            return
    item = job["service"]
    link = root/item["link"]
    current = os.readlink(link) if link.is_symlink() else None
    if phase in ("prepare", "upload", "verify"):
        # Another upload can finish before this task obtains the commit slot.
        job["before"] = current
        names = set(job["hashes"])
        if job["action"] in ("nav-rollback", "rollback"):
            target, _ = recovery(root, job["module"])
            job["release"] = target
            job["hashes"] = digests(root, target, item["names"])
        if job["module"] == "nav":
            for version in (current, job["release"]):
                if version and re.fullmatch("nav-[0-9a-f]{16}", version):
                    manifest = root/version/"SHA256SUMS"
                    if manifest.is_file() and not manifest.is_symlink():
                        for line in manifest.read_text().splitlines():
                            match = re.fullmatch(r"[0-9a-f]{64}  ([A-Za-z0-9][A-Za-z0-9_.-]*)", line)
                            if match:
                                names.add(match[1])
            if job["action"] == "nav-rollback":
                job["hashes"] = digests(root, job["release"], names)
        hashes = job["hashes"]
        before = digests(root, current, names | set(hashes))
        job["changes"] = sorted(n for n in set(before) | set(hashes) if before.get(n) != hashes.get(n))
        job.pop("code", None)
        if hashes:
            raw = "".join("%s  %s\n" % (hashes[n], n) for n in sorted(hashes) if n != "SHA256SUMS")
            job["code"] = "sha256:" + hashlib.sha256(raw.encode()).hexdigest()
    if status is not None:
        status = int(status)
        if not status:
            phase = "confirm"
        else:
            phase = job["phase"]
        job.update(after=current, exit=status, result="failed" if status else "succeeded")
        if status:
            lines = tail(base.with_suffix(".log"), 900).strip().splitlines()
            job["reason"] = reason or (lines[-1][:400] if lines else "%s exit %d" % (phase, status))
        if job["release"]:
            job["installed_match"] = job["release"] == current
        if item["unit"]:
            try:
                service(root, job, item, False)
            except Exception as exc:
                job["evidence"] = str(exc)
            if current and job.get("running"):
                job["active_match"] = current == job["running"]
    job.update(updated=now, phase=phase)
    job["events"].append(dict(at=now, phase=phase, result=job["result"]))
    save(path, job)
    if len(job["events"]) == 1:
        save(root/"logs/.deploy-latest.json", {k: job[k] for k in ("token", "action", "release")})
    if status is not None:
        save(base.with_suffix(".exit"), status)
