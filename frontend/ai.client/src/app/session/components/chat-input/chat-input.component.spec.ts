import { computed, NO_ERRORS_SCHEMA, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AgentMentionService, MentionableAgent } from '../../../agents/services/agent-mention.service';
import { SkillCommand, SkillCommandService } from '../../../services/skill/skill-command.service';
import { FileMetadata, FileUploadService, PendingUpload } from '../../../services/file-upload';
import { FileSourceService } from '../../../assistants/services/file-source.service';
import { SystemPromptsService } from '../../../services/system-prompts/system-prompts.service';
import { ToastService } from '../../../services/toast/toast.service';
import { ToolService } from '../../../services/tool/tool.service';
import { ModelService } from '../../services/model/model.service';
import { AudioRecorderService, NOVA_SONIC_VOICES, VoiceChatService, findVoice } from '../../services/voice';
import { CdkMenu, CdkMenuItem, CdkMenuTrigger } from '@angular/cdk/menu';
import {
  DictationService,
  DictationUnavailableError,
  type DictationEndReason,
  type DictationHandlers,
  type DictationStatus,
} from '../../services/dictation';
import { SteeringService } from '../../services/chat/steering.service';
import { ChatStateService } from '../../services/chat/chat-state.service';
import { ComposerDraftService } from '../../services/session/composer-draft.service';
import {
  ComposerDraftStorageService,
  NEW_CONVERSATION_DRAFT_KEY,
} from '../../services/session/composer-draft-storage.service';
import { ChatInputComponent, spliceDictation } from './chat-input.component';
import { ComposerHandoffService } from './composer-handoff.service';
import { InlineBudgetNoticeComponent } from './inline-budget-notice.component';
import { SessionPrewarmService } from '../../services/session/session-prewarm.service';
import { ShortcutTargetsService } from '../../../components/shortcuts/shortcut-targets.service';

const AGENTS: MentionableAgent[] = [
  { agentId: 'a1', name: 'Alpha', group: 'own' },
  { agentId: 'a2', name: 'Bravo', group: 'own' },
  { agentId: 'a3', name: 'Charlie', group: 'pinned' },
];

/**
 * Stand-in for SteeringService: same surface, no HTTP.
 *
 * A DI token rather than a `vi.mock`, per the house rule — module mocking
 * leaks across spec files, and the real service reaches SessionService →
 * HttpClient, which these specs have no business standing up.
 */
class SteeringServiceStub {
  readonly applied = signal<string[]>([]);
  /** Set by a test to decide whether the backend "armed" the entry. */
  armResult = true;
  toolsInUse = false;
  /** Signal, not a plain field: the hold has to re-run the flush effect when
   *  the prompt clears, or a dismissed prompt would strand the queue. */
  readonly held = signal(false);
  published: { id: string; text: string }[] = [];
  readonly armCalls: { sessionId: string; entryId: string; text: string }[] = [];
  readonly withdrawCalls: { sessionId: string; entryId: string }[] = [];

  canSteer(sessionId: string | null): boolean {
    return !!sessionId && this.toolsInUse;
  }
  markToolUsed(): void {}
  startTurn(): void {}
  async arm(sessionId: string, entryId: string, text: string): Promise<boolean> {
    this.armCalls.push({ sessionId, entryId, text });
    return this.armResult;
  }
  async withdraw(sessionId: string, entryId: string): Promise<void> {
    this.withdrawCalls.push({ sessionId, entryId });
  }
  shouldHoldQueue(): boolean {
    return this.held();
  }
  publishQueue(_sessionId: string | null, entries: { id: string; text: string }[]): void {
    this.published = entries;
  }
  carriedFor(): { id: string; text: string }[] {
    return this.published;
  }
  recordApplied(): void {}
  consumeApplied(entryId: string): void {
    this.applied.update((ids) => ids.filter((id) => id !== entryId));
  }
  reset(): void {}
}

const SKILLS: SkillCommand[] = [
  { skillId: 's1', slug: 'brand-deck', name: 'Brand Deck', description: 'Build a deck' },
  { skillId: 's2', slug: 'brand-voice', name: 'Brand Voice', description: 'House style' },
  { skillId: 's3', slug: 'web-research', name: 'Web Research', description: 'Search the web' },
];

/**
 * Stand-in for SkillCommandService. A DI token rather than a `vi.mock`, per the house
 * rule — and required rather than optional, because the real one reaches SkillService →
 * HttpClient, which Angular 21 root-provides a live backend for.
 */
class SkillCommandServiceStub {
  readonly commands = signal<SkillCommand[]>(SKILLS);
  readonly loading = signal(false);
  readonly agentLocked = signal(false);
  readonly resolving = signal(false);
  async load(): Promise<void> {}
  search(query: string): SkillCommand[] {
    const needle = query.trim().toLowerCase();
    return this.commands().filter((command) => command.slug.startsWith(needle));
  }
  bySlugOrUndefined(slug: string): SkillCommand | undefined {
    return this.commands().find((command) => command.slug === slug);
  }
}

/**
 * Stand-in for ModelService. Required rather than optional: the real one loads
 * `/models` from its constructor, and Angular 21 root-provides a live HttpClient.
 */
class ModelServiceStub {
  readonly selectedModel = signal<{ modelId: string; inputModalities: string[] }>({
    modelId: 'us.anthropic.claude-haiku-4-5-20251001-v1:0',
    inputModalities: ['TEXT', 'IMAGE'],
  });
}

class MentionServiceStub {
  readonly mentionable = signal<MentionableAgent[]>(AGENTS);
  readonly loading = signal(false);
  async load(): Promise<void> {}
  search(query: string): MentionableAgent[] {
    const needle = query.trim().toLowerCase();
    return this.mentionable().filter((agent) => agent.name.toLowerCase().startsWith(needle));
  }
}

describe('ChatInputComponent — the `@` menu keyboard path (D11)', () => {
  let fixture: ComponentFixture<ChatInputComponent>;
  let component: ChatInputComponent;
  let textarea: HTMLTextAreaElement;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ChatInputComponent],
      providers: [
        { provide: AgentMentionService, useClass: MentionServiceStub },
        { provide: SkillCommandService, useClass: SkillCommandServiceStub },
        {
          provide: FileUploadService,
          useValue: {
            pendingUploadsList: signal([]),
            hasActivePendingUploads: signal(false), presigningCount: signal(0), presigningFor: () => 0,
            readyUploadIds: signal([]),
            readyUploads: signal([]),
            clearReadyUploads: () => undefined,
            clearPendingUpload: () => undefined,
            listSessionFiles: async () => [],
            registerKnownFile: () => undefined,
          },
        },
        { provide: ToastService, useValue: { error: () => undefined, warning: () => undefined, info: () => undefined } },
        { provide: ToolService, useValue: {} },
        { provide: ModelService, useClass: ModelServiceStub },
        {
          provide: VoiceChatService,
          useValue: {
            status: signal('idle'),
            isVoiceActive: signal(false),
            agentTranscript: signal(''),
          },
        },
        { provide: SystemPromptsService, useValue: { activePrompt: signal(null) } },
        { provide: Router, useValue: { navigate: () => Promise.resolve(true) } },
        { provide: SteeringService, useClass: SteeringServiceStub },
      ],
    })
      // The composer's child components (model dropdown, quota banners, file cards) drag in
      // their own service graphs and have nothing to do with the keyboard path under test.
      .overrideComponent(ChatInputComponent, {
        set: { imports: [], schemas: [NO_ERRORS_SCHEMA] },
      })
      .compileComponents();

    fixture = TestBed.createComponent(ChatInputComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('showFileControls', false);
    fixture.componentRef.setInput('showVoiceControl', false);
    fixture.componentRef.setInput('autoFocus', false);
    fixture.detectChanges();

    textarea = fixture.nativeElement.querySelector('textarea') as HTMLTextAreaElement;
  });

  /** Type into the textarea the way the DOM does: value first, then the input event. */
  function type(value: string): void {
    textarea.value = value;
    textarea.setSelectionRange(value.length, value.length);
    textarea.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  /**
   * A key press as the browser delivers it — `keydown` *and* `keyup`. The keyup half is
   * the whole point: it is bound to the caret-move handler, and an unconditional token
   * resync there used to snap the highlight back to the first row.
   */
  function pressKey(key: string): void {
    textarea.dispatchEvent(new KeyboardEvent('keydown', { key, cancelable: true, bubbles: true }));
    textarea.dispatchEvent(new KeyboardEvent('keyup', { key, bubbles: true }));
    fixture.detectChanges();
  }

  it('tells session prewarm about every input, which warms an armed conversation once', () => {
    // The service decides; the composer only reports. Typing and pasting both
    // arrive as `input` events.
    const noted = vi.spyOn(TestBed.inject(SessionPrewarmService), 'noteTyping');
    type('h');
    type('hi');
    expect(noted).toHaveBeenCalledTimes(2);
  });

  it('draws the quota notice unless another composer on the page has it', () => {
    const banner = () => fixture.nativeElement.querySelector('app-quota-warning-banner');
    expect(banner()).not.toBeNull();
    fixture.componentRef.setInput('showQuotaNotice', false);
    fixture.detectChanges();
    expect(banner()).toBeNull();
  });

  it('opens the menu on a word-initial `@`', () => {
    type('@');
    expect(component.isMentionMenuOpen()).toBe(true);
  });

  it('walks the list with ArrowDown and stays where it lands (regression: keyup reset)', () => {
    type('@');

    pressKey('ArrowDown');
    expect(component.mentionActiveIndex()).toBe(1);

    pressKey('ArrowDown');
    expect(component.mentionActiveIndex()).toBe(2);
  });

  it('wraps with ArrowUp from the first row', () => {
    type('@');
    pressKey('ArrowUp');
    expect(component.mentionActiveIndex()).toBe(AGENTS.length - 1);
  });

  it('resets the highlight when the query itself changes', () => {
    type('@');
    pressKey('ArrowDown');
    expect(component.mentionActiveIndex()).toBe(1);

    type('@B');
    expect(component.mentionActiveIndex()).toBe(0);
  });

  it('commits the highlighted agent on Enter rather than sending the message', () => {
    let submitted = false;
    component.messageSubmitted.subscribe(() => (submitted = true));

    type('@');
    pressKey('ArrowDown');
    pressKey('Enter');

    expect(submitted).toBe(false);
    expect(component.mentionedAgent()?.name).toBe('Bravo');
    expect(component.userInput()).toBe('@Bravo ');
  });

  it('un-mentions once the @Name is deleted, since the highlighted name is the only indicator', () => {
    type('@');
    pressKey('Enter');
    expect(component.mentionedAgent()?.name).toBe('Alpha');

    type('@Alp');
    expect(component.mentionedAgent()).toBeNull();
  });

  it('keeps the mention while the @Name is still in the text', () => {
    type('@');
    pressKey('Enter');
    type('@Alpha please summarise this');
    expect(component.mentionedAgent()?.name).toBe('Alpha');
  });
});

/**
 * The `/` skill-command menu.
 *
 * Two things separate it from the `@` menu and both are covered here. First, `/` is
 * ordinary punctuation — dates, fractions, paths and URLs all contain one — so the token
 * rule has to keep the menu shut far more often than it opens it. Second, there is no
 * remembered pick: the invoked set is DERIVED from the composer text, so a hand-typed
 * command works exactly like a menu pick and the chip can never disagree with what is
 * about to be sent.
 */
describe('ChatInputComponent — the `/` skill-command menu', () => {
  let fixture: ComponentFixture<ChatInputComponent>;
  let component: ChatInputComponent;
  let textarea: HTMLTextAreaElement;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ChatInputComponent],
      providers: [
        { provide: AgentMentionService, useClass: MentionServiceStub },
        { provide: SkillCommandService, useClass: SkillCommandServiceStub },
        {
          provide: FileUploadService,
          useValue: {
            pendingUploadsList: signal([]),
            hasActivePendingUploads: signal(false), presigningCount: signal(0), presigningFor: () => 0,
            readyUploadIds: signal([]),
            readyUploads: signal([]),
            clearReadyUploads: () => undefined,
            clearPendingUpload: () => undefined,
            listSessionFiles: async () => [],
            registerKnownFile: () => undefined,
          },
        },
        { provide: ToastService, useValue: { error: () => undefined, warning: () => undefined, info: () => undefined } },
        { provide: ToolService, useValue: {} },
        { provide: ModelService, useClass: ModelServiceStub },
        {
          provide: VoiceChatService,
          useValue: {
            status: signal('idle'),
            isVoiceActive: signal(false),
            agentTranscript: signal(''),
          },
        },
        { provide: SystemPromptsService, useValue: { activePrompt: signal(null) } },
        { provide: Router, useValue: { navigate: () => Promise.resolve(true) } },
        { provide: SteeringService, useClass: SteeringServiceStub },
      ],
    })
      .overrideComponent(ChatInputComponent, {
        set: { imports: [], schemas: [NO_ERRORS_SCHEMA] },
      })
      .compileComponents();

    fixture = TestBed.createComponent(ChatInputComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('showFileControls', false);
    fixture.componentRef.setInput('showVoiceControl', false);
    fixture.componentRef.setInput('autoFocus', false);
    fixture.detectChanges();

    textarea = fixture.nativeElement.querySelector('textarea') as HTMLTextAreaElement;
  });

  function type(value: string): void {
    textarea.value = value;
    textarea.setSelectionRange(value.length, value.length);
    textarea.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  function pressKey(key: string): void {
    textarea.dispatchEvent(new KeyboardEvent('keydown', { key, cancelable: true, bubbles: true }));
    textarea.dispatchEvent(new KeyboardEvent('keyup', { key, bubbles: true }));
    fixture.detectChanges();
  }

  it('opens the menu on a word-initial `/`', () => {
    type('/');
    expect(component.isSkillMenuVisible()).toBe(true);
  });

  it('filters as the slug is typed', () => {
    type('/brand-v');
    expect(component.skillResults().map((c) => c.slug)).toEqual(['brand-voice']);
  });

  it.each(['and/or', 'open 24/7', 'see https://example.com', 'edit src/app/foo'])(
    'leaves `/` as punctuation in %j',
    (text) => {
      type(text);
      expect(component.isSkillMenuVisible()).toBe(false);
    },
  );

  it('closes once a second `/` makes the token a path', () => {
    type('/usr');
    expect(component.isSkillMenuVisible()).toBe(true);

    type('/usr/');
    expect(component.isSkillMenuVisible()).toBe(false);
  });

  it('walks the list and commits on Enter rather than sending the message', () => {
    let submitted = false;
    component.messageSubmitted.subscribe(() => (submitted = true));

    type('/');
    pressKey('ArrowDown');
    pressKey('Enter');

    expect(submitted).toBe(false);
    expect(component.userInput()).toBe('/brand-voice ');
  });

  it('yields the keyboard to the `@` menu when both tokens would match', () => {
    // `@` is the narrower token; two menus claiming the arrow keys would make neither
    // usable.
    type('@');
    expect(component.isMentionMenuOpen()).toBe(true);
    expect(component.isSkillMenuVisible()).toBe(false);
  });

  it('derives the invoked skills from the text, so a typed command counts', () => {
    type('use /web-research to check this');
    expect(component.invokedSkills().map((c) => c.skillId)).toEqual(['s3']);
  });

  it('ignores a slug the user has not turned on', () => {
    type('run /not-a-skill please');
    expect(component.invokedSkills()).toEqual([]);
  });

  it('de-duplicates a slug repeated in one message', () => {
    type('/brand-deck and again /brand-deck');
    expect(component.invokedSkills().map((c) => c.slug)).toEqual(['brand-deck']);
  });

  it('sends the derived ids with the message', () => {
    let payload: { invokedSkillIds?: string[] } | undefined;
    component.messageSubmitted.subscribe((event) => (payload = event));

    type('/brand-deck /web-research make me a deck');
    component.submitChatRequest();

    expect(payload?.invokedSkillIds).toEqual(['s1', 's3']);
  });

  it('omits the field entirely when no command was used', () => {
    let payload: { invokedSkillIds?: string[] } | undefined;
    component.messageSubmitted.subscribe((event) => (payload = event));

    type('just a normal message');
    component.submitChatRequest();

    expect(payload?.invokedSkillIds).toBeUndefined();
  });

  describe('paste count (a length only, never the text)', () => {
    function paste(text: string): void {
      // jsdom has no DataTransfer, so the event carries a stub with the one
      // method the composer reads.
      const event = new Event('paste', { bubbles: true });
      Object.defineProperty(event, 'clipboardData', {
        value: { getData: (type: string) => (type === 'text/plain' ? text : '') },
      });
      textarea.dispatchEvent(event);
      type(textarea.value + text);
    }

    function sent(): { pastedChars?: number } | undefined {
      let payload: { pastedChars?: number } | undefined;
      component.messageSubmitted.subscribe((event) => (payload = event));
      component.submitChatRequest();
      return payload;
    }

    it('sends how many characters were pasted', () => {
      type('Summarise this: ');
      paste('x'.repeat(5_000));
      expect(sent()?.pastedChars).toBe(5_000);
    });

    it('omits the field when nothing was pasted', () => {
      type('typed by hand');
      expect(sent()?.pastedChars).toBeUndefined();
    });

    it('never counts more than the message holds', () => {
      paste('y'.repeat(400));
      type('short');
      expect(sent()?.pastedChars).toBe(5);
    });

    it('forgets a paste once the text is cleared', () => {
      paste('z'.repeat(300));
      type('');
      type('fresh message');
      expect(sent()?.pastedChars).toBeUndefined();
    });

    it('starts again from zero after a send', () => {
      paste('a'.repeat(50));
      sent();
      type('next one, typed');
      expect(sent()?.pastedChars).toBeUndefined();
    });
  });

  it('tints the command in place, and deleting it un-invokes, because the text is the binding', () => {
    type('/brand-deck make me a deck');
    const marked = component['highlightSegments']()?.filter((segment) => segment.mark);
    expect(marked?.map((segment) => segment.text)).toEqual(['/brand-deck']);

    type('make me a deck');
    expect(component.invokedSkills()).toEqual([]);
    expect(component['highlightSegments']()).toBeNull();
  });
});

