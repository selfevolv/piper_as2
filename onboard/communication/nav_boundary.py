"""Two ROS contexts in separate processes. Only application data crosses the socket."""
import json
from pathlib import Path
import socket
import subprocess
import sys
import threading

ROOT = Path(__file__).resolve().parent


def link(node, sock, setup, external=False):
    import rclpy
    from rclpy.executors import ExternalShutdownException
    def send(value):
        sock.sendall((json.dumps(value,ensure_ascii=False,allow_nan=False)+'\n').encode())
    receive = setup(node,send)
    # Publish and update state on the ROS executor, with backpressure on the peer.
    slot = []
    done = threading.Event()
    closing = threading.Event()
    def dispatch():
        try:
            item = slot.pop()
            if isinstance(item,Exception):
                raise item
            receive(item)
        finally:
            done.set()
    guard = node.create_guard_condition(dispatch)
    def reader():
        try:
            with sock.makefile('r',encoding='utf8') as stream:
                for line in stream:
                    if closing.is_set():return
                    done.clear()
                    slot.append(json.loads(line))
                    guard.trigger()
                    done.wait()
                if external:raise ExternalShutdownException()
                raise ConnectionError('AS2 domain peer disconnected')
        except Exception as exc:
            if not closing.is_set():
                slot.append(exc)
                guard.trigger()
    worker = threading.Thread(target=reader,daemon=True)
    worker.start()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt,ExternalShutdownException):
        pass
    finally:
        closing.set()
        done.set()
        try:sock.shutdown(socket.SHUT_RDWR)
        except OSError:pass
        worker.join()


def uslam(node,send,external):
    from rclpy.qos import qos_profile_sensor_data
    from std_msgs.msg import String
    command,report = '/uslam/client_command','/uslam/server_log'
    src,dst = (command,report) if external else (report,command)
    publisher = node.create_publisher(String,dst,10)
    node.create_subscription(String,src,lambda m:send(m.data),qos_profile_sensor_data if external else 10)
    return lambda text:publisher.publish(String(data=text))


def vendor(node,send):
    from unitree_api.msg import Request,Response
    from nav_drive import request
    from nav_diagnostics import publication_observer
    observe = publication_observer()
    pub = node.create_publisher(Request,'/api/sport/request',1)
    pending_stop = None
    def reply(msg):
        nonlocal pending_stop
        identity = msg.header.identity
        if identity.api_id == 1003 and pending_stop and identity.id == pending_stop[0]:
            send([pending_stop[1], msg.header.status.code])
            pending_stop = None
    node.create_subscription(Response,'/api/sport/response',reply,1)
    def publish(args):
        nonlocal pending_stop
        message = request(Request, *args[:4])
        if args[0] == 1003:
            pending_stop = message.header.identity.id, args[4]
        pub.publish(message)
        if observe and args[0] == 1008:
            observe(args[1])
    return publish


def run(mode,fd=None):
    import rclpy
    from nav_drive import attach
    external = fd is not None
    drive = mode=='drive'
    if mode not in ('uslam','drive'):raise ValueError(mode)
    if external:
        setup = vendor if drive else lambda n,s:uslam(n,s,True)
    else:
        setup = attach if drive else lambda n,s:uslam(n,s,False)
    rclpy.init(args=[])
    node = rclpy.create_node('as2_'+mode+('_vendor' if external else '_private'))
    child = None
    try:
        if external:
            with socket.socket(fileno=fd) as sock:link(node,sock,setup,True)
        else:
            sock,peer = socket.socketpair()
            with sock,peer:
                child = subprocess.Popen(['/bin/bash',str(ROOT/'navigation_frontend.sh'),
                                          'vendor',mode,str(peer.fileno())],pass_fds=(peer.fileno(),))
                peer.close()
                link(node,sock,setup)
    finally:
        if child is not None:
            try:child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        node.destroy_node()
        if rclpy.ok():rclpy.shutdown()


if __name__=='__main__':
    run(sys.argv[1],int(sys.argv[2]) if len(sys.argv)>2 else None)
