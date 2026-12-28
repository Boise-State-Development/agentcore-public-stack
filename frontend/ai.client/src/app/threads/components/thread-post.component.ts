import { ChangeDetectionStrategy, Component, computed, inject, input, output, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  heroArrowUturnLeft,
  heroChevronRight,
  heroHandThumbDown,
  heroHandThumbUp,
  heroMagnifyingGlass,
} from '@ng-icons/heroicons/outline';
import { heroHandThumbDownSolid, heroHandThumbUpSolid } from '@ng-icons/heroicons/solid';
import { ItemFeedback } from '../../services/notifications/notification.model';
import { NotificationsService } from '../../services/notifications/notifications.service';
import { StreamingTextComponent } from '../../session/components/message-list/components/streaming-text.component';
import { TasksService } from '../tasks.service';
import { ThreadPost, isTaskUpdatePost } from '../thread.models';
import { postBubbles } from '../thread-timeline';

/** A horizontal drag this far on a touch screen replies to the post. */
const SWIPE_REPLY_PX = 56;

/**
 * One post in a standing thread (chief-of-staff-thread.md §4.5, §5.5): an incoming message from
 * the agent, left-aligned in a neutral fill, with the schedule's label, its item chips, Useful /
 * Not useful (the item's inbox rows), **How I found this** (the run's own conversation) and
 * Reply, which quotes the post's first line into the composer. A brief's parts are one burst of
 * bubbles under one label. A swipe right on a touch screen replies too, like a messages app.
 *
 * A task's own messages (`task_started`, `task_result`, §9.5) read as replies to the task: a
 * one-line reference to it above the bubble (the card's title, opening the task in the panel)
 * in place of the label, and **Open task** where a finding has How I found this. A started
 * message takes no Useful / Not useful: there is nothing in it to rate.
 *
 * A run waiting on the user is the same neutral bubble, marked by a dot beside its label and a
 * **Review** button under it: the button is what stands out, not a tinted card.
 */
@Component({
  selector: 'app-thread-post',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NgIcon, RouterLink, StreamingTextComponent],
  viewProviders: [
    provideIcons({
      heroArrowUturnLeft,
      heroChevronRight,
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
      [attr.aria-label]="ariaLabel()"
      [attr.id]="'post-' + post().postId"
      [style.transform]="swipeOffset() ? 'translateX(' + swipeOffset() + 'px)' : null"
      (pointerdown)="onPointerDown($event)"
      (pointermove)="onPointerMove($event)"
      (pointerup)="onPointerEnd()"
      (pointercancel)="onPointerCancel()"
    >
      @if (taskUpdate()) {
        @if (post().runSessionId; as run) {
          <button
            type="button"
            data-task-reference
            (click)="openTask(run)"
            [attr.aria-label]="'About the task: ' + taskTitle()"
            class="flex max-w-full items-center gap-1 rounded-md pl-3 text-xs/5 font-medium text-gray-600 underline-offset-2 hover:text-gray-900 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-gray-400 dark:hover:text-white"
          >
            <ng-icon name="heroArrowUturnLeft" class="size-3.5 shrink-0" aria-hidden="true" />
            <span class="min-w-0 truncate">{{ taskTitle() }}</span>
          </button>
        } @else {
          <p data-task-reference class="flex max-w-full items-center gap-1 pl-3 text-xs/5 font-medium text-gray-600 dark:text-gray-400">
            <ng-icon name="heroArrowUturnLeft" class="size-3.5 shrink-0" aria-hidden="true" />
            <span class="sr-only">About the task: </span>
            <span class="min-w-0 truncate">{{ taskTitle() }}</span>
          </p>
        }
      } @else if (post().kind === 'waiting') {
        <span class="flex max-w-full items-center gap-1.5 pl-3 text-xs/5 font-medium text-gray-600 dark:text-gray-400">
          <span data-waiting-dot class="size-2 shrink-0 rounded-full bg-state-warning-500 dark:bg-state-warning-400" aria-hidden="true"></span>
          <span class="min-w-0 truncate">{{ post().label || 'Waiting for you' }}</span>
        </span>
      } @else if (post().label) {
        <span class="pl-3 text-xs/5 font-medium text-gray-600 dark:text-gray-400">{{ post().label }}</span>
      }
      @for (bubble of bubbles(); track $index; let last = $last) {
        <div
          class="rounded-2xl bg-gray-100 px-4 py-2.5 text-base/6 text-gray-900 dark:bg-gray-800 dark:text-gray-100"
          [class.rounded-bl-md]="last"
        >
          <app-streaming-text class="[&_p+p]:mt-3" [text]="bubble" />
        </div>
      }
      @if (post().kind === 'waiting' && post().runSessionId) {
        <a
          [routerLink]="['/s', post().runSessionId]"
          class="my-1 inline-flex rounded-full border border-gray-300 px-4 py-1 text-sm/6 font-semibold text-primary-accessible hover:bg-gray-100 dark:border-white/20 dark:text-primary-300 dark:hover:bg-white/5 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500"
        >Review</a>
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
        @if (taskUpdate() && post().runSessionId; as run) {
          <button
            type="button"
            (click)="openTask(run)"
            class="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 hover:bg-gray-100 hover:text-gray-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:hover:bg-white/5 dark:hover:text-white"
          >
            <ng-icon name="heroChevronRight" class="size-3.5" aria-hidden="true" />
            Open task
          </button>
        } @else if (post().runSessionId && post().kind !== 'waiting') {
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
  private readonly tasks = inject(TasksService);

  readonly post = input.required<ThreadPost>();
  /** Reply to this post: the page quotes its first line into the composer. */
  readonly replyTo = output<ThreadPost>();

  protected readonly bubbles = computed(() => {
    const bubbles = postBubbles(this.post());
    return bubbles.length === 0 && this.post().kind === 'waiting' ? ['Waiting for you.'] : bubbles;
  });
  /** A task's started or finished message, shown as a reply to the task. */
  protected readonly taskUpdate = computed(() => isTaskUpdatePost(this.post()));
  /** The task's name: a task message's label is its card's title. */
  protected readonly taskTitle = computed(() => this.post().label || 'Your task');
  protected readonly ariaLabel = computed(() => {
    const post = this.post();
    if (post.kind === 'task_started') return `Task started: ${this.taskTitle()}`;
    if (post.kind === 'task_result') return `Task update: ${this.taskTitle()}`;
    return `Message from ${post.label || 'your agent'}`;
  });
  /** The inbox rows Useful / Not useful marks: one per item the run reported. None on a started message. */
  protected readonly feedbackIds = computed<string[]>(() =>
    this.post().kind === 'task_started'
      ? []
      : this.post().items.map(item => item.notificationId).filter((id): id is string => !!id),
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

  /** The task this post is about, in the Tasks panel beside the thread (§9.11). */
  protected openTask(sessionId: string): void {
    const taskId = this.post().taskIds?.[0] ?? sessionId;
    this.tasks.openTask({ taskId, title: this.taskTitle(), sessionId });
  }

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
