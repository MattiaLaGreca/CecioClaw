"""Backward-compatibility re-export module for DelegaTool."""
import sys
import core.system_tools.delega.tool as _real_module
from core.system_tools.delega.tool import *
from core.system_tools.delega.tool import DelegaTool

sys.modules[__name__] = _real_module
if "tools.delega" in sys.modules:
    setattr(sys.modules["tools.delega"], "tool", _real_module)
