"""Tests never change the real system: the Task Scheduler and the registry are blocked here (S8)."""

import os

os.environ["TOKENOMETER_BLOCK_SYSTEM_CHANGES"] = "1"
