"""Sandbox Lifecycle Manager for CecioClaw.

Manages creation, cloning, inspection, and destruction of air-gapped sandboxes.
Enforces instant agent cloning without production file modification and
minimal workspace template seeding.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import shutil
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.common.exceptions import SecurityAccessDeniedError, ValidationError
from core.common.paths import ROOT, Paths
from core.security.context import ToolExecutionContext

logger = logging.getLogger("cecioclaw.sandbox.manager")

SANDBOX_ID_PATTERN = re.compile(r"^sb_[a-zA-Z0-9_-]+$")


@dataclass
class SandboxMeta:
    """Metadata schema representing a sandbox instance."""
    sandbox_id: str
    cloned_from: str
    created_at: str
    status: str = "active"
    system_prompt: str = ""
    parameters: Dict[str, Any] = field(default_factory=dict)
    tools: List[str] = field(default_factory=list)
    agent_profile: Dict[str, Any] = field(default_factory=dict)
    custom_metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "sandbox_id": self.sandbox_id,
            "cloned_from": self.cloned_from,
            "created_at": self.created_at,
            "status": self.status,
            "system_prompt": self.system_prompt,
            "parameters": self.parameters,
            "tools": self.tools,
            "agent_profile": self.agent_profile,
            "custom_metadata": self.custom_metadata,
        }


@dataclass
class SandboxInstance:
    """Active sandbox handle exposing paths and execution context."""
    sandbox_id: str
    root_dir: Path
    workspace_dir: Path
    sessions_dir: Path
    blackboard_path: Path
    meta_path: Path
    meta: SandboxMeta

    def get_execution_context(self) -> ToolExecutionContext:
        """Create a ToolExecutionContext for tools operating in this sandbox."""
        cloned_agent_id = self.meta.agent_profile.get("name") or f"{self.meta.cloned_from}_{self.sandbox_id}"
        return ToolExecutionContext(
            is_sandbox=True,
            sandbox_id=self.sandbox_id,
            workspace_dir=self.workspace_dir,
            agent_id=cloned_agent_id,
        )

    def copy_on_demand(
        self,
        relative_path: Union[str, Path],
        source_base: Optional[Path] = None,
    ) -> Optional[Path]:
        """Convenience method to clone a production file into this sandbox workspace."""
        manager = SandboxManager(sandboxes_dir=self.root_dir.parent)
        return manager.copy_on_demand(relative_path, self.workspace_dir, source_base=source_base)


class SandboxManager:
    """Manages lifecycle, agent cloning, and boundary isolation for virtual sandboxes."""

    def __init__(self, sandboxes_dir: Optional[Path] = None) -> None:
        self.sandboxes_dir = (sandboxes_dir or Paths.sandboxes).resolve()
        self.sandboxes_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def validate_sandbox_id(sandbox_id: str) -> None:
        """Validate sandbox ID to prevent path traversal or malformed identifiers."""
        if not sandbox_id or not isinstance(sandbox_id, str):
            raise ValidationError("Sandbox ID must be a non-empty string.", field="sandbox_id")
        if ".." in sandbox_id or "/" in sandbox_id or "\\" in sandbox_id:
            raise SecurityAccessDeniedError("Sandbox ID cannot contain path traversal or separator characters.")
        if not SANDBOX_ID_PATTERN.match(sandbox_id):
            raise ValidationError(
                f"Invalid sandbox ID '{sandbox_id}'. Must start with 'sb_' and contain only alphanumeric, dash, or underscore characters.",
                field="sandbox_id",
            )

    def clone_agent_profile(
        self,
        source_agent: str,
        sandbox_id: str,
        custom_system_prompt: Optional[str] = None,
        custom_parameters: Optional[Dict[str, Any]] = None,
        custom_tools: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Clone production agent configuration into an isolated sandbox profile.
        
        Reads source agent configuration and identity in read-only mode without mutating
        production files or blackboard.
        """
        from core.config import get_store
        store = get_store()
        configured_agents = store.get("agents") if hasattr(store, "get") else {}
        agent_in_config = (
            (isinstance(configured_agents, dict) and source_agent in configured_agents and source_agent != "<agent_name>")
            or (hasattr(store, "has") and store.has(f"agents.{source_agent}") and source_agent != "<agent_name>")
        )
        source_agent_dir = ROOT / "agents" / source_agent
        if not agent_in_config and not source_agent_dir.exists():
            raise ValidationError(f"Agent '{source_agent}' does not exist", field="source_agent")

        agent_cfg = store.get(f"agents.{source_agent}") if agent_in_config else {}
        cfg = copy.deepcopy(agent_cfg) if isinstance(agent_cfg, dict) else {}

        # Tools extraction
        tools_dict = cfg.get("tools", {})
        if custom_tools is not None:
            cloned_tools = list(custom_tools)
        elif isinstance(tools_dict, dict):
            cloned_tools = list(tools_dict.keys())
        elif isinstance(tools_dict, list):
            cloned_tools = list(tools_dict)
        else:
            cloned_tools = []

        # Model & Parameters extraction
        model_key = cfg.get("model") or store.get_default("global.default_model", default="LMStudio/default")
        parameters = copy.deepcopy(custom_parameters) if custom_parameters else {
            "temperature": cfg.get("temperature", 0.6),
            "top_p": cfg.get("top_p", 0.95),
            "max_tokens": cfg.get("max_tokens", 4096),
        }

        # System prompt extraction or override
        if custom_system_prompt:
            system_prompt = custom_system_prompt
        else:
            prompt_parts = []
            for doc_name in ("identity.md", "agent.md", "instructions.md"):
                doc_path = source_agent_dir / doc_name
                if doc_path.exists():
                    try:
                        content = doc_path.read_text(encoding="utf-8")
                        prompt_parts.append(f"### {doc_name}\n{content}")
                    except Exception as e:
                        logger.warning("Could not read %s for cloning: %s", doc_path, e)
            system_prompt = "\n\n".join(prompt_parts) if prompt_parts else f"Sei {source_agent} in sandbox {sandbox_id}."

        cloned_name = f"{source_agent}_{sandbox_id}"
        workspace_rel = f"sandboxes/{sandbox_id}/workspace"

        return {
            "name": cloned_name,
            "cloned_from": source_agent,
            "model_key": model_key,
            "system_prompt": system_prompt,
            "parameters": parameters,
            "tools": cloned_tools,
            "working_dir": workspace_rel,
            "shared_dirs": [],  # Strictly empty: sandbox is air-gapped
            "scoped_files": ["blackboard.md"],
        }

    def create_sandbox(
        self,
        sandbox_id: Optional[str] = None,
        source_agent: Optional[str] = None,
        seed_template: Optional[str] = None,
        seed_files: Optional[Dict[str, str]] = None,
        custom_system_prompt: Optional[str] = None,
        custom_parameters: Optional[Dict[str, Any]] = None,
        custom_tools: Optional[List[str]] = None,
    ) -> SandboxInstance:
        """Create and initialize a virtual sandbox directory structure."""
        if not source_agent or source_agent == "default":
            try:
                from core.config import get_store
                store = get_store()
                eff_agent = store.get_default("global.default_agent", "default") if store else "default"
                source_agent = eff_agent or "default"
            except Exception:
                source_agent = "default"
        if sandbox_id is None:
            sandbox_id = f"sb_{uuid.uuid4().hex[:8]}"

        self.validate_sandbox_id(sandbox_id)

        root_dir = self.sandboxes_dir / sandbox_id
        if root_dir.exists():
            raise FileExistsError(f"Sandbox '{sandbox_id}' already exists at {root_dir}")

        workspace_dir = root_dir / "workspace"
        sessions_dir = root_dir / "sessions"
        blackboard_path = root_dir / "blackboard.md"
        meta_path = root_dir / "meta.json"

        # Create directories
        workspace_dir.mkdir(parents=True, exist_ok=True)
        sessions_dir.mkdir(parents=True, exist_ok=True)

        # Clone agent profile
        agent_profile = self.clone_agent_profile(
            source_agent=source_agent,
            sandbox_id=sandbox_id,
            custom_system_prompt=custom_system_prompt,
            custom_parameters=custom_parameters,
            custom_tools=custom_tools,
        )

        # Create isolated local blackboard
        blackboard_content = (
            f"# Sandbox Blackboard\n"
            f"Isolated blackboard for sandbox '{sandbox_id}' (cloned from {source_agent}).\n"
        )
        blackboard_path.write_text(blackboard_content, encoding="utf-8")

        # Create metadata
        now_iso = datetime.now(timezone.utc).isoformat()
        meta = SandboxMeta(
            sandbox_id=sandbox_id,
            cloned_from=source_agent,
            created_at=now_iso,
            status="active",
            system_prompt=agent_profile["system_prompt"],
            parameters=agent_profile["parameters"],
            tools=agent_profile["tools"],
            agent_profile=agent_profile,
        )
        meta_path.write_text(json.dumps(meta.to_dict(), indent=2), encoding="utf-8")

        # Seed workspace (starts completely empty by default for Lotto 2 Copy-on-Demand)
        if seed_files:
            for fname, content in seed_files.items():
                target_f = workspace_dir / fname
                target_f.parent.mkdir(parents=True, exist_ok=True)
                target_f.write_text(content, encoding="utf-8")

        return SandboxInstance(
            sandbox_id=sandbox_id,
            root_dir=root_dir,
            workspace_dir=workspace_dir,
            sessions_dir=sessions_dir,
            blackboard_path=blackboard_path,
            meta_path=meta_path,
            meta=meta,
        )

    def get_sandbox(self, sandbox_id: str) -> Optional[SandboxInstance]:
        """Retrieve existing sandbox instance by ID."""
        self.validate_sandbox_id(sandbox_id)
        root_dir = self.sandboxes_dir / sandbox_id
        if not root_dir.is_dir():
            return None

        workspace_dir = root_dir / "workspace"
        sessions_dir = root_dir / "sessions"
        blackboard_path = root_dir / "blackboard.md"
        meta_path = root_dir / "meta.json"

        if not meta_path.exists():
            return None

        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
            meta = SandboxMeta(
                sandbox_id=data.get("sandbox_id", sandbox_id),
                cloned_from=data.get("cloned_from", "unknown"),
                created_at=data.get("created_at", ""),
                status=data.get("status", "active"),
                system_prompt=data.get("system_prompt", ""),
                parameters=data.get("parameters", {}),
                tools=data.get("tools", []),
                agent_profile=data.get("agent_profile", {}),
                custom_metadata=data.get("custom_metadata", {}),
            )
            return SandboxInstance(
                sandbox_id=sandbox_id,
                root_dir=root_dir,
                workspace_dir=workspace_dir,
                sessions_dir=sessions_dir,
                blackboard_path=blackboard_path,
                meta_path=meta_path,
                meta=meta,
            )
        except Exception as e:
            logger.error("Failed to load sandbox '%s': %s", sandbox_id, e)
            return None

    def list_sandboxes(self) -> List[SandboxInstance]:
        """List all active sandboxes."""
        instances = []
        if not self.sandboxes_dir.exists():
            return instances
        for d in sorted(self.sandboxes_dir.iterdir()):
            if d.is_dir() and d.name.startswith("sb_"):
                inst = self.get_sandbox(d.name)
                if inst:
                    instances.append(inst)
        return instances

    def delete_sandbox(self, sandbox_id: str) -> bool:
        """Completely clean up and remove a sandbox directory."""
        self.validate_sandbox_id(sandbox_id)
        root_dir = self.sandboxes_dir / sandbox_id
        if not root_dir.exists():
            return False
        shutil.rmtree(root_dir)
        return True

    def copy_on_demand(
        self,
        relative_path: Union[str, Path],
        workspace_dir: Path,
        source_base: Optional[Path] = None,
    ) -> Optional[Path]:
        """Clone an existing production file on-the-fly into the sandbox workspace via shutil.copy2.

        Args:
            relative_path: Relative path to the target file.
            workspace_dir: Destination sandbox workspace directory.
            source_base: Production base directory (default: Paths.workspace).

        Returns:
            The cloned Path inside workspace_dir, or None if source file does not exist in production.
        """
        if source_base is None:
            source_base = Paths.workspace.resolve()
        else:
            source_base = Path(source_base).resolve()

        ws_resolved = Path(workspace_dir).resolve()

        rel_str = str(relative_path).strip().replace("\\", "/").strip("\"'")
        if rel_str.startswith("/"):
            rel_str = rel_str.lstrip("/")
        if rel_str.lower().startswith("main_workspace/"):
            rel_str = rel_str[len("main_workspace/"):]

        raw = Path(rel_str)
        from core.security.security_guard import _is_subpath
        from core.common.exceptions import SecurityAccessDeniedError

        if raw.is_absolute() or raw.drive:
            if _is_subpath(raw.resolve(), source_base):
                rel = raw.resolve().relative_to(source_base)
                dst_file = (ws_resolved / rel).resolve()
            elif _is_subpath(raw.resolve(), ws_resolved):
                dst_file = raw.resolve()
            else:
                dst_file = raw.resolve()
        else:
            dst_file = (ws_resolved / raw).resolve()

        if not _is_subpath(dst_file, ws_resolved):
            raise SecurityAccessDeniedError(f"Access denied: {dst_file} is outside sandbox workspace {ws_resolved}")

        if dst_file.exists():
            return dst_file

        rel_within_ws = dst_file.relative_to(ws_resolved)
        src_file = (source_base / rel_within_ws).resolve()

        if src_file.exists() and src_file.is_file():
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)
            logger.info("Sandbox copy-on-demand: cloned '%s' -> '%s'", src_file, dst_file)
            return dst_file

        return None
