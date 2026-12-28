#!/usr/bin/env python3
"""Installed PA²S maintenance launcher."""
import argparse
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
kit = Path.home() / '.config/pa2s'
sys.path.insert(0, str(kit if (kit / 'install_inventory.py').is_file() else Path(__file__).resolve().parent))
from install_inventory import observe


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', action='store_true')
    parser.add_argument('command', choices=('help', 'status', 'update'), nargs='?', default='help')
    args = parser.parse_args()
    if args.version:
        print(observe(Path.home(), kit)['version'])
    elif args.command == 'help':
        parser.print_help()
    elif args.command == 'status':
        print(json.dumps(observe(Path.home(), kit), indent=2))
    else:
        parser.error('Update command is pending integration')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
