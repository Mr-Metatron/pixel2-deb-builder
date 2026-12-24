#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Set up, try or install Debian ES on the 5-inch Google Pixel 2."""
import sys

sys.dont_write_bytecode = True

from wizard.cli import main

if __name__ == "__main__":
    sys.exit(main())
