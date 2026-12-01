import { ChangeDetectionStrategy, Component, computed, inject, input, output, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { heroArrowUturnLeft, heroHandThumbDown, heroHandThumbUp, heroMagnifyingGlass } from '@ng-icons/heroicons/outline';
import { heroHandThumbDownSolid, heroHandThumbUpSolid } from '@ng-icons/heroicons/solid';
import { ItemFeedback } from '../../services/notifications/notification.model';
import { NotificationsService } from '../../services/notifications/notifications.service';
import { StreamingTextComponent } from '../../session/components/message-list/components/streaming-text.component';
import { ThreadPost } from '../thread.models';
import { postBubbles } from '../thread-timeline';

/** A horizontal drag this far on a touch screen replies to the post. */
const SWIPE_REPLY_PX = 56;

/**
 * One post in a standing thread (chief-of-staff-thread.md §4.5, §5.5): an incoming message from
 * the agent, left-aligned in a neutral fill, with the schedule's label, its item chips, Useful /
 * Not useful (the item's inbox rows), **How I found this** (the run's own conversation) and
 * Reply, which quotes the post's first line into the composer. A brief's parts are one burst of
 * bubbles under one label. A swipe right on a touch screen replies too, like a messages app.
 */
@Component({
  selector: 'app-thread-post',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NgIcon, RouterLink, StreamingTextComponent],
  viewProviders: [
    provideIcons({
      heroArrowUturnLeft,
      heroHandThumbDown,
      heroHandThumbUp,
      heroHandThumbDownSolid,
      heroHandThumbUpSolid,
      heroMagnifyingGlass,
    }),
  ],
  host: { class: 'block' },
  template: `
    <article
      class="group flex max-w-[85%] flex-col items-start gap-1 sm:max-w-[75%]"
      [attr.aria-label]="'Message from ' + (post().label || 'your agent')"
      [attr.id]="'post-' + post().postId"
      [style.transform]="swipeOffset() ? 'translateX(' + swipeOffset() + 'px)' : null"
      (pointerdown)="onPointerDown($event)"
      (pointermove)="onPointerMove($event)"
      (pointerup)="onPointerEnd()"
      (pointercancel)="onPointerCancel()"
    >
      @if (post().label) {
        <span class="pl-3 text-xs/5 font-medium text-gray-600 dark:text-gray-400">{{ post().label }}</span>
      }
      @if (post().kind === 'waiting') {
        <div class="rounded-2xl rounded-bl-md border border-state-warning-300 bg-state-warning-50 px-4 py-2.5 text-sm/6 text-gray-900 dark:border-state-warning-700 dark:bg-state-warning-900/30 dark:text-gray-100">
          <p class="whitespace-pre-wrap">{{ post().text || 'Waiting for you.' }}</p>
          @if (post().runSessionId; as run) {
            <a
              [routerLink]="['/s', run]"
              class="mt-1 inline-block font-medium text-primary-700 underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-primary-300"
            >Review</a>
          }
        </div>
      } @else {
        @for (bubble of bubbles(); track $index; let last = $last) {
          <div
            class="rounded-2xl bg-gray-100 px-4 py-2.5 text-base/6 text-gray-900 dark:bg-gray-800 dark:text-gray-100"
            [class.rounded-bl-md]="last"
          >
            <app-streaming-text [text]="bubble" />
          </div>
        }
      }

      @if (post().items.length > 0 && post().kind !== 'waiting') {
        <ul role="list" class="flex flex-wrap gap-1.5 pl-1" aria-label="What it found">
          @for (item of post().items; track $index) {
            <li class="max-w-full truncate rounded-full border border-gray-200 bg-white px-2.5 py-0.5 text-xs/5 text-gray-700 dark:border-white/10 dark:bg-gray-900 dark:text-gray-300">
              @if (item.urgency === 'now') {
                <span class="mr-1 inline-block size-1.5 rounded-full bg-state-danger-600 align-middle dark:bg-state-danger-400" aria-hidden="true"></span>
                <span class="sr-only">Urgent: </span>
              }
              {{ item.title }}
            </li>
          }
        </ul>
      }

      <div class="flex flex-wrap items-center gap-1 pl-1 text-xs/5 text-gray-600 dark:text-gray-400" role="group" aria-label="Message actions">
        <button
          type="button"
          (click)="replyTo.emit(post())"
          class="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 hover:bg-gray-100 hover:text-gray-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:hover:bg-white/5 dark:hover:text-white"
        >
          <ng-icon name="heroArrowUturnLeft" class="size-3.5" aria-hidden="true" />
          Reply
        </button>
        @if (feedbackIds().length > 0) {
          <button
            type="button"
            [attr.aria-pressed]="feedback() === 'useful'"
            [disabled]="saving()"
            (click)="give('useful')"
            class="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 hover:bg-gray-100 hover:text-gray-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:opacity-60 dark:hover:bg-white/5 dark:hover:text-white"
          >
            <ng-icon [name]="feedback() === 'useful' ? 'heroHandThumbUpSolid' : 'heroHandThumbUp'" class="size-3.5" aria-hidden="true" />
            Useful
          </button>
          <button
            type="button"
            [attr.aria-pressed]="feedback() === 'not_useful'"
            [disabled]="saving()"
            (click)="give('not_useful')"
            class="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 hover:bg-gray-100 hover:text-gray-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:opacity-60 dark:hover:bg-white/5 dark:hover:text-white"
          >
            <ng-icon [name]="feedback() === 'not_useful' ? 'heroHandThumbDownSolid' : 'heroHandThumbDown'" class="size-3.5" aria-hidden="true" />
            Not useful
          </button>
        }
        @if (post().runSessionId && post().kind !== 'waiting') {
          <a
            [routerLink]="['/s', post().runSessionId]"
            class="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 hover:bg-gray-100 hover:text-gray-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:hover:bg-white/5 dark:hover:text-white"
          >
            <ng-icon name="heroMagnifyingGlass" class="size-3.5" aria-hidden="true" />
            How I found this
          </a>
        }
        @if (failed()) {
          <span role="status" class="text-state-danger-700 dark:text-state-danger-400">Couldn't save that. Try again.</span>
        }
      </div>
    </article>
  `,
})
export class ThreadPostComponent {
  private readonly notifications = inject(NotificationsService);

