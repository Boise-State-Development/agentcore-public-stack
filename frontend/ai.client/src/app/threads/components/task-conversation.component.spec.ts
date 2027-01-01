import { ChangeDetectionStrategy, Component, input, output, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ChatInputComponent } from '../../session/components/chat-input/chat-input.component';
import { ExpiredSessionNoticeComponent } from '../../session/components/expired-session-notice/expired-session-notice.component';
import { MessageListComponent } from '../../session/components/message-list/message-list.component';
import { ChatHttpService } from '../../session/services/chat/chat-http.service';
import { ChatRequestService } from '../../session/services/chat/chat-request.service';
import { ChatStateService } from '../../session/services/chat/chat-state.service';
import { StreamParserService } from '../../session/services/chat/stream-parser.service';
import { ModelDataNoticeService } from '../../session/services/model/model-data-notice.service';
import { Message } from '../../session/services/models/message.model';
import { MessageMapService } from '../../session/services/session/message-map.service';
import { SessionService } from '../../session/services/session/session.service';
import { TaskConversationComponent } from './task-conversation.component';

@Component({ selector: 'app-message-list', changeDetection: ChangeDetectionStrategy.OnPush, template: '{{ messages().length }} messages' })
class MessageListStub {
  readonly messages = input<Message[]>([]);
  readonly isChatLoading = input(false);
  readonly streamingMessageId = input<string | null>(null);
  readonly embeddedMode = input(false);
  readonly sessionId = input<string | null>(null);
  readonly insightSessionId = input<string | null>(null);
  readonly continueRequested = output<void>();
  readonly outageRetryRequested = output<void>();
  readonly modelNoticeReviewRequested = output<void>();
}

@Component({ selector: 'app-chat-input', changeDetection: ChangeDetectionStrategy.OnPush, template: '<button (click)="messageSubmitted.emit({ content: \'Only the leads\', fileUploadIds: [\'up-1\'] })">Send</button>' })
class ChatInputStub {
  readonly idPrefix = input('');
  readonly idleText = input<string | null>(null);
  readonly sessionId = input<string | null>(null);
  readonly draftKey = input<string | null>(null);
  readonly isChatLoading = input(false);
  readonly showAnnouncements = input(true);
  readonly showQuotaNotice = input(true);
  readonly showFileControls = input(true);
  readonly showVoiceControl = input(true);
  readonly showDictationControl = input(true);
  readonly showAgentMentions = input(true);
  readonly showSkillCommands = input(true);
  readonly autoFocus = input(true);
  readonly compact = input(false);
  readonly plain = input(false);
  readonly messageSubmitted = output<{ content: string; fileUploadIds?: string[] }>();
  readonly messageCancelled = output<void>();
}

@Component({ selector: 'app-expired-session-notice', changeDetection: ChangeDetectionStrategy.OnPush, template: 'Archived' })
class ExpiredStub {}

const MESSAGES: Message[] = [{ id: 'msg-side-1-0', role: 'user', content: [{ type: 'text', text: 'Send the agenda' }] }];

