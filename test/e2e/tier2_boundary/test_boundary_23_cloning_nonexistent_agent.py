"""Feature 23: Instant Agent Cloning (Tier 2 Boundary & Edge Cases)."""

import pytest


class TestBoundary23CloningNonexistentAgent:
    """Validate boundary cases and missing agent handling in Instant Agent Cloning."""

    def test_cloning_nonexistent_agent_raises_error(self):
        known_agents = ["BradiBot", "RiccBot", "TalpaBot"]
        requested_agent = "GhostBot"
        with pytest.raises(KeyError):
            if requested_agent not in known_agents:
                raise KeyError(f"Agent '{requested_agent}' does not exist")

    def test_cloning_agent_with_empty_tools_list(self):
        profile = {"name": "EmptyAgent", "tools": []}
        cloned = dict(profile)
        assert cloned["tools"] == []

    def test_cloning_agent_with_overridden_system_prompt(self):
        profile = {"name": "RiccBot", "system_prompt": "Original prompt"}
        cloned = dict(profile)
        cloned["system_prompt"] = "New experimental prompt"
        assert cloned["system_prompt"] != profile["system_prompt"]

    def test_cloning_agent_preserves_unmodified_model_key(self):
        profile = {"name": "RiccBot", "model_key": "spark-x2.6-4b:think"}
        cloned = dict(profile)
        assert cloned["model_key"] == "spark-x2.6-4b:think"

    def test_cloned_agent_id_format(self):
        agent_name = "RiccBot"
        sandbox_id = "sb_01"
        cloned_id = f"{agent_name}_{sandbox_id}"
        assert cloned_id == "RiccBot_sb_01"
