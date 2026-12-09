import { inject } from '@angular/core';
import { Routes } from '@angular/router';
import { FEATURES } from '../services/features';

/**
 * Notification preferences serve the bell (proactive runs) and the phone (push), so the page
 * exists while either is on (proactive-trust §6, push-notifications P.3).
 */
export const notificationSettingsEnabled = (): boolean => {
  const features = inject(FEATURES);
  return features.proactiveRuns || features.pushNotifications;
};

export const settingsRoutes: Routes = [
  {
    path: '',
    redirectTo: 'profile',
    pathMatch: 'full',
  },
  {
    path: 'profile',
    loadComponent: () =>
      import('./pages/profile/profile-settings.page').then(m => m.ProfileSettingsPage),
  },
  {
    path: 'appearance',
    loadComponent: () =>
      import('./pages/appearance/appearance-settings.page').then(m => m.AppearanceSettingsPage),
  },
  {
    path: 'chat',
    loadComponent: () =>
      import('./pages/chat-preferences/chat-preferences-settings.page').then(m => m.ChatPreferencesSettingsPage),
  },
  {
    path: 'notifications',
    canMatch: [notificationSettingsEnabled],
    loadComponent: () =>
      import('./pages/notifications/notification-settings.page').then(m => m.NotificationSettingsPage),
  },
  {
    // The assistant's settings moved to its own page (docs/specs/personal-assistants.md §8.1);
    // the old path redirects so links and bookmarks still land. No `canMatch` here: Angular
    // refuses one beside `redirectTo` (NG04014), and `/assistant` carries the flag itself, so
    // with personal assistants off this ends at Not found like any other unknown path.
    path: 'assistant',
    redirectTo: '/assistant',
    pathMatch: 'full',
  },
  {
    path: 'api-keys',
    loadComponent: () =>
      import('./pages/api-keys/api-keys.page').then(m => m.ApiKeysPage),
  },
  {
    path: 'usage',
    loadComponent: () =>
      import('./pages/usage/usage-settings.page').then(m => m.UsageSettingsPage),
  },
];
