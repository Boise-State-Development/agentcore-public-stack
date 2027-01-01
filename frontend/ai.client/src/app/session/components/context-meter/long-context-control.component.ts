import { Dialog } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import {
  afterNextRender,
  ChangeDetectionStrategy,
  Component,
  computed,
  DestroyRef,
  effect,
  ElementRef,
  inject,
  Injector,
  input,
  signal,
  untracked,
} from '@angular/core';
import { firstValueFrom } from 'rxjs';
import {
  ConfirmationDialogComponent,
  ConfirmationDialogData,
} from '../../../components/confirmation-dialog/confirmation-dialog.component';
import { ChatStateService } from '../../services/chat/chat-state.service';
import { ModelService } from '../../services/model/model.service';
import { SessionLongContext } from '../../services/models/session-metadata.model';
import { LongContextService } from '../../services/session/long-context.service';
import { SessionService } from '../../services/session/session.service';
import { longContextPrice } from './long-context-price';

/**
 * "Keep more of this conversation": lets one conversation go past its model's long-prompt price
 * line, after the user accepts the price. Draws nothing unless the model offers it and an admin
 * allows it. docs/specs/compaction-threshold-settings.md §3.11.
 *
 * Rendered inside the meter's open panel, so it reads the session when the panel opens and again
 * when a response finishes: a turn can change which model the conversation is on.
 */
@Component({
  selector: 'app-long-context-control',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @if (view(); as v) {
      <div class="mt-3 border-t border-gray-200 pt-3 dark:border-gray-700">
        <div class="flex items-center justify-between gap-3">
          @if (v.on) {
            <span class="font-medium text-gray-900 dark:text-white">Keeping more of this conversation</span>
          }
          <button
            type="button"
            [disabled]="busy()"
            (click)="v.on ? turnOff(v.modelId) : keepMore(v)"
            class="shrink-0 rounded-md border border-gray-300 px-2 py-1 font-medium text-gray-700 hover:bg-gray-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-60 dark:border-gray-600 dark:text-gray-200 dark:hover:bg-gray-700"
          >
            {{ v.on ? 'Turn off' : 'Keep more of this conversation' }}
          </button>
        </div>
        <p class="mt-1.5 text-[11px]/4 text-gray-600 dark:text-gray-400">
          @if (streaming()) {
            You can change this when the response finishes.
          } @else if (v.on) {
            On {{ v.modelName }}, {{ v.price }}.
          } @else if (turnedOff()) {
            Off. Your next message still includes the whole conversation. Earlier messages are summarized after that.
          } @else {
            Earlier messages are summarized later. Costs more once the conversation is long.
          }
        </p>
      </div>
    }
    <p role="status" class="sr-only">{{ announcement() }}</p>
    @if (error(); as message) {
      <p role="alert" class="mt-1.5 text-[11px]/4 text-state-danger-700 dark:text-state-danger-400">{{ message }}</p>
    }
  `,
})
export class LongContextControlComponent {
  private readonly service = inject(LongContextService);
  private readonly sessions = inject(SessionService);
  private readonly chatState = inject(ChatStateService);
  private readonly models = inject(ModelService);
  private readonly dialog = inject(Dialog);
  private readonly injector = inject(Injector);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

  readonly sessionId = input.required<string>();
  /** False only for a user known to have no monthly limit. */
  readonly hasLimit = input(true);

  private readonly state = signal<SessionLongContext | null>(null);
  private readonly saving = signal(false);
  protected readonly turnedOff = signal(false);
  protected readonly announcement = signal('');
  protected readonly error = signal<string | null>(null);
  /** Bumped by every read and write, so a slow answer never replaces a newer one. */
  private request = 0;
  private destroyed = false;

  protected readonly streaming = computed(() => this.chatState.isSessionLoading(this.sessionId()));
  protected readonly busy = computed(() => this.saving() || this.streaming());

  protected readonly view = computed(() => {
    const state = this.state();
    const price = state && longContextPrice(state);
    // A stored choice the admin no longer allows isn't in force, so it isn't shown as on.
    if (!state?.offered || !state.modelId || !price) return null;
    const { modelId } = state;
    return {
      modelId,
      modelName: this.models.availableModels().find((m) => m.modelId === modelId)?.modelName ?? 'this model',
      price,
      on: state.modelIds.includes(modelId),
    };
  });

  constructor() {
    inject(DestroyRef).onDestroy(() => (this.destroyed = true));
    effect(() => {
      const id = this.sessionId();
      if (this.streaming()) return;
      untracked(() => void this.load(id));
    });
  }

  private async load(id: string): Promise<void> {
    const request = ++this.request;
    this.error.set(null);
    this.announcement.set('');
    this.turnedOff.set(false);
    const known = this.sessions.currentSession();
    this.state.set(known.sessionId === id ? (known.longContext ?? null) : null);
    try {
      const state = await this.service.load(id);
      if (request === this.request) this.apply(id, state);
    } catch {
      // Nothing to offer until it can be read. The rest of the meter still works.
      if (request === this.request) this.state.set(null);
    }
  }

  protected async keepMore(view: { modelId: string; modelName: string; price: string }): Promise<void> {
    const id = this.sessionId();
    const ref = this.dialog.open<boolean>(ConfirmationDialogComponent, {
      data: {
        title: 'Keep more of this conversation?',
        message:
          `On ${view.modelName}, ${view.price}. ` +
          (this.hasLimit() ? 'This counts toward your monthly limit. ' : '') +
          'It applies only to this conversation and this model.',
        confirmText: 'Keep more',
      } satisfies ConfirmationDialogData,
    });
    if ((await firstValueFrom(ref.closed)) !== true || id !== this.sessionId()) return;
    await this.write(id, () => this.service.allow(id, view.modelId), 'Keeping more of this conversation.');
  }

  protected async turnOff(modelId: string): Promise<void> {
    const id = this.sessionId();
    const done = await this.write(
      id,
      () => this.service.turnOff(id, modelId),
      'Off. Your next message still includes the whole conversation.',
    );
    if (done) this.turnedOff.set(true);
  }

  private async write(
    id: string,
    send: () => Promise<SessionLongContext>,
    announcement: string,
  ): Promise<boolean> {
    const request = ++this.request;
    this.saving.set(true);
    this.error.set(null);
    this.announcement.set('');
    this.turnedOff.set(false);
    try {
      const state = await send();
      if (request !== this.request) return false;
      this.apply(id, state);
      this.announcement.set(announcement);
      return true;
    } catch (err) {
      if (request === this.request) {
        const detail: unknown = err instanceof HttpErrorResponse ? err.error?.detail : null;
        this.error.set(typeof detail === 'string' ? detail : "Couldn't change this. Please try again.");
      }
      return false;
    } finally {
      this.saving.set(false);
      this.refocus();
    }
  }

  private apply(id: string, state: SessionLongContext | null): void {
    this.state.set(state);
    // So the next open shows the right state at once, before its own read answers.
    if (this.sessions.currentSession().sessionId === id) {
      this.sessions.currentSession.update((session) => ({ ...session, longContext: state ?? undefined }));
    }
  }

  /** Disabling the button while saving drops focus to the page; give it back. */
  private refocus(): void {
    if (this.destroyed) return;
    afterNextRender(
      () => {
        if (document.activeElement === document.body) this.host.nativeElement.querySelector('button')?.focus();
      },
      { injector: this.injector },
    );
  }
}
