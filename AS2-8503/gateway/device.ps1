param(
    [string]$LocalAddress = '192.168.123.222',
    [string]$Peer = '192.168.123.161:60361',
    [string]$StateTopic = 'rt/lf/sportmodestate'
)

$ErrorActionPreference = 'Stop'
$script = Join-Path $PSScriptRoot 'script/as2-pointcloud.py'

# Python and Cyclone DDS report different interface names on Windows.
# Use Python's name for argument validation and the local IPv4 address for DDS.
@'
import importlib.util
import ipaddress
from pathlib import Path
import socket
import sys
from xml.sax.saxutils import quoteattr

path = Path(sys.argv[1])
address = str(ipaddress.IPv4Address(sys.argv[2]))
peer = sys.argv[3]
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
    probe.bind((address, 0))
interface = socket.if_nameindex()[0][1]
sys.path.insert(0, str(path.parent))
spec = importlib.util.spec_from_file_location("as2_pointcloud", path)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
original_config = module.dds_config
module.dds_config = lambda name, peers: original_config(name, peers).replace(
    "name=" + quoteattr(name), "address=" + quoteattr(address), 1
)
peers = dict.fromkeys((peer, *module.DEFAULT_PEERS))
arguments = [str(path), "--interface", interface, "--state-topic", sys.argv[4]]
for candidate in peers:
    arguments.extend(("--peer", candidate))
sys.argv = arguments
module.main()
'@ | python - $script $LocalAddress $Peer $StateTopic
