"""Pipe transport for isolated simulation and data acquisition processes."""
import queue
import subprocess
import threading
from contextlib import suppress


def launch(args, *, cwd=None, stdout=subprocess.PIPE, stderr=None):
    return subprocess.Popen(args, cwd=cwd, stdin=subprocess.PIPE, stdout=stdout,
                            stderr=stderr, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def send_line(process, text):
    process.stdin.write((text + "\n").encode())
    process.stdin.flush()


def read_lines(stream):
    """One reader per pipe. EOF must wake a blocked request even after a read error."""
    inbox = queue.Queue()

    def read():
        try:
            for line in stream:
                inbox.put(line)
        finally:
            inbox.put(None)

    threading.Thread(target=read, daemon=True).start()
    return inbox


def stop_worker(process, timeout=2, *, terminate_timeout=4):
    # A closed pipe requests graceful shutdown. Windows may report EINVAL after child exit.
    with suppress(OSError):
        process.stdin.close()
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        if terminate_timeout:
            process.terminate()
            try:
                return process.wait(timeout=terminate_timeout)
            except subprocess.TimeoutExpired:
                pass
        process.kill()
        process.wait(timeout=2)
    finally:
        if process.stdout:
            process.stdout.close()


def worker_health(process, available, error="", *, stopping=False):
    """Observe a subprocess without sending commands, starting it, or refreshing its watchdog."""
    running = process is not None and process.poll() is None
    if process is not None and not running and not stopping:
        error = error or "工作进程意外退出"
    if stopping:
        status = "stopping"
    elif error:
        status = "failed"
    elif running:
        status = "running"
    else:
        status = "idle" if available else "unavailable"
    return dict(available=available, running=running, status=status, error=error)