/**
 * Queue-instead-of-interrupt (kaizen 2026-08-28 #5).
 *
 * Enter used to route to Stop while a response was streaming, so a follow-up
 * typed out of habit killed the run the user was waiting on. And a send that
 * raced the single-flight guard cleared the composer before the 409 came back,
 * losing the text outright. Both are covered here.
 */
describe('ChatInputComponent — queueing a follow-up mid-stream', () => {
  let fixture: ComponentFixture<ChatInputComponent>;
  let component: ChatInputComponent;
  let textarea: HTMLTextAreaElement;
  let submitted: { content: string; timestamp: Date; mentionAgentId?: string }[];
  let cancelled: number;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ChatInputComponent],
      providers: [
        { provide: AgentMentionService, useClass: MentionServiceStub },
        { provide: SkillCommandService, useClass: SkillCommandServiceStub },
        {
          provide: FileUploadService,
          useValue: {
            pendingUploadsList: signal([]),
            hasActivePendingUploads: signal(false), presigningCount: signal(0), presigningFor: () => 0,
            readyUploadIds: signal([]),
            readyUploads: signal([]),
            clearReadyUploads: () => undefined,
            clearPendingUpload: () => undefined,
            listSessionFiles: async () => [],
            registerKnownFile: () => undefined,
          },
        },
        { provide: ToastService, useValue: { error: () => undefined, warning: () => undefined, info: () => undefined } },
        { provide: ToolService, useValue: {} },
        { provide: ModelService, useClass: ModelServiceStub },
        {
          provide: VoiceChatService,
          useValue: {
            status: signal('idle'),
            isVoiceActive: signal(false),
            agentTranscript: signal(''),
          },
        },
        { provide: SystemPromptsService, useValue: { activePrompt: signal(null) } },
        { provide: Router, useValue: { navigate: () => Promise.resolve(true) } },
        { provide: SteeringService, useClass: SteeringServiceStub },
      ],
    })
      .overrideComponent(ChatInputComponent, {
        set: { imports: [], schemas: [NO_ERRORS_SCHEMA] },
      })
      .compileComponents();

    fixture = TestBed.createComponent(ChatInputComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('showFileControls', false);
    fixture.componentRef.setInput('showVoiceControl', false);
    fixture.componentRef.setInput('autoFocus', false);

    submitted = [];
    cancelled = 0;
    component.messageSubmitted.subscribe(m => submitted.push(m));
    component.messageCancelled.subscribe(() => cancelled++);

    fixture.detectChanges();
    textarea = fixture.nativeElement.querySelector('textarea') as HTMLTextAreaElement;
  });

  function type(value: string): void {
    textarea.value = value;
    textarea.setSelectionRange(value.length, value.length);
    textarea.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  function pressEnter(): void {
    textarea.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Enter', cancelable: true, bubbles: true }),
    );
    fixture.detectChanges();
  }

  function setStreaming(streaming: boolean): void {
    fixture.componentRef.setInput('isChatLoading', streaming);
    fixture.detectChanges();
  }

  it('sends immediately when nothing is streaming', () => {
    type('first question');
    pressEnter();
    expect(submitted.map(m => m.content)).toEqual(['first question']);
  });

  it('queues instead of aborting the run when Enter lands mid-stream', () => {
    setStreaming(true);
    type('actually, use TypeScript');
    pressEnter();

    // The regression this replaces: Enter routed to Stop.
    expect(cancelled).toBe(0);
    expect(submitted).toEqual([]);
    expect(component.queuedMessages().map(q => q.content)).toEqual(['actually, use TypeScript']);
  });

  it('clears the composer on queue so the next follow-up can be typed', () => {
    setStreaming(true);
    type('one');
    pressEnter();
    expect(component.userInput()).toBe('');

    type('two');
    pressEnter();
    expect(component.queuedMessages().map(q => q.content)).toEqual(['one', 'two']);
  });

  it('sends exactly one queued message when the turn finishes', () => {
    setStreaming(true);
    type('one');
    pressEnter();
    type('two');
    pressEnter();

    setStreaming(false);

    // One per completion — the backend serialises turns per session, so
    // flushing both at once would just collide with the single-flight guard.
    expect(submitted.map(m => m.content)).toEqual(['one']);
    expect(component.queuedMessages().map(q => q.content)).toEqual(['two']);
  });

  it('drains the rest of the queue across subsequent completions, in order', () => {
    setStreaming(true);
    type('one');
    pressEnter();
    type('two');
    pressEnter();

    setStreaming(false);
    setStreaming(true);
    setStreaming(false);

    expect(submitted.map(m => m.content)).toEqual(['one', 'two']);
    expect(component.queuedMessages()).toEqual([]);
  });

  it('flushes after an aborted turn too, not just a clean finish', () => {
    // The Stop the user pressed is the end of that turn, so what they queued
    // while it ran is still what they want next.
    setStreaming(true);
    type('follow-up');
    pressEnter();

    component.cancelChatRequest();
    setStreaming(false);

    expect(cancelled).toBe(1);
    expect(submitted.map(m => m.content)).toEqual(['follow-up']);
  });

  describe('when the turn ends in an error', () => {
    // A turn that fails slowly (a model read timeout: minutes of silence under
    // the loader's silence hint) is exactly when a user types "is this working?" or the
    // next request. Sending that the instant the error lands started a new turn
    // under the failed one's "Please try again" — and the server re-sends the
    // failed turn's attachments with the first turn after a failure, so the
    // failed request really did run again, alongside the new one.
    beforeEach(() => {
      fixture.componentRef.setInput('sessionId', 'sess-1');
      fixture.detectChanges();
    });

    function failTurn(): void {
      TestBed.inject(ChatStateService).setStopReason('sess-1', 'error');
      setStreaming(false);
    }

    it('puts the queued follow-up back in the composer instead of sending it', () => {
      setStreaming(true);
      type('is this still working?');
      pressEnter();

      failTurn();

      expect(submitted).toEqual([]);
      expect(component.queuedMessages()).toEqual([]);
      expect(component.userInput()).toBe('is this still working?');
      expect(textarea.value).toBe('is this still working?');
    });

    it('returns every queued follow-up, ahead of what is being typed, in order', () => {
      setStreaming(true);
      type('one');
      pressEnter();
      type('two');
      pressEnter();
      type('three, still typing');

      failTurn();

      expect(submitted).toEqual([]);
      expect(component.userInput()).toBe('one\n\ntwo\n\nthree, still typing');
    });

    it('sends normally once the user presses Enter on it', () => {
      setStreaming(true);
      type('try that again');
      pressEnter();
      failTurn();

      pressEnter();

      expect(submitted.map(m => m.content)).toEqual(['try that again']);
    });

    it('still flushes after a max_tokens ending, which is not a failure', () => {
      setStreaming(true);
      type('follow-up');
      pressEnter();

      TestBed.inject(ChatStateService).setStopReason('sess-1', 'max_tokens');
      setStreaming(false);

      expect(submitted.map(m => m.content)).toEqual(['follow-up']);
    });
  });

  it('stamps the timestamp at send time, not queue time', () => {
    setStreaming(true);
    type('later');
    pressEnter();
    const queuedAt = Date.now();

    setStreaming(false);

    // Ordering in the message list is by timestamp; stamping at queue time
    // would sort this ahead of the reply that was still streaming.
    expect(submitted[0].timestamp.getTime()).toBeGreaterThanOrEqual(queuedAt);
  });

  function button(label: string): HTMLButtonElement | null {
    return fixture.nativeElement.querySelector(`button[aria-label="${label}"]`);
  }

  it('has no send button on a keyboard device — Enter sends', () => {
    type('something to send');
    expect(button('Send message')).toBeNull();
    expect(button('Stop response')).toBeNull();
  });

  it('shows Stop only while streaming, and it stops without sending the typed text', () => {
    setStreaming(true);
    type('typed but not sent');

    button('Stop response')!.click();

    expect(cancelled).toBe(1);
    expect(submitted).toEqual([]);
    // The text is untouched — stopping is not sending.
    expect(component.userInput()).toBe('typed but not sent');

    setStreaming(false);
    expect(button('Stop response')).toBeNull();
  });

  it('stops on Escape while streaming', () => {
    setStreaming(true);
    textarea.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true, bubbles: true }));
    expect(cancelled).toBe(1);
  });

  it('does not stop on Shift+Esc, the focus-the-composer shortcut', () => {
    setStreaming(true);
    const event = new KeyboardEvent('keydown', { key: 'Escape', shiftKey: true, cancelable: true, bubbles: true });
    textarea.dispatchEvent(event);
    expect(cancelled).toBe(0);
    expect(event.defaultPrevented).toBe(false);
  });

  it('is what Shift+Esc focuses', () => {
    document.body.appendChild(fixture.nativeElement);
    try {
      textarea.blur();
      expect(TestBed.inject(ShortcutTargetsService).focusComposer()).toBe(true);
      expect(document.activeElement).toBe(textarea);
    } finally {
      fixture.nativeElement.remove();
    }
  });

  it('ignores Escape when nothing is streaming', () => {
    textarea.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true, bubbles: true }));
    expect(cancelled).toBe(0);
  });

  it('says how to stop on the status line while a compact composer streams', () => {
    fixture.componentRef.setInput('compact', true);
    expect(component['statusHint']()).toBeNull();
    setStreaming(true);
    expect(component['statusHint']()).toBe('Esc to stop');
  });

  it('shows no stop hint under the empty-state composer, which is swapped out on send', () => {
    setStreaming(true);
    expect(component['statusHint']()).toBeNull();
  });

  it('lets a queued message be taken back before it sends', () => {
    setStreaming(true);
    type('one');
    pressEnter();
    type('two');
    pressEnter();

    component.removeQueuedMessage(0);
    setStreaming(false);

    expect(submitted.map(m => m.content)).toEqual(['two']);
  });

  it('refuses to queue an empty composer', () => {
    setStreaming(true);
    type('   ');
    pressEnter();
    expect(component.queuedMessages()).toEqual([]);
  });

  it('carries the turn-scoped @-mention with the queued message', () => {
    setStreaming(true);
    type('@Alpha');
    fixture.detectChanges();
    pressEnter(); // commits the mention from the open menu
    type('@Alpha check this');
    pressEnter(); // queues

    setStreaming(false);

    expect(submitted[0].mentionAgentId).toBe('a1');
  });
});


