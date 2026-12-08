import { Dialog } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { heroCog6Tooth, heroDocumentText } from '@ng-icons/heroicons/outline';
import { PersonalAssistantService } from '../../personal-assistant/personal-assistant.service';
import { FEATURES } from '../../services/features';
import { ThreadView } from '../thread.models';
import {
  ThreadNotesDialogComponent,
  ThreadNotesDialogData,
  ThreadNotesDialogResult,
} from './thread-notes-dialog.component';

/**
 * A standing thread's name in the conversation's top bar, like a contact at the top of a messages
 * app (chief-of-staff-thread.md §5.5), with **Notes** (§7.4). The thread of the user's personal
 * assistant also links to the assistant's page, where its settings live (personal-assistants.md
 * §8.1).
 */
@Component({
  selector: 'app-thread-header',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NgIcon, RouterLink],
  viewProviders: [provideIcons({ heroCog6Tooth, heroDocumentText })],
  host: { class: 'flex min-w-0 items-center gap-2' },
  template: `
    <span
      class="flex size-7 shrink-0 items-center justify-center rounded-full bg-primary-100 text-xs font-semibold text-primary-800 dark:bg-primary-900/50 dark:text-primary-100"
      aria-hidden="true"
    >{{ initial() }}</span>
    <span class="min-w-0 truncate text-sm/6 font-medium text-gray-900 dark:text-white">{{ thread().title || 'Thread' }}</span>
    <button
      type="button"
      (click)="openNotes()"
      class="inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-1 text-xs/5 font-medium text-gray-600 hover:bg-gray-100 hover:text-gray-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-gray-300 dark:hover:bg-white/5 dark:hover:text-white"
    >
      <ng-icon name="heroDocumentText" class="size-4" aria-hidden="true" />
      Notes
    </button>
    @if (isAssistantThread()) {
      <a
        routerLink="/assistant"
        class="inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-1 text-xs/5 font-medium text-gray-600 hover:bg-gray-100 hover:text-gray-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-gray-300 dark:hover:bg-white/5 dark:hover:text-white"
      >
        <ng-icon name="heroCog6Tooth" class="size-4" aria-hidden="true" />
        Settings
      </a>
    }
  `,
})
export class ThreadHeaderComponent {
  private readonly dialog = inject(Dialog);
  private readonly features = inject(FEATURES);
  private readonly assistant = inject(PersonalAssistantService);

  readonly thread = input.required<ThreadView>();
  protected readonly initial = computed(() => (this.thread().title || 'T').trim().charAt(0).toUpperCase() || 'T');
  /** This is the thread of the user's own assistant, so its settings are one click away. */
  protected readonly isAssistantThread = computed(
    () => this.features.personalAssistants && this.assistant.assistant()?.assistantId === this.thread().scope,
  );

  openNotes(): void {
    const { scope, title } = this.thread();
    this.dialog.open<ThreadNotesDialogResult, ThreadNotesDialogData>(ThreadNotesDialogComponent, {
      data: { scope, title: title || 'Thread' },
    });
  }
}
