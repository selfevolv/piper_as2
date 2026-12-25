"""Ownership and cleanup of child processes and their process groups."""
import os
from pathlib import Path
import signal
import subprocess


class Processes:
    """Frontend scripts own process groups. Native Nav2 binaries are direct children."""

    def __init__(self, directory, *, groups=False):
        self.directory = Path(directory)
        self.groups = groups
        self.children = []

    def start(self, name, args, env=None, *, cwd=None):
        with (self.directory / (name + '.log')).open('ab') as log:
            child = subprocess.Popen(
                args, env=env, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, start_new_session=self.groups
            )
        self.children.append((name, child))

    def take(self, names):
        """Transfer ownership before a background reaper touches any process."""
        detached = Processes(self.directory, groups=self.groups)
        detached.children = [pair for pair in self.children if pair[0] in names]
        self.children = [pair for pair in self.children if pair[0] not in names]
        return detached

    def exited(self):
        for name, child in self.children:
            code = child.poll()
            if code is not None:
                return dict(name=name, pid=child.pid, code=code, error=f'{name} exited ({code})',
                            signal=signal.strsignal(-code) if code < 0 else None)

    def failure(self):
        return (self.exited() or {}).get('error', '')

    def close(self):
        for _, child in reversed(self.children):
            if self.groups:
                try:
                    os.killpg(child.pid, signal.SIGINT)
                except ProcessLookupError:
                    pass
            elif child.poll() is None:
                child.send_signal(signal.SIGINT)
        for _, child in reversed(self.children):
            try:
                child.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                if self.groups:
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    child.kill()
                child.wait()
            if self.groups and os.name == 'posix':
                # The supervisor may have already died, leaving the vendor DDS
                # endpoint alive in its session. Reap the whole owned group.
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        self.children.clear()