describe('ChatInputComponent — mid-turn steering (PR-5)', () => {
  let fixture: ComponentFixture<ChatInputComponent>;
  let component: ChatInputComponent;
  let textarea: HTMLTextAreaElement;
  let steering: SteeringServiceStub;
  let readyUploadIds: ReturnType<typeof signal<string[]>>;
  let submitted: { content: string }[];

  beforeEach(async () => {
    readyUploadIds = signal<string[]>([]);
    await TestBed.configureTestingModule({
      imports: [ChatInputComponent],
      providers: [
        { provide: AgentMentionService, useClass: MentionServiceStub },
        { provide: SkillCommandService, useClass: SkillCommandServiceStub },
        {
          provide: FileUploadService,
          useValue: {
            pendingUploadsList: signal([]),
            hasActivePendingUploads: signal(false), presigningCount: signal(0), presigningFor: () => 0,
            readyUploadIds,
            // Kept in step with the ids: the composer reads the full upload to
            // record an attachment's filename and size in the draft.
            readyUploads: computed(() =>
              readyUploadIds().map((uploadId) => ({
                uploadId,
                file: new File(['x'], `${uploadId}.pdf`, { type: 'application/pdf' }),
                status: 'ready' as const,
                progress: 100,
              })),
            ),
            clearReadyUploads: () => undefined,
            clearPendingUpload: () => undefined,
            listSessionFiles: async () => [],
            registerKnownFile: () => undefined,
          },
        },
        { provide: ToastService, useValue: { error: () => undefined, warning: () => undefined, info: () => undefined } },
        { provide: ToolService, useValue: {} },
        { provide: ModelService, useClass: ModelServiceStub },
        {
          provide: VoiceChatService,
          useValue: {
            status: signal('idle'),
            isVoiceActive: signal(false),
            agentTranscript: signal(''),
          },
        },
        { provide: SystemPromptsService, useValue: { activePrompt: signal(null) } },
        { provide: Router, useValue: { navigate: () => Promise.resolve(true) } },
        { provide: SteeringService, useClass: SteeringServiceStub },
      ],
    })
      .overrideComponent(ChatInputComponent, {
        set: { imports: [], schemas: [NO_ERRORS_SCHEMA] },
      })
      .compileComponents();

    fixture = TestBed.createComponent(ChatInputComponent);
    component = fixture.componentInstance;
    steering = TestBed.inject(SteeringService) as unknown as SteeringServiceStub;
    fixture.componentRef.setInput('showFileControls', false);
    fixture.componentRef.setInput('showVoiceControl', false);
    fixture.componentRef.setInput('autoFocus', false);
    fixture.componentRef.setInput('sessionId', 'sess-1');

    submitted = [];
    component.messageSubmitted.subscribe((m) => submitted.push(m));

    fixture.detectChanges();
    textarea = fixture.nativeElement.querySelector('textarea') as HTMLTextAreaElement;
  });

  function type(value: string): void {
    textarea.value = value;
    textarea.setSelectionRange(value.length, value.length);
    textarea.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  function pressEnter(): void {
    textarea.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Enter', cancelable: true, bubbles: true }),
    );
    fixture.detectChanges();
  }

  function setStreaming(streaming: boolean): void {
    fixture.componentRef.setInput('isChatLoading', streaming);
    fixture.detectChanges();
  }

  /** Let the fire-and-forget arm request settle. */
  const settle = () => Promise.resolve().then(() => undefined);

  it('arms a queued follow-up against the running turn', async () => {
    setStreaming(true);
    type('use the other file');
    pressEnter();
    await settle();

    expect(steering.armCalls).toHaveLength(1);
    expect(steering.armCalls[0].sessionId).toBe('sess-1');
    expect(steering.armCalls[0].text).toBe('use the other file');
    // The id armed on the backend is the id on the queued entry — that shared
    // id is what makes the ack able to name exactly one composer entry.
    expect(steering.armCalls[0].entryId).toBe(component.queuedMessages()[0].id);
  });

  it('marks the entry armed once the backend confirms', async () => {
    setStreaming(true);
    type('hi');
    pressEnter();
    await settle();
    fixture.detectChanges();

    expect(component.queuedMessages()[0].armed).toBe(true);
  });

  it('leaves the entry unarmed when there was no live turn to steer', async () => {
    steering.armResult = false;
    setStreaming(true);
    type('too late');
    pressEnter();
    await settle();

    // Not an error: it stays queued and the falling edge sends it normally.
    expect(component.queuedMessages()[0].armed).toBeUndefined();
    setStreaming(false);
    expect(submitted.map((m) => m.content)).toEqual(['too late']);
  });

  it('does not arm a follow-up carrying file attachments', async () => {
    readyUploadIds.set(['upload-1']);
    setStreaming(true);
    type('look at this');
    pressEnter();
    await settle();

    // An injection is a text block on the tool-result message; it cannot carry
    // files. Skipping the round trip is what makes that automatic instead of a
    // backend rejection.
    expect(steering.armCalls).toEqual([]);
  });

  it('does not arm a follow-up carrying an @-mention', async () => {
    setStreaming(true);
    type('@Alpha');
    fixture.detectChanges();
    pressEnter();
    type('@Alpha check this');
    pressEnter();
    await settle();

    // A mention picks the Agent that runs a *turn*; a mid-turn injection
    // cannot change which agent is already running.
    expect(steering.armCalls).toEqual([]);
  });

  it('drops the entry when the backend acks the injection', async () => {
    setStreaming(true);
    type('use the other file');
    pressEnter();
    await settle();
    const entryId = component.queuedMessages()[0].id;

    steering.applied.set([entryId]);
    fixture.detectChanges();

    expect(component.queuedMessages()).toEqual([]);
  });

  it('does not also send an acked follow-up at the end of the turn', async () => {
    setStreaming(true);
    type('use the other file');
    pressEnter();
    await settle();

    steering.applied.set([component.queuedMessages()[0].id]);
    fixture.detectChanges();
    setStreaming(false);

    // The whole point: injected once, not injected and then sent again.
    expect(submitted).toEqual([]);
  });

  it('ignores an ack for an entry it does not hold', async () => {
    setStreaming(true);
    type('mine');
    pressEnter();
    await settle();

    steering.applied.set(['some-other-composers-entry']);
    fixture.detectChanges();

    expect(component.queuedMessages().map((q) => q.content)).toEqual(['mine']);
  });

  it('withdraws an entry the user removes from the composer', async () => {
    setStreaming(true);
    type('never mind');
    pressEnter();
    await settle();
    const entryId = component.queuedMessages()[0].id;

    component.removeQueuedMessage(0);

    expect(steering.withdrawCalls).toEqual([{ sessionId: 'sess-1', entryId }]);
    expect(component.queuedMessages()).toEqual([]);
  });

  it('keeps a removed entry removed even if its arm lands afterwards', async () => {
    setStreaming(true);
    type('never mind');
    pressEnter();
    component.removeQueuedMessage(0);
    await settle();
    fixture.detectChanges();

    // The arm resolving must not resurrect an entry the user already took
    // back — it re-reads the queue rather than closing over the entry.
    expect(component.queuedMessages()).toEqual([]);
  });

  it('promises end-of-turn delivery until the turn has used a tool', () => {
    setStreaming(true);
    fixture.detectChanges();
    expect(textarea.getAttribute('placeholder')).toContain('when this response finishes');
  });

  it('promises next-step delivery once the turn has tool boundaries', () => {
    steering.toolsInUse = true;
    setStreaming(true);
    fixture.detectChanges();
    // A turn that calls no tools has nowhere to put an injection, so
    // over-promising here is the failure that teaches users not to trust it.
    expect(textarea.getAttribute('placeholder')).toContain('at the next step');
  });

  it('goes back to the idle placeholder when nothing is streaming', () => {
    steering.toolsInUse = true;
    setStreaming(false);
    expect(textarea.getAttribute('placeholder')).toBe('How can I help you today?');
  });
});


describe('ChatInputComponent — a queue held behind a paused turn (PR-6)', () => {
  let fixture: ComponentFixture<ChatInputComponent>;
  let component: ChatInputComponent;
  let textarea: HTMLTextAreaElement;
  let steering: SteeringServiceStub;
  let submitted: { content: string }[];

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ChatInputComponent],
      providers: [
        { provide: AgentMentionService, useClass: MentionServiceStub },
        { provide: SkillCommandService, useClass: SkillCommandServiceStub },
        {
          provide: FileUploadService,
          useValue: {
            pendingUploadsList: signal([]),
            hasActivePendingUploads: signal(false), presigningCount: signal(0), presigningFor: () => 0,
            readyUploadIds: signal([]),
            readyUploads: signal([]),
            clearReadyUploads: () => undefined,
            clearPendingUpload: () => undefined,
            listSessionFiles: async () => [],
            registerKnownFile: () => undefined,
          },
        },
        { provide: ToastService, useValue: { error: () => undefined, warning: () => undefined, info: () => undefined } },
        { provide: ToolService, useValue: {} },
        { provide: ModelService, useClass: ModelServiceStub },
        {
          provide: VoiceChatService,
          useValue: {
            status: signal('idle'),
            isVoiceActive: signal(false),
            agentTranscript: signal(''),
          },
        },
        { provide: SystemPromptsService, useValue: { activePrompt: signal(null) } },
        { provide: Router, useValue: { navigate: () => Promise.resolve(true) } },
        { provide: SteeringService, useClass: SteeringServiceStub },
      ],
    })
      .overrideComponent(ChatInputComponent, {
        set: { imports: [], schemas: [NO_ERRORS_SCHEMA] },
      })
      .compileComponents();

    fixture = TestBed.createComponent(ChatInputComponent);
    component = fixture.componentInstance;
    steering = TestBed.inject(SteeringService) as unknown as SteeringServiceStub;
    fixture.componentRef.setInput('showFileControls', false);
    fixture.componentRef.setInput('showVoiceControl', false);
    fixture.componentRef.setInput('autoFocus', false);
    fixture.componentRef.setInput('sessionId', 'sess-1');

    submitted = [];
    component.messageSubmitted.subscribe((m) => submitted.push(m));

    fixture.detectChanges();
    textarea = fixture.nativeElement.querySelector('textarea') as HTMLTextAreaElement;
  });

  function type(value: string): void {
    textarea.value = value;
    textarea.setSelectionRange(value.length, value.length);
    textarea.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  function pressEnter(): void {
    textarea.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Enter', cancelable: true, bubbles: true }),
    );
    fixture.detectChanges();
  }

  function setStreaming(streaming: boolean): void {
    fixture.componentRef.setInput('isChatLoading', streaming);
    fixture.detectChanges();
  }

  /** A turn that pauses: the stream closes (loading falls) with a prompt up. */
  function pauseTurn(): void {
    steering.held.set(true);
    setStreaming(false);
  }

  it('queues a follow-up typed AFTER the pause, rather than sending it', () => {
    // The sequence a real user performs, and the one the original PR-6 tests
    // missed: they queued while streaming and then paused. A pause closes the
    // stream, so `isChatLoading` is already false by the time the prompt is on
    // screen — and gating the queue on loading alone routed Enter straight to
    // `submitChatRequest`, firing a brand-new turn that abandoned the paused
    // one. Observed live on dev.
    pauseTurn();

    type('after the greeting, also tell me the day');
    pressEnter();

    expect(submitted).toEqual([]);
    expect(component.queuedMessages().map((q) => q.content)).toEqual([
      'after the greeting, also tell me the day',
    ]);
  });

  it('the touch Send button makes the same decision as Enter while held', () => {
    // Two affordances that disagree about what "send" means is worse than
    // either behaviour on its own.
    component['isCoarsePointer'].set(true);
    pauseTurn();

    type('via the button');
    (fixture.nativeElement.querySelector('button[aria-label="Send message"]') as HTMLButtonElement).click();

    expect(submitted).toEqual([]);
    expect(component.queuedMessages().map((q) => q.content)).toEqual(['via the button']);
  });

  it('does not try to arm an entry queued while paused', async () => {
    // The paused turn released its lease when the stream closed, so there is
    // no inbox to arm against — the entry rides the resume request instead.
    pauseTurn();

    type('rides the resume');
    pressEnter();
    await Promise.resolve();

    expect(steering.armCalls).toEqual([]);
    expect(steering.published.map((e) => e.text)).toEqual(['rides the resume']);
  });

  it('still sends immediately when nothing is paused and nothing is streaming', () => {
    // The ordinary idle path must not become a queue.
    steering.held.set(false);
    setStreaming(false);

    type('just a normal message');
    pressEnter();

    expect(submitted.map((m) => m.content)).toEqual(['just a normal message']);
    expect(component.queuedMessages()).toEqual([]);
  });

  it('does not send a follow-up while a prompt is awaiting an answer', () => {
    setStreaming(true);
    type('actually use the local file');
    pressEnter();

    pauseTurn();

    // Sending here starts a NEW turn, which abandons the paused one the user
    // is in the middle of answering — and can race the resume that follows
    // into the single-flight guard.
    expect(submitted).toEqual([]);
    expect(component.queuedMessages().map((q) => q.content)).toEqual([
      'actually use the local file',
    ]);
  });

  it('flushes as soon as the prompt is dismissed', () => {
    setStreaming(true);
    type('never mind the calendar');
    pressEnter();
    pauseTurn();

    steering.held.set(false);
    fixture.detectChanges();

    // The hold must be bounded by an action the user already has, or a prompt
    // they never answer strands the follow-up forever.
    expect(submitted.map((m) => m.content)).toEqual(['never mind the calendar']);
  });

  it('publishes the queue so the resume request can carry it', () => {
    setStreaming(true);
    type('one');
    pressEnter();
    type('two');
    pressEnter();

    expect(steering.published.map((e) => e.text)).toEqual(['one', 'two']);
    expect(steering.published.map((e) => e.id)).toEqual(
      component.queuedMessages().map((q) => q.id),
    );
  });

  it('stops publishing an entry once it is acked', async () => {
    setStreaming(true);
    type('use the other file');
    pressEnter();
    await Promise.resolve();

    steering.applied.set([component.queuedMessages()[0].id]);
    fixture.detectChanges();

    // A carried entry the resumed turn already injected must not be carried
    // again by a second resume.
    expect(steering.published).toEqual([]);
  });

  it('explains the hold in the placeholder', () => {
    pauseTurn();
    // The turn is not streaming while it is paused, so without this the idle
    // placeholder would promise immediate delivery on the slowest path.
    expect(textarea.getAttribute('placeholder')).toContain('when you answer above');
  });

  it('still flushes normally when nothing is paused', () => {
    setStreaming(true);
    type('ordinary follow-up');
    pressEnter();
    setStreaming(false);

    expect(submitted.map((m) => m.content)).toEqual(['ordinary follow-up']);
  });
});


/**
 * The rotating discovery hints in the empty composer.
 *
 * The contract worth pinning is the accessibility one: the *visible* line
 * cycles, the *accessible* placeholder never does. Everything else here exists
 * so the rotation cannot quietly turn into something that runs forever.
 */
