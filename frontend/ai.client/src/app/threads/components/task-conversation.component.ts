import {
  ChangeDetectionStrategy,
  Component,
  Injector,
  Signal,
  afterNextRender,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { SpinnerComponent } from '../../components/spinner/spinner.component';
import { ChatInputComponent } from '../../session/components/chat-input/chat-input.component';
import { ExpiredSessionNoticeComponent } from '../../session/components/expired-session-notice/expired-session-notice.component';
import { MessageListComponent } from '../../session/components/message-list/message-list.component';
import { ChatHttpService } from '../../session/services/chat/chat-http.service';
import { ChatRequestService } from '../../session/services/chat/chat-request.service';
import { ChatStateService } from '../../session/services/chat/chat-state.service';
import { lastUserText } from '../../session/services/chat/provider-outage';
import { StreamParserService } from '../../session/services/chat/stream-parser.service';
import { ModelDataNoticeService } from '../../session/services/model/model-data-notice.service';
import { Message } from '../../session/services/models/message.model';
import { MessageMapService } from '../../session/services/session/message-map.service';
import { SessionService } from '../../session/services/session/session.service';

/** How often the conversation is read again while its task works on the server: nothing streams it. */
const REFRESH_MS = 5_000;

/**
 * A task's own conversation inside the Tasks panel (chief-of-staff-thread.md §9.11): read it,
 * answer what it asks and chat with it, while its thread stays on the page beside it.
 *
 * It is a second conversation on screen, so it never becomes the viewed one and never navigates;
 * everything here reads and writes by its own session id. A follow-up runs on the Agent the task
 * ran on, read from the conversation itself. While the task works on the server the composer
 * gives way to a line saying so, because a message sent then would be refused.
 */
@Component({
  selector: 'app-task-conversation',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ChatInputComponent, ExpiredSessionNoticeComponent, MessageListComponent, SpinnerComponent],
  host: { class: 'flex min-h-0 flex-1 flex-col' },
  template: `
    <div class="min-h-0 flex-1 scroll-pt-4 overflow-y-auto px-4 py-4" [style.container-type]="'size'">
      @if (messages().length > 0) {
        <app-message-list
          [messages]="messages()"
          [isChatLoading]="isLoading()"
          [streamingMessageId]="streamingMessageId()"
          [embeddedMode]="true"
          [sessionId]="sessionId()"
          [insightSessionId]="sessionId()"
          (continueRequested)="continueTurn()"
          (outageRetryRequested)="retry()"
          (modelNoticeReviewRequested)="reviewNotice()"
        />
      } @else if (failed()) {
        <p class="mt-8 text-center text-sm/6 text-gray-700 dark:text-gray-300" role="alert">
          Couldn’t load this conversation.
          <button
            type="button"
            (click)="read()"
            class="rounded-sm font-medium text-primary-accessible underline hover:no-underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-primary-300"
          >Try again</button>
        </p>
      } @else if (!starting() && !loaded()) {
        <div class="mt-8 flex justify-center"><app-spinner label="Loading the task" /></div>
      }
    </div>

    <div class="shrink-0 px-4 pt-2 pb-3">
      @if (workingElsewhere()) {
        <p class="flex items-center gap-2 py-2 text-sm/6 text-gray-700 dark:text-gray-300" role="status">
          <app-spinner size="sm" [label]="starting() ? 'Starting' : 'Working'" />
          {{ starting() ? 'Starting…' : 'Working on it. You can reply when it finishes.' }}
        </p>
      } @else if (isArchived()) {
        <app-expired-session-notice />
      } @else if (loaded()) {
        @if (agentId()) {
          <app-chat-input
            idPrefix="task-"
            idleText="Reply to this task"
            [sessionId]="sessionId()"
            [draftKey]="sessionId()"
            [isChatLoading]="isLoading()"
            [showAnnouncements]="false"
            [showQuotaNotice]="false"
            [showVoiceControl]="false"
            [showDictationControl]="false"
            [showAgentMentions]="false"
            [showSkillCommands]="false"
            [autoFocus]="false"
            [compact]="true"
            [plain]="true"
            (messageSubmitted)="submit($event.content, $event.fileUploadIds)"
            (messageCancelled)="stop()"
          />
        } @else {
          <p class="py-2 text-sm/6 text-gray-700 dark:text-gray-300">Open the full conversation to reply to this task.</p>
        }
      }
    </div>
  `,
})
export class TaskConversationComponent {
  readonly sessionId = input.required<string>();
  /** The Agent on the task's row, for a conversation whose own record doesn't name one. */
  readonly rowAgentId = input('');
  /** Run was pressed and the task's first turn hasn't started, so there is no conversation yet. */
  readonly starting = input(false);
  /** The task's row says it is starting or running. */
  readonly working = input(false);
  /** Changes when the task's row does, so what its run wrote is read again. */
  readonly revision = input('');
  /** A turn sent or resumed here ended, so the task's row may have moved. */
  readonly turnEnded = output<void>();

