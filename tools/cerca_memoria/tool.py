"""Backward-compatibility re-export module for CercaMemoriaTool."""
import sys
import core.system_tools.cerca_memoria.tool as _real_module
from core.system_tools.cerca_memoria.tool import *
from core.system_tools.cerca_memoria.tool import CercaMemoriaTool

sys.modules[__name__] = _real_module
if "tools.cerca_memoria" in sys.modules:
    setattr(sys.modules["tools.cerca_memoria"], "tool", _real_module)
