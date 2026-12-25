#!/usr/bin/env bash
# Execute via an interactive SSH session. No daemon, controller, or remote file changes.
export LC_ALL=C
date -u +%FT%TZ
timedatectl show -p NTPSynchronized -p NTP 2>/dev/null
ip -br addr show | awk '{print $1,$2,$3}'
ip -4 route
ls -1 /sys/class/ieee80211/ 2>/dev/null
lspci -nn | grep -iE 'ethernet|wireless|network'
lsusb | cut -c1-75
ls /sys/bus/sdio/devices
ps -eo comm | grep -Ei 'slam|nav2|lidar|odom|camera|loc(a|_)|mapping|planner|bridge|zenoh|ros2' | sort -u
dpkg-query -W -f='${Package} ${Version}\n' | grep -E 'cyclonedds|foxy-(nav2-bringup|robot-localization|rosbag2) ' 2>/dev/null
grep -hE '^(export )?(ROS_DOMAIN_ID|RMW_IMPLEMENTATION|CYCLONEDDS_URI|ROS_LOCALHOST_ONLY)=' ~/.bashrc ~/unitree_ros2/setup.sh 2>/dev/null | grep -viE 'security|password|token|secret|keyfile' | cut -c1-320
source /opt/ros/foxy/setup.bash
test ! -f ~/unitree_ros2/cyclonedds_ws/install/setup.bash || source ~/unitree_ros2/cyclonedds_ws/install/setup.bash
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
echo "Probe domain ${ROS_DOMAIN_ID:-0}"
export CYCLONEDDS_URI='<CycloneDDS><Domain><General><Interfaces><NetworkInterface name="eth0"/></Interfaces></General><Tracing><Verbosity>finest</Verbosity><OutputFile>stderr</OutputFile></Tracing></Domain></CycloneDDS>'
# Only source locators, participant identifiers and names from discovery, no application payloads.
timeout 25 python3 -B - <<'PY' 2> >(grep --line-buffered -E 'SPDP ST0|selected interface|config:.*(AllowMulticast|Domain/Id)|[Ee]rror:|[Ff]ailed to|Traceback|Exception|Error:' | grep -viE 'token|password|secret|keyfile' | cut -c1-520 | awk 'NR<=150')
import time, rclpy, json
rclpy.init()
n=rclpy.create_node('as2_graph_observer',enable_rosout=False,start_parameter_services=False)
time.sleep(8)
print('NODES',json.dumps(n.get_node_names_and_namespaces()))
for topic, types in n.get_topic_names_and_types():
    try:
        pubs=[p.node_namespace.rstrip('/')+'/'+p.node_name for p in n.get_publishers_info_by_topic(topic)]
    except Exception:
        pubs=None
    print('TOPIC',json.dumps([topic,types,pubs]))
n.destroy_node()
rclpy.shutdown()
PY
echo END_GRAPH
