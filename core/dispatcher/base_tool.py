"""Abstract base class for CecioClaw tools."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional, Dict, Any, Union


@dataclass
class ToolResult:
    """Standardized result returned by CecioClaw tools."""
    success: bool
    output: str
    error: Optional[str] = None
    data: Optional[Dict[str, Any]] = None

    def __str__(self) -> str:
        return self.output

    def __contains__(self, item: str) -> bool:
        return item in self.output

    def __eq__(self, other: Any) -> bool:
        if isinstance(other, ToolResult):
            return (self.success, self.output, self.error, self.data) == (other.success, other.output, other.error, other.data)
        if isinstance(other, str):
            return self.output == other
        return False

    def __getattr__(self, name: str) -> Any:
        if hasattr(self.output, name):
            return getattr(self.output, name)
        raise AttributeError(f"'{type(self).__name__}' object has no attribute '{name}'")


class BaseTool(ABC):
    """Abstract base class for all CecioClaw tools.
    
    Standardizes the interface, OpenAI function calling schemas,
    and CLI argument parsing across all tools.
    """
    name: str = ""
    description: str = ""
    user_command: bool = True
    exclude_from_schema: bool = False
    allow_in_subagents: bool = True
    system_only: bool = False
    parameters: Dict[str, Any] = {
        "type": "object",
        "properties": {},
        "required": []
    }
    reflex_criteria: Optional[str] = None
    reflex_parameter_questions: Optional[Dict[str, Any]] = None

    def __init__(self):
        """Initialize BaseTool with sensible fallbacks for name and description."""
        if not self.name:
            self.name = self.__class__.__name__.lower().replace("tool", "")
        if not self.description:
            self.description = (self.__doc__ or f"{self.name} tool").strip()

    @abstractmethod
    async def execute(
        self,
        args: Dict[str, Any],
        agent_name: str = "default",
        execution_context: Optional[Any] = None,
    ) -> Union[ToolResult, str]:
        """Execute the tool receiving structured dictionary arguments and agent context.
        
        Args:
            args: Dictionary containing structured tool arguments matching self.parameters.
            agent_name: Name of the agent invoking the tool. Defaults to "default".
            execution_context: Optional ToolExecutionContext carrying sandbox boundary.
            
        Returns:
            ToolResult or string output of the tool execution.
        """
        pass

    def get_primary_parameter(self) -> Optional[str]:
        """Return the primary parameter name for this tool.

        Default implementation:
        - checks if 'command' is in properties,
        - or if exactly 1 property exists returns it,
        - or returns first 'required' parameter,
        - or None. Individual tools can override it.
        """
        properties = self.parameters.get("properties", {}) if isinstance(self.parameters, dict) else {}
        if "command" in properties:
            return "command"
        if len(properties) == 1:
            return next(iter(properties.keys()))
        required = self.parameters.get("required", []) if isinstance(self.parameters, dict) else []
        if required and isinstance(required, (list, tuple)) and len(required) > 0:
            return required[0]
        return None

    def get_reflex_criteria(self) -> str:
        """Return the reflex triggering criteria description for this tool.

        Default implementation: returns self.reflex_criteria or self.description.
        """
        if getattr(self, "reflex_criteria", None):
            return str(self.reflex_criteria)
        return self.description

    def get_reflex_parameter_questions(self) -> Optional[Dict[str, Any]]:
        """Return the reflex parameter extraction questions for this tool, if any.

        Default implementation: returns self.reflex_parameter_questions or None.
        """
        return getattr(self, "reflex_parameter_questions", None)

    def parse_cli_args(self, raw_args: Union[str, list, dict]) -> Dict[str, Any]:
        """Convert raw textual or tokenized CLI arguments into a parameters-compatible dict.
        
        Default implementation:
        - If already a dict, returns it directly.
        - If string or list, converts to a single string.
        - If parameters has 'command' property, maps to {'command': ...}.
        - If parameters has exactly 1 property, maps to that single property key.
        - Otherwise returns {'command': ...} if arg_str else {}.
        """
        if isinstance(raw_args, dict):
            return raw_args

        if isinstance(raw_args, list):
            arg_str = " ".join(str(x) for x in raw_args).strip()
        elif isinstance(raw_args, str):
            arg_str = raw_args.strip()
        else:
            arg_str = str(raw_args).strip()

        properties = self.parameters.get("properties", {}) if isinstance(self.parameters, dict) else {}

        if "command" in properties:
            return {"command": arg_str}

        if len(properties) == 1:
            key = next(iter(properties.keys()))
            return {key: arg_str}

        return {"command": arg_str} if arg_str else {}
