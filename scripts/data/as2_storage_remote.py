"""Shared recording checks for the SSH and WebRTC transports."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys


def require(ok, message):
    if not ok:
        raise ValueError(message)


def directory(path):
    require(stat.S_ISDIR(path.lstat().st_mode), "Not a physical directory: " + path.name)
    return path


def regular(path):
    s = path.lstat()
    require(stat.S_ISREG(s.st_mode) and s.st_nlink == 1, "Not a standalone file: " + path.name)
    return s


def digest(path):
    regular(path)
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def recording(root, key):
    require(re.fullmatch(r"(?:record|paced|capture|static)-[A-Za-z0-9_-]+", key), "Unsupported recording ID")
    return directory(directory(root / "recordings") / key)


def snapshot(folder):
    files = {}
    for p in folder.iterdir():
        require(not p.name.endswith(("-wal", "-shm", "-journal")), "SQLite sidecars")
        require(re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", p.name)
                and not p.name.endswith("."), "Unexpected file")
        s = regular(p)
        files[p.name] = (s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
    require(files and len(set(n.lower() for n in files)) == len(files), "Empty or ambiguous recording")
    require(any(n.endswith((".db3", ".sqlite")) for n in files), "No recording data")
    if "status.json" in files:
        state = json.loads((folder / "status.json").read_text()).get("state")
        require(state in ("FAILED", "PARTIAL", "STOPPED", "COMPLETED"), "Recording not closed")
    return files


def details(folder):
    info = {}
    try:
        meta = folder / "metadata.yaml"
        status = folder / "status.json"
        if meta.exists() and regular(meta).st_size < 1024 * 1024:
            text = meta.read_text()
            for field, label in (("nanoseconds_since_epoch", "stamp"), ("nanoseconds", "duration")):
                m = re.search(r"(?m)^\s*" + field + r":\s*(\d{1,20})\s*$", text)
                if m:
                    info[label] = int(m[1]) / 1e9
            info["topics"] = re.findall(r"(?m)^\s*name:\s*(/[\w/]+)", text)[:16]
        elif status.exists() and regular(status).st_size < 1024 * 1024:
            data = json.loads(status.read_text())
            info["topics"] = [s for s in data.get("topics", []) if isinstance(s, str)][:16]
            info["planned"] = data.get("seconds")
            info["stamp"] = status.stat().st_mtime
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return info


def fingerprint(files):
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def inventory(root, extended=False):
    disk = shutil.disk_usage(root)
    rows = []
    versions = {}
    for folder in directory(root / "recordings").iterdir():
        if not stat.S_ISDIR(folder.lstat().st_mode):
            continue
        size = sum(s.st_blocks * 512 if hasattr(s, "st_blocks") else s.st_size
                   for s in map(Path.lstat, folder.iterdir()) if stat.S_ISREG(s.st_mode))
        try:
            files = snapshot(recording(root, folder.name))
            state = json.loads((folder / "status.json").read_text())["state"] if "status.json" in files else "-"
            versions[folder.name] = fingerprint(files)
        except (ValueError, OSError, AttributeError) as exc:
            state = "SKIP-SQLite" if str(exc) == "SQLite sidecars" else "SKIP"
        rows.append([size, folder.name, state])
    result = dict(total=disk.total, free=disk.free, rows=sorted(rows, reverse=True))
    if extended:
        import subprocess
        result["details"] = {key: dict(details(root / "recordings" / key), version=versions.get(key))
                             for _, key, _ in rows}
        result["groups"] = {}
        items = [p for p in root.iterdir() if not p.is_symlink() and
                 (p.name in ("maps", "logs", "ros2_ws", "releases", "models") or p.name.startswith("nav-"))]
        if items:
            output = subprocess.check_output(["du", "-sx", "-B1", "--", *items], text=True)
            for line in output.splitlines():
                size, path = line.split("\t", 1)
                result["groups"][Path(path).name] = int(size)
    return result


def check_open(folder):
    targets = {str(folder), *(str(p) for p in folder.iterdir())}
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if proc.stat().st_uid != os.getuid():
                continue
            for fd in (proc / "fd").iterdir():
                try:
                    require(os.readlink(fd) not in targets, "Recording is in use")
                except FileNotFoundError:
                    pass
        except (FileNotFoundError, ProcessLookupError):
            pass


def worker(root, op, key="", name="", expected=None):
    directory(root)
    if op in ("list", "overview"):
        return inventory(root, op == "overview")
    folder = recording(root, key)
    if op == "fetch":
        require(name in snapshot(folder), "Unknown file")
        with (folder / name).open("rb") as src:
            shutil.copyfileobj(src, sys.stdout.buffer, 1024 * 1024)
        return
    if op == "bytes":
        return sum(s[1] for s in snapshot(folder).values())
    if op == "manifest":
        files = snapshot(folder)
        hashes = {n: digest(folder / n) for n in files}
        require(files == snapshot(folder), "Recording changed during scan")
        return hashes
    require(op in ("remove", "delete_selected") and expected, "Missing selection or verified backup")
    import fcntl
    lock = directory(root / "logs") / "acquire.lock"
    regular(lock)
    with lock.open("rb") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        files = snapshot(folder)
        if op == "delete_selected":
            require(fingerprint(files) == expected, "Recording changed since selection")
            require(all(n in ("metadata.yaml", "status.json", "health.jsonl", "capture.log")
                        or n.endswith((".db3", ".sqlite")) for n in files), "Unrecognized recording contents")
        else:
            require(set(files) == set(expected), "File list changed")
            check_open(folder)
            for n in files:
                require(digest(folder / n) == expected[n], "Backup mismatch: " + n)
        check_open(folder)
        require(files == snapshot(recording(root, key)), "Recording changed")
        # Never recursively remove a directory or follow unexpected entries.
        for n in files:
            (folder / n).unlink()
        folder.rmdir()
        return dict(removed=key, files=len(files))
