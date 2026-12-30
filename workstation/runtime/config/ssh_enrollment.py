"""One pending enrollment per local default Orin. Exchange codes over verified chat."""
from base64 import b64decode, b64encode
from hashlib import sha256

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey

INFO = b"as2-ssh-enrollment-v1"


def suite():
    try:
        from cryptography.hazmat.primitives.hpke import AEAD, KDF, KEM, Suite
    except ImportError:
        raise ValueError("无线申请需要更新 dependencies/python/webrtc.txt 中的 cryptography 依赖") from None
    return Suite(KEM.X25519, KDF.HKDF_SHA256, AEAD.AES_256_GCM)


def encode(data):
    return b64encode(data).decode("ascii")


def decode(code):
    try:
        return b64decode("".join(code.split()), validate=True)
    except ValueError:
        raise ValueError("配对码格式错误，请完整复制") from None


def fingerprint(code):
    return sha256(code.encode("ascii")).hexdigest()[:32]


def host_key(value):
    parts = value.split()
    if len(parts) < 2 or parts[0] != "ssh-ed25519":
        raise ValueError("请输入以 ssh-ed25519 开头的机载主机公钥")
    try:
        raw = b64decode(parts[1], validate=True)
    except ValueError:
        raw = b""
    if len(raw) != 51 or not raw.startswith(b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20"):
        raise ValueError("机载主机公钥格式无效")
    return " ".join(parts[:2])


class Enrollment:
    def __init__(self, login):
        self.suite = suite()
        self.login = login
        self.private = X25519PrivateKey.generate()
        self.code = encode(self.private.public_key().public_bytes_raw() + self.login.encode("ascii"))

    def open(self, login, approval):
        if login != self.login:
            raise ValueError("登录公钥已变化，请重新申请")
        try:
            data = self.suite.decrypt(decode(approval), self.private, INFO + self.login.encode("ascii"))
            return host_key(data[32:].decode("ascii")), data[:32]
        except (ValueError, InvalidTag):
            raise ValueError("授权码与当前申请不匹配，请核对或重新申请") from None


def parse_request(code):
    data = decode(code)
    login = host_key(data[32:].decode("ascii"))
    if data[32:] != login.encode("ascii"):
        raise ValueError("申请码包含多余内容")
    return X25519PublicKey.from_public_bytes(data[:32]), login


def approve(recipient, login, host, key):
    if len(key) != 32:
        raise ValueError("请核对管理员电脑上的 SSH 配对记录")
    return encode(suite().encrypt(key + host_key(host).encode("ascii"), recipient, INFO + login.encode("ascii")))
