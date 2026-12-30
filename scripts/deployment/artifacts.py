"""Flat release inputs shared by the installers and Orin inspection."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FILES = ['deployment/common/env.sh','data/arm.py','data/paced.py','data/profile_as2.py',
         'communication/receive.py','mapping/fastlio/fastlio.yaml','mapping/fastlio/lio_session.py',
         'mapping/preview/preview.py','mapping/preview/preview.cpp','data/sensors.yaml','mapping/fastlio/build-lio.sh']


def package_files(module):
    if module == "install":
        return [ROOT/"onboard"/name for name in FILES]
    if module == "storage":
        files = [ROOT/"onboard/data/storage_service.py", ROOT/"onboard/data/as2-storage.service",
                 ROOT/"scripts/data/as2_storage_remote.py", ROOT/"scripts/data/storage_wire.py",
                 ROOT/"onboard/deployment/common/env.sh"]
        return files
    if module == "ssh":
        from scripts.setup.setup_kcp import SOURCE_FILES
        files = [ROOT/"onboard/deployment/common"/name for name in
                 ("ssh_service.py", "as2-ssh.service", "env.sh")]
        return files + [ROOT/"scripts/data/storage_wire.py", ROOT/"scripts/data/ssh_kcp.py", *SOURCE_FILES]
    if module == "cbf":
        files = [ROOT/"onboard/control/cbf_preview.py", ROOT/"onboard/control/as2-cbf-preview.service",
                 ROOT/"shared/cbf.py"]
        return files
    if module == "slam":
        names = ('deployment/common/env.sh', 'data/profile_as2.py', 'data/sensors.yaml', 'mapping/fastlio/fastlio.yaml', 'mapping/fastlio/lio_session.py',
                 'mapping/preview/preview.py', 'mapping/preview/preview.cpp', 'mapping/fastlio/slam.py', 'mapping/fastlio/live_mapping.py',
                 'deployment/mapping/as2-onboard.service', 'deployment/mapping/activate-slam.sh', 'deployment/mapping/verify-slam.sh')
        files = [ROOT/'onboard'/name for name in names]
        shared = ROOT/'shared'
        files.extend(shared/name for name in ('rtab_survey.py','memory.py','lio_map.py'))
        files.extend(ROOT/'workstation/mapping/grid'/name for name in ('direction.py', 'grid.py'))
        files.extend([ROOT/'onboard/mapping/fastlio/registered_survey.py',
                      ROOT/'onboard/mapping/fastlio/visual_survey.py',
                      ROOT/'onboard/mapping/fastlio/as2-front-720p.json',
                      ROOT/'onboard/mapping/fastlio/camera_clock.py',
                      ROOT/'onboard/mapping/fastlio/camera_clock.cpp',
                      ROOT/'onboard/mapping/localization/nav_sensors.py',
                      ROOT/'onboard/mapping/localization/nav_calibration.py',
                      ROOT/'shared/memory_worker.cpp',
                      ROOT/'onboard/deployment/mapping/CMakeLists.txt',
                      ROOT/'scripts/mapping/static_cloud.py'])
        return files
    raise ValueError(module)
