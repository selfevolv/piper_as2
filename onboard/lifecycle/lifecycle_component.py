"""Launch specification and public lifecycle states for supervised processes."""
from typing import NamedTuple


class Component(NamedTuple):
    args: list
    environment: dict
    options: dict


def component_states(runtime):
    # Preserve the detailed ROS-facing readiness fields on the existing interface.
    phases = {'error': 'FAILED', 'waiting': 'STARTING', 'recovering': 'RECOVERING',
              'ready': 'READY', 'running': 'RUNNING', 'stopping': 'STOPPING', 'idle': 'STOPPED'}
    return {name: dict(item, state=phases[item['phase']])
            for name, item in runtime.get('components', {}).items()}
