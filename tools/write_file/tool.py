"""Backward-compatibility re-export module for WriteFileTool."""
import sys
import core.system_tools.write_file.tool as _real_module
from core.system_tools.write_file.tool import *
from core.system_tools.write_file.tool import WriteFileTool

sys.modules[__name__] = _real_module
if "tools.write_file" in sys.modules:
    setattr(sys.modules["tools.write_file"], "tool", _real_module)
