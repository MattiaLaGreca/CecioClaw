# Dynamic Config Reload

## Overview

CecioClaw now supports **dynamic configuration reloading** - the application automatically detects changes to `config.yaml` and reloads the configuration without restarting.

## Features

### ✅ Automatic File Monitoring

- **Polling-based**: Checks file every 2 seconds (configurable)
- **Efficient**: Uses SHA256 hash comparison to detect actual changes
- **Thread-safe**: Runs in background daemon thread

### ✅ Smart Reloading

- Only reloads when file actually changes
- Validates new config before applying
- Reverts to previous config if validation fails
- Updates engine and components automatically

### ✅ Event-Based Notifications

- Components can register callbacks to be notified of config changes
- Callbacks receive the new config data
- Errors in callbacks are caught and logged

## How It Works

### 1. **File Watching (Background)**

```python
config.start_watching(poll_interval=2)  # Check every 2 seconds
```

- Runs in a daemon thread
- Periodically calculates file hash
- Detects changes efficiently

### 2. **Reload on Change**

When file changes are detected:

1. Load new YAML from file
2. Validate against schema
3. Normalize configuration
4. Update internal state
5. Trigger registered callbacks
6. Log the reload

### 3. **Callback System**

```python
def on_config_change(new_config_data):
    print(f"Config changed! New data: {new_config_data}")

config.on_reload(on_config_change)
```

Components can subscribe to changes:

- Engine updates when config changes
- New agents are loaded
- Model config is refreshed
- API keys can be updated

## Usage in main.py

The main application automatically:

1. Starts config watching after initialization
2. Registers engine reload callback
3. Stops watching on shutdown

```python
# Start watching (runs in background)
config.start_watching(poll_interval=2)

# Register reload callback
def on_config_reload(new_config_data):
    # Re-initialize engine with new config
    ...

config.on_reload(on_config_reload)
```

## Manual Control

### Check for Changes (Manual Poll)

```python
if config.reload():  # Returns True if reloaded
    print("Config was reloaded!")
else:
    print("No changes detected")
```

### Stop Watching

```python
config.stop_watching()
```

### Check Watch Status

```python
if config._watching:
    print("Config file watching is active")
```

## Configuration Changes Supported

### ✅ Can be changed dynamically

- Agent configuration
- Model definitions and API keys
- Provider settings
- Log levels
- Feature flags

### ⚠️ Limitations

- Some changes may require application restart
- Callbacks must handle changes gracefully
- Invalid config will revert to previous state

## Example: Changing Agent at Runtime

**Before (old workflow):**

```log
Edit config.yaml
Restart application
```

**After (new workflow):**

```log
Edit config.yaml
Application auto-reloads in 2 seconds
Callbacks trigger to update engine
No restart needed!
```

## Monitoring

Check the logs to see reload activity:

```log
2025-05-02 14:23:15 [INFO] Config file changed, reloading from /path/config.yaml
2025-05-02 14:23:15 [INFO] Config reloaded and validated successfully
2025-05-02 14:23:15 [INFO] Reloading engine due to config changes...
2025-05-02 14:23:15 [INFO] Engine reloaded successfully
```

## Error Handling

If config becomes invalid:

```log
2025-05-02 14:24:30 [ERROR] Failed to reload config: Invalid schema
2025-05-02 14:24:30 [WARNING] Keeping previous config state
```

- Previous valid config is retained
- Application continues operating
- File is still monitored for next change

## Performance

- **Polling overhead**: Minimal (file hash check every 2 seconds)
- **Memory**: ~1KB for file hash + callback list
- **CPU**: Negligible (brief hash calculation)
- **Thread**: Daemon thread, won't block shutdown

## Advanced: Custom Reload Interval

```python
config = ConfigManager(CONFIG_PATH)
config.validate()

# Custom polling interval (5 seconds)
config.start_watching(poll_interval=5)
```

## Advanced: Programmatic Reload

```python
# Force reload regardless of changes
config.reload()

# Check if file has changed (without reloading)
if config._file_has_changed():
    print("File has changes waiting to be loaded")
```

## Disabling Auto-Reload

If you want to disable auto-reload (e.g., for production):

```python
# Simply don't call start_watching()
# config.start_watching(poll_interval=2)  # Comment this line
```

Or stop it at any time:

```python
config.stop_watching()
```

## Thread Safety

All file watching operations are thread-safe:

- Uses `threading.RLock()` for internal consistency
- Safe to call reload() from any thread
- Callbacks are executed in watcher thread

## Future Enhancements

Possible improvements:

- [ ] File system watcher (FSEvents/inotify) for real-time updates
- [ ] Selective reload (only reload changed sections)
- [ ] Config diff reporting
- [ ] Rollback functionality
- [ ] Backup versioning for config history

---

**See also**: [Config Architecture](./config/README.md), [Development Guide](./DEVELOPMENT_GUIDE.md)
