import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { RouterOutlet } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { heroBars3, heroCog6Tooth } from '@ng-icons/heroicons/outline';
import { SidenavService } from '../services/sidenav/sidenav.service';

/**
 * The settings shell.
 *
 * Deliberately thin, like `AdminLayout`. The settings navigation lives in
 * `SettingsNav`, which the app sidenav renders in place of the chat nav on any
 * route under `/settings` (`SETTINGS_CHROME`), so this only gives the active
 * page its padding and width.
 *
 * `max-w-6xl` is a sprawl guard for forms, not the old cap: on a laptop the
 * content area is narrower than that, so the page gets all of it.
 *
 * Below `lg` the sidenav is an overlay, so the bar here carries the opener,
 * and the shell's controls capsule stays out of its way.
 */
@Component({
  selector: 'app-settings',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterOutlet, NgIcon],
  providers: [provideIcons({ heroBars3, heroCog6Tooth })],
  host: { class: 'block' },
  template: `
    <div class="flex min-h-dvh flex-col">
      <!-- Small-screen bar: the only way to the settings nav while the sidenav
           is an overlay. Hidden from lg up, where the sidenav is always on. -->
      <div
        class="sticky top-0 z-10 flex h-14 shrink-0 items-center gap-3 border-b border-gray-200 bg-gray-50/80 px-4 backdrop-blur-sm lg:hidden dark:border-white/10 dark:bg-gray-900/50"
      >
        <button
          type="button"
          (click)="sidenavService.open()"
          class="-ml-2 flex size-11 items-center justify-center rounded-md text-gray-500 transition-colors hover:bg-gray-200 hover:text-gray-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-secondary-500 dark:text-gray-400 dark:hover:bg-white/10 dark:hover:text-white"
          aria-label="Open settings navigation"
        >
          <ng-icon name="heroBars3" class="size-6" aria-hidden="true" />
        </button>
        <div class="flex items-center gap-2">
          <ng-icon name="heroCog6Tooth" class="size-5 text-gray-400 dark:text-gray-500" aria-hidden="true" />
          <h1 class="text-base/7 font-semibold text-gray-900 dark:text-white">Settings</h1>
        </div>
      </div>
      <!-- From lg up the bar is gone; the page still needs its h1. -->
      <h1 class="sr-only max-lg:hidden">Settings</h1>

      <main class="mx-auto w-full min-w-0 max-w-6xl flex-1 px-4 py-8 sm:px-6 lg:px-8 lg:py-10">
        <router-outlet />
      </main>
    </div>
  `,
})
export class SettingsPage {
  protected sidenavService = inject(SidenavService);
}