describe('ChatInputComponent — rotating discovery hints', () => {
  let fixture: ComponentFixture<ChatInputComponent>;
  let textarea: HTMLTextAreaElement;
  let mentions: MentionServiceStub;
  let skills: SkillCommandServiceStub;

  /**
   * The line the overlay is painting, or null when the composer has handed the
   * placeholder back to the textarea. Excludes a node still playing its exit
   * animation, which briefly shares the DOM with its replacement.
   */
  function hint(): HTMLElement | null {
    const nodes = fixture.nativeElement.querySelectorAll(
      '.composer-hint:not(.composer-hint-leave)',
    );
    return (nodes[nodes.length - 1] as HTMLElement | undefined) ?? null;
  }

  function hintText(): string | null {
    return hint()?.textContent?.trim() ?? null;
  }

  function tick(): void {
    vi.advanceTimersByTime(4500);
    fixture.detectChanges();
  }

  beforeEach(async () => {
    vi.useFakeTimers();
    await TestBed.configureTestingModule({
      imports: [ChatInputComponent],
      providers: [
        { provide: AgentMentionService, useClass: MentionServiceStub },
        { provide: SkillCommandService, useClass: SkillCommandServiceStub },
        {
          provide: FileUploadService,
          useValue: {
            pendingUploadsList: signal([]),
            hasActivePendingUploads: signal(false), presigningCount: signal(0), presigningFor: () => 0,
            readyUploadIds: signal([]),
            readyUploads: signal([]),
            clearReadyUploads: () => undefined,
            clearPendingUpload: () => undefined,
            listSessionFiles: async () => [],
            registerKnownFile: () => undefined,
          },
        },
        { provide: ToastService, useValue: { error: () => undefined, warning: () => undefined, info: () => undefined } },
        { provide: ToolService, useValue: {} },
        { provide: ModelService, useClass: ModelServiceStub },
        {
          provide: VoiceChatService,
          useValue: {
            status: signal('idle'),
            isVoiceActive: signal(false),
            agentTranscript: signal(''),
          },
        },
        { provide: SystemPromptsService, useValue: { activePrompt: signal(null) } },
        { provide: Router, useValue: { navigate: () => Promise.resolve(true) } },
        { provide: SteeringService, useClass: SteeringServiceStub },
      ],
    })
      .overrideComponent(ChatInputComponent, {
        set: { imports: [], schemas: [NO_ERRORS_SCHEMA] },
      })
      .compileComponents();

    fixture = TestBed.createComponent(ChatInputComponent);
    mentions = TestBed.inject(AgentMentionService) as unknown as MentionServiceStub;
    skills = TestBed.inject(SkillCommandService) as unknown as SkillCommandServiceStub;
    fixture.componentRef.setInput('showFileControls', false);
    fixture.componentRef.setInput('showVoiceControl', false);
    fixture.componentRef.setInput('autoFocus', false);
    fixture.detectChanges();

    textarea = fixture.nativeElement.querySelector('textarea') as HTMLTextAreaElement;
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('paints the idle line first, hidden from assistive tech', () => {
    expect(hintText()).toBe('How can I help you today?');
    expect(hint()?.getAttribute('aria-hidden')).toBe('true');
  });

  it('cycles through the shortcuts a user cannot otherwise discover', () => {
    tick();
    expect(hintText()).toContain('Type @');

    tick();
    expect(hintText()).toContain('Type /');
  });

  it('leaves the accessible placeholder alone while the pixels change', () => {
    tick();
    // The overlay is decoration. A placeholder that rotated with it would
    // re-announce the field every few seconds.
    expect(textarea.getAttribute('placeholder')).toBe('How can I help you today?');
  });

  it('cycles more than once — a single pass is over before anyone looks', () => {
    // 3 hints x 3 passes. Sampling the head of the second pass is what would
    // catch a regression back to stopping after one.
    for (let i = 0; i < 3; i++) tick();
    expect(hintText()).toBe('How can I help you today?');

    tick();
    expect(hintText()).toContain('Type @');
  });

  it('comes to rest on the idle line instead of looping forever', () => {
    // Nothing on screen may auto-update indefinitely without a pause control,
    // so the passes run out and the composer settles.
    for (let i = 0; i < 9; i++) tick();
    expect(hintText()).toBe('How can I help you today?');

    for (let i = 0; i < 4; i++) tick();
    expect(hintText()).toBe('How can I help you today?');
  });

  it('rests in the overlay rather than handing back to the placeholder', () => {
    for (let i = 0; i < 10; i++) tick();

    // Unmounting at rest would exit-animate a copy of the idle line straight
    // off the native placeholder, which spells the same words.
    expect(hint()).not.toBeNull();
    expect(textarea.className).toContain('placeholder:text-transparent');
  });

  it('stops the moment the user starts typing', () => {
    textarea.value = 'h';
    textarea.dispatchEvent(new KeyboardEvent('keydown', { key: 'h', bubbles: true }));
    textarea.dispatchEvent(new Event('input'));
    fixture.detectChanges();

    expect(hint()).toBeNull();

    // And it does not pick back up where it left off if the box is emptied —
    // a hint that returned every time would be pestering, not teaching.
    textarea.value = '';
    textarea.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    tick();
    expect(hintText()).toBe('How can I help you today?');
  });

  it('starts over on a brand-new conversation', () => {
    textarea.value = 'h';
    textarea.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    textarea.value = '';
    textarea.dispatchEvent(new Event('input'));
    fixture.detectChanges();

    fixture.componentRef.setInput('sessionId', 'sess-1');
    fixture.detectChanges();
    fixture.componentRef.setInput('sessionId', null);
    fixture.detectChanges();

    // An empty composer on a new conversation is the one moment the hints are
    // worth showing again.
    tick();
    expect(hintText()).toContain('Type @');
  });

  it('never advertises a shortcut this composer does not offer', () => {
    mentions.mentionable.set([]);
    skills.commands.set([]);
    fixture.detectChanges();

    // With nothing left to teach, the idle string alone is not worth animating
    // — and a `/` hint for a user with no skills opens an empty menu.
    expect(hint()).toBeNull();
    expect(textarea.getAttribute('placeholder')).toBe('How can I help you today?');
  });

  it('yields to the mid-stream placeholder while a turn is running', () => {
    fixture.componentRef.setInput('isChatLoading', true);
    fixture.detectChanges();

    // The streaming placeholder says where a follow-up will land. That is
    // state, and it outranks a discovery hint.
    expect(hint()).toBeNull();
    expect(textarea.getAttribute('placeholder')).toContain('when this response finishes');
  });
});

describe('ChatInputComponent — composer drafts (feedback retry-with-correction)', () => {
  let fixture: ComponentFixture<ChatInputComponent>;
  let component: ChatInputComponent;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ChatInputComponent],
      providers: [
        { provide: AgentMentionService, useClass: MentionServiceStub },
        { provide: SkillCommandService, useClass: SkillCommandServiceStub },
        {
          provide: FileUploadService,
          useValue: {
            pendingUploadsList: signal([]),
            hasActivePendingUploads: signal(false), presigningCount: signal(0), presigningFor: () => 0,
            readyUploadIds: signal([]),
            readyUploads: signal([]),
            clearReadyUploads: () => undefined,
            clearPendingUpload: () => undefined,
            listSessionFiles: async () => [],
            registerKnownFile: () => undefined,
          },
        },
        { provide: ToastService, useValue: { error: () => undefined, warning: () => undefined, info: () => undefined } },
        { provide: ToolService, useValue: {} },
        { provide: ModelService, useClass: ModelServiceStub },
        {
          provide: VoiceChatService,
          useValue: { status: signal('idle'), isVoiceActive: signal(false), agentTranscript: signal('') },
        },
        { provide: SystemPromptsService, useValue: { activePrompt: signal(null) } },
        { provide: Router, useValue: { navigate: () => Promise.resolve(true) } },
        { provide: SteeringService, useClass: SteeringServiceStub },
      ],
    })
      .overrideComponent(ChatInputComponent, { set: { imports: [], schemas: [NO_ERRORS_SCHEMA] } })
      .compileComponents();

    fixture = TestBed.createComponent(ChatInputComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('showFileControls', false);
    fixture.componentRef.setInput('showVoiceControl', false);
    fixture.componentRef.setInput('autoFocus', false);
    fixture.componentRef.setInput('sessionId', 's1');
    fixture.detectChanges();
  });

  it('takes a draft for its own session into the textarea without submitting', () => {
    const drafts = TestBed.inject(ComposerDraftService);
    let submitted = 0;
    component.messageSubmitted.subscribe(() => submitted++);

    drafts.request('s1', 'That answer ignored my instructions. ');
    fixture.detectChanges();

    expect(component.userInput()).toBe('That answer ignored my instructions. ');
    const textarea = fixture.nativeElement.querySelector('textarea') as HTMLTextAreaElement;
    expect(textarea.value).toBe('That answer ignored my instructions. ');
    expect(drafts.pending()).toBeNull();
    expect(submitted).toBe(0);
  });

  it('leaves another session\'s draft alone', () => {
    const drafts = TestBed.inject(ComposerDraftService);
    drafts.request('s2', 'not mine');
    fixture.detectChanges();
    expect(component.userInput()).toBe('');
    expect(drafts.pending()?.text).toBe('not mine');
  });
});

