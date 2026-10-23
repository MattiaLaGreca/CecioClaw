"""Backward-compatibility re-export module for HeartbeatTool."""
import sys
import core.system_tools.heartbeat.tool as _real_module
from core.system_tools.heartbeat.tool import *
from core.system_tools.heartbeat.tool import HeartbeatTool

sys.modules[__name__] = _real_module
if "tools.heartbeat" in sys.modules:
    setattr(sys.modules["tools.heartbeat"], "tool", _real_module)
