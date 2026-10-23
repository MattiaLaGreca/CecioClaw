"""Backward-compatibility re-export module for ReadFileTool."""
import sys
import core.system_tools.read_file.tool as _real_module
from core.system_tools.read_file.tool import *
from core.system_tools.read_file.tool import ReadFileTool

sys.modules[__name__] = _real_module
if "tools.read_file" in sys.modules:
    setattr(sys.modules["tools.read_file"], "tool", _real_module)
