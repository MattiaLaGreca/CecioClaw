"""Backward-compatibility re-export module for ListDirectoryTool."""
import sys
import core.system_tools.list_directory.tool as _real_module
from core.system_tools.list_directory.tool import *
from core.system_tools.list_directory.tool import ListDirectoryTool

sys.modules[__name__] = _real_module
if "tools.list_directory" in sys.modules:
    setattr(sys.modules["tools.list_directory"], "tool", _real_module)
