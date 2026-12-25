"""List Explorer devices and optionally show one exact device's key locally."""

from getpass import getpass
import re
import sys

from unitree_webrtc_connect import UnitreeCloud, UnitreeCloudError


def main():
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        sys.exit("请在本机交互式终端运行，请勿重定向输出。")
    email = input("宇树中国区账号邮箱：").strip()
    if not email:
        return
    cloud = UnitreeCloud(region="cn", device_type="As2")
    try:
        cloud.login_email(email, getpass("宇树账号密码（输入时不显示）："))
        devices = cloud.list_devices()
    except UnitreeCloudError as exc:
        sys.exit(f"宇树云请求失败（{type(exc).__name__}），请核对账号和网络。")
    if not devices:
        sys.exit("当前账号没有返回绑定设备。")
    for device in devices:
        print("系列", device.series or "未知", "  型号", device.model or "未知",
              "  序列号", device.sn or "未提供", "  密钥", "有" if device.key else "无")
    sn = input("核对机身或 App 后，输入完整序列号以在本机显示该设备的密钥。直接回车退出：").strip()
    if not sn:
        return
    matches = [d for d in devices if str(d.sn) == sn]
    if len(matches) != 1:
        sys.exit("没有唯一匹配的设备，未显示密钥。")
    key = matches[0].key
    if not re.fullmatch(r"[0-9a-fA-F]{32}", key or ""):
        sys.exit("云端未返回有效的 32 位 AES 密钥。")
    print("仅粘贴到本机连接页，请勿截图或分享。")
    print(key)


if __name__ == "__main__":
    main()
