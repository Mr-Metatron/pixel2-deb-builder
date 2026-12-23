#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-only
import os
import sys

from navigation import parse_launch

if __name__ == "__main__":
    options = parse_launch(sys.argv[1:], os.environ)
    from browser import run

    sys.exit(run(*options))
