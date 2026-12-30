"""Authenticated storage and SSH messages over the shared AS2 uSLAM topics."""
import base64
import json
import subprocess
import time
import os
import struct

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

COMMAND = "as2storage/"
REPLY = "AS2STORAGE "
SSH_COMMAND = "as2ssh/"
SSH_REPLY = "AS2SSH "
SSH_UP = "as2kcp/"
SSH_DOWN = "AS2KCP "
SSH_STREAM = b"KCP1:"
TEXT_LIMIT = 14000
BLOCK = 8192
WINDOW = 8
HEADER = struct.Struct(">16sIBQ")  # request id, block in window, status, total bytes


def seal(cipher, prefix, payload):
    nonce = os.urandom(12)
    encrypted = cipher.encrypt(nonce, payload, prefix.encode())
    return prefix + base64.b64encode(nonce + encrypted).decode("ascii")


def unseal(cipher, prefix, text):
    if not isinstance(text, str) or len(text) > TEXT_LIMIT or not text.startswith(prefix):
        return None
    try:
        raw = base64.b64decode(text[len(prefix):], validate=True)
        if len(raw) < 28:
            return None
        return cipher.decrypt(raw[:12], raw[12:], prefix.encode())
    except (ValueError, InvalidTag):
        return None


def load_key(path):
    return AESGCM(path.read_bytes())


class Service:
    def __init__(self, root, cipher, command, reply):
        self.root, self.cipher = root, cipher
        self.command, self.reply = command, reply
        self.session = None
        self.reset()

    def decode(self, text):
        if text.startswith('"' + self.command):
            try:
                text = json.loads(text)
            except ValueError:
                return
        raw = unseal(self.cipher, self.command, text)
        if not raw or len(raw) < 18:
            return
        try:
            query = json.loads(raw[16:])
        except ValueError:
            return
        if isinstance(query, dict):
            return raw[:16], query

    def respond(self, text):
        request = self.decode(text)
        if request:
            yield from self.answer(*request)

    def answer(self, ticket, query):
        try:
            if query["op"] == "open":
                self.session = os.urandom(16).hex()
                self.sequence = 0
                self.reset()
                data = self.session.encode()
                size = len(data)
            else:
                if (not self.session or query["session"] != self.session
                        or query["seq"] <= self.sequence or time.monotonic() > self.expires):
                    return
                self.sequence = query["seq"]
                size, data = self.read(query)
            self.expires = time.monotonic() + 120
        except (KeyError, ValueError, TypeError, OSError, AttributeError, OverflowError, RuntimeError, subprocess.SubprocessError):
            yield seal(self.cipher, self.reply, HEADER.pack(ticket, 0, 1, 0))
            return
        for pos in range(0, max(1, len(data)), BLOCK):
            header = HEADER.pack(ticket, pos // BLOCK, 0, size)
            yield seal(self.cipher, self.reply, header + data[pos:pos+BLOCK])


def spin(service, name, maintenance=None):
    import rclpy
    from rclpy.qos import qos_profile_sensor_data
    from std_msgs.msg import String

    rclpy.init()
    node = rclpy.create_node(name)
    if maintenance:
        node.create_timer(1, maintenance)
    streaming = hasattr(service, "tick")
    publisher = node.create_publisher(String, "/uslam/server_log", service.window if streaming else 16)
    if streaming:
        def tick():
            for reply in service.tick():
                publisher.publish(String(data=reply))
        node.create_timer(service.interval, tick)

    def receive(msg):
        text = msg.data
        for reply in service.respond(text):
            publisher.publish(String(data=reply))
            if not streaming:
                time.sleep(.003)

    node.create_subscription(String, "/uslam/client_command", receive, qos_profile_sensor_data)
    try:
        rclpy.spin(node)
    finally:
        node.destroy_node()
        rclpy.shutdown()
