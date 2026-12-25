"""Build recording metadata from the installed Unitree fixed-layout DDS types."""
from functools import lru_cache
from typing import get_args, get_type_hints
from rosbags.typesys import Stores, get_typestore, get_types_from_msg

from communication.dds.schema import ROBOT, ros_name
import unitree_sdk2py


BODY_TOPICS = frozenset({"rt/lf/lowstate", "rt/lf/sportmodestate", "rt/lowstate", "rt/sportmodestate"})


@lru_cache(maxsize=1)
def body_store():
    store = get_typestore(Stores.ROS2_FOXY)
    definitions = {}

    def field_type(value):
        args = get_args(value)
        if args:
            dtype, meta = args
            if hasattr(meta, "length"):
                return f"{field_type(get_args(dtype)[0])}[{meta.length}]"
            if meta not in {"float32", "float64", "uint8", "int8", "uint16", "int16", "uint32", "int32"}:
                raise ValueError(f"unsupported Unitree scalar {meta}")
            return meta
        name = ros_name(value)
        if name not in definitions:
            fields = get_type_hints(value, localns={"unitree_sdk2py": unitree_sdk2py}, include_extras=True)
            spec = "\n".join(f"{field_type(kind)} {key}" for key, kind in fields.items())
            definitions.update(get_types_from_msg(spec, name))
        return name.replace("/msg/", "/")

    for topic in sorted(BODY_TOPICS):
        field_type(ROBOT[topic])
    store.register(definitions)
    return store
