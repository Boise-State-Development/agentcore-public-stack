import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { RouterLink, RouterLinkActive } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  heroArrowLeft,
  heroBell,
  heroChartBar,
  heroChatBubbleLeftRight,
  heroKey,
  heroPaintBrush,
  heroUser,
} from '@ng-icons/heroicons/outline';
import { FEATURES } from '../services/features';
import { SidenavService } from '../services/sidenav/sidenav.service';

export interface SettingsNavItem {
  label: string;
  icon: string;
  route: string;
}

const ACTIVE_CLASSES = 'bg-gray-200/80 text-gray-900 dark:bg-white/10 dark:text-white';

/**
 * The settings navigation, rendered as the *body of the app sidenav* (see
 * `SETTINGS_CHROME`), the way `AdminNav` is for the admin console.
 *
 * It used to be a column inside `SettingsPage`, so every settings page sat
 * between two navigations: the chat sidenav, listing conversations, and this
 * one. The sidenav keeps its frame (logo, collapse control, user menu), and
 * "Back to Chat" at the top is the way out.
 */
@Component({
  selector: 'app-settings-nav',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, RouterLinkActive, NgIcon],
  providers: [
    provideIcons({
      heroArrowLeft,
      heroBell,
      heroChartBar,
      heroChatBubbleLeftRight,
      heroKey,
      heroPaintBrush,
      heroUser,
    }),
  ],
  host: { class: 'flex min-h-0 flex-1 flex-col' },
  template: `
    <div class="sidenav-body-enter shrink-0 px-3 pb-2">
      <a
        routerLink="/"
        (click)="sidenavService.close()"
        class="group flex w-full cursor-pointer items-center gap-3 rounded-md px-2 py-1.5 text-left transition-colors hover:bg-gray-200/60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-secondary-500 dark:hover:bg-white/5"
      >
        <div class="flex size-7 shrink-0 items-center justify-center text-gray-500 dark:text-gray-400">
          <ng-icon name="heroArrowLeft" class="size-5" aria-hidden="true" />
        </div>
        <span class="text-sm font-medium text-gray-700 dark:text-gray-300">Back to Chat</span>
      </a>
    </div>

    <nav class="flex-1 overflow-y-auto px-3 pb-4" aria-label="Settings navigation">
      <div class="sidenav-body-enter" [style.animation-delay.ms]="60">
        <h2 class="px-2 text-xs/5 font-semibold uppercase tracking-wide text-gray-500 dark:text-gray-400">
          Settings
        </h2>
        <ul role="list" class="mt-1 flex flex-col gap-0.5">
          @for (item of items; track item.route) {
            <li>
              <a
                [routerLink]="item.route"
                [routerLinkActive]="activeClasses"
                ariaCurrentWhenActive="page"
                (click)="sidenavService.close()"
                class="group flex items-center gap-3 rounded-md px-2 py-1.5 text-sm font-medium text-gray-700 transition-colors hover:bg-gray-200/60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-secondary-500 dark:text-gray-300 dark:hover:bg-white/5"
              >
                <div class="flex size-7 shrink-0 items-center justify-center text-gray-500 dark:text-gray-400">
                  <ng-icon [name]="item.icon" class="size-5" aria-hidden="true" />
                </div>
                <span class="min-w-0 flex-1 truncate">{{ item.label }}</span>
              </a>
            </li>
          }
        </ul>
      </div>
    </nav>
  `,
})
export class SettingsNav {
  private features = inject(FEATURES);
  protected sidenavService = inject(SidenavService);
  protected readonly activeClasses = ACTIVE_CLASSES;

  /** Notifications serve the bell and the phone, so the entry shows while either is on. */
  readonly items: SettingsNavItem[] = [
    { label: 'Profile', icon: 'heroUser', route: '/settings/profile' },
    { label: 'Appearance', icon: 'heroPaintBrush', route: '/settings/appearance' },
    { label: 'Chat', icon: 'heroChatBubbleLeftRight', route: '/settings/chat' },
    ...(this.features.proactiveRuns || this.features.pushNotifications
      ? [{ label: 'Notifications', icon: 'heroBell', route: '/settings/notifications' }]
      : []),
    { label: 'API Keys', icon: 'heroKey', route: '/settings/api-keys' },
    { label: 'Usage', icon: 'heroChartBar', route: '/settings/usage' },
  ];
}
