import { NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, OnInit, computed, inject, signal } from '@angular/core';
import { RouterLink, RouterLinkActive } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { heroCog6Tooth, heroSparkles } from '@ng-icons/heroicons/outline';
import { SidenavService } from '../../services/sidenav/sidenav.service';
import { listTime } from '../../threads/thread-timeline';
import { ThreadsService } from '../../threads/threads.service';
import { CREATE_ASSISTANT_PITCH } from '../onboarding';
import { PersonalAssistantService } from '../personal-assistant.service';

const ROW =
  'flex min-w-0 flex-1 items-center gap-2.5 rounded-md px-2 py-1.5 text-gray-700 hover:bg-gray-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-gray-300 dark:hover:bg-white/5 dark:focus-visible:outline-primary-300';

/** The onboarded row: the assistant as a contact, opening its thread once it has one. */
interface AssistantRow {
  name: string;
  emoji: string;
  line: string;
  time: string;
  unread: boolean;
  /** The thread's current day session; `null` while there is no thread, which a click then starts. */
  link: string[] | null;
  queryParams: Record<string, string> | null;
}

/**
 * The sidebar's assistant slot, above the threads (docs/specs/personal-assistants.md §8.1). Three
 * states from the one `GET /assistant`:
 *
 * - nothing offered (or the flag off, or the read failed): nothing is drawn;
 * - offered and not onboarded: **Create a personal assistant** with a line under it, opening the
 *   onboarding;
 * - onboarded: the assistant's own row, opening its thread (starting it if there is none, §8.2),
 *   with a gear to its page.
 *
 * The sidenav renders this only under `features.personalAssistants`. The thread it shows is left
 * out of the Threads list (`ThreadListComponent`), so it is never listed twice.
 */
@Component({
  selector: 'app-assistant-entry',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NgTemplateOutlet, RouterLink, RouterLinkActive, NgIcon],
  viewProviders: [provideIcons({ heroCog6Tooth, heroSparkles })],
  template: `
    @if (row(); as r) {
      <div class="sidenav-body-enter relative mb-3 flex items-center gap-0.5" style="animation-delay: 30ms" data-testid="assistant-row">
        @if (r.link; as link) {
          <a
            [routerLink]="link"
            [queryParams]="r.queryParams"
            routerLinkActive="bg-gray-200 dark:bg-white/5"
            (click)="sidenav.close()"
            [class]="rowClass"
          >
            <ng-container [ngTemplateOutlet]="rowBody" [ngTemplateOutletContext]="{ $implicit: r }" />
          </a>
        } @else {
          <button type="button" [disabled]="opening()" (click)="start()" [class]="rowClass + ' text-left disabled:opacity-60'">
            <ng-container [ngTemplateOutlet]="rowBody" [ngTemplateOutletContext]="{ $implicit: r }" />
          </button>
        }
        <a
          routerLink="/assistant"
          (click)="sidenav.close()"
          [attr.aria-label]="r.name + ' settings'"
          class="flex size-8 shrink-0 items-center justify-center rounded-md text-gray-500 hover:bg-gray-100 hover:text-gray-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-gray-400 dark:hover:bg-white/5 dark:hover:text-white dark:focus-visible:outline-primary-300"
        >
          <ng-icon name="heroCog6Tooth" class="size-4" aria-hidden="true" />
        </a>
      </div>
    } @else if (service.offer()) {
      <a
        routerLink="/assistant/setup"
        (click)="sidenav.close()"
        data-testid="assistant-create"
        class="sidenav-body-enter mb-3 flex items-start gap-2.5 rounded-md border border-dashed border-primary-300 px-2 py-2 text-gray-700 hover:bg-primary-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:border-primary-700 dark:text-gray-300 dark:hover:bg-white/5 dark:focus-visible:outline-primary-300"
        style="animation-delay: 30ms"
      >
        <span
          class="flex size-8 shrink-0 items-center justify-center rounded-full bg-primary-100 text-primary-800 dark:bg-primary-900/50 dark:text-primary-100"
          aria-hidden="true"
        >
          <ng-icon name="heroSparkles" class="size-4" />
        </span>
        <span class="flex min-w-0 flex-1 flex-col">
          <span class="text-sm/5 font-semibold text-gray-900 dark:text-white">Create a personal assistant</span>
          <span class="text-xs/4 text-gray-600 dark:text-gray-400">{{ pitch }}</span>
        </span>
      </a>
    }
    <ng-template #rowBody let-r>
      <span
        class="flex size-8 shrink-0 items-center justify-center rounded-full bg-primary-100 text-sm font-semibold text-primary-800 dark:bg-primary-900/50 dark:text-primary-100"
        aria-hidden="true"
      >
        @if (r.emoji) {
          {{ r.emoji }}
        } @else {
          <ng-icon name="heroSparkles" class="size-4" />
        }
      </span>
      <span class="flex min-w-0 flex-1 flex-col">
        <span class="flex items-baseline gap-2">
          <span class="min-w-0 flex-1 truncate text-sm/5" [class]="r.unread ? 'font-semibold text-gray-900 dark:text-white' : 'font-medium text-gray-900 dark:text-white'">{{ r.name }}</span>
          @if (r.time) {
            <span class="shrink-0 text-[11px]/4 tabular-nums text-gray-500 dark:text-gray-400">{{ r.time }}</span>
          }
        </span>
        <span class="truncate text-xs/4 text-gray-600 dark:text-gray-400">{{ r.line }}</span>
      </span>
      @if (r.unread) {
        <span class="size-2 shrink-0 rounded-full bg-primary-500 dark:bg-primary-400" aria-hidden="true"></span>
        <span class="sr-only">(unread)</span>
      }
    </ng-template>
  `,
})
export class AssistantEntryComponent implements OnInit {
  protected readonly service = inject(PersonalAssistantService);
  protected readonly sidenav = inject(SidenavService);
  private readonly threads = inject(ThreadsService);

  protected readonly pitch = CREATE_ASSISTANT_PITCH;
  protected readonly rowClass = ROW;
  protected readonly opening = signal(false);
  protected readonly failed = signal(false);

  protected readonly row = computed<AssistantRow | null>(() => {
    const assistant = this.service.assistant();
    if (!assistant) return null;
    const listed = this.threads.threads.hasValue();
    const thread = listed ? this.threads.threads.value().find(t => t.scope === assistant.assistantId) : undefined;
    const base = { name: assistant.name || 'Your assistant', emoji: assistant.emoji };
    if (!thread) {
      return {
        ...base,
        line: this.failed() ? 'Couldn’t open the chat. Try again.' : listed ? 'Start chatting' : 'Open your thread',
        time: '',
        unread: false,
        link: null,
        queryParams: null,
      };
    }
    const line = thread.lastLine;
    return {
      ...base,
      line: line ? (line.who === 'user' ? `You: ${line.text}` : line.text) : 'Open your thread',
      time: listTime(line?.at ?? thread.lastPostAt),
      unread: !!thread.unread,
      link: ['/s', thread.currentSessionId],
      queryParams: { assistantId: thread.scope },
    };
  });

  protected async start(): Promise<void> {
    this.opening.set(true);
    this.failed.set(false);
    try {
      await this.service.openThread();
      this.sidenav.close();
    } catch {
      this.failed.set(true);
    } finally {
      this.opening.set(false);
    }
  }

  ngOnInit(): void {
    void this.service.ensureLoaded();
  }
}
