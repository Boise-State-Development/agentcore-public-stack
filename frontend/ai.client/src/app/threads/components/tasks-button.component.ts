import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { heroListBullet } from '@ng-icons/heroicons/outline';
import { TasksService } from '../tasks.service';

/** Opens the Tasks panel from the right of a thread's top bar, while it is closed (§9.11). */
@Component({
  selector: 'app-tasks-button',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NgIcon],
  viewProviders: [provideIcons({ heroListBullet })],
  host: { class: 'contents' },
  template: `
    @if (tasks.isAvailable && !tasks.isOpen()) {
      <button
        type="button"
        id="tasks-panel-open"
        (click)="tasks.open()"
        class="inline-flex shrink-0 items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-sm/6 font-medium text-gray-700 hover:bg-gray-100 hover:text-gray-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-gray-300 dark:hover:bg-white/10 dark:hover:text-white"
      >
        <ng-icon name="heroListBullet" class="size-5" aria-hidden="true" />
        <span class="max-sm:sr-only">Tasks</span>
      </button>
    }
  `,
})
export class TasksButtonComponent {
  protected readonly tasks = inject(TasksService);
}
