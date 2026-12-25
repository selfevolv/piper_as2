"""Package and install the web navigation bridge via pinned SSH or paired local WebRTC."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import shutil
import sys

ROOT=Path(__file__).resolve().parents[2]
# Repository paths are grouped by responsibility. The installed release stays flat.
ONBOARD = ROOT / 'onboard'
LIFECYCLE_SOURCES = (
    'lifecycle/lifecycle_component.py', 'lifecycle/lifecycle_recovery.py',
    'lifecycle/lifecycle_client.py', 'lifecycle/lifecycle_service.py',
    'lifecycle/lifecycle_dependency.py', 'lifecycle/lifecycle_health.py',
    'lifecycle/lifecycle_process.py', 'lifecycle/lifecycle_supervisor.py',
    'deployment/navigation/as2-lifecycle.service',
)
DEFAULT_SOURCES = LIFECYCLE_SOURCES + (
    'communication/nav_boundary.py', 'communication/as2-domain-bridge.service',
    'control/nav_drive.py',
    'perception/lidar/nav_clock.py', 'perception/lidar/nav_deskew.py',
    'perception/lidar/nav_jt128.py', 'perception/lidar/jt128.csv', 'perception/lidar/nav_perception.py',
    'perception/lidar/build-cmu.sh',
    'mapping/localization/ekf.yaml', 'mapping/localization/nav_factory.py', 'mapping/localization/nav_calibration.py', 'mapping/localization/nav_reference.py',
    'mapping/localization/nav_localization.py', 'mapping/localization/nav_gicp.py',
    'mapping/localization/nav_sensors.py', 'mapping/localization/pcd.py',
    'mapping/fastlio/fastlio.yaml',
    'navigation/mission/navigation.py', 'navigation/stack/nav_runtime.py', 'navigation/stack/nav_stack.py',
    'navigation/stack/nav_launch.py', 'navigation/config/navigation.yaml', 'navigation/config/navigation.yaml.sha256',
    'navigation/config/configuration.json', 'navigation/config/navigate.xml', 'navigation/config/navigate-free.xml',
    'navigation/mission/nav_diagnostics.py', 'navigation/mission/nav_accumulated.py',
    'deployment/common/lyrical-env.sh', 'deployment/navigation/navigation.sh', 'deployment/navigation/navigation_frontend.sh',
    'deployment/navigation/as2-navigation.service', 'deployment/navigation/activate-navigation.sh',
    'deployment/navigation/verify-navigation.sh',
    'cmu_live',
)
DEFAULT_FILES = [Path(path).name for path in DEFAULT_SOURCES]
# Package the same Python sources used by ROS, without requiring ROS package imports on board.
SHARED_FILES=['lio_registration.py','recorded_obstacles.py','as2.py','scan_projection.py']
SHARED_DIR=ROOT/'shared'


FILTER_FILES = {'nav_self_filter.py', 'nav_joints.py', 'as2.urdf', 'base_link_from_jt128.json'}


TERRAIN = {'nav_map_stream.py', 'nav_vendor_maps.py', 'nav_terrain.py'}


def check_filter(names):
    if 'libas2_layer.so' in names and not (TERRAIN | {'as2_mesh.npz'}).issubset(names):
        raise ValueError('Incomplete Unitree terrain layer')
    if ('as2_mesh.npz' in names) != ('base_link_from_factory_body.json' in names):
        raise ValueError('Factory mesh and sensor transform must be packaged together')
    if (FILTER_FILES.intersection(names) or 'as2_mesh.npz' in names) and not FILTER_FILES.issubset(names):
        raise ValueError('Incomplete dynamic self-filter: '+str(sorted(FILTER_FILES.difference(names))))


def source_paths(inputs=None, self_filter=None):
    files = {Path(path).name: ONBOARD / path for path in DEFAULT_SOURCES}
    files.update({name:SHARED_DIR/name for name in SHARED_FILES})
    if inputs:
        doc=json.loads(Path(inputs).read_text(encoding='utf8'))
        if not isinstance(doc,dict):raise ValueError('Release inputs must map flat filenames to source paths')
        for name,path in doc.items():
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*',name):raise ValueError('Invalid release filename')
            source = Path(path).resolve()
            # Ignore stale checkout locations only for known default files.
            # Keep explicit profile overrides, including missing ones, for validation.
            if name in DEFAULT_FILES and not source.exists():
                module = files[name].relative_to(ONBOARD).parts[0]
                if source in (ONBOARD/name, ONBOARD/module/name):
                    continue
                if name == 'nav_clock.py' and source == ONBOARD/'communication/nav_clock.py':
                    continue
            files[name] = source
    if self_filter:
        mount, urdf = map(Path, self_filter)
        # A standing profile can pin an older launcher and perception node.
        for path in ('perception/lidar/nav_perception.py', 'deployment/navigation/navigation_frontend.sh',
                     'mapping/localization/nav_factory.py', 'perception/lidar/nav_clock.py',
                     'perception/lidar/nav_deskew.py',
                     'perception/body/nav_self_filter.py', 'perception/body/nav_joints.py'):
            files[Path(path).name] = ONBOARD / path
        files['base_link_from_jt128.json'] = mount
        files['as2.urdf'] = urdf
    if 'libas2_layer.so' in files:
        for name in TERRAIN:
            files.setdefault(name, ONBOARD/'perception/lidar'/name)
    if 'libas2_scan.so' in files:
        files.setdefault('nav_scan.py', ONBOARD/'perception/lidar/nav_scan.py')
        files.setdefault('nav_scan_transport.py', ONBOARD/'perception/lidar/nav_scan_transport.py')
    check_filter(files)
    return files


def sources(inputs=None, self_filter=None, lifecycle=False):
    files = source_paths(inputs, self_filter)
    if lifecycle:
        # Frozen manifests must not replace only one side of a protocol.
        coupled = {'navigation.py', 'nav_runtime.py', 'nav_stack.py', 'nav_launch.py',
                   'nav_localization.py', 'nav_perception.py', 'nav_drive.py',
                   'nav_boundary.py', 'nav_diagnostics.py', 'as2-navigation.service', 'verify-navigation.sh'}
        coupled.update(Path(source).name for source in LIFECYCLE_SOURCES)
        coupled.update({'navigation.sh', 'activate-navigation.sh', 'nav_accumulated.py'})
        for source in DEFAULT_SOURCES:
            if Path(source).name in coupled:
                files[Path(source).name] = ONBOARD/source
        if 'libas2_scan.so' in files:
            # Keep the binary's matching parameter adapter from the supplied manifest.
            files['nav_scan_transport.py'] = ONBOARD/'perception/lidar/nav_scan_transport.py'
            required = {'scan_planner_node', 'closed_loop_controller', 'planner.yaml', 'controllers.yaml',
                        'nav_scan.py', 'libscan_planner_msgs__rosidl_generator_c.so',
                        'libscan_planner_msgs__rosidl_typesupport_cpp.so',
                        'libscan_planner_msgs__rosidl_typesupport_introspection_cpp.so'}
            if not required.issubset(files):
                raise ValueError('Missing SCAN artifacts: '+str(sorted(required-files.keys())))
    missing=[str(path) for path in files.values() if not path.is_file()]
    if missing:raise ValueError('Missing release artifacts:\n'+'\n'.join(missing))
    if FILTER_FILES.issubset(files):
        sys.path.insert(0, str(ROOT))
        try:
            from onboard.perception.body.nav_self_filter import Model
            from onboard.mapping.localization.nav_sensors import rigid
            mount = rigid(json.loads(files['base_link_from_jt128.json'].read_bytes()))
            model = Model(files['as2.urdf'], mount)
            if 'as2_mesh.npz' in files:
                model.load_mesh(files['as2_mesh.npz'], files['base_link_from_factory_body.json'])
            model.poses(model.limits.mean(axis=1))
        finally:
            sys.path.pop(0)
    return files


def prepare(output,inputs=None,self_filter=None,lifecycle=False):
    files=sources(inputs,self_filter,lifecycle)
    checks=''.join(hashlib.sha256(path.read_bytes()).hexdigest()+'  '+name+'\n' for name,path in sorted(files.items()))
    name='nav-'+hashlib.sha256(checks.encode()).hexdigest()[:16]
    destination=Path(output)/name
    if destination.exists():
        verify(destination)
        return destination
    destination.mkdir(parents=True)
    for filename,path in files.items():shutil.copy2(path,destination/filename)
    (destination/'SHA256SUMS').write_text(checks,encoding='utf8',newline='\n')
    verify(destination)
    return destination


def verify(folder):
    folder=Path(folder)
    if not re.fullmatch(r'nav-[a-f0-9]{16}',folder.name):raise ValueError('Invalid navigation release')
    raw=(folder/'SHA256SUMS').read_bytes()
    if folder.name!='nav-'+hashlib.sha256(raw).hexdigest()[:16]:raise ValueError('Release manifest identity mismatch')
    names=set()
    for line in raw.decode().splitlines():
        digest,name=line.split('  ',1)
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*',name) or name in names:raise ValueError('Invalid manifest file')
        names.add(name)
        if hashlib.sha256((folder/name).read_bytes()).hexdigest()!=digest:raise ValueError('Artifact digest mismatch: '+name)
    if not set(DEFAULT_FILES+SHARED_FILES)<=names:
        raise ValueError('Incomplete navigation release')
    check_filter(names)
    if {p.name for p in folder.iterdir()} != names | {'SHA256SUMS'}:
        raise ValueError('Unlisted release artifact')
    return folder


def connection():
    folder = Path(__file__).resolve().parent
    spec = importlib.util.spec_from_file_location('as2_deployment', folder/'deploy-as2.py')
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(folder))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.pop(0)
    return module


def deploy(folder, wireless=False):
    folder = verify(folder)
    connection().publish("nav", sorted(folder.iterdir()), wireless)


def rollback(wireless=False):
    connection().publish("nav-rollback", wireless=wireless)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    actions=parser.add_mutually_exclusive_group(required=True)
    actions.add_argument('--prepare',action='store_true')
    actions.add_argument('--deploy',action='store_true')
    actions.add_argument('--rollback',action='store_true')
    parser.add_argument('--wireless',action='store_true',help='Use pinned SSH over the paired local WebRTC tunnel')
    parser.add_argument('--inputs',help='JSON object mapping artifact names to existing source paths')
    parser.add_argument('--output',type=Path,default=ROOT/'.cache/navigation-releases')
    parser.add_argument('--release',type=Path,help='Previously prepared immutable release')
    parser.add_argument('--lifecycle',action='store_true',
                        help='Use current lifecycle sources together, overriding pinned copies in --inputs')
    parser.add_argument('--self-filter', nargs=2, metavar=('MOUNT_JSON','AS2_URDF'),
                        help='Include experimental joint filtering with base_link from JT128 (requires NumPy)')
    args=parser.parse_args()
    if args.lifecycle and (args.release or args.rollback):
        parser.error('--lifecycle requires preparing a new release')
    if args.self_filter and (args.release or args.rollback):
        parser.error('--self-filter requires preparing a new release')
    if args.prepare and args.wireless:
        parser.error('--wireless requires --deploy or --rollback')
    if args.rollback:
        return rollback(args.wireless)
    release=verify(args.release) if args.release else prepare(args.output,args.inputs,args.self_filter,args.lifecycle)
    print(release)
    if args.deploy:
        deploy(release, args.wireless)


if __name__=='__main__':main()
