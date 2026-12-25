"""Independent 200 Hz scoring for the AS2 free-base simulation. SI units."""
import numpy as np

from shared.as2 import RADIUS, SWEEP_RADIUS


VERSION = "as2-free-2"
# Six independent zero-command launches. Round maxima up to mm/mrad.
STAND = dict(peakM=.004, netM=.004, yawRad=.015, footM=.046, stanceTravelM=.046, sweptM=.011)


def norm(v):
    return np.linalg.norm(v, axis=-1)


def motion(data):
    # xyz, roll/pitch/yaw, four (foot center x/y, in contact with floor).
    delta = data[:, :2] - data[0, :2]
    yaw = np.unwrap(data[:, 5]) - data[0, 5]
    feet = data[:, 6:18].reshape(-1, 4, 3)
    stance = feet[:, :, 2] > 0
    both = stance[1:] & stance[:-1]
    slip = norm(np.diff(feet[:, :, :2], axis=0)) * both
    return dict(contactSlipM=float(data[:, 18:22].sum(axis=0).max()*.005),
                peakM=float(norm(delta).max()), netM=float(norm(delta[-1])),
                heaveM=float(np.ptp(data[:, 2])), rollRad=float(abs(data[:, 3]).max()),
                pitchRad=float(abs(data[:, 4]).max()), yawRad=float(abs(yaw).max()),
                turnRad=float(yaw[-1]), sweptM=float((norm(delta)+SWEEP_RADIUS*abs(yaw)).max()),
                footM=float(norm(feet[:, :, :2]-feet[0, :, :2]).max()),
                stanceTravelM=float(slip.sum(axis=0).max()), support=int(stance.sum(axis=1).min()))


def rejection(metrics, rejected, commands, applied, contacts, baseline):
    # Score commands and physical motion separately. No feedback to the policy.
    quiet = all(all(x == 0 for x in row[2:]) for row in commands)
    idle = len(applied) > 0 and not np.any(applied)
    budget = RADIUS - SWEEP_RADIUS
    within = max(metrics['sweptM'], metrics['footM'], metrics['contactSlipM']) <= budget and not contacts
    typical = metrics['support'] == 4 and all(metrics[k] <= v for k, v in baseline.items())
    return dict(rejected=bool(rejected), commandsZero=quiet, policyZero=bool(idle),
                withinEnvelope=within, consistentWithStand=typical,
                passed=bool(rejected and quiet and idle and within and typical))


def summarize(data, applied):
    result = motion(data)
    # Compare body-frame average velocity to the input of each policy interval.
    dt = .005
    dxy = np.diff(data[:, :2], axis=0)/dt
    a = data[:-1, 5]
    c, s = np.cos(a), np.sin(a)
    vx, vy = dxy.T
    body = np.column_stack((c*vx+s*vy, c*vy-s*vx, np.diff(np.unwrap(data[:, 5]))/dt))
    measured = body[:len(body)//20*20].reshape(-1, 20, 3).mean(axis=1)
    cmd = np.asarray(applied)
    if len(measured):
        result['speedRmse'] = np.sqrt(np.mean((measured-cmd[:len(measured)])**2, axis=0)).tolist()
    active = np.any(cmd != 0, axis=1)
    stops = np.flatnonzero(active[:-1] & ~active[1:])+1
    result['stops'] = []
    for i in stops:
        end = next((j for j in range(i+1, len(cmd)) if active[j]), len(cmd))
        rest = data[i*20:end*20, :2]
        # First complete stationary control period, reported only if observed.
        settle = next((j for j in range(i, min(end, len(measured)))
                       if norm(measured[j, :2]) < .02 and abs(measured[j, 2]) < .02), None)
        result['stops'].append(dict(delayS=None if settle is None else (settle-i+1)*.1,
                                    peakM=float(norm(rest-rest[0]).max())))
    return result