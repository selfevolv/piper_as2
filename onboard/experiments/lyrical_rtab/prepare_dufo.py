"""Stage the AS2MAP adapter. Keep the AS2SUR service independent."""
import argparse
from pathlib import Path
import sys
from prepare import replace_once, anchor

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]/"scripts/deployment"))
from artifacts import package_files


def adapt(s):
    profile = s['profile_as2.py']
    s['profile_as2.py'] = profile[:anchor(profile, 'def isolate_replay()')] + """
def isolate_replay():
    os.environ.update(ROS_DOMAIN_ID='195')


def record_command(bag):
    return [sys.executable, '-Bu', HERE/'record.py', bag]


""" + profile[anchor(profile, 'def verify_bag('):anchor(profile, 'def main(')]
    slam = replace_once(s['slam.py'], 'profile_as2.record_command(folder),',
                        "profile_as2.record_command(folder), env=dict(os.environ, ROS_DOMAIN_ID='193'),")
    # ROS runs in the Lyrical interpreter. The RTAB and SciPy processes use
    # Ubuntu libraries and read the same anonymous file via an inherited fd.
    slam = replace_once(slam, '            finish_job(job, registered, scans)', '''            output, poses, count = registered
            if scans.stamps != [row[0] for row in poses]:
                raise ValueError("Incomplete live FAST-LIO cloud/pose pairs")
            stream.seek(0)
            fd = stream.fileno()
            env = {k:v for k,v in os.environ.items() if k not in
                   ('LD_LIBRARY_PATH','PYTHONPATH','CONDA_PREFIX','LD_PRELOAD')}
            subprocess.run([os.environ['AS2_STATIC_PYTHON'],'-B',Path(__file__).with_name('finalize.py'),str(fd)],
                           input=json.dumps([job,str(output),poses,count]).encode(),
                           env=env, pass_fds=(fd,), check=True)''')
    s['slam.py'] = replace_once(slam, '    import lio_session', '    import finish_lio as lio_session')
    s['finalize.py'] = """import os, sys, json
from pathlib import Path
from slam import finish_job
from body_scans import BodyScans

job, output, poses, count = json.load(sys.stdin)
with os.fdopen(int(sys.argv[1]), 'rb') as stream:
    scans = BodyScans(stream)
    scans.stamps = [row[0] for row in poses]
    finish_job(job, (Path(output), poses, count), scans)
"""
    live = s['live_mapping.py']
    s['body_scans.py'] = 'import numpy as np\n' + live[anchor(live,'class BodyScans:'):anchor(live,'class LiveInput:')]
    lio = s['lio_session.py']
    split = anchor(lio, 'def finish(')
    s['finish_lio.py'] = 'import json\n' + lio[split:]
    lio = replace_once(lio[:split], "'ros2_ws/install/fast_lio/lib/fast_lio/fastlio_mapping'",
                       "'lyrical-lio/fastlio_mapping'")
    lio = replace_once(lio, "str(Path(__file__).resolve().with_name(\"fastlio.yaml\"))",
                       "'navigation-current/fastlio.yaml'")
    # nav_jt128 shifts device time into ROS time only in the CDR header.
    lio = replace_once(lio, "msg.header.frame_id!='hesai_lidar'", "msg.header.frame_id!='utlidar_lidar'")
    lio = replace_once(lio, "!=127 or abs(stamps[0]*1e9-stamp)>1000000", ">127")
    lio = replace_once(lio, "end=round(stamps[-1]*1e9)", "end=stamp+round((stamps[-1]-stamps[0])*1e9)")
    s['lio_session.py'] = replace_once(lio, "from registered_survey import xyz", "from body_xyz import xyz")
    survey = s['registered_survey.py']
    s['body_xyz.py'] = 'import numpy as np\n' + survey[anchor(survey,'def xyz('):anchor(survey,'class RegisteredSurvey')]
    s['static_cloud.py'] = replace_once(s['static_cloud.py'], 'from dufomap import dufomap',
                                        'from native_dufo import NativeMap as dufomap')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    out = args.output
    out.mkdir(exist_ok=True)
    files = {p.name:p.read_text(encoding='utf8') for p in package_files('slam') if p.suffix=='.py'}
    for name in ('native_dufo.py','record.py','run-dufo.sh','requirements-arm64.txt','install-runtime.sh',
                 'livo_session.py','livo_camera.py','rgb_send.py'):
        files[name] = (HERE/name).read_text(encoding='utf8')
    livo = HERE.parents[2]/'simulation/fastlivo2'
    files['livo_config.py'] = (livo/'livo_config.py').read_text(encoding='utf8')
    files['livo_survey.py'] = (livo/'survey.py').read_text(encoding='utf8')
    adapt(files)
    for name, text in files.items():
        if name.endswith('.py'):
            compile(text, name, 'exec')
        (out/name).write_bytes(text.encode())
