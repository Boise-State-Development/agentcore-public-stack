import { ChangeDetectionStrategy, Component, computed, effect, inject, input, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { heroArrowRight } from '@ng-icons/heroicons/outline';
import { ThreadView } from '../thread.models';
import { ThreadsService } from '../threads.service';

/**
 * The way forward from an earlier day of a standing thread (chief-of-staff-thread.md §5.5), above
 * the composer. A post can start the thread's new day while an older one is on screen, and it is
 * never shown here. The page is not moved by itself: a draft, or a task open beside the thread,
 * belongs to what is on screen.
 */
@Component({
  selector: 'app-thread-newer-day',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NgIcon, RouterLink],
  viewProviders: [provideIcons({ heroArrowRight })],
  host: { '(window:focus)': 'threads.refresh()' },
  template: `
    <div role="status">
      @if (newer(); as day) {
        <div class="flex justify-center pb-2">
          <a
            [routerLink]="['/s', day.currentSessionId]"
            queryParamsHandling="preserve"
            class="inline-flex items-center gap-1.5 rounded-full bg-white px-3 py-1.5 text-sm/6 font-medium text-primary-700 shadow-sm outline -outline-offset-1 outline-gray-300 hover:bg-gray-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:bg-slate-800 dark:text-primary-300 dark:outline-white/10 dark:hover:bg-slate-700"
          >
            {{ day.unread ? 'New messages in the latest day' : 'Go to the latest day' }}
            <ng-icon name="heroArrowRight" size="16" aria-hidden="true" />
          </a>
        </div>
      }
    </div>
  `,
})
export class ThreadNewerDayComponent {
  readonly thread = input.required<ThreadView>();
  readonly sessionId = input.required<string | null>();

  protected readonly threads = inject(ThreadsService);

  protected readonly newer = computed(() => {
    const { scope, previousSessionId } = this.thread();
    const listed = this.threads.threads.hasValue() ? this.threads.threads.value().find(t => t.scope === scope) : undefined;
    if (!listed || listed.currentSessionId === this.sessionId()) return null;
    // A list read before this day began still names the day before it.
    return listed.currentSessionId === previousSessionId ? null : listed;
  });

  constructor() {
    // A day the list doesn't know as the current one: the list may be the older of the two.
    effect(() => {
      const id = this.sessionId();
      untracked(() => {
        if (id && !this.threads.threadForSession(id)) this.threads.refresh();
      });
    });
  }
}
