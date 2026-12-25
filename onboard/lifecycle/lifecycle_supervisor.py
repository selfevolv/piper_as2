"""Serialized process supervision. Business adapters supply health and restart hooks."""
from concurrent.futures import ThreadPoolExecutor

from lifecycle_component import Component
from lifecycle_process import Processes
from lifecycle_recovery import Recovery


class Supervisor:
    def __init__(self, directory, map_id, recovery):
        self.map_id = map_id
        self.recovery = recovery
        self.worker = ThreadPoolExecutor(1, thread_name_prefix='lifecycle')
        self.job = None
        self.incident = Recovery()
        self.replacing = set()
        self.commands = {}
        self.cleanup_error = None
        self.failure = ''
        self.closed = False
        self.processes = Processes(directory, groups=True)

    def start(self, name, args, environment, **options):
        self.commands[name] = Component(args, environment, options)
        self.processes.start(name, args, environment, **options)

    def restart(self, names):
        for name, (args, env, options) in self.commands.items():
            if self.closed:
                return
            if name in names:
                self.processes.start(name, args, env, **options)

    def _base(self):
        result = self._initial()
        if self.incident.last:
            result['lastFault'] = self.incident.last
        if self.incident.first:
            result.update(phase='recovering', firstFault=self.incident.first, faultId=self.incident.first['id'], error=self.incident.first['error'])
        return result

    def snapshot(self):
        return self.status

    def _exited(self, event, result):
        self.incident.record(event, result, self.map_id)
        if self.incident.failed or not self.recovery:
            self.failure = event['error']
        else:
            self.replacing = self.dependencies.affected(event['name'], self.commands)
        self._invalidate(event['name'], result)
        result.update(phase='error' if self.failure else 'recovering', error=event['error'])
        return result

    def tick(self):
        """Advance one monitoring cycle. Observers read only the committed snapshot."""
        try:
            self.status = self._advance()
        except Exception as exc:
            self.failure = str(exc)
            self.status = dict(self._base(), phase='error', error=self.failure)
        return self.status

    def _advance(self):
        result = self._base()
        if self.closed or self.failure:
            return self._failed()
        if self.job:
            if not self.job.done():
                return self._waiting(result)
            job, self.job = self.job, None
            job.result()
            self.replacing.clear()
        if self.replacing:
            # Report the fault for a full bridge cycle before stopping anything.
            self.job = self.worker.submit(self._rebuild, self.replacing.copy())
            return self._waiting(result)

        components = result['components']
        pids = {name: child.pid for name, child in self.processes.children}
        for name, pid in pids.items():
            components[name] = dict(pid=pid, phase='running')
        self._observe(result, pids)
        exited = self.processes.exited()
        if exited:
            return self._exited(exited, result)
        self._check_health(result, pids)
        if result.get("exited"):
            return self._exited(result.pop("exited"), result)
        if self.incident.first:
            if result['phase'] == 'ready':
                self.incident.resolved()
                result.pop('faultId')
                result.pop('firstFault')
            else:
                result.update(phase='recovering', error=self.incident.first['error'])
        return result
