#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Prepare and send the ES RAM session for a 5-inch Google Pixel 2."""
import sys

sys.dont_write_bytecode = True

from wizard.cli import main

if __name__ == "__main__":
    sys.exit(main())