describe('TaskConversationComponent', () => {
  let fixture: ComponentFixture<TaskConversationComponent>;
  const loading = signal(false);
  const messages = signal<Message[]>(MESSAGES);
  const chatState = { isSessionLoading: () => loading(), isSessionUnread: () => true, clearSessionUnread: vi.fn(), setViewedSession: vi.fn() };
  const request = { submitTaskRequest: vi.fn().mockResolvedValue(undefined) };
  const map = { getMessagesForSession: () => messages, reloadMessagesForSession: vi.fn(), isArchiveServed: vi.fn(() => false) };
  const sessions = { getSessionMetadata: vi.fn() };

  beforeEach(() => {
    TestBed.resetTestingModule();
    vi.clearAllMocks();
    loading.set(false);
    map.reloadMessagesForSession.mockResolvedValue(true);
    map.isArchiveServed.mockReturnValue(false);
    sessions.getSessionMetadata.mockResolvedValue({ preferences: { assistantId: 'ast-cos' } });
    TestBed.configureTestingModule({
      providers: [
        { provide: ChatStateService, useValue: chatState },
        { provide: ChatRequestService, useValue: request },
        { provide: ChatHttpService, useValue: { cancelChatRequest: vi.fn() } },
        { provide: MessageMapService, useValue: map },
        { provide: StreamParserService, useValue: { streamingMessageIdFor: () => signal(null) } },
        { provide: SessionService, useValue: sessions },
        { provide: ModelDataNoticeService, useValue: { confirmRequired: vi.fn() } },
      ],
    }).overrideComponent(TaskConversationComponent, {
      remove: { imports: [ChatInputComponent, ExpiredSessionNoticeComponent, MessageListComponent] },
      add: { imports: [ChatInputStub, ExpiredStub, MessageListStub] },
    });
  });

  afterEach(() => {
    fixture.destroy();
    vi.useRealTimers();
  });

  async function render(inputs: Record<string, unknown> = {}) {
    fixture = TestBed.createComponent(TaskConversationComponent);
    fixture.componentRef.setInput('sessionId', 'side-1');
    for (const [name, value] of Object.entries(inputs)) fixture.componentRef.setInput(name, value);
    fixture.detectChanges();
    await settle();
    return fixture.nativeElement as HTMLElement;
  }
  async function settle() {
    for (let i = 0; i < 5; i++) await Promise.resolve();
    fixture.detectChanges();
  }

  it('reads the conversation, and a reply runs on the Agent the task ran on', async () => {
    const el = await render({ rowAgentId: 'from-the-row' });
    expect(map.reloadMessagesForSession).toHaveBeenCalledWith('side-1');
    el.querySelector<HTMLButtonElement>('app-chat-input button')!.click();
    await settle();
    expect(request.submitTaskRequest).toHaveBeenCalledWith({ sessionId: 'side-1', agentId: 'ast-cos', message: 'Only the leads', fileUploadIds: ['up-1'] });
    expect(chatState.clearSessionUnread).toHaveBeenCalledWith('side-1');
    expect(chatState.setViewedSession).not.toHaveBeenCalled();
  });

  it("uses the row's Agent when the conversation doesn't name one, and offers no composer without either", async () => {
    sessions.getSessionMetadata.mockRejectedValue(new Error('404'));
    let el = await render({ rowAgentId: 'from-the-row' });
    el.querySelector<HTMLButtonElement>('app-chat-input button')!.click();
    await settle();
    expect(request.submitTaskRequest).toHaveBeenCalledWith(expect.objectContaining({ agentId: 'from-the-row' }));
    fixture.destroy();
    el = await render();
    expect(el.querySelector('app-chat-input')).toBeNull();
    expect(el.textContent).toContain('Open the full conversation');
  });

  it('while the task works on the server it reads again and takes no reply', async () => {
    vi.useFakeTimers();
    const el = await render({ working: true });
    expect(el.querySelector('app-chat-input')).toBeNull();
    expect(el.textContent).toContain('Working on it');
    map.reloadMessagesForSession.mockClear();
    vi.advanceTimersByTime(5_000);
    expect(map.reloadMessagesForSession).toHaveBeenCalledTimes(1);
  });

  it('reads nothing while the first turn has not started', async () => {
    const el = await render({ working: true, starting: true });
    expect(map.reloadMessagesForSession).not.toHaveBeenCalled();
    expect(el.textContent).toContain('Starting');
  });

  it('never reads under a stream this tab holds, and says when that turn ends', async () => {
    loading.set(true);
    const el = await render({ working: true });
    const ended = vi.fn();
    fixture.componentInstance.turnEnded.subscribe(ended);
    expect(map.reloadMessagesForSession).not.toHaveBeenCalled();
    expect(el.querySelector('app-chat-input')).not.toBeNull();
    loading.set(false);
    fixture.detectChanges();
    expect(ended).toHaveBeenCalledTimes(1);
  });

  it('says a conversation could not be read, and reads it again on request', async () => {
    messages.set([]);
    map.reloadMessagesForSession.mockResolvedValue(false);
    const el = await render();
    messages.set(MESSAGES);
    expect(el.querySelector('[role=alert]')!.textContent).toContain('Couldn’t load');
    map.reloadMessagesForSession.mockResolvedValue(true);
    el.querySelector<HTMLButtonElement>('[role=alert] button')!.click();
    await settle();
    expect(el.textContent).toContain('1 messages');
  });
});