describe('ChatInputComponent — unsent text survives leaving the conversation', () => {
  let fixture: ComponentFixture<ChatInputComponent>;
  let component: ChatInputComponent;
  let textarea: HTMLTextAreaElement;

  /** Live "ready" uploads the stubbed FileUploadService reports, per test. */
  let stubReadyUploads: { uploadId: string; file: File; status: 'ready'; progress: number }[];
  /** What `GET /files?sessionId=` answers, and what it was asked about. */
  let stubSessionFiles: FileMetadata[];
  let listedSessions: string[];
  let listSessionFilesImpl: (sessionId: string) => Promise<FileMetadata[]>;

  function serverFile(uploadId: string, sessionId = 'staged-1'): FileMetadata {
    return {
      uploadId,
      filename: `${uploadId}.pdf`,
      mimeType: 'application/pdf',
      sizeBytes: 2048,
      sessionId,
      status: 'ready',
      createdAt: '2026-09-21T00:00:00Z',
    };
  }

  function readyUpload(uploadId: string) {
    return {
      uploadId,
      file: new File(['x'], `${uploadId}.pdf`, { type: 'application/pdf' }),
      status: 'ready' as const,
      progress: 100,
    };
  }

  async function mount(draftKey: string | null): Promise<void> {
    TestBed.resetTestingModule();
    const readyUploads = signal(stubReadyUploads);
    await TestBed.configureTestingModule({
      imports: [ChatInputComponent],
      providers: [
        { provide: AgentMentionService, useClass: MentionServiceStub },
        { provide: SkillCommandService, useClass: SkillCommandServiceStub },
        {
          provide: FileUploadService,
          useValue: {
            pendingUploadsList: readyUploads,
            hasActivePendingUploads: signal(false), presigningCount: signal(0), presigningFor: () => 0,
            readyUploadIds: computed(() => readyUploads().map((u) => u.uploadId)),
            readyUploads,
            clearReadyUploads: () => readyUploads.set([]),
            clearPendingUpload: (uploadId: string) =>
              readyUploads.update((list) => list.filter((u) => u.uploadId !== uploadId)),
            registerKnownFile: () => undefined,
            listSessionFiles: (sessionId: string) => {
              listedSessions.push(sessionId);
              return listSessionFilesImpl(sessionId);
            },
          },
        },
        { provide: ToastService, useValue: { error: () => undefined, warning: () => undefined, info: () => undefined } },
        { provide: ToolService, useValue: {} },
        { provide: ModelService, useClass: ModelServiceStub },
        {
          provide: VoiceChatService,
          useValue: { status: signal('idle'), isVoiceActive: signal(false), agentTranscript: signal('') },
        },
        { provide: SystemPromptsService, useValue: { activePrompt: signal(null) } },
        { provide: Router, useValue: { navigate: () => Promise.resolve(true) } },
        { provide: SteeringService, useClass: SteeringServiceStub },
      ],
    })
      .overrideComponent(ChatInputComponent, { set: { imports: [], schemas: [NO_ERRORS_SCHEMA] } })
      .compileComponents();

    fixture = TestBed.createComponent(ChatInputComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('showFileControls', false);
    fixture.componentRef.setInput('showVoiceControl', false);
    fixture.componentRef.setInput('autoFocus', false);
    fixture.componentRef.setInput('sessionId', draftKey);
    fixture.componentRef.setInput('draftKey', draftKey);
    fixture.detectChanges();
    textarea = fixture.nativeElement.querySelector('textarea') as HTMLTextAreaElement;
  }

  /** Type into the textarea the way the DOM does. */
  function type(value: string): void {
    textarea.value = value;
    textarea.setSelectionRange(value.length, value.length);
    textarea.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  /** Let the background reconcile resolve, then flush what it changed. */
  async function settleMicrotasks(): Promise<void> {
    await Promise.resolve();
    await Promise.resolve();
    fixture.detectChanges();
  }

  beforeEach(() => {
    localStorage.clear();
    stubReadyUploads = [];
    stubSessionFiles = [];
    listedSessions = [];
    listSessionFilesImpl = async () => stubSessionFiles;
  });

  afterEach(() => {
    localStorage.clear();
  });

  it('reinstates the draft when the composer comes back to the conversation', async () => {
    await mount('s1');
    type('where was I');

    // Navigating away and back: the component is torn down and rebuilt.
    await mount('s1');

    expect(component.userInput()).toBe('where was I');
    expect(textarea.value).toBe('where was I');
  });

  it('opens a conversation the user never typed in with an empty composer', async () => {
    await mount('s1');
    type('only in s1');

    await mount('s2');

    expect(component.userInput()).toBe('');
  });

  it('files the outgoing text under the conversation being left, not the one arriving', async () => {
    await mount('s1');
    type('belongs to s1');

    // The live swap: one component instance, `draftKey` changing underneath it.
    fixture.componentRef.setInput('draftKey', 's2');
    fixture.detectChanges();
    expect(component.userInput()).toBe('');

    fixture.componentRef.setInput('draftKey', 's1');
    fixture.detectChanges();
    expect(component.userInput()).toBe('belongs to s1');
  });

  it('swaps in the other conversation\'s draft rather than carrying text across', async () => {
    await mount('s1');
    type('question for s1');
    fixture.componentRef.setInput('draftKey', 's2');
    fixture.detectChanges();
    type('question for s2');

    fixture.componentRef.setInput('draftKey', 's1');
    fixture.detectChanges();

    expect(component.userInput()).toBe('question for s1');
  });

  it('forgets the new-conversation draft when the first send tears the composer down', async () => {
    await mount(NEW_CONVERSATION_DRAFT_KEY);
    type('first message');

    // The empty state's composer is replaced by the compact one on the first
    // send, so it is destroyed before another change detection pass can run
    // its draft effect.
    component.submitChatRequest();
    fixture.destroy();

    await mount(NEW_CONVERSATION_DRAFT_KEY);
    expect(component.userInput()).toBe('');
  });

  it('forgets the draft once the message is sent', async () => {
    await mount('s1');
    type('about to send');

    component.submitChatRequest();
    fixture.detectChanges();

    await mount('s1');
    expect(component.userInput()).toBe('');
  });

  it('brings an undelivered follow-up back as composer text, not as a chip', async () => {
    await mount('s1');
    fixture.componentRef.setInput('isChatLoading', true);
    fixture.detectChanges();
    type('a follow-up');

    textarea.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', cancelable: true, bubbles: true }));
    fixture.detectChanges();
    expect(component.queuedMessages().length).toBe(1);

    await mount('s1');

    // A chip would promise delivery at the end of a turn this component never
    // saw start, so the flush edge never comes and it would sit there forever.
    expect(component.queuedMessages()).toEqual([]);
    expect(component.userInput()).toBe('a follow-up');
  });

  it('puts queued follow-ups ahead of the live text, in the order they were typed', async () => {
    await mount('s1');
    fixture.componentRef.setInput('isChatLoading', true);
    fixture.detectChanges();

    type('first');
    textarea.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', cancelable: true, bubbles: true }));
    fixture.detectChanges();
    type('second');
    textarea.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', cancelable: true, bubbles: true }));
    fixture.detectChanges();
    type('still being typed');

    await mount('s1');

    expect(component.userInput()).toBe('first\n\nsecond\n\nstill being typed');
  });

  it('does not bring back a follow-up the backend confirmed it holds', async () => {
    await mount('s1');
    fixture.componentRef.setInput('isChatLoading', true);
    fixture.detectChanges();
    type('already delivered');

    textarea.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', cancelable: true, bubbles: true }));
    fixture.detectChanges();
    // The arm lands: the backend is holding this text against the running turn,
    // so restoring it would be the duplicate.
    component.queuedMessages.update((queue) => queue.map((entry) => ({ ...entry, armed: true })));
    fixture.detectChanges();

    await mount('s1');

    expect(component.userInput()).toBe('');
  });

  it('keeps the new-conversation composer separate from any session', async () => {
    await mount(NEW_CONVERSATION_DRAFT_KEY);
    type('a thought, before I pick a thread');

    await mount('s1');
    expect(component.userInput()).toBe('');

    await mount(NEW_CONVERSATION_DRAFT_KEY);
    expect(component.userInput()).toBe('a thought, before I pick a thread');
  });

  it('remembers nothing for a placement that opts out', async () => {
    await mount(null);
    type('throwaway preview text');

    expect(localStorage.length).toBe(0);
  });

  // -- attachments ---------------------------------------------------------

  it('brings back the files attached to a conversation', async () => {
    stubReadyUploads = [readyUpload('u1'), readyUpload('u2')];
    await mount('s1');
    type('have a look at these');

    stubReadyUploads = [];
    stubSessionFiles = [serverFile('u1', 's1'), serverFile('u2', 's1')];
    await mount('s1');
    await settleMicrotasks();

    expect(component.restoredAttachments().map((a) => a.uploadId)).toEqual(['u1', 'u2']);
    expect(component.attachmentIds()).toEqual(['u1', 'u2']);
  });

  it('sends the restored ids rather than showing a card that does not travel', async () => {
    stubReadyUploads = [readyUpload('u1')];
    await mount('s1');
    type('about the attached file');

    stubReadyUploads = [];
    stubSessionFiles = [serverFile('u1', 's1')];
    await mount('s1');
    await settleMicrotasks();

    const sent: { fileUploadIds?: string[] }[] = [];
    component.messageSubmitted.subscribe((m) => sent.push(m));
    component.submitChatRequest();

    expect(sent[0].fileUploadIds).toEqual(['u1']);
    expect(component.restoredAttachments()).toEqual([]);
  });

  it('drops a restored attachment the server no longer confirms', async () => {
    stubReadyUploads = [readyUpload('u1'), readyUpload('u2')];
    await mount('s1');
    type('two files');

    // u2 was deleted from the file browser in the meantime. Held open so the
    // pre-reconcile frame is observable rather than a race with the mount.
    stubReadyUploads = [];
    let release!: (files: FileMetadata[]) => void;
    listSessionFilesImpl = () => new Promise((resolve) => (release = resolve));
    await mount('s1');

    // Painted straight from storage — the cards do not wait on the round trip.
    expect(component.restoredAttachments().map((a) => a.uploadId)).toEqual(['u1', 'u2']);

    release([serverFile('u1', 's1')]);
    await settleMicrotasks();

    expect(component.restoredAttachments().map((a) => a.uploadId)).toEqual(['u1']);
  });

  it('keeps the cached cards when the reconcile itself fails', async () => {
    stubReadyUploads = [readyUpload('u1')];
    await mount('s1');
    type('one file');

    stubReadyUploads = [];
    listSessionFilesImpl = async () => {
      throw new Error('network');
    };
    await mount('s1');
    await settleMicrotasks();

    // A blip must not silently strip an attachment; the send re-checks anyway.
    expect(component.restoredAttachments().map((a) => a.uploadId)).toEqual(['u1']);
  });

  it('lets a restored attachment be taken off the composer', async () => {
    stubReadyUploads = [readyUpload('u1')];
    await mount('s1');
    type('one file');

    stubReadyUploads = [];
    stubSessionFiles = [serverFile('u1', 's1')];
    await mount('s1');
    await settleMicrotasks();

    component.onFileRemove('u1');
    fixture.detectChanges();

    expect(component.attachmentIds()).toEqual([]);
    await mount('s1');
    await settleMicrotasks();
    expect(component.restoredAttachments()).toEqual([]);
  });

  it('does not carry one conversation\'s attachments into another', async () => {
    stubReadyUploads = [readyUpload('u1')];
    await mount('s1');
    type('for s1 only');

    fixture.componentRef.setInput('draftKey', 's2');
    fixture.componentRef.setInput('sessionId', 's2');
    fixture.detectChanges();

    expect(component.attachmentIds()).toEqual([]);
  });

  it('carries the attachments of a follow-up queued behind a streaming turn', async () => {
    stubReadyUploads = [readyUpload('u1')];
    await mount('s1');
    fixture.componentRef.setInput('isChatLoading', true);
    fixture.detectChanges();
    type('what does this say');
    textarea.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', cancelable: true, bubbles: true }));
    fixture.detectChanges();

    stubReadyUploads = [];
    stubSessionFiles = [serverFile('u1', 's1')];
    await mount('s1');
    await settleMicrotasks();

    // The question comes back with the file it was about, not without it.
    expect(component.userInput()).toBe('what does this say');
    expect(component.attachmentIds()).toEqual(['u1']);
  });

  // -- mentions -------------------------------------------------------------

  it('re-binds a restored `@`-mention to the current Agent row', async () => {
    await mount('s1');
    type('@Al');
    component.onMentionPicked(AGENTS[0]);
    fixture.detectChanges();

    await mount('s1');

    expect(component.mentionedAgent()?.agentId).toBe('a1');
    const sent: { mentionAgentId?: string }[] = [];
    component.messageSubmitted.subscribe((m) => sent.push(m));
    component.submitChatRequest();
    expect(sent[0].mentionAgentId).toBe('a1');
  });

  it('does not re-bind an Agent that is no longer offered', async () => {
    await mount('s1');
    type('@Al');
    component.onMentionPicked({ agentId: 'gone', name: 'Deleted', group: 'own' });
    fixture.detectChanges();

    await mount('s1');

    // The id resolves against a live list, so an Agent that was deleted or
    // unshared comes back as prose rather than as a binding the send rejects.
    expect(component.mentionedAgent()).toBeNull();
  });

  it('drops a pending `@`-mention when the conversation changes under it', async () => {
    await mount('s1');
    type('@Al');
    component.onMentionPicked(AGENTS[0]);
    fixture.detectChanges();
    expect(component.mentionedAgent()).not.toBeNull();

    fixture.componentRef.setInput('draftKey', 's2');
    fixture.detectChanges();

    expect(component.mentionedAgent()).toBeNull();
  });
});


describe('ChatInputComponent — compact layout, touch and first-send handoff', () => {
  let fixture: ComponentFixture<ChatInputComponent>;
  let component: ChatInputComponent;
  let textarea: HTMLTextAreaElement;
  let submitted: Array<{ content: string }>;
  let handoff: ComposerHandoffService;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ChatInputComponent],
      providers: [
        {
          provide: FileUploadService,
          useValue: {
            pendingUploadsList: signal([]),
            hasActivePendingUploads: signal(false), presigningCount: signal(0), presigningFor: () => 0,
            readyUploadIds: signal([]),
            readyUploads: signal([]),
            clearReadyUploads: () => undefined,
            clearPendingUpload: () => undefined,
            listSessionFiles: async () => [],
            registerKnownFile: () => undefined,
          },
        },
        { provide: ToastService, useValue: { error: () => undefined, warning: () => undefined, info: () => undefined } },
        { provide: ToolService, useValue: {} },
        { provide: ModelService, useClass: ModelServiceStub },
        {
          provide: VoiceChatService,
          useValue: { status: signal('idle'), isVoiceActive: signal(false), agentTranscript: signal('') },
        },
        { provide: SystemPromptsService, useValue: { activePrompt: signal(null) } },
        { provide: Router, useValue: { navigate: () => Promise.resolve(true) } },
        { provide: SteeringService, useClass: SteeringServiceStub },
      ],
    })
      .overrideComponent(ChatInputComponent, {
        set: { imports: [], schemas: [NO_ERRORS_SCHEMA] },
      })
      .compileComponents();

    handoff = TestBed.inject(ComposerHandoffService);
    fixture = TestBed.createComponent(ChatInputComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('showFileControls', false);
    fixture.componentRef.setInput('showVoiceControl', false);
    fixture.componentRef.setInput('autoFocus', false);
    submitted = [];
    component.messageSubmitted.subscribe((m) => submitted.push(m));
  });

  function render(compact: boolean): void {
    fixture.componentRef.setInput('compact', compact);
    fixture.detectChanges();
    textarea = fixture.nativeElement.querySelector('textarea') as HTMLTextAreaElement;
  }

  function type(value: string): void {
    textarea.value = value;
    textarea.setSelectionRange(value.length, value.length);
    textarea.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  function pressEnter(): KeyboardEvent {
    const event = new KeyboardEvent('keydown', { key: 'Enter', cancelable: true, bubbles: true });
    textarea.dispatchEvent(event);
    fixture.detectChanges();
    return event;
  }

  const row = () => fixture.nativeElement.querySelector('.composer-row') as HTMLElement;

  it('is one row in compact, and stacked in the empty state', () => {
    render(true);
    expect(row().classList).not.toContain('composer-row--stacked');

    fixture.componentRef.setInput('compact', false);
    fixture.detectChanges();
    expect(row().classList).toContain('composer-row--stacked');
    expect(row().classList).toContain('composer-row--full');
  });

  it('unfolds a compact draft once it wraps, and folds back only when it is empty', async () => {
    render(true);
    type('first line\nsecond line');
    expect(component['unfolded']()).toBe(true);
    await fixture.whenStable();
    expect(row().classList).toContain('composer-row--stacked');

    // Shortening it back onto one line does not fold: that would flicker at the wrap point.
    type('first line');
    expect(component['unfolded']()).toBe(true);

    type('');
    await fixture.whenStable();
    fixture.detectChanges();
    expect(component['unfolded']()).toBe(false);
  });

  it('never unfolds in the empty state, which is stacked already', () => {
    render(false);
    type('first line\nsecond line');
    expect(component['unfolded']()).toBe(false);
  });

  it('puts the model picker under the shell in both the empty state and compact', () => {
    render(false);
    expect(fixture.nativeElement.querySelector('.composer-tools app-model-dropdown')).toBeNull();
    expect(fixture.nativeElement.querySelector('app-model-dropdown[size="compact"]')).not.toBeNull();

    fixture.componentRef.setInput('compact', true);
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.composer-tools app-model-dropdown')).toBeNull();
    expect(fixture.nativeElement.querySelector('app-model-dropdown[size="compact"]')).not.toBeNull();
  });

  it('on touch, return adds a line and a Send button appears once there is text', () => {
    render(true);
    component['isCoarsePointer'].set(true);
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('button[aria-label="Send message"]')).toBeNull();

    type('hello');
    const enter = pressEnter();
    expect(enter.defaultPrevented).toBe(false);
    expect(submitted).toEqual([]);

    (fixture.nativeElement.querySelector('button[aria-label="Send message"]') as HTMLButtonElement).click();
    expect(submitted.map((m) => m.content)).toEqual(['hello']);
  });

  it('the empty-state composer leaves its height for the compact one on send', () => {
    render(false);
    const leave = vi.spyOn(handoff, 'leave');
    type('first question');
    pressEnter();
    expect(leave).toHaveBeenCalledTimes(1);
  });

  it('a compact composer does not leave a handoff when it sends', () => {
    render(true);
    const leave = vi.spyOn(handoff, 'leave');
    type('follow-up');
    pressEnter();
    expect(leave).not.toHaveBeenCalled();
  });
});

