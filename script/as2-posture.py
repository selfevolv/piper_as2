#!/usr/bin/env python3
"""Send one posture command to a Unitree AS2 using its Sport service."""

import argparse
import json
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("stand-up", "stand-down", "status"))
    parser.add_argument("--interface", required=True, help="Network interface for AS2 DDS traffic")
    args = parser.parse_args()

    try:
        from unitree_sdk2py.as2.sport.sport_client import SportClient
        from unitree_sdk2py.core.channel import ChannelFactoryInitialize
    except ImportError as exc:
        print(f"Cannot load Unitree AS2 Python SDK or its dependencies: {exc}", file=sys.stderr)
        return 1

    try:
        ChannelFactoryInitialize(0, args.interface)
        client = SportClient()
        client.SetTimeout(5.0)
        client.Init()
    except Exception as exc:
        print(f"Cannot initialize AS2 SDK on {args.interface}: {exc}", file=sys.stderr)
        return 1

    state = {}
    try:
        if args.command == "stand-up":
            code = client.StandUp()
        elif args.command == "stand-down":
            code = client.StandDown()
        else:
            code = client.GetState(state)
    except Exception as exc:
        print(f"{args.command}: SDK result unavailable: {exc}", file=sys.stderr)
        return 1

    if code != 0:
        print(f"{args.command}: SDK returned {code}", file=sys.stderr)
        return 1

    if args.command == "status":
        print(json.dumps(state, ensure_ascii=False))
    else:
        print(f"{args.command}: SDK returned 0, verify the final posture before the next command")
    return 0


if __name__ == "__main__":
    sys.exit(main())
