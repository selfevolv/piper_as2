"""Owned DDS runtime. Startup is idle and never restores capture or control."""
import asyncio
import time

import httpx
from runtime.config.runtime_config import DDS_PYTHON, ROOT
from runtime.workers.worker_io import launch, stop_worker, worker_health


class SensorWorker:
    def __init__(self, port, args):
        self.port = port
        self.args = args
        self.process = None
        self.error = ""
        self.ready = False

    @property
    def running(self):
        return self.ready and self.process is not None and self.process.poll() is None

    def health(self):
        running = self.running
        if self.process and self.process.poll() is not None:
            self.error = f"DDS 进程已退出 ({self.process.returncode})"
        if self.process and self.process.poll() is None and not running:
            return dict(status="starting", running=True, available=False, error=self.error)
        return worker_health(self.process, running, self.error)

    async def start(self, client):
        if self.process and self.process.poll() is None:
            return
        self.close()
        cmd = [DDS_PYTHON, "-B", "-X", "utf8", "-u", ROOT / "scripts/launch/as2-sensors.py",
               "--workspace", "--managed", "--port", str(self.port), *self.args]
        try:
            self.process = launch(cmd, cwd=ROOT, stdout=None)
        except OSError:
            self.error = "无法启动 DDS 环境"
            return
        deadline = time.monotonic() + 30
        while self.process.poll() is None and time.monotonic() < deadline:
            try:
                response = await client.get(f"http://127.0.0.1:{self.port}/health/ready", timeout=.5)
                # Windows venv launchers may spawn a second interpreter.
                info = response.json()
                if response.is_success and self.process.pid in (info.get("pid"), info.get("parent")):
                    self.ready = True
                    self.error = ""
                    return
            except (httpx.HTTPError, ValueError, AttributeError):
                pass
            await asyncio.sleep(.1)
        self.error = "DDS 启动超时" if self.process.poll() is None else "DDS 启动失败"
        self.close()

    def close(self):
        self.ready = False
        if self.process:
            stop_worker(self.process, timeout=10)
            self.process = None
