"""Correlate a recovery attempt with the original fault and subsequent exits."""
import secrets
import time


class Recovery:
    def __init__(self):
        self.first = self.last = None

    @property
    def failed(self):
        # A replacement exited before the original incident resolved.
        return self.first is not None and self.first is not self.last

    def record(self, event, result, map_id):
        self.last = dict(event, id=secrets.token_hex(8), at=time.monotonic(), mapId=map_id)
        self.first = self.first or self.last
        result['components'][event['name']] = dict(self.last, phase='error')
        result.update(lastFault=self.last, firstFault=self.first, faultId=self.first['id'])

    def resolved(self):
        self.first = None
