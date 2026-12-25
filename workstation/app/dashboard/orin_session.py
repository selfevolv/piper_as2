"""One serialized OpenSSH client shared by tabs on the same paired AS2."""
import subprocess
from threading import Lock, Timer
import uuid

from runtime.workers.worker_io import launch, stop_worker
from scripts.deployment import ssh


class OrinSession:
    def __init__(self, target, *, command=None):
        self.users = 0  # Updated only by the dashboard event loop.
        self.command = command
        self.lock = Lock()
        self.closed = False
        self.target = target
        self.process = None

    def close(self):
        with self.lock:
            self.closed = True
            self._stop()

    def _stop(self):
        p, self.process = self.process, None
        if p is not None:
            stop_worker(p)

    def run(self, script):
        with self.lock:
            if self.closed:
                raise ConnectionError("Orin SSH session closed")
            return self._run(script)

    def _run(self, script):
        # Called serially by the workbench, never with user-supplied shell text.
        if self.process is None or self.process.poll() is not None:
            self._stop()
            self.process = launch(
                self.command or [ssh.SSH[0], "-C", *ssh.tunnel_options(self.target), *ssh.SSH[1:], "bash -se"],
                stderr=subprocess.STDOUT)
        p = self.process
        marker = uuid.uuid4().hex
        timer = Timer(50, p.kill)
        timer.start()
        try:
            p.stdin.write((script + f"\necho {marker}\n").encode())
            p.stdin.flush()
            lines, errors = [], []
            for raw in p.stdout:
                line = raw.decode(errors="replace").strip()
                if line == marker:
                    return lines
                if line.startswith("{"):
                    lines.append(line)
                elif line:
                    errors.append(line)
            raise ConnectionError("\n".join(errors)[-400:] or "Orin SSH 连接已断开，请刷新")
        except OSError:
            self._stop()
            raise
        finally:
            timer.cancel()
