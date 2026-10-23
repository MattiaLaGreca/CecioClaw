"""Backward-compatibility re-export module for RoutineTool."""
import sys
import core.system_tools.routine.tool as _real_module
from core.system_tools.routine.tool import *
from core.system_tools.routine.tool import RoutineTool

sys.modules[__name__] = _real_module
if "tools.routine" in sys.modules:
    setattr(sys.modules["tools.routine"], "tool", _real_module)
