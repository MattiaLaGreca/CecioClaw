"""Backward-compatibility re-export module for SummarizeSessionTool."""
import sys
import core.system_tools.summarize_session.tool as _real_module
from core.system_tools.summarize_session.tool import *
from core.system_tools.summarize_session.tool import SummarizeSessionTool

sys.modules[__name__] = _real_module
if "tools.summarize_session" in sys.modules:
    setattr(sys.modules["tools.summarize_session"], "tool", _real_module)
