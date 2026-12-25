"""Compatibility entry point for the original DDS and UI installation commands."""
import argparse

from setup_as2 import install, setup_ui


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ui-only", action="store_true")
    args = parser.parse_args()
    setup_ui()
    if not args.ui_only:
        install("dds")
