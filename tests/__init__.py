"""Automatic Makeflow test suite isolation defaults (GH-783).

Prevents direct ``python3 -m unittest`` runs and child processes from playing
audio alerts, flashing host terminals, or writing host terminal titles unless
a caller explicitly opts in via environment variables.
"""

import os

os.environ.setdefault("MAKEFLOW_DISABLE_ALERTS", "1")
os.environ.setdefault("MAKEFLOW_DISABLE_TERMINAL_TITLE", "1")
