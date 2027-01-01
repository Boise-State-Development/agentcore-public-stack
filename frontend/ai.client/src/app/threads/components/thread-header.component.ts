import { Dialog } from '@angular/cdk/dialog';
import { CdkMenu, CdkMenuItem, CdkMenuTrigger } from '@angular/cdk/menu';
import { ConnectedPosition } from '@angular/cdk/overlay';
import { ChangeDetectionStrategy, Component, ElementRef, computed, inject, input, viewChild } from '@angular/core';
import { RouterLink } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { heroChevronDown, heroClock, heroCog6Tooth, heroDocumentText } from '@ng-icons/heroicons/outline';
import { PersonalAssistantService } from '../../personal-assistant/personal-assistant.service';
import { FEATURES } from '../../services/features';
import { ThreadView } from '../thread.models';
import {
  ThreadNotesDialogComponent,
  ThreadNotesDialogData,
  ThreadNotesDialogResult,
} from './thread-notes-dialog.component';

const ITEM =
  'flex w-full items-center gap-2 px-3 py-2 text-sm/6 text-gray-700 hover:bg-gray-50 focus:bg-gray-50 focus:outline-hidden dark:text-gray-300 dark:hover:bg-gray-700 dark:focus:bg-gray-700';

/**
 * A standing thread's name in the conversation's top bar, like a contact at the top of a messages
 * app (chief-of-staff-thread.md §5.5). It stands in for the conversation's title and its menu:
 * Rename, Share, Pin and Delete act on one day's conversation, not the thread, and stay on that
 * day's row in the sidebar. The name opens what belongs to the thread itself: **Notes** (§7.4),
 * and **Settings** on the user's own assistant's page (personal-assistants.md §8.1) or, for any
 * other thread, the **Schedules** that post to it.
 */
@Component({
  selector: 'app-thread-header',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [CdkMenu, CdkMenuItem, CdkMenuTrigger, NgIcon, RouterLink],
  viewProviders: [provideIcons({ heroChevronDown, heroClock, heroCog6Tooth, heroDocumentText })],
  host: { class: 'flex min-w-0 items-center' },
  template: `
    <button
      #trigger
      type="button"
      [cdkMenuTriggerFor]="threadMenu"
      [cdkMenuPosition]="menuPositions"
      [attr.aria-label]="'Options for ' + name()"
      class="group/thread flex min-w-0 items-center gap-2 rounded-md px-2 py-1 text-gray-900 hover:bg-gray-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-white dark:hover:bg-white/10"
    >
      <span
        class="flex size-7 shrink-0 items-center justify-center rounded-full bg-primary-100 text-xs font-semibold text-primary-800 dark:bg-primary-900/50 dark:text-primary-100"
        aria-hidden="true"
      >{{ initial() }}</span>
      <span class="min-w-0 truncate text-[0.9375rem]/7 font-semibold sm:text-base/7">{{ name() }}</span>
      <ng-icon
        name="heroChevronDown"
        size="13"
        class="shrink-0 text-gray-500 transition-transform duration-150 group-aria-expanded/thread:rotate-180 motion-reduce:transition-none dark:text-gray-400"
        aria-hidden="true"
      />
    </button>

    <ng-template #threadMenu>
      <div
        cdkMenu
        class="min-w-36 rounded-md bg-white py-1 shadow-lg ring-1 ring-black/5 focus:outline-hidden dark:bg-gray-800 dark:ring-white/10"
      >
        <button cdkMenuItem type="button" (cdkMenuItemTriggered)="openNotes()" [class]="item">
          <ng-icon name="heroDocumentText" class="size-4" aria-hidden="true" />
          <span>Notes</span>
        </button>
        @if (isAssistantThread()) {
          <a cdkMenuItem routerLink="/assistant" [class]="item">
            <ng-icon name="heroCog6Tooth" class="size-4" aria-hidden="true" />
            <span>Settings</span>
          </a>
        } @else {
          <a cdkMenuItem routerLink="/schedules" [class]="item">
            <ng-icon name="heroClock" class="size-4" aria-hidden="true" />
            <span>Schedules</span>
          </a>
        }
      </div>
    </ng-template>
  `,
})
export class ThreadHeaderComponent {
  private readonly dialog = inject(Dialog);
  private readonly features = inject(FEATURES);
  private readonly assistant = inject(PersonalAssistantService);

  readonly thread = input.required<ThreadView>();
  protected readonly name = computed(() => this.thread().title?.trim() || 'Thread');
  protected readonly initial = computed(() => this.name().charAt(0).toUpperCase());
  /** This is the thread of the user's own assistant, whose schedules are on its settings page too. */
  protected readonly isAssistantThread = computed(
    () => this.features.personalAssistants && this.assistant.assistant()?.assistantId === this.thread().scope,
  );

  private readonly trigger = viewChild.required<ElementRef<HTMLElement>>('trigger');
  protected readonly item = ITEM;
  protected readonly menuPositions: ConnectedPosition[] = [
    { originX: 'start', originY: 'bottom', overlayX: 'start', overlayY: 'top', offsetY: 4 },
  ];

  protected openNotes(): void {
    this.dialog.open<ThreadNotesDialogResult, ThreadNotesDialogData>(ThreadNotesDialogComponent, {
      data: { scope: this.thread().scope, title: this.name() },
      // The menu item that opened it is gone by the time it closes.
      restoreFocus: this.trigger().nativeElement,
    });
  }
}
