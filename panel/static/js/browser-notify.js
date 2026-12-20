// Thin wrapper around the browser Notification API (graceful when unsupported).

export function notificationSupported() {
  return typeof window !== 'undefined' && 'Notification' in window;
}

export function notificationPermission() {
  if (!notificationSupported()) return 'unsupported';
  return Notification.permission; // 'default' | 'granted' | 'denied'
}

export async function requestNotificationPermission() {
  if (!notificationSupported()) return 'unsupported';
  try {
    return await Notification.requestPermission();
  } catch {
    return Notification.permission;
  }
}

export function showBrowserNotification(title, body, { tag = 'boinc-umbrel', url = '/', onClick = null } = {}) {
  if (!notificationSupported() || Notification.permission !== 'granted') return false;
  if (document.visibilityState === 'visible' && document.hasFocus()) {
    // Still show it: users explicitly asked for browser notifications.
  }
  try {
    const notification = new Notification(title, {
      body,
      tag,
      icon: '/static/icon.svg',
      badge: '/static/icon.svg',
      lang: document.documentElement.lang || 'it',
    });
    notification.onclick = () => {
      try {
        window.focus();
        notification.close();
        if (typeof onClick === 'function') onClick();
        else if (url) window.location.hash = url;
      } catch {
        // ignore focus errors
      }
    };
    return true;
  } catch {
    return false;
  }
}
