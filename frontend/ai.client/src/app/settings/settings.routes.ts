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
    // Personal assistants (docs/specs/personal-assistants.md §8): the user's own assistant settings.
    path: 'assistant',
    canMatch: [() => inject(FEATURES).personalAssistants],
    loadComponent: () =>
      import('./pages/assistant/assistant-settings.page').then(m => m.AssistantSettingsPage),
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