  private readonly chatState = inject(ChatStateService);
  private readonly chatRequest = inject(ChatRequestService);
  private readonly chatHttp = inject(ChatHttpService);
  private readonly messageMap = inject(MessageMapService);
  private readonly parser = inject(StreamParserService);
  private readonly sessions = inject(SessionService);
  private readonly notice = inject(ModelDataNoticeService);
  private readonly injector = inject(Injector);

  private readonly list = viewChild(MessageListComponent);
  private readonly messagesRef = signal<Signal<Message[]>>(signal([]));
  protected readonly messages = computed(() => this.messagesRef()());
  protected readonly isLoading = computed(() => this.chatState.isSessionLoading(this.sessionId()));
  protected readonly streamingMessageId = computed(() => this.parser.streamingMessageIdFor(this.sessionId())());
  protected readonly isArchived = computed(() => this.messageMap.isArchiveServed(this.sessionId()));
  /** Running on the server, not in a stream this tab holds. */
  protected readonly workingElsewhere = computed(() => this.working() && !this.isLoading());

  private readonly loadedId = signal<string | null>(null);
  protected readonly loaded = computed(() => this.loadedId() === this.sessionId());
  protected readonly failed = signal(false);
  private readonly boundAgent = signal<string | null>(null);
  protected readonly agentId = computed(() => this.boundAgent() || this.rowAgentId());
  private reading: { id: string; done: Promise<void> } | null = null;

  constructor() {
    effect(() => {
      const id = this.sessionId();
      untracked(() => {
        this.messagesRef.set(this.messageMap.getMessagesForSession(id));
        this.boundAgent.set(null);
        this.failed.set(false);
      });
    });
    effect(() => {
      this.sessionId();
      this.revision();
      if (this.starting()) return;
      untracked(() => void this.read());
    });
    effect(onCleanup => {
      if (!this.workingElsewhere() || this.starting()) return;
      const timer = setInterval(() => void this.read(), REFRESH_MS);
      onCleanup(() => clearInterval(timer));
    });
    // The user is looking at it, though it is never the page's conversation.
    effect(() => {
      const id = this.sessionId();
      if (this.chatState.isSessionUnread(id)) untracked(() => this.chatState.clearSessionUnread(id));
    });
    let was: { id: string; loading: boolean } | null = null;
    effect(() => {
      const next = { id: this.sessionId(), loading: this.isLoading() };
      const ended = was?.id === next.id && was.loading && !next.loading;
      was = next;
      if (ended) untracked(() => this.turnEnded.emit());
    });
  }

  /** Read the conversation again. One read at a time, and never under a stream this tab holds. */
  protected read(): Promise<void> {
    const id = this.sessionId();
    if (this.reading?.id === id) return this.reading.done;
    const done = this.readOnce(id).finally(() => {
      if (this.reading?.id === id) this.reading = null;
    });
    this.reading = { id, done };
    return done;
  }

  private async readOnce(id: string): Promise<void> {
    const first = !this.loaded();
    const [read] = await Promise.all([
      this.chatState.isSessionLoading(id) ? true : this.messageMap.reloadMessagesForSession(id),
      this.boundAgent() ? undefined : this.readAgent(id),
    ]);
    if (this.sessionId() !== id) return;
    this.failed.set(!read);
    if (!read) return;
    this.loadedId.set(id);
    if (first) this.scrollToLastMessage('auto');
  }

  private async readAgent(id: string): Promise<void> {
    try {
      const session = await this.sessions.getSessionMetadata(id, { quiet: true });
      if (this.sessionId() === id) this.boundAgent.set(session.preferences?.assistantId ?? null);
    } catch {
      // The row's Agent stands in, and without one the composer points at the full conversation.
    }
  }

  protected async submit(text: string, fileUploadIds?: string[]): Promise<void> {
    const sessionId = this.sessionId();
    const agentId = this.agentId();
    if (!agentId || (!text.trim() && !fileUploadIds?.length)) return;
    // A read still in flight would replace the messages, and drop this one from the screen.
    await this.reading?.done;
    const sending = this.chatRequest.submitTaskRequest({ sessionId, agentId, message: text, fileUploadIds });
    this.scrollToLastMessage('smooth');
    await sending.catch(error => console.error('Error sending to a task:', error));
  }

  protected stop(): void {
    this.chatHttp.cancelChatRequest(this.sessionId());
  }

  protected continueTurn(): void {
    this.chatRequest
      .continueTruncatedTurn(this.sessionId(), this.agentId() || undefined)
      .catch(error => console.error('Error continuing a task:', error));
  }

  protected retry(): void {
    const text = lastUserText(this.messages());
    if (text) void this.submit(text);
  }

  protected async reviewNotice(): Promise<void> {
    const sessionId = this.sessionId();
    const notice = this.chatState.lastTurnFor(sessionId).lastTurnModelNotice();
    if (!notice || !(await this.notice.confirmRequired(notice))) return;
    this.chatState.setLastTurnModelNotice(sessionId, null);
    this.retry();
  }

  private scrollToLastMessage(behavior: ScrollBehavior): void {
    afterNextRender(() => this.list()?.scrollToLastUserMessage(behavior), { injector: this.injector });
  }
}
