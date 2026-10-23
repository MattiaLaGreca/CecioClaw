"""Backward-compatibility re-export module for TimerTool."""
import sys
import core.system_tools.timer.tool as _real_module
from core.system_tools.timer.tool import *
from core.system_tools.timer.tool import TimerTool

sys.modules[__name__] = _real_module
if "tools.timer" in sys.modules:
    setattr(sys.modules["tools.timer"], "tool", _real_module)