describe('ComposerHandoffService', () => {
  it('hands a height over once, and only while it is fresh', () => {
    vi.useFakeTimers();
    try {
      const service = new ComposerHandoffService();
      service.leave(132);
      expect(service.take()).toBe(132);
      expect(service.take()).toBeNull();

      service.leave(132);
      vi.advanceTimersByTime(2500);
      expect(service.take()).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('spliceDictation', () => {
  it('pads with a space only where the neighbours lack whitespace', () => {
    expect(spliceDictation({ before: 'Hi', after: 'there' }, 'you')).toEqual({
      value: 'Hi you there',
      caret: 6,
    });
    expect(spliceDictation({ before: 'Hi ', after: ' there' }, 'you')).toEqual({
      value: 'Hi you there',
      caret: 6,
    });
    expect(spliceDictation({ before: '', after: '' }, '  Hello.  ')).toEqual({
      value: 'Hello.',
      caret: 6,
    });
  });

  it('leaves the text alone when nothing was heard', () => {
    expect(spliceDictation({ before: 'a', after: 'b' }, '   ')).toEqual({ value: 'ab', caret: 1 });
  });
});

/** DictationService as a DI stand-in: the test drives status, transcript and the end. */
class DictationServiceStub {
  readonly status = signal<DictationStatus>('idle');
  readonly levels = signal<number[]>([0, 0.5, 1]);
  readonly unavailable = signal(false);
  readonly isSupported = signal(true);
  readonly transcript = signal('');
  readonly isActive = computed(() => this.status() !== 'idle');
  handlers: DictationHandlers | null = null;
  startError: Error | null = null;

  readonly start = vi.fn(async (handlers: DictationHandlers) => {
    if (this.startError) throw this.startError;
    this.handlers = handlers;
    this.status.set('listening');
  });
  readonly finish = vi.fn(() => this.status.set('finishing'));
  readonly cancel = vi.fn(() => {
    this.status.set('idle');
    this.transcript.set('');
  });

  /** The server's `done`: what DictationService does when Done completes. */
  end(text: string, reason: DictationEndReason = 'stopped'): void {
    const handlers = this.handlers;
    this.handlers = null;
    this.status.set('idle');
    this.transcript.set('');
    handlers?.onEnd(text, reason);
  }
}

describe('ChatInputComponent — dictation', () => {
  let fixture: ComponentFixture<ChatInputComponent>;
  let component: ChatInputComponent;
  let textarea: HTMLTextAreaElement;
  let dictation: DictationServiceStub;
  let toast: { error: ReturnType<typeof vi.fn>; warning: ReturnType<typeof vi.fn>; info: ReturnType<typeof vi.fn> };
  let voiceActive: ReturnType<typeof signal<boolean>>;

  beforeEach(async () => {
    dictation = new DictationServiceStub();
    toast = { error: vi.fn(), warning: vi.fn(), info: vi.fn() };
    voiceActive = signal(false);
    await TestBed.configureTestingModule({
      imports: [ChatInputComponent],
      providers: [
        { provide: AgentMentionService, useClass: MentionServiceStub },
        { provide: SkillCommandService, useClass: SkillCommandServiceStub },
        {
          provide: FileUploadService,
          useValue: {
            pendingUploadsList: signal([]),
            hasActivePendingUploads: signal(false), presigningCount: signal(0), presigningFor: () => 0,
            readyUploadIds: signal([]),
            readyUploads: signal([]),
            clearReadyUploads: () => undefined,
            clearPendingUpload: () => undefined,
            listSessionFiles: async () => [],
            registerKnownFile: () => undefined,
          },
        },
        { provide: ToastService, useValue: toast },
        { provide: ToolService, useValue: {} },
        { provide: ModelService, useClass: ModelServiceStub },
        {
          provide: VoiceChatService,
          useValue: { status: signal('idle'), isVoiceActive: voiceActive, agentTranscript: signal('') },
        },
        { provide: DictationService, useValue: dictation },
        { provide: SystemPromptsService, useValue: { activePrompt: signal(null) } },
        { provide: Router, useValue: { navigate: () => Promise.resolve(true) } },
        { provide: SteeringService, useClass: SteeringServiceStub },
      ],
    })
      .overrideComponent(ChatInputComponent, {
        set: { imports: [], schemas: [NO_ERRORS_SCHEMA] },
      })
      .compileComponents();

    fixture = TestBed.createComponent(ChatInputComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('showFileControls', false);
    fixture.componentRef.setInput('showVoiceControl', false);
    fixture.componentRef.setInput('autoFocus', false);
    fixture.detectChanges();
    textarea = fixture.nativeElement.querySelector('textarea') as HTMLTextAreaElement;
  });

  function type(value: string, caret = value.length): void {
    textarea.value = value;
    textarea.dispatchEvent(new Event('input'));
    textarea.setSelectionRange(caret, caret);
    fixture.detectChanges();
  }

  function button(label: string): HTMLButtonElement | null {
    return fixture.nativeElement.querySelector(`button[aria-label="${label}"]`);
  }

  async function startDictating(): Promise<void> {
    button('Dictate')!.click();
    await fixture.whenStable();
    fixture.detectChanges();
  }

  function hear(text: string): void {
    dictation.transcript.set(text);
    fixture.detectChanges();
  }

  it('offers Dictate only where the browser can record and the server allows it', () => {
    expect(button('Dictate')).not.toBeNull();

    dictation.unavailable.set(true);
    fixture.detectChanges();
    expect(button('Dictate')).toBeNull();

    dictation.unavailable.set(false);
    fixture.componentRef.setInput('showDictationControl', false);
    fixture.detectChanges();
    expect(button('Dictate')).toBeNull();
  });

  it('is disabled while voice mode is live', () => {
    voiceActive.set(true);
    fixture.detectChanges();
    expect(button('Dictate')!.disabled).toBe(true);
  });

  it('previews the transcript at the caret, read-only, without touching the typed text', async () => {
    type('Please  tomorrow', 7);
    await startDictating();

    expect(dictation.start).toHaveBeenCalledTimes(1);
    expect(textarea.readOnly).toBe(true);
    expect(textarea.classList).toContain('italic');
    expect(button('Cancel dictation')).not.toBeNull();
    expect(button('Insert dictated text')).not.toBeNull();

    hear('email the dean');
    expect(textarea.value).toBe('Please email the dean tomorrow');
    expect(component.userInput()).toBe('Please  tomorrow');
  });

  it('Done inserts the final text at the anchor and puts the caret after it', async () => {
    type('Hi');
    await startDictating();
    hear('there');

    button('Insert dictated text')!.click();
    expect(dictation.finish).toHaveBeenCalledTimes(1);

    dictation.end('there friend.');
    fixture.detectChanges();

    expect(component.userInput()).toBe('Hi there friend.');
    expect(textarea.value).toBe('Hi there friend.');
    expect(textarea.readOnly).toBe(false);
    expect(textarea.selectionStart).toBe('Hi there friend.'.length);
    expect(button('Dictate')).not.toBeNull();
  });

  it('Cancel restores the composer exactly', async () => {
    type('Keep me');
    await startDictating();
    hear('throw this away');

    button('Cancel dictation')!.click();
    fixture.detectChanges();

    expect(dictation.cancel).toHaveBeenCalledTimes(1);
    expect(component.userInput()).toBe('Keep me');
    expect(textarea.value).toBe('Keep me');
    expect(textarea.readOnly).toBe(false);
  });

  it('Enter finishes and Escape cancels, and neither sends', async () => {
    const sent: unknown[] = [];
    component.messageSubmitted.subscribe(message => sent.push(message));
    type('Draft');
    await startDictating();

    textarea.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', cancelable: true }));
    expect(dictation.finish).toHaveBeenCalledTimes(1);
    dictation.end('more words');
    fixture.detectChanges();

    await startDictating();
    textarea.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }));
    expect(dictation.cancel).toHaveBeenCalledTimes(1);

    expect(sent).toEqual([]);
    expect(component.userInput()).toBe('Draft more words');
  });

  it('an empty dictation leaves the text as it was', async () => {
    type('Unchanged');
    await startDictating();
    dictation.end('   ');
    fixture.detectChanges();
    expect(component.userInput()).toBe('Unchanged');
    expect(textarea.value).toBe('Unchanged');
  });

  it('says so when the environment has dictation switched off', async () => {
    dictation.startError = new DictationUnavailableError();
    type('Still here');
    await startDictating();

    expect(toast.info).toHaveBeenCalledWith('Dictation', 'Dictation is not available here.');
    expect(textarea.readOnly).toBe(false);
    expect(textarea.value).toBe('Still here');
  });

  it('a failure mid-dictation surfaces the message and restores the composer', async () => {
    type('Before');
    await startDictating();
    hear('lost words');

    const handlers = dictation.handlers!;
    dictation.status.set('idle');
    handlers.onError('Dictation was interrupted.');
    fixture.detectChanges();

    expect(toast.error).toHaveBeenCalledWith('Dictation', 'Dictation was interrupted.');
    expect(textarea.value).toBe('Before');
    expect(component.userInput()).toBe('Before');
  });

  it('a time-limit end still inserts, and explains why it stopped', async () => {
    await startDictating();
    dictation.end('long speech', 'limit');
    fixture.detectChanges();
    expect(component.userInput()).toBe('long speech');
    expect(toast.info).toHaveBeenCalledWith('Dictation', 'Dictation stopped at its time limit.');
  });
});

describe('ChatInputComponent voice mode options', () => {
  let fixture: ComponentFixture<ChatInputComponent>;
  let component: ChatInputComponent;
  let status: ReturnType<typeof signal<'idle' | 'listening' | 'speaking' | 'connecting'>>;
  let isVoiceActive: ReturnType<typeof signal<boolean>>;
  let voiceId: ReturnType<typeof signal<string>>;
  let setVoice: ReturnType<typeof vi.fn>;
  let inputDeviceId: ReturnType<typeof signal<string | null>>;
  let setInputDevice: ReturnType<typeof vi.fn>;
  let devices: { deviceId: string; label: string }[];

  beforeEach(async () => {
    status = signal<'idle' | 'listening' | 'speaking' | 'connecting'>('idle');
    isVoiceActive = signal(false);
    voiceId = signal('tiffany');
    setVoice = vi.fn(async (id: string) => voiceId.set(id));
    inputDeviceId = signal<string | null>(null);
    setInputDevice = vi.fn((id: string | null) => inputDeviceId.set(id));
    devices = [];

    await TestBed.configureTestingModule({
      imports: [ChatInputComponent],
      providers: [
        { provide: AgentMentionService, useClass: MentionServiceStub },
        { provide: SkillCommandService, useClass: SkillCommandServiceStub },
        {
          provide: FileUploadService,
          useValue: {
            pendingUploadsList: signal([]),
            hasActivePendingUploads: signal(false), presigningCount: signal(0), presigningFor: () => 0,
            readyUploadIds: signal([]),
            readyUploads: signal([]),
            clearReadyUploads: () => undefined,
            clearPendingUpload: () => undefined,
            listSessionFiles: async () => [],
            registerKnownFile: () => undefined,
          },
        },
        { provide: ToastService, useValue: { error: () => undefined, warning: () => undefined, info: () => undefined } },
        { provide: ToolService, useValue: {} },
        { provide: ModelService, useClass: ModelServiceStub },
        {
          provide: VoiceChatService,
          useValue: {
            status,
            isVoiceActive,
            agentTranscript: signal(''),
            voiceId,
            voice: computed(() => findVoice(voiceId())!),
            setVoice,
            connect: vi.fn(async () => undefined),
            disconnect: vi.fn(async () => undefined),
          },
        },
        {
          provide: AudioRecorderService,
          useValue: {
            // DictationService (real, root-provided) reads these two.
            isSupported: signal(false),
            isRecording: signal(false),
            inputDeviceId,
            setInputDevice,
            listInputDevices: vi.fn(async () => devices),
          },
        },
        { provide: SystemPromptsService, useValue: { activePrompt: signal(null) } },
        { provide: Router, useValue: { navigate: () => Promise.resolve(true) } },
        { provide: SteeringService, useClass: SteeringServiceStub },
      ],
    })
      // The CDK menu directives stay real so the options menu actually opens;
      // every child component is stubbed out as in the other suites.
      .overrideComponent(ChatInputComponent, {
        set: { imports: [CdkMenu, CdkMenuItem, CdkMenuTrigger], schemas: [NO_ERRORS_SCHEMA] },
      })
      .compileComponents();

    fixture = TestBed.createComponent(ChatInputComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('showFileControls', false);
    fixture.componentRef.setInput('showVoiceControl', true);
    fixture.componentRef.setInput('autoFocus', false);
    fixture.componentRef.setInput('sessionId', 's1');
    fixture.detectChanges();
  });

  afterEach(() => {
    document.querySelectorAll('.cdk-overlay-container').forEach((el) => el.remove());
  });

  const control = () => fixture.nativeElement.querySelector('.voice-control') as HTMLElement;
  const trigger = () => fixture.nativeElement.querySelector('.voice-menu-trigger') as HTMLButtonElement | null;
  const menu = () => document.querySelector('.voice-menu') as HTMLElement | null;

  async function openMenu(): Promise<void> {
    trigger()!.click();
    fixture.detectChanges();
    await fixture.whenStable();
    // The device list lands a microtask after the menu opens.
    await new Promise((resolve) => setTimeout(resolve, 0));
    fixture.detectChanges();
  }

  it('is a split control: the waveform and an options chevron, one bar per path so they can animate', () => {
    expect(control()).not.toBeNull();
    expect(control().classList).toContain('voice-control--idle');
    expect(control().querySelectorAll('.voice-wave-bar').length).toBe(5);
    expect(trigger()).not.toBeNull();
    expect(trigger()!.getAttribute('aria-haspopup')).toBe('menu');
    expect(trigger()!.getAttribute('aria-expanded')).toBe('false');
  });

  it('drops the chevron while a session is live, because the options are fixed at connect', () => {
    status.set('listening');
    isVoiceActive.set(true);
    fixture.detectChanges();
    expect(control().classList).not.toContain('voice-control--idle');
    expect(trigger()).toBeNull();
  });

  it('opens the options menu naming the current voice and microphone', async () => {
    await openMenu();
    expect(trigger()!.getAttribute('aria-expanded')).toBe('true');
    const items = menu()!;
    expect(items.querySelector('[data-testid="voice-picker-trigger"]')!.textContent).toContain('Tiffany · English (US)');
    expect(items.querySelector('[data-testid="microphone-picker-trigger"]')!.textContent).toContain('System default');
  });

  it('lists every voice grouped by language and persists the choice through the voice service', async () => {
    await openMenu();
    (menu()!.querySelector('[data-testid="voice-picker-trigger"]') as HTMLButtonElement).click();
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    const picker = document.querySelector('[data-testid="voice-picker"]')!;
    const options = Array.from(picker.querySelectorAll('[data-voice-id]'));
    expect(options.length).toBe(NOVA_SONIC_VOICES.length);
    expect(picker.textContent).toContain('French');
    expect(picker.querySelector('[data-voice-id="tiffany"]')!.getAttribute('aria-checked')).toBe('true');

    (picker.querySelector('[data-voice-id="carlos"]') as HTMLButtonElement).click();
    expect(setVoice).toHaveBeenCalledWith('carlos');
  });

  it('shows "No devices found" when there is no microphone, and the devices when there are', async () => {
    await openMenu();
    (menu()!.querySelector('[data-testid="microphone-picker-trigger"]') as HTMLButtonElement).click();
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(document.querySelector('[data-testid="microphone-picker"]')!.textContent).toContain('No devices found');
  });

  it('lets the user pick a microphone, and says when labels need a permission grant first', async () => {
    devices = [
      { deviceId: 'dev-1', label: '' },
      { deviceId: 'dev-2', label: '' },
    ];
    await openMenu();
    (menu()!.querySelector('[data-testid="microphone-picker-trigger"]') as HTMLButtonElement).click();
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    const picker = document.querySelector('[data-testid="microphone-picker"]')!;
    expect(picker.textContent).toContain('Allow microphone access once');
    expect(picker.querySelector('[data-device-id="dev-2"]')!.textContent).toContain('Microphone 2');

    (picker.querySelector('[data-device-id="dev-2"]') as HTMLButtonElement).click();
    expect(setInputDevice).toHaveBeenCalledWith('dev-2');
  });

  it('can start the conversation from the menu too', async () => {
    const voice = TestBed.inject(VoiceChatService);
    await openMenu();
    (menu()!.querySelector('[data-testid="voice-menu-start"]') as HTMLButtonElement).click();
    // No Agent on this chat, so voice names none (#625).
    expect(voice.connect).toHaveBeenCalledWith('s1', null);
  });
});

describe('ChatInputComponent — attaching to a text-only model', () => {
  let fixture: ComponentFixture<ChatInputComponent>;
  let component: ChatInputComponent;
  let model: ModelServiceStub;
  let infos: { title: string; message: string }[];
  let uploaded: string[];

  beforeEach(async () => {
    infos = [];
    uploaded = [];
    await TestBed.configureTestingModule({
      imports: [ChatInputComponent],
      providers: [
        { provide: AgentMentionService, useClass: MentionServiceStub },
        { provide: SkillCommandService, useClass: SkillCommandServiceStub },
        {
          provide: FileUploadService,
          useValue: {
            pendingUploadsList: signal([]),
            hasActivePendingUploads: signal(false), presigningCount: signal(0), presigningFor: () => 0,
            readyUploadIds: signal([]),
            readyUploads: signal([]),
            clearReadyUploads: () => undefined,
            clearPendingUpload: () => undefined,
            listSessionFiles: async () => [],
            registerKnownFile: () => undefined,
            uploadFile: async (_sessionId: string, file: File) => {
              uploaded.push(file.name);
            },
          },
        },
        {
          provide: ToastService,
          useValue: {
            error: () => undefined,
            warning: () => undefined,
            info: (title: string, message: string) => infos.push({ title, message }),
          },
        },
        // Spreadsheet Analysis enabled, so the tabular nudge stays out of the way.
        { provide: ToolService, useValue: { enabledToolIds: () => ['analyze_spreadsheet'] } },
        { provide: ModelService, useClass: ModelServiceStub },
        {
          provide: VoiceChatService,
          useValue: { status: signal('idle'), isVoiceActive: signal(false), agentTranscript: signal('') },
        },
        { provide: SystemPromptsService, useValue: { activePrompt: signal(null) } },
        { provide: Router, useValue: { navigate: () => Promise.resolve(true) } },
        { provide: SteeringService, useClass: SteeringServiceStub },
      ],
    })
      .overrideComponent(ChatInputComponent, { set: { imports: [], schemas: [NO_ERRORS_SCHEMA] } })
      .compileComponents();

    fixture = TestBed.createComponent(ChatInputComponent);
    component = fixture.componentInstance;
    model = TestBed.inject(ModelService) as unknown as ModelServiceStub;
    fixture.componentRef.setInput('showVoiceControl', false);
    fixture.componentRef.setInput('autoFocus', false);
    fixture.componentRef.setInput('sessionId', 's1');
    fixture.detectChanges();
  });

  function file(name: string, type: string): File {
    return new File(['x'], name, { type });
  }

  async function drop(...files: File[]): Promise<void> {
    const event = {
      preventDefault: () => undefined,
      stopPropagation: () => undefined,
      dataTransfer: { files },
    } as unknown as DragEvent;
    await component.onDrop(event);
  }

  function useTextOnlyModel(): void {
    model.selectedModel.set({ modelId: 'zai.glm-5', inputModalities: ['TEXT'] });
  }

  it('says nothing for a model that reads images and documents', async () => {
    await drop(file('photo.png', 'image/png'), file('report.pdf', 'application/pdf'));
    expect(infos).toEqual([]);
    expect(uploaded).toEqual(['photo.png', 'report.pdf']);
  });

  it('warns once per batch that images will be skipped, and still uploads them', async () => {
    useTextOnlyModel();
    await drop(file('a.png', 'image/png'), file('b.jpg', 'image/jpeg'));
    expect(infos.map((i) => i.title)).toEqual(['Images will be skipped']);
    expect(uploaded).toEqual(['a.png', 'b.jpg']);
  });

  it('warns once per batch that documents arrive as extracted text', async () => {
    useTextOnlyModel();
    await drop(file('a.pdf', 'application/pdf'), file('b.md', 'text/markdown'), file('c.docx', ''));
    expect(infos.map((i) => i.title)).toEqual(['This model reads text only']);
    expect(infos[0].message).toContain('Layout and images are lost');
  });

  it('gives a mixed batch one notice per kind', async () => {
    useTextOnlyModel();
    await drop(file('a.pdf', 'application/pdf'), file('b.png', 'image/png'), file('c.txt', 'text/plain'));
    expect(infos.map((i) => i.title)).toEqual(['This model reads text only', 'Images will be skipped']);
  });

  it('says nothing about spreadsheets or decks, which go to their tools whatever the model', async () => {
    useTextOnlyModel();
    await drop(file('a.csv', 'text/csv'), file('b.xlsx', ''), file('c.pptx', ''));
    expect(infos).toEqual([]);
  });

  it('warns again on the next batch', async () => {
    useTextOnlyModel();
    await drop(file('a.png', 'image/png'));
    await drop(file('b.png', 'image/png'));
    expect(infos.map((i) => i.title)).toEqual(['Images will be skipped', 'Images will be skipped']);
  });

  it('treats a row that also declares DOCUMENT or IMAGE as not text-only', async () => {
    model.selectedModel.set({ modelId: 'x', inputModalities: ['TEXT', 'DOCUMENT'] });
    await drop(file('a.pdf', 'application/pdf'));
    expect(infos).toEqual([]);
  });
});

describe('ChatInputComponent — the `+` menu hand-offs', () => {
  let fixture: ComponentFixture<ChatInputComponent>;
  let component: ChatInputComponent;
  let attachToConversation: ReturnType<typeof vi.fn>;
  let deleteFile: ReturnType<typeof vi.fn>;
  let registerKnownFile: ReturnType<typeof vi.fn>;
  let attachedEvents: string[];

  const DRIVE = { providerId: 'google', displayName: 'Google Drive', iconName: 'x', connected: true };
  const META: FileMetadata = {
    uploadId: 'up-1',
    filename: 'Quarterly Notes.docx',
    mimeType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    sizeBytes: 1234,
    sessionId: 's1',
    status: 'ready',
    createdAt: '2026-10-13T00:00:00Z',
  };

  beforeEach(async () => {
    attachedEvents = [];
    attachToConversation = vi.fn(async () => META);
    deleteFile = vi.fn(async () => undefined);
    registerKnownFile = vi.fn();
    await TestBed.configureTestingModule({
      imports: [ChatInputComponent],
      providers: [
        { provide: AgentMentionService, useClass: MentionServiceStub },
        { provide: SkillCommandService, useClass: SkillCommandServiceStub },
        {
          provide: FileUploadService,
          useValue: {
            pendingUploadsList: signal([]),
            hasActivePendingUploads: signal(false), presigningCount: signal(0), presigningFor: () => 0,
            readyUploadIds: signal([]),
            readyUploads: signal([]),
            clearReadyUploads: () => undefined,
            clearPendingUpload: () => undefined,
            listSessionFiles: async () => [],
            registerKnownFile,
            deleteFile,
          },
        },
        { provide: FileSourceService, useValue: { attachToConversation } },
        { provide: ToastService, useValue: { error: () => undefined, warning: () => undefined, info: () => undefined } },
        { provide: ToolService, useValue: { enabledToolIds: () => [] } },
        { provide: ModelService, useClass: ModelServiceStub },
        {
          provide: VoiceChatService,
          useValue: { status: signal('idle'), isVoiceActive: signal(false), agentTranscript: signal('') },
        },
        { provide: SystemPromptsService, useValue: { activePrompt: signal(null) } },
        { provide: Router, useValue: { navigate: () => Promise.resolve(true) } },
        { provide: SteeringService, useClass: SteeringServiceStub },
      ],
    })
      .overrideComponent(ChatInputComponent, { set: { imports: [], schemas: [NO_ERRORS_SCHEMA] } })
      .compileComponents();

    fixture = TestBed.createComponent(ChatInputComponent);
    component = fixture.componentInstance;
    component.fileAttached.subscribe((file) => attachedEvents.push(file.name));
    fixture.componentRef.setInput('showVoiceControl', false);
    fixture.componentRef.setInput('autoFocus', false);
    fixture.componentRef.setInput('sessionId', 's1');
    fixture.detectChanges();
  });

  async function flush(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve, 0));
    await new Promise((resolve) => setTimeout(resolve, 0));
    fixture.detectChanges();
  }

  it('refuses a dropped sixth attachment when the five come from mixed sources', async () => {
    // Restored, importing and folder attachments all fill slots; the drop
    // path used to count pendingUploads() only (unified-attachment-delivery §1.3).
    const upload = TestBed.inject(FileUploadService) as unknown as { uploadFile: ReturnType<typeof vi.fn> };
    upload.uploadFile = vi.fn(async () => ({}));
    const toast = TestBed.inject(ToastService);
    const warning = vi.spyOn(toast, 'warning');

    component.restoredAttachments.set([META, { ...META, uploadId: 'up-2' }, { ...META, uploadId: 'up-3' }]);
    component.importingAttachments.set([
      { file: new File(['x'], 'Doc.docx'), uploadId: 'import-1', status: 'uploading', progress: 0 },
    ]);
    component.attachedFolders.set([
      {
        localId: 'f1', folderAttachId: 'fa1', sessionId: 's1', name: 'Reports', source: 'Google Drive',
        row: null, phase: 'attached', error: null,
      },
    ]);
    expect(component.remainingFileSlots()).toBe(0);

    const dropped = new File(['SELECT 1;'], 'q.sql', { type: 'text/plain' });
    await (component as unknown as { processFiles(f: File[]): Promise<void> }).processFiles([dropped]);

    expect(upload.uploadFile).not.toHaveBeenCalled();
    expect(warning).toHaveBeenCalledWith('File Limit', 'Maximum 5 files per message. You can add 0 more.');
  });

  it('shows a card while app-api fetches a file-source file, then holds it as metadata', async () => {
    let resolve!: (meta: FileMetadata) => void;
    attachToConversation.mockImplementationOnce(() => new Promise<FileMetadata>((r) => (resolve = r)));

    component.onSourceFilesPicked({ connector: DRIVE, files: [{ fileId: 'f1', name: 'Quarterly Notes' }] });
    await flush();

    // The page is asked to stage a session, as it is for a device upload.
    expect(attachedEvents).toEqual(['Quarterly Notes']);
    expect(attachToConversation).toHaveBeenCalledWith('s1', 'google', 'f1');
    const importing = component.importingAttachments();
    expect(importing).toHaveLength(1);
    expect(importing[0].status).toBe('uploading');
    expect(importing[0].statusLabel).toBe('Adding from Google Drive…');
    expect(importing[0].file.name).toBe('Quarterly Notes');
    expect(component.hasActivePendingUploads()).toBe(true);
    expect(component.remainingFileSlots()).toBe(4);

    resolve(META);
    await flush();

    expect(component.importingAttachments()).toEqual([]);
    expect(component.restoredAttachments()).toEqual([META]);
    expect(component.attachmentIds()).toEqual(['up-1']);
    expect(component.hasActivePendingUploads()).toBe(false);
    // The thread's user message draws its card through the upload service.
    expect(registerKnownFile).toHaveBeenCalledWith(META);
  });

  it('keeps a failed import as an error card that Retry asks for again', async () => {
    attachToConversation.mockRejectedValueOnce(new Error('Google Drive could not be reached'));

    component.onSourceFilesPicked({ connector: DRIVE, files: [{ fileId: 'f1', name: 'a.pdf' }] });
    await flush();

    const failed = component.importingAttachments()[0];
    expect(failed.status).toBe('error');
    expect(failed.error).toBe('Google Drive could not be reached');
    expect(component.hasActivePendingUploads()).toBe(false);

    await component.onFileRetry(failed);
    await flush();

    expect(attachToConversation).toHaveBeenCalledTimes(2);
    expect(component.importingAttachments()).toEqual([]);
    expect(component.restoredAttachments()).toEqual([META]);
  });

  it('a card removed mid-flight takes the landed file back out of storage', async () => {
    let resolve!: (meta: FileMetadata) => void;
    attachToConversation.mockImplementationOnce(() => new Promise<FileMetadata>((r) => (resolve = r)));

    component.onSourceFilesPicked({ connector: DRIVE, files: [{ fileId: 'f1', name: 'a.pdf' }] });
    await flush();
    component.onFileRemove(component.importingAttachments()[0].uploadId);
    expect(component.importingAttachments()).toEqual([]);

    resolve(META);
    await flush();

    expect(component.restoredAttachments()).toEqual([]);
    expect(deleteFile).toHaveBeenCalledWith('up-1');
  });

  it('refuses a pick that would exceed the per-message limit', async () => {
    const files = Array.from({ length: 6 }, (_, i) => ({ fileId: `f${i}`, name: `f${i}.pdf` }));

    component.onSourceFilesPicked({ connector: DRIVE, files });
    await flush();

    expect(attachToConversation).not.toHaveBeenCalled();
    expect(component.importingAttachments()).toEqual([]);
  });

  it('writes a picked skill into the message as its /command, padded from the text', () => {
    const textarea = fixture.nativeElement.querySelector('textarea') as HTMLTextAreaElement;
    textarea.value = 'Please';
    textarea.setSelectionRange(6, 6);
    textarea.dispatchEvent(new Event('input'));
    fixture.detectChanges();

    component.insertSkillCommand(SKILLS[0]);

    expect(component.userInput()).toBe('Please /brand-deck ');
    expect(textarea.value).toBe('Please /brand-deck ');
    expect(textarea.selectionStart).toBe('Please /brand-deck '.length);

    component.insertSkillCommand(SKILLS[2]);
    expect(component.userInput()).toBe('Please /brand-deck /web-research ');
  });

  it('starts an empty message with the command and no leading space', () => {
    component.insertSkillCommand(SKILLS[1]);
    expect(component.userInput()).toBe('/brand-voice ');
  });
});

/**
 * A project conversation's composer: with no launch card, the placeholder is
 * what names where a message goes.
 */
describe('ChatInputComponent — a project conversation', () => {
  let fixture: ComponentFixture<ChatInputComponent>;
  let textarea: HTMLTextAreaElement;

  const PROJECT = { projectId: 'p1', name: 'Biology 101' };

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ChatInputComponent],
      providers: [
        { provide: AgentMentionService, useClass: MentionServiceStub },
        { provide: SkillCommandService, useClass: SkillCommandServiceStub },
        {
          provide: FileUploadService,
          useValue: {
            pendingUploadsList: signal([]),
            hasActivePendingUploads: signal(false), presigningCount: signal(0), presigningFor: () => 0,
            readyUploadIds: signal([]),
            readyUploads: signal([]),
            clearReadyUploads: () => undefined,
            clearPendingUpload: () => undefined,
            listSessionFiles: async () => [],
            registerKnownFile: () => undefined,
          },
        },
        { provide: ToastService, useValue: { error: () => undefined, warning: () => undefined, info: () => undefined } },
        { provide: ToolService, useValue: {} },
        { provide: ModelService, useClass: ModelServiceStub },
        {
          provide: VoiceChatService,
          useValue: {
            status: signal('idle'),
            isVoiceActive: signal(false),
            agentTranscript: signal(''),
          },
        },
        { provide: SystemPromptsService, useValue: { activePrompt: signal(null) } },
        { provide: Router, useValue: { navigate: () => Promise.resolve(true) } },
        { provide: SteeringService, useClass: SteeringServiceStub },
      ],
    })
      .overrideComponent(ChatInputComponent, {
        set: { imports: [], schemas: [NO_ERRORS_SCHEMA] },
      })
      .compileComponents();

    fixture = TestBed.createComponent(ChatInputComponent);
    fixture.componentRef.setInput('showFileControls', false);
    fixture.componentRef.setInput('showVoiceControl', false);
    fixture.componentRef.setInput('autoFocus', false);
    fixture.detectChanges();

    textarea = fixture.nativeElement.querySelector('textarea') as HTMLTextAreaElement;
  });

  function setProject(): void {
    fixture.componentRef.setInput('project', PROJECT);
    fixture.detectChanges();
  }

  it('keeps the usual placeholder outside a project', () => {
    expect(textarea.getAttribute('placeholder')).toBe('How can I help you today?');
  });

  it('names the project in the placeholder', () => {
    setProject();
    expect(textarea.getAttribute('placeholder')).toBe('Ask anything in Biology 101…');
  });

  it('starts the hint rotation on the project line, so it settles there too', () => {
    setProject();
    const hint = fixture.nativeElement.querySelector('.composer-hint') as HTMLElement | null;
    expect(hint?.textContent?.trim()).toBe('Ask anything in Biology 101…');
  });

  it('names the project in a thread too', () => {
    fixture.componentRef.setInput('compact', true);
    setProject();
    expect(textarea.getAttribute('placeholder')).toBe('Ask anything in Biology 101…');
  });

  function hints(): string[] {
    return (fixture.componentInstance as unknown as { composerHints: () => string[] }).composerHints();
  }

  function type(value: string): void {
    textarea.value = value;
    textarea.setSelectionRange(value.length, value.length);
    textarea.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  it('never suggests `@`: a project runs its own harness, not a personal Agent', () => {
    expect(hints().some((hint) => hint.includes('Type @'))).toBe(true);
    setProject();
    expect(hints().some((hint) => hint.includes('Type @'))).toBe(false);
  });

  it('keeps the `@` menu shut in a project', () => {
    setProject();
    type('@');
    expect(fixture.componentInstance.isMentionMenuOpen()).toBe(false);
  });

  it('drops a mention picked before the project was, so the send cannot leave the project', () => {
    const component = fixture.componentInstance;
    type('@');
    component.onMentionPicked(AGENTS[0]);
    fixture.detectChanges();
    expect(component.mentionedAgent()).not.toBeNull();

    setProject();
    expect(component.mentionedAgent()).toBeNull();

    const sent: { mentionAgentId?: string }[] = [];
    component.messageSubmitted.subscribe((event) => sent.push(event));
    component.submitChatRequest();
    expect(sent[0].mentionAgentId).toBeUndefined();
  });

  it("offers `/` as the project's skills when the project binds its own", () => {
    (TestBed.inject(SkillCommandService) as unknown as SkillCommandServiceStub).agentLocked.set(true);
    setProject();
    expect(hints()).toContain("Type / to run one of this project's skills");
  });

  it("offers `/` as the member's own skills when the project binds none", () => {
    setProject();
    expect(hints()).toContain('Type / to run one of your skills');
  });

  // A project's harness dictates the skills, to none when it binds none, so a member's
  // own skills are never offered in one. These pin what the composer says instead.
  function lockToProjectWithNoSkills(): SkillCommandServiceStub {
    const commands = TestBed.inject(SkillCommandService) as unknown as SkillCommandServiceStub;
    commands.agentLocked.set(true);
    commands.commands.set([]);
    setProject();
    return commands;
  }

  it('says where skills come from when the project binds none', () => {
    lockToProjectWithNoSkills();
    expect(hints()).toContain('Skills for this project are chosen on its Skills page');
    expect(hints().some((hint) => hint.startsWith('Type /'))).toBe(false);
  });

  it('does not repeat that hint when the project has skills to run', () => {
    (TestBed.inject(SkillCommandService) as unknown as SkillCommandServiceStub).agentLocked.set(true);
    setProject();
    expect(hints()).not.toContain('Skills for this project are chosen on its Skills page');
  });

  it('keeps that hint out of a plain conversation with no skills', () => {
    (TestBed.inject(SkillCommandService) as unknown as SkillCommandServiceStub).commands.set([]);
    fixture.detectChanges();
    expect(hints()).not.toContain('Skills for this project are chosen on its Skills page');
  });

  it('opens the `/` menu in a project that binds no skills, so its empty state can point at the Skills page', () => {
    lockToProjectWithNoSkills();
    type('/');
    expect(fixture.componentInstance.isSkillMenuOpen()).toBe(true);
    expect(fixture.componentInstance.projectSkillsLocked()).toBe(true);
  });

  it('says nothing about the Skills page while the project\'s skills are still resolving', () => {
    // A member's commands are empty until the Agent resolves its bound skills for them.
    // That gap is not "the project has no skills", so the hint and the menu wait.
    const commands = lockToProjectWithNoSkills();
    commands.resolving.set(true);
    fixture.detectChanges();
    expect(hints()).not.toContain('Skills for this project are chosen on its Skills page');
    type('/');
    expect(fixture.componentInstance.isSkillMenuOpen()).toBe(false);

    commands.resolving.set(false);
    fixture.detectChanges();
    expect(hints()).toContain('Skills for this project are chosen on its Skills page');
    expect(fixture.componentInstance.isSkillMenuOpen()).toBe(true);
  });

  it('keeps the `/` menu shut outside a project when there are no skills', () => {
    (TestBed.inject(SkillCommandService) as unknown as SkillCommandServiceStub).commands.set([]);
    type('/');
    expect(fixture.componentInstance.isSkillMenuOpen()).toBe(false);
  });

  it("sends Browse to the project's Skills page, not Customize, in a project", () => {
    const router = TestBed.inject(Router);
    const navigate = vi.spyOn(router, 'navigate');
    lockToProjectWithNoSkills();
    fixture.componentInstance.onSkillBrowseAll();
    expect(navigate).toHaveBeenCalledWith(['/projects', 'p1', 'skills']);

    fixture.componentRef.setInput('project', null);
    fixture.detectChanges();
    fixture.componentInstance.onSkillBrowseAll();
    expect(navigate).toHaveBeenLastCalledWith(['/customize/skills']);
  });
});