  readonly post = input.required<ThreadPost>();
  /** Reply to this post: the page quotes its first line into the composer. */
  readonly replyTo = output<ThreadPost>();

  protected readonly bubbles = computed(() => postBubbles(this.post()));
  /** The inbox rows Useful / Not useful marks: one per item the run reported. */
  protected readonly feedbackIds = computed(() =>
    this.post().items.map(item => item.notificationId).filter((id): id is string => !!id),
  );

  /** What the user said here, else what the bell's copy of the first row says. */
  private readonly given = signal<{ value: ItemFeedback | null } | null>(null);
  protected readonly feedback = computed<ItemFeedback | null>(() => {
    const given = this.given();
    if (given) return given.value;
    const first = this.feedbackIds()[0];
    return this.notifications.notifications().find(n => n.notificationId === first)?.feedback ?? null;
  });
  protected readonly saving = signal(false);
  protected readonly failed = signal(false);

  /** A second press of the same answer clears it, as in the bell. */
  async give(value: ItemFeedback): Promise<void> {
    const next = this.feedback() === value ? null : value;
    const previous = this.feedback();
    this.saving.set(true);
    this.failed.set(false);
    this.given.set({ value: next });
    const results = await Promise.all(this.feedbackIds().map(id => this.notifications.setFeedbackById(id, next)));
    this.saving.set(false);
    if (results.some(ok => !ok)) {
      this.given.set({ value: previous });
      this.failed.set(true);
    }
  }

  // ── swipe to reply (touch only; Reply is the keyboard and mouse path) ──

  private swipeStart: { x: number; y: number; id: number } | null = null;
  protected readonly swipeOffset = signal(0);

  onPointerDown(event: PointerEvent): void {
    if (event.pointerType !== 'touch') return;
    this.swipeStart = { x: event.clientX, y: event.clientY, id: event.pointerId };
  }

  onPointerMove(event: PointerEvent): void {
    const start = this.swipeStart;
    if (!start || event.pointerId !== start.id) return;
    const dx = event.clientX - start.x;
    const dy = Math.abs(event.clientY - start.y);
    if (dy > Math.abs(dx)) {
      // A scroll, not a swipe.
      this.onPointerCancel();
      return;
    }
    this.swipeOffset.set(Math.max(0, Math.min(dx, SWIPE_REPLY_PX + 16)));
  }

  onPointerEnd(): void {
    const replied = this.swipeStart !== null && this.swipeOffset() >= SWIPE_REPLY_PX;
    this.onPointerCancel();
    if (replied) this.replyTo.emit(this.post());
  }

  onPointerCancel(): void {
    this.swipeStart = null;
    this.swipeOffset.set(0);
  }
}
