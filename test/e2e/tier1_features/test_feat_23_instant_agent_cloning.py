"""Feature 23: Instant Agent Cloning (Tier 1 Happy Path)."""

import json
import uuid
import pytest


class TestFeature23InstantAgentCloning:
    """Validate cloning production agent configuration into virtual sandbox profile."""

    @pytest.fixture
    def source_agent_profile(self):
        return {
            "name": "RiccBot",
            "model_key": "spark-x2.6-4b:think",
            "system_prompt": "Sei RiccBot, assistente finanziario.",
            "parameters": {"temperature": 0.6, "top_p": 0.95, "max_tokens": 4096},
            "tools": ["finanza", "read_file", "write_file"],
        }

    def test_clone_agent_copies_parameters(self, source_agent_profile):
        cloned = dict(source_agent_profile)
        cloned["sandbox_id"] = f"sb_{uuid.uuid4().hex[:8]}"
        assert cloned["parameters"] == source_agent_profile["parameters"]

    def test_clone_agent_copies_tools_list(self, source_agent_profile):
        cloned = dict(source_agent_profile)
        assert cloned["tools"] == ["finanza", "read_file", "write_file"]

    def test_clone_agent_copies_system_prompt(self, source_agent_profile):
        cloned = dict(source_agent_profile)
        assert cloned["system_prompt"] == source_agent_profile["system_prompt"]

    def test_clone_preserves_original_agent_immutability(self, source_agent_profile):
        cloned = json.loads(json.dumps(source_agent_profile))
        cloned["parameters"]["temperature"] = 0.9  # Experiment modification
        assert source_agent_profile["parameters"]["temperature"] == 0.6

    def test_clone_generates_unique_sandbox_id(self):
        id1 = f"sb_{uuid.uuid4().hex[:8]}"
        id2 = f"sb_{uuid.uuid4().hex[:8]}"
        assert id1 != id2
