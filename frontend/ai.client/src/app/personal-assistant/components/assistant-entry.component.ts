import { ChangeDetectionStrategy, Component, OnInit, inject } from '@angular/core';
import { RouterLink } from '@angular/router';
import { SidenavService } from '../../services/sidenav/sidenav.service';
import { PersonalAssistantService } from '../personal-assistant.service';

/**
 * The sidebar's way in to a personal assistant (docs/specs/personal-assistants.md §8): while the user
 * is offered one and has none, a "Set up your assistant" row above the threads. Once set up, the
 * assistant lives in its thread (listed under Threads) and Settings → Assistant, so the row goes.
 * The sidenav renders this only under `features.personalAssistants`; a deployment with no blueprint
 * sees nothing (§10).
 */
@Component({
  selector: 'app-assistant-entry',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink],
  template: `
    @if (service.offer(); as offer) {
      <a
        routerLink="/assistant/setup"
        (click)="sidenav.close()"
        class="sidenav-body-enter mb-3 flex items-center gap-2.5 rounded-md px-2 py-1.5 text-gray-700 hover:bg-gray-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-gray-300 dark:hover:bg-white/5 dark:focus-visible:outline-primary-300"
        style="animation-delay: 30ms"
      >
        <span
          class="flex size-8 shrink-0 items-center justify-center rounded-full bg-primary-100 text-sm font-semibold text-primary-800 dark:bg-primary-900/50 dark:text-primary-100"
          aria-hidden="true"
          >{{ offer.emoji || '✦' }}</span
        >
        <span class="flex min-w-0 flex-1 flex-col">
          <span class="truncate text-sm/5 font-semibold text-gray-900 dark:text-white">Set up your assistant</span>
          <span class="truncate text-xs/4 text-gray-600 dark:text-gray-400">{{ offer.name }}</span>
        </span>
      </a>
    }
  `,
})
export class AssistantEntryComponent implements OnInit {
  protected readonly service = inject(PersonalAssistantService);
  protected readonly sidenav = inject(SidenavService);

  ngOnInit(): void {
    void this.service.ensureLoaded();
  }
}
