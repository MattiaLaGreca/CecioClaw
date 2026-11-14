/**
 * Backward compatibility bridge forwarder for CecioClaw Web Station.
 * Delegates all logic to app.js.
 */
import './app.js';

export const initMonitorAppBridge = () => {
  window.addEventListener('keydown', (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'l') {
      // Quick switcher shortcut listener bridged to Web Station app.js
    }
  });
};
