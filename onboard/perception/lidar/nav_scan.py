"""SCAN configuration coupled to the deployed controller and planner binaries."""
import json
import math

import yaml


def profile(root):
    # Inherit SCAN's geometry and speed limits from the upstream YAML files.
    result = {}
    for node, filename in [('scan_planner_node', 'planner'), ('closed_loop_controller', 'controllers')]:
        params = yaml.safe_load((root / (filename+'.yaml')).read_bytes())[node]['ros__parameters']
        if filename == 'planner':
            params.update({'fsm.navi_mode': 3, 'grid_map.frame_id': 'odom'})
        result['/as2_scan/'+node] = {'ros__parameters': params}
    finish = result['/as2_scan/closed_loop_controller']['ros__parameters']['finish_dist']
    if not math.isfinite(finish) or finish <= 0:
        raise ValueError('SCAN finish_dist must be a positive distance in metres')
    result['/as2_scan/scan_planner_node']['ros__parameters']['manager.finish_dist'] = finish
    return result


def double_cylinder_footprint(radius, offset, resolution):
    """Circumscribe the union of SCAN's overlapping discs in base_footprint."""
    if not (math.isfinite(radius) and 0 <= offset < radius and
            math.isfinite(resolution) and resolution > 0):
        raise ValueError('SCAN requires overlapping cylinders and positive costmap resolution')
    # Follow the exposed front arc between the two circle intersections.
    # Adjacent tangents meet outside the disc, with edges at most one cell long.
    angle = math.acos(-offset / radius)
    count = math.ceil(angle / (2 * math.atan(resolution / (2 * radius))))
    step = angle / count
    distance = radius / math.cos(step / 2)
    front = [[0., -math.sqrt(radius**2 - offset**2)]]
    for i in range(-count, count):
        theta = (i + .5) * step
        front.append([offset + distance * math.cos(theta), distance * math.sin(theta)])
    return front + [[-x, -y] for x, y in front]


def configure_nav2(config, root):
    """Keep FollowPath and its stop chain aligned with the SCAN tracker."""
    nodes = profile(root)
    planner = nodes['/as2_scan/scan_planner_node']['ros__parameters']
    maps = [config[name][name]['ros__parameters'] for name in ('global_costmap', 'local_costmap')]
    footprint = json.dumps(double_cylinder_footprint(
        planner['grid_map.double_cylinder_radius'], planner['grid_map.double_cylinder_offset'],
        min(layer['resolution'] for layer in maps)))
    for layer in maps:
        layer.update(footprint=footprint, footprint_padding=0.)
    tracker = nodes['/as2_scan/closed_loop_controller']['ros__parameters']
    vx, vy = tracker['max_vx'], tracker['max_vy']
    server = config['controller_server']['ros__parameters']
    smoother = config['velocity_smoother']['ros__parameters']
    server['FollowPath'] = {
        'plugin': 'as2::ScanController', 'max_speed': max(vx, vy),
        'goal_rotation': {'rotate_to_heading_angular_vel': tracker['max_vyaw'],
                          'max_angular_accel': smoother['max_accel'][2]},
    }
    # SCAN stops at finish_dist. A tighter checker would wait for a stopped robot.
    for checker in server['goal_checker_plugins']:
        server[checker]['xy_goal_tolerance'] = tracker['finish_dist']
    smoother['max_velocity'][:2] = [vx, vy]
    smoother['min_velocity'][1] = -vy
