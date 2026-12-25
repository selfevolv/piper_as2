"""AS2 native sport-request transport for user-started Nav2 tasks.

Uses installed unitree_api/Request, same sport1008/1003 wire API as the existing
AS2 SDK. Startup creates publishers/subscribers only, never a motor request.
Nav2 velocity_smoother publishes the final /cmd_vel for both tracking and recovery.
"""
import json
import math
import os
import time


class DriveGate:
    def __init__(self, send):
        self.send = send
        self.task = None

    def control(self, command):
        op, task = command.get('op'), command.get('taskid')
        if not isinstance(task,str) or not task:
            raise ValueError('Task identity is required')
        if op == 'enable':
            if self.task is not None and self.task != task:
                raise ValueError('Another task owns the drive')
            self.task = task
        elif op in ('pause','stop'):
            if self.task == task:
                self.task = None
                self.send(1003,{},1,False)
        else:
            raise ValueError('Unsupported drive operation')

    def velocity(self, x,y,yaw):
        if self.task is None:return
        if not all(math.isfinite(v) for v in (x,y,yaw)):
            raise ValueError('Invalid velocity')
        self.send(1008,{'x':float(x),'y':float(y),'z':float(yaw)},0,True)


def request(message_type, api, values, priority, noreply):
    msg = message_type()
    msg.header.identity.id = time.monotonic_ns()
    msg.header.identity.api_id = api
    msg.header.policy.priority = priority
    msg.header.policy.noreply = noreply
    msg.parameter = json.dumps(values,allow_nan=False,separators=(',',':'))
    return msg


def attach(node,send):
    """Gate requests in the navigation domain before handing them to Foxy."""
    from geometry_msgs.msg import TwistStamped
    from std_msgs.msg import String
    status = node.create_publisher(String,'/as2_nav/drive_state',1)
    last_error = ['']
    stop_id = stop_response = stop_token = None
    def publish(api, p, priority, noreply):
        nonlocal stop_id, stop_response
        args = [api, p, priority, noreply]
        if api == 1003:
            stop_id, stop_response = time.monotonic_ns(), None
            args.append(stop_id)
        send(args)
    gate = DriveGate(publish)
    def report():
        status.publish(String(data=json.dumps(dict(taskid=gate.task, enabled=gate.task is not None,
            processId=os.getpid(), error=last_error[0], stopResponse=stop_response, stopToken=stop_token))))
    def command(msg):
        nonlocal stop_id, stop_response, stop_token
        try:
            body=json.loads(msg.data)
            if not isinstance(body, dict):
                raise ValueError('Invalid drive command')
            if body.get('processId', os.getpid()) != os.getpid():
                return
            previous = stop_id
            gate.control(body)
            if body.get('op') == 'enable':
                stop_id = stop_response = stop_token = None
            elif stop_id != previous:
                stop_token = body.get('stopToken')
            last_error[0]=''
        except (ValueError,TypeError,AttributeError) as exc:
            last_error[0]=str(exc)
        report()
    def velocity(msg):
        try:gate.velocity(msg.twist.linear.x,msg.twist.linear.y,msg.twist.angular.z)
        except ValueError as exc:last_error[0]=str(exc);report()
    def response(reply):
        nonlocal stop_response
        key, code = reply
        if key != stop_id:
            return
        stop_response = code
        last_error[0]='' if code == 0 else 'StopMove response '+str(code)
        report()
    node.create_subscription(String,'/as2_nav/task_control',command,1)
    node.create_subscription(TwistStamped,'/cmd_vel',velocity,1)
    node.create_timer(1.,report)
    return response


if __name__=='__main__':
    from nav_boundary import run
    run('drive')