describe('ChatInputComponent — the combined inline budget, before send', () => {
  let fixture: ComponentFixture<ChatInputComponent>;
  let component: ChatInputComponent;
  const pendingUploads = signal<PendingUpload[]>([]);
  const MB = 1_000_000;

  /** A local upload of `size` bytes; only name, type and size are read. */
  function upload(uploadId: string, name: string, size: number, type = 'application/pdf', status: PendingUpload['status'] = 'ready'): PendingUpload {
    return { file: { name, type, size } as File, uploadId, status, progress: 100 };
  }

  function restored(uploadId: string, filename: string, sizeBytes: number): FileMetadata {
    return { uploadId, filename, mimeType: 'application/pdf', sizeBytes, sessionId: 's1', status: 'ready', createdAt: '' };
  }

  function notice(): HTMLElement | null {
    return (fixture.nativeElement as HTMLElement).querySelector('[data-testid="inline-budget-notice"]');
  }

  beforeEach(async () => {
    pendingUploads.set([]);
    await TestBed.configureTestingModule({
      imports: [ChatInputComponent],
      providers: [
        { provide: AgentMentionService, useClass: MentionServiceStub },
        { provide: SkillCommandService, useClass: SkillCommandServiceStub },
        {
          provide: FileUploadService,
          useValue: {
            pendingUploadsList: pendingUploads,
            hasActivePendingUploads: signal(false), presigningCount: signal(0), presigningFor: () => 0,
            readyUploadIds: computed(() => pendingUploads().filter(u => u.status === 'ready').map(u => u.uploadId)),
            readyUploads: signal([]),
            clearReadyUploads: () => undefined,
            clearPendingUpload: () => undefined,
            listSessionFiles: async () => [],
            registerKnownFile: () => undefined,
          },
        },
        { provide: ToastService, useValue: { error: () => undefined, warning: () => undefined, info: () => undefined } },
        { provide: ToolService, useValue: {} },
        { provide: ModelService, useClass: ModelServiceStub },
        {
          provide: VoiceChatService,
          useValue: { status: signal('idle'), isVoiceActive: signal(false), agentTranscript: signal('') },
        },
        { provide: SystemPromptsService, useValue: { activePrompt: signal(null) } },
        { provide: Router, useValue: { navigate: () => Promise.resolve(true) } },
        { provide: SteeringService, useClass: SteeringServiceStub },
      ],
    })
      .overrideComponent(ChatInputComponent, { set: { imports: [InlineBudgetNoticeComponent], schemas: [NO_ERRORS_SCHEMA] } })
      .compileComponents();

    fixture = TestBed.createComponent(ChatInputComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('showVoiceControl', false);
    fixture.componentRef.setInput('autoFocus', false);
    fixture.componentRef.setInput('sessionId', 's1');
    fixture.detectChanges();
  });

  it('says nothing while the attachments fit', () => {
    pendingUploads.set([upload('u1', 'policy-b.pdf', 3.9 * MB), upload('u2', 'policy-c.pdf', 2.7 * MB)]);
    fixture.detectChanges();

    expect(component.budgetOverflow()).toBeNull();
    expect(notice()).toBeNull();
    // The live region is already there, so the notice is announced when it comes.
    expect((fixture.nativeElement as HTMLElement).querySelector('app-inline-budget-notice')?.getAttribute('role')).toBe('status');
  });

  it('says nothing about a document past the budget, which is read on demand', () => {
    pendingUploads.set([
      upload('u1', 'policy-a.pdf', 5.7 * MB),
      upload('u2', 'policy-b.pdf', 3.9 * MB),
      upload('u3', 'policy-c.pdf', 0.17 * MB),
      // Still uploading: it will travel, so it counts.
      upload('u4', 'policy-d.pdf', 4.0 * MB, 'application/pdf', 'uploading'),
      upload('u5', 'policy-e.pdf', 2.7 * MB),
    ]);
    fixture.detectChanges();

    expect(component.budgetOverflow()?.byReference.map(f => f.filename)).toEqual(['policy-d.pdf']);
    expect(notice()).toBeNull();
    expect((fixture.nativeElement as HTMLElement).querySelector('app-inline-budget-notice')?.textContent?.trim()).toBe('');
  });

  it('judges restored attachments first, in the order the send carries them', () => {
    component.restoredAttachments.set([restored('r1', 'earlier.pdf', 3.9 * MB)]);
    pendingUploads.set([upload('u1', 'photo.png', 3.5 * MB, 'image/png')]);
    fixture.detectChanges();

    expect(component.budgetOverflow()?.dropped.map(f => f.filename)).toEqual(['photo.png']);
    expect(notice()?.textContent).toContain('Send it in a follow-up message.');
  });

  it('ignores a failed upload, which does not travel', () => {
    pendingUploads.set([upload('u1', 'a.pdf', 3.9 * MB), upload('u2', 'b.pdf', 3.9 * MB, 'application/pdf', 'error')]);
    fixture.detectChanges();

    expect(notice()).toBeNull();
  });
});

/**
 * The per-message file limit, held on every path a file reaches the message
 * by, and the send that would otherwise lose files past it. Uploads run one at
 * a time, so most of a batch is waiting while the first file uploads: a second
 * pick in that window once saw only the started ones and went past five.
 */
describe('ChatInputComponent — the per-message file limit', () => {
  let fixture: ComponentFixture<ChatInputComponent>;
  let component: ChatInputComponent;
  let pendingUploads: ReturnType<typeof signal<PendingUpload[]>>;
  let warnings: string[];
  let started: string[];
  let releaseUploads: () => void;
  let submitted: { content: string; fileUploadIds?: string[] }[];

  beforeEach(async () => {
    localStorage.clear();
    pendingUploads = signal<PendingUpload[]>([]);
    warnings = [];
    started = [];
    submitted = [];
    let gate!: Promise<void>;
    let open!: () => void;
    gate = new Promise<void>(resolve => (open = resolve));
    releaseUploads = () => open();
    await TestBed.configureTestingModule({
      imports: [ChatInputComponent],
      providers: [
        { provide: AgentMentionService, useClass: MentionServiceStub },
        { provide: SkillCommandService, useClass: SkillCommandServiceStub },
        {
          provide: FileUploadService,
          useValue: {
            pendingUploadsList: pendingUploads,
            hasActivePendingUploads: signal(false),
            presigningCount: signal(0), presigningFor: () => 0,
            readyUploadIds: computed(() => pendingUploads().filter(u => u.status === 'ready').map(u => u.uploadId)),
            readyUploads: computed(() => pendingUploads().filter(u => u.status === 'ready')),
            clearReadyUploads: () => pendingUploads.set([]),
            clearPendingUpload: () => undefined,
            listSessionFiles: async () => [],
            registerKnownFile: () => undefined,
            // Each upload shows its card and waits on the gate, as a slow PDF
            // upload would, then turns ready.
            uploadFile: async (_sessionId: string, file: File) => {
              started.push(file.name);
              const card: PendingUpload = { file, uploadId: file.name, status: 'uploading', progress: 0 };
              pendingUploads.update(list => [...list, card]);
              await gate;
              pendingUploads.update(list =>
                list.map(u => (u.uploadId === file.name ? { ...u, status: 'ready' as const } : u)),
              );
            },
          },
        },
        {
          provide: ToastService,
          useValue: {
            error: () => undefined,
            warning: (title: string) => warnings.push(title),
            info: () => undefined,
          },
        },
        { provide: ToolService, useValue: { enabledToolIds: () => [] } },
        { provide: ModelService, useClass: ModelServiceStub },
        {
          provide: VoiceChatService,
          useValue: { status: signal('idle'), isVoiceActive: signal(false), agentTranscript: signal('') },
        },
        { provide: SystemPromptsService, useValue: { activePrompt: signal(null) } },
        { provide: Router, useValue: { navigate: () => Promise.resolve(true) } },
        { provide: SteeringService, useClass: SteeringServiceStub },
      ],
    })
      .overrideComponent(ChatInputComponent, { set: { imports: [], schemas: [NO_ERRORS_SCHEMA] } })
      .compileComponents();

    fixture = TestBed.createComponent(ChatInputComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('showVoiceControl', false);
    fixture.componentRef.setInput('autoFocus', false);
    fixture.componentRef.setInput('sessionId', 's1');
    fixture.componentRef.setInput('draftKey', NEW_CONVERSATION_DRAFT_KEY);
    component.messageSubmitted.subscribe(message => submitted.push(message));
    fixture.detectChanges();
  });

  afterEach(() => {
    releaseUploads();
    localStorage.clear();
  });

  function pdf(name: string): File {
    return new File(['x'], name, { type: 'application/pdf' });
  }

  function drop(...files: File[]): Promise<void> {
    const event = {
      preventDefault: () => undefined,
      stopPropagation: () => undefined,
      dataTransfer: { files },
    } as unknown as DragEvent;
    return component.onDrop(event);
  }

  function ready(uploadId: string): PendingUpload {
    return { file: { name: `${uploadId}.pdf`, type: 'application/pdf', size: 10 } as File, uploadId, status: 'ready', progress: 100 };
  }

  it('counts files still waiting to upload, so a second pick mid-batch is refused', async () => {
    const first = drop(pdf('a.pdf'), pdf('b.pdf'), pdf('c.pdf'), pdf('d.pdf'));
    await new Promise(resolve => setTimeout(resolve, 0));
    await new Promise(resolve => setTimeout(resolve, 0));
    // Only a.pdf has started; b, c and d are queued behind it.
    expect(started).toEqual(['a.pdf']);
    expect(component.remainingFileSlots()).toBe(1);
    expect(component.hasActivePendingUploads()).toBe(true);

    await drop(pdf('e.pdf'), pdf('f.pdf'));

    expect(warnings).toEqual(['File Limit']);
    releaseUploads();
    await first;
    expect(started).toEqual(['a.pdf', 'b.pdf', 'c.pdf', 'd.pdf']);
    expect(component.remainingFileSlots()).toBe(1);
  });

  it('refuses to send more files than one message carries, rather than lose the rest', () => {
    component.restoredAttachments.set([
      { uploadId: 'r1', filename: 'r1.pdf', mimeType: 'application/pdf', sizeBytes: 10, sessionId: 's1', status: 'ready', createdAt: '' },
    ]);
    pendingUploads.set(['u1', 'u2', 'u3', 'u4', 'u5'].map(ready));
    component.userInput.set('compare these');

    component.submitChatRequest();

    expect(submitted).toEqual([]);
    expect(warnings).toEqual(['Too Many Files']);
    expect(component.attachmentIds()).toHaveLength(6);
  });

  it('sends a starter prompt with the files on the composer, and empties its draft', () => {
    pendingUploads.set(['u1', 'u2'].map(ready));
    fixture.detectChanges();
    expect(TestBed.inject(ComposerDraftStorageService).read(NEW_CONVERSATION_DRAFT_KEY).attachments).toHaveLength(2);

    component.submitText('Help me draft a budget justification.');

    expect(submitted).toHaveLength(1);
    expect(submitted[0].content).toBe('Help me draft a budget justification.');
    expect(submitted[0].fileUploadIds).toEqual(['u1', 'u2']);
    fixture.detectChanges();
    expect((fixture.nativeElement as HTMLElement).querySelector('textarea')?.value).toBe('');
    expect(TestBed.inject(ComposerDraftStorageService).read(NEW_CONVERSATION_DRAFT_KEY).attachments).toBeUndefined();
  });

  it('takes down restored files the page found belong to a conversation already sent', () => {
    component.restoredAttachments.set([
      { uploadId: 'r1', filename: 'r1.pdf', mimeType: 'application/pdf', sizeBytes: 10, sessionId: 's1', status: 'ready', createdAt: '' },
    ]);
    component.userInput.set('keep this text');
    fixture.detectChanges();

    TestBed.inject(ComposerDraftStorageService).discardAttachments(NEW_CONVERSATION_DRAFT_KEY);
    fixture.detectChanges();

    expect(component.restoredAttachments()).toEqual([]);
    expect(component.userInput()).toBe('keep this text');
  });

  it('files its uploads under its own draft when it is destroyed, and lets go of them', () => {
    pendingUploads.set(['u1'].map(ready));
    fixture.detectChanges();

    // Another Agent's new conversation renders a new composer; this one goes.
    fixture.destroy();

    expect(pendingUploads()).toEqual([]);
    expect(
      TestBed.inject(ComposerDraftStorageService)
        .read(NEW_CONVERSATION_DRAFT_KEY)
        .attachments?.map(a => a.uploadId),
    ).toEqual(['u1']);
  });

  it('takes down only the files a started workflow run took, and keeps the text and the rest', () => {
    component.restoredAttachments.set([
      { uploadId: 'r1', filename: 'r1.pdf', mimeType: 'application/pdf', sizeBytes: 10, sessionId: 's1', status: 'ready', createdAt: '' },
      { uploadId: 'r2', filename: 'r2.pdf', mimeType: 'application/pdf', sizeBytes: 10, sessionId: 's1', status: 'ready', createdAt: '' },
    ]);
    component.userInput.set('keep this text');
    fixture.detectChanges();

    TestBed.inject(ComposerDraftStorageService).releaseAttachments(NEW_CONVERSATION_DRAFT_KEY, ['r1']);
    fixture.detectChanges();

    expect(component.restoredAttachments().map(a => a.uploadId)).toEqual(['r2']);
    expect(component.userInput()).toBe('keep this text');
    expect(
      TestBed.inject(ComposerDraftStorageService).read(NEW_CONVERSATION_DRAFT_KEY).attachments?.map(a => a.uploadId),
    ).toEqual(['r2']);
  });

  it("ignores a release for another conversation's draft", () => {
    component.restoredAttachments.set([
      { uploadId: 'r1', filename: 'r1.pdf', mimeType: 'application/pdf', sizeBytes: 10, sessionId: 's1', status: 'ready', createdAt: '' },
    ]);
    fixture.detectChanges();

    TestBed.inject(ComposerDraftStorageService).releaseAttachments('other-session', ['r1']);
    fixture.detectChanges();

    expect(component.restoredAttachments()).toHaveLength(1);
  });

  it("ignores a discard for another conversation's draft", () => {
    component.restoredAttachments.set([
      { uploadId: 'r1', filename: 'r1.pdf', mimeType: 'application/pdf', sizeBytes: 10, sessionId: 's1', status: 'ready', createdAt: '' },
    ]);
    fixture.detectChanges();

    TestBed.inject(ComposerDraftStorageService).discardAttachments('new:agent:ast-other');
    fixture.detectChanges();

    expect(component.restoredAttachments()).toHaveLength(1);
  });
});
