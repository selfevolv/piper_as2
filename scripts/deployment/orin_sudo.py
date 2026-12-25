"""Store the Orin sudo password locally, protected by the Windows sign-in."""
from base64 import b64decode, b64encode
import ctypes
from getpass import getpass
from pathlib import Path
import sys

from dotenv import dotenv_values, set_key

ENV_FILE = Path(__file__).resolve().parents[2] / '.env'
KEY = 'AS2_ORIN_SUDO_DPAPI'


class _Blob(ctypes.Structure):
    _fields_ = [('size', ctypes.c_uint32), ('data', ctypes.c_void_p)]


def _dpapi(value, *, protect):
    if sys.platform != 'win32':
        raise OSError('Windows DPAPI required')
    crypt = ctypes.windll.crypt32
    operation = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    source = _Blob(len(value), ctypes.cast(ctypes.c_char_p(value), ctypes.c_void_p))
    result = _Blob()
    # CRYPTPROTECT_UI_FORBIDDEN, scoped to the current user, never LOCAL_MACHINE.
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(result.data, 0, result.size)
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(result.data))


def password_input():
    """Return one line for sudo's stdin. Never export it to the environment."""
    saved = dotenv_values(ENV_FILE, encoding='utf-8-sig', interpolate=False).get(KEY)
    if not saved:
        return None
    try:
        value = _dpapi(b64decode(saved, validate=True), protect=False)
        if not value or any(c in value for c in (b'\0', b'\r', b'\n')):
            raise ValueError
        return value + b'\n'
    except (ValueError, OSError):
        raise SystemExit('Cannot unlock Orin sudo password. Run python scripts/deployment/orin_sudo.py again.') from None


def configure():
    if not sys.stdin.isatty() or not sys.stderr.isatty() or len(sys.argv) != 1:
        raise SystemExit('Run python scripts/deployment/orin_sudo.py in a local Windows terminal.')
    if ENV_FILE.is_symlink():
        raise SystemExit('Refusing to write through a symlink.')
    print('AS2 Orin  |  本机加密保存 sudo 密码，不连接机械狗。输入时不显示字符。')
    while True:
        first = getpass('请输入 unitree 的 sudo 密码（留空取消）  ')
        if not first:
            raise SystemExit('已取消，配置未更改。')
        if first == getpass('请再输入一次  '):
            break
        print('两次输入不一致，请重新输入。')
    encrypted = b64encode(_dpapi(first.encode('utf8'), protect=True)).decode('ascii')
    set_key(ENV_FILE, KEY, encrypted, quote_mode='never')
    if password_input() != first.encode('utf8') + b'\n':
        raise SystemExit('本机解密校验失败。')
    print('已加密保存并通过本机解密校验。')


if __name__ == '__main__':
    configure()
