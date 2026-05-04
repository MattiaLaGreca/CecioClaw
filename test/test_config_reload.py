"""Tests for dynamic config reload functionality."""

import pytest
import time
import yaml
from pathlib import Path
from core.config import ConfigManager


class TestConfigReload:
    """Test config reload and file watching."""
    
    def test_file_hash_calculation(self, tmp_path):
        """Verify file hash is calculated correctly."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text("key: value", encoding='utf-8')
        
        cfg = ConfigManager(config_file)
        hash1 = cfg._file_hash
        
        # Same file should have same hash
        assert hash1 is not None
        assert cfg._get_file_hash() == hash1
    
    def test_file_change_detection(self, tmp_path):
        """Verify changes are detected correctly."""
        config_file = tmp_path / "config.yaml"
        content = {
            'default_agent': 'BradiBot',
            'provider': 'lm_studio',
            'model': 'test'
        }
        config_file.write_text(yaml.dump(content), encoding='utf-8')
        
        cfg = ConfigManager(config_file)
        
        # No changes initially
        assert not cfg._file_has_changed()
        
        # Modify file
        content['model'] = 'updated'
        config_file.write_text(yaml.dump(content), encoding='utf-8')
        
        # Change should be detected
        assert cfg._file_has_changed()
    
    def test_reload_valid_config(self, valid_config):
        """Test reloading valid config."""
        config_file = valid_config
        
        cfg = ConfigManager(config_file)
        initial_data = cfg.data.copy()
        initial_model = cfg.data.get('global', {}).get('default_model')
        
        # Modify config by updating model
        with open(config_file, 'r', encoding='utf-8') as f:
            content = yaml.safe_load(f)
        
        # Change something that won't break schema validation
        new_model = 'lm_studio/modified_model_' + str(time.time())[-4:]
        content['global']['default_model'] = new_model
        
        with open(config_file, 'w', encoding='utf-8') as f:
            yaml.dump(content, f, allow_unicode=True, default_flow_style=False)
        
        # Reload should succeed
        assert cfg.reload() is True
        assert cfg.data.get('global', {}).get('default_model') == new_model
        assert cfg.data.get('global', {}).get('default_model') != initial_model
    
    def test_reload_invalid_config_reverts(self, valid_config):
        """Test that invalid config is reverted."""
        config_file = valid_config
        import yaml
        
        cfg = ConfigManager(config_file)
        original_data = cfg.data.copy()
        
        # Write invalid YAML
        config_file.write_text("invalid: [unclosed", encoding='utf-8')
        
        # Reload should fail but revert to original
        assert cfg.reload() is False
        # Data should remain unchanged
        assert cfg.data == original_data
    
    def test_reload_callbacks(self, valid_config):
        """Test callback triggering on reload."""
        config_file = valid_config
        
        cfg = ConfigManager(config_file)
        
        # Register callback
        callback_data = {'called': False, 'data': None}
        
        def callback(new_data):
            callback_data['called'] = True
            callback_data['data'] = new_data
        
        cfg.on_reload(callback)
        
        # Modify config and reload
        with open(config_file, 'r', encoding='utf-8') as f:
            content = yaml.safe_load(f)
        
        content['global']['default_model'] = 'lm_studio/newmodel'
        
        with open(config_file, 'w', encoding='utf-8') as f:
            yaml.dump(content, f, allow_unicode=True, default_flow_style=False)
        
        cfg.reload()
        
        # Verify callback was triggered
        assert callback_data['called'] is True
        assert callback_data['data'].get('global', {}).get('default_model') == 'lm_studio/newmodel'
    
    def test_multiple_callbacks(self, valid_config):
        """Test multiple callbacks are all triggered."""
        config_file = valid_config
        
        cfg = ConfigManager(config_file)
        
        # Register multiple callbacks
        calls = []
        
        def callback1(data):
            calls.append('callback1')
        
        def callback2(data):
            calls.append('callback2')
        
        cfg.on_reload(callback1)
        cfg.on_reload(callback2)
        
        # Modify and reload
        with open(config_file, 'r', encoding='utf-8') as f:
            content = yaml.safe_load(f)
        
        content['global']['default_model'] = 'lm_studio/newmodel'
        
        with open(config_file, 'w', encoding='utf-8') as f:
            yaml.dump(content, f, allow_unicode=True, default_flow_style=False)
        
        cfg.reload()
        
        # Both callbacks should be triggered
        assert 'callback1' in calls
        assert 'callback2' in calls
    
    def test_watch_start_stop(self, tmp_path):
        """Test starting and stopping file watch."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text("default_agent: test", encoding='utf-8')
        
        cfg = ConfigManager(config_file)
        
        # Initially not watching
        assert cfg._watching is False
        
        # Start watching
        cfg.start_watching(poll_interval=1)
        assert cfg._watching is True
        assert cfg._watch_thread is not None
        
        # Stop watching
        cfg.stop_watching()
        assert cfg._watching is False
    
    def test_no_reload_if_no_changes(self, tmp_path):
        """Test that reload returns False if no changes."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text("key: value", encoding='utf-8')
        
        cfg = ConfigManager(config_file)
        
        # First reload should return False (no changes since load)
        assert cfg.reload() is False
    
    def test_duplicate_callback_registration(self, tmp_path):
        """Test that same callback isn't registered twice."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text("key: value", encoding='utf-8')
        
        cfg = ConfigManager(config_file)
        
        def my_callback(data):
            pass
        
        cfg.on_reload(my_callback)
        cfg.on_reload(my_callback)  # Register again
        
        # Should only have one instance
        assert cfg._reload_callbacks.count(my_callback) == 1
