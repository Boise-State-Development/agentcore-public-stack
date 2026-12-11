import { ChangeDetectionStrategy, Component, OnInit, computed, inject } from '@angular/core';
import { RouterLink, RouterLinkActive } from '@angular/router';
import { PersonalAssistantService } from '../../personal-assistant/personal-assistant.service';
import { FEATURES } from '../../services/features';
import { SidenavService } from '../../services/sidenav/sidenav.service';
import { DEFAULT_THREAD_SCOPE, ThreadSummary } from '../thread.models';
import { listTime } from '../thread-timeline';
import { ThreadsService } from '../threads.service';

/** What one row of the list shows. */
interface ThreadRow {
  thread: ThreadSummary;
  initial: string;
  preview: string;
  time: string;
  queryParams: Record<string, string> | null;
}

/**
 * The user's standing threads, above the conversation list (chief-of-staff-thread.md §5.1, §5.5):
 * each like a row of a messages app, with the thread's name, its newest line, the time and the
 * unread dot. Opening one goes to its current day session. Shown only under
 * `features.standingThreads` (the sidenav decides) and only once there is a thread.
 *
 * The user's personal assistant's thread is left out: the sidebar's assistant slot above already
 * shows it, with its settings (personal-assistants.md §8.1). If the assistant can't be read, its
 * thread stays here.
 */
@Component({
  selector: 'app-thread-list',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, RouterLinkActive],
  template: `
    @if (rows().length > 0) {
      <section class="sidenav-body-enter mb-3" style="animation-delay: 40ms" aria-labelledby="thread-list-heading">
        <h3 id="thread-list-heading" class="px-2 pb-0.5 text-[11px]/5 font-medium text-gray-600 dark:text-gray-300">Threads</h3>
        <ul role="list" class="flex flex-col gap-y-0.5">
          @for (row of rows(); track row.thread.scope) {
            <li class="relative">
              <a
                [routerLink]="['/s', row.thread.currentSessionId]"
                [queryParams]="row.queryParams"
                routerLinkActive="bg-gray-200 dark:bg-white/5"
                (click)="sidenav.close()"
                class="flex items-center gap-2.5 rounded-md px-2 py-1.5 pr-6 text-gray-700 hover:bg-gray-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-gray-300 dark:hover:bg-white/5 dark:focus-visible:outline-primary-300"
              >
                <span
                  class="flex size-8 shrink-0 items-center justify-center rounded-full bg-primary-100 text-sm font-semibold text-primary-800 dark:bg-primary-900/50 dark:text-primary-100"
                  aria-hidden="true"
                >{{ row.initial }}</span>
                <span class="flex min-w-0 flex-1 flex-col">
                  <span class="flex items-baseline gap-2">
                    <span class="min-w-0 flex-1 truncate text-sm/5" [class]="row.thread.unread ? 'font-semibold text-gray-900 dark:text-white' : ''">{{ row.thread.title || 'Thread' }}</span>
                    @if (row.time) {
                      <span class="shrink-0 text-[11px]/4 tabular-nums text-gray-500 dark:text-gray-400">{{ row.time }}</span>
                    }
                  </span>
                  @if (row.preview) {
                    <span class="truncate text-xs/4 text-gray-600 dark:text-gray-400">{{ row.preview }}</span>
                  }
                </span>
                @if (row.thread.unread) {
                  <span class="sr-only">(unread)</span>
                }
              </a>
              @if (row.thread.unread) {
                <span
                  class="pointer-events-none absolute right-2 top-1/2 size-2 -translate-y-1/2 rounded-full bg-primary-500 dark:bg-primary-400"
                  aria-hidden="true"
                ></span>
              }
            </li>
          }
        </ul>
      </section>
    }
  `,
})
export class ThreadListComponent implements OnInit {
  private readonly threadsService = inject(ThreadsService);
  protected readonly sidenav = inject(SidenavService);
  private readonly features = inject(FEATURES);
  private readonly assistant = inject(PersonalAssistantService);

  protected readonly rows = computed<ThreadRow[]>(() => {
    const all = this.threadsService.threads.hasValue() ? this.threadsService.threads.value() : [];
    const own = this.features.personalAssistants ? this.assistant.assistant()?.assistantId : undefined;
    const list = own ? all.filter(thread => thread.scope !== own) : all;
    return list.map(thread => {
      const line = thread.lastLine;
      return {
        thread,
        initial: (thread.title || 'T').trim().charAt(0).toUpperCase() || 'T',
        preview: line ? (line.who === 'user' ? `You: ${line.text}` : line.text) : '',
        time: listTime(line?.at ?? thread.lastPostAt),
        queryParams: thread.scope && thread.scope !== DEFAULT_THREAD_SCOPE ? { assistantId: thread.scope } : null,
      };
    });
  });

  ngOnInit(): void {
    this.threadsService.openList();
  }
}
