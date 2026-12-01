import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NO_ERRORS_SCHEMA, signal } from '@angular/core';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { UserMessageComponent } from './user-message.component';
import { LocalSettingsService } from '../../../../services/local-settings.service';
import type { Message } from '../../../services/models/message.model';
import { FailedSendService } from '../../../services/chat/failed-send.service';
import { ConversationRewindService } from '../../../services/session/conversation-rewind.service';
import { ConversationForkService } from '../../../services/session/conversation-fork.service';

/**
 * The "Show more" affordance on a user bubble is driven by ONE measurement of
 * the content wrapper. It used to be taken once in `ngAfterViewInit` and never
 * revisited, so a reading taken before layout settled latched forever: a
 * one-line mid-turn steer rendered a "Show more" and a fade dimming its own
 * single line, on dev, permanently.
 *
 * jsdom has no layout engine, so `scrollHeight` is whatever we say it is —
 * which is exactly what makes the *sequence* testable: an early wrong reading
 * followed by a correct one must end at the correct answer.
 */
describe('UserMessageComponent — overflow measurement', () => {
  let fixture: ComponentFixture<UserMessageComponent>;
  let component: UserMessageComponent;
  let observed: Element | null;
  let fireResize: () => void;

  const message = (text: string, steering = false): Message => ({
    id: 'msg-1',
    role: 'user',
    content: [{ type: 'text', text }],
    ...(steering ? { steering: true } : {}),
  });

  /** Pretend the wrapper measures `height` px of content. */
  function setScrollHeight(height: number): void {
    const wrapper = fixture.nativeElement.querySelector('.overflow-hidden');
    Object.defineProperty(wrapper, 'scrollHeight', { value: height, configurable: true });
  }

  beforeEach(async () => {
    observed = null;
    fireResize = () => undefined;
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(cb: () => void) {
          fireResize = cb;
        }
        observe(el: Element) {
          observed = el;
        }
        disconnect() {
          observed = null;
        }
      },
    );

    await TestBed.configureTestingModule({
      imports: [UserMessageComponent],
      providers: [
        { provide: LocalSettingsService, useValue: { showDebugOutput: signal(false) } },
      ],
    })
      .overrideComponent(UserMessageComponent, {
        set: { imports: [], schemas: [NO_ERRORS_SCHEMA] },
      })
      .compileComponents();

    fixture = TestBed.createComponent(UserMessageComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('message', message('a short follow-up'));
    fixture.detectChanges();
  });

  it('observes the content wrapper rather than measuring once', () => {
    expect(observed).not.toBeNull();
    expect((observed as unknown as Element).classList.contains('overflow-hidden')).toBe(true);
  });

  it('corrects an early mis-measurement once the box settles', () => {
    // The bug, in sequence: an unsettled container wraps a short line into
    // dozens of wrapped ones...
    setScrollHeight(960);
    fireResize();
    fixture.detectChanges();
    expect(component.isOverflowing()).toBe(true);

    // ...and then layout settles and it is one line again. Before the fix
    // nothing measured a second time, so the bubble kept a "Show more" and a
    // fade over its own single line forever.
    setScrollHeight(24);
    fireResize();
    fixture.detectChanges();

    expect(component.isOverflowing()).toBe(false);
    const buttons = [...fixture.nativeElement.querySelectorAll('button')] as HTMLButtonElement[];
    expect(buttons.some((b) => b.textContent?.includes('Show more'))).toBe(false);
  });

  it('still shows the affordance for genuinely long content', () => {
    setScrollHeight(960);
    fireResize();
    fixture.detectChanges();

    expect(component.isOverflowing()).toBe(true);
    expect(fixture.nativeElement.querySelector('button').textContent.trim()).toBe('Show more');
  });

  it('gives a steering message the same bubble as any other user message', () => {
    const bubbleOf = (steering: boolean) => {
      const f = TestBed.createComponent(UserMessageComponent);
      f.componentRef.setInput('message', message('hello', steering));
      f.detectChanges();
      return f.nativeElement.querySelector('.rounded-2xl').className;
    };
    // The caption is the only distinction; a second visual treatment made a
    // steer read as a different kind of object rather than the same kind of
    // message sent at an unusual moment.
    expect(bubbleOf(true)).toBe(bubbleOf(false));
  });

  it('disconnects the observer on destroy', () => {
    fixture.destroy();
    expect(observed).toBeNull();
  });
});

describe('UserMessageComponent — a message that was not sent', () => {
  // Dev, 2026-10-09: a follow-up refused before anything streamed left a
  // bubble that looked delivered, with no reply under it and no way to resend.
  let failedSends: { canRetry: ReturnType<typeof vi.fn>; retry: ReturnType<typeof vi.fn> };

  const notSent = (): Message => ({
    id: 'msg-s1-6',
    role: 'user',
    content: [{ type: 'text', text: 'and the third one?' }],
    sendFailure: { reason: 'Your sign-in was being renewed when this was sent.' },
  });

  async function render(message: Message, canRetry = true): Promise<HTMLElement> {
    vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
    failedSends = { canRetry: vi.fn().mockReturnValue(canRetry), retry: vi.fn() };
    await TestBed.configureTestingModule({
      imports: [UserMessageComponent],
      providers: [
        { provide: LocalSettingsService, useValue: { showDebugOutput: signal(false) } },
        { provide: FailedSendService, useValue: failedSends },
      ],
    })
      .overrideComponent(UserMessageComponent, { set: { imports: [], schemas: [NO_ERRORS_SCHEMA] } })
      .compileComponents();
    const fixture = TestBed.createComponent(UserMessageComponent);
    fixture.componentRef.setInput('message', message);
    fixture.detectChanges();
    return fixture.nativeElement;
  }

  it('says so on the message, with the reason, and offers a retry', async () => {
    const el = await render(notSent());

    const alert = el.querySelector('[role="alert"]');
    expect(alert?.textContent).toContain('Not sent.');
    expect(alert?.textContent).toContain('Your sign-in was being renewed when this was sent.');

    const retry = alert?.querySelector('button') as HTMLButtonElement;
    expect(retry.textContent?.trim()).toBe('Retry');
    retry.click();
    expect(failedSends.retry).toHaveBeenCalledWith('msg-s1-6');
  });

  it('hides the retry while a resend could not start a turn', async () => {
    const el = await render(notSent(), false);

    expect(el.querySelector('[role="alert"]')?.textContent).toContain('Not sent.');
    expect(el.querySelector('[role="alert"] button')).toBeNull();
  });

  it('a delivered message carries no notice', async () => {
    const delivered = { ...notSent(), sendFailure: undefined };
    const el = await render(delivered);

    expect(el.querySelector('[role="alert"]')).toBeNull();
  });
});

describe('UserMessageComponent — rewind', () => {
  let rewinder: {
    enabled: boolean;
    canRewind: ReturnType<typeof vi.fn>;
    rewind: ReturnType<typeof vi.fn>;
    isSummarized: () => boolean;
    summarized: ReturnType<typeof signal<boolean>>;
    pendingMessageId: ReturnType<typeof signal<string | null>>;
  };

  const sent = (overrides: Partial<Message> = {}): Message => ({
    id: 'msg-s1-2',
    role: 'user',
    content: [{ type: 'text', text: 'what about the second draft?' }],
    ...overrides,
  });

  async function render(
    message: Message,
    { enabled = true, canRewind = true, summarized = false, rewindResult = true } = {},
  ): Promise<HTMLElement> {
    vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
    rewinder = {
      enabled,
      canRewind: vi.fn().mockReturnValue(canRewind),
      rewind: vi.fn().mockResolvedValue(rewindResult),
      summarized: signal(summarized),
      isSummarized: () => rewinder.summarized(),
      pendingMessageId: signal<string | null>(null),
    };
    TestBed.resetTestingModule();
    await TestBed.configureTestingModule({
      imports: [UserMessageComponent],
      providers: [
        { provide: LocalSettingsService, useValue: { showDebugOutput: signal(false) } },
        { provide: ConversationRewindService, useValue: rewinder },
      ],
    })
      .overrideComponent(UserMessageComponent, { set: { imports: [], schemas: [NO_ERRORS_SCHEMA] } })
      .compileComponents();
    fixture = TestBed.createComponent(UserMessageComponent);
    fixture.componentRef.setInput('message', message);
    fixture.detectChanges();
    return fixture.nativeElement;
  }
  let fixture: ComponentFixture<UserMessageComponent>;

  const rewindButton = (el: HTMLElement) =>
    el.querySelector('button[aria-label="Rewind to here"]') as HTMLButtonElement | null;

  it('offers "Rewind to here" and hands the message to the rewind service', async () => {
    const el = await render(sent());

    const button = rewindButton(el);
    expect(button).not.toBeNull();
    button!.click();
    expect(rewinder.rewind).toHaveBeenCalledWith(expect.objectContaining({ id: 'msg-s1-2' }));
  });

  it('is disabled, not hidden, while it cannot run', async () => {
    const el = await render(sent(), { canRewind: false });

    expect(rewindButton(el)?.disabled).toBe(true);
  });

  it('is absent with the flag off, on a steer and on an unsent message', async () => {
    expect(rewindButton(await render(sent(), { enabled: false }))).toBeNull();
    expect(rewindButton(await render(sent({ steering: true })))).toBeNull();
    expect(rewindButton(await render(sent({ sendFailure: { reason: 'x' } })))).toBeNull();
  });

  it('is absent on a message the compaction summary covers', async () => {
    expect(rewindButton(await render(sent(), { summarized: true }))).toBeNull();
  });

  it('keeps keyboard focus in the row when a summary refusal takes the button away', async () => {
    const el = await render(sent(), { rewindResult: false });
    document.body.appendChild(el);
    try {
      rewinder.rewind.mockImplementation(async () => {
        rewinder.summarized.set(true);
        return false;
      });
      const button = rewindButton(el)!;
      button.focus();
      button.click();
      await fixture.whenStable();
      fixture.detectChanges();
      await fixture.whenStable();

      expect(rewindButton(el)).toBeNull();
      expect(document.activeElement?.getAttribute('aria-label')).toBe('Copy message');
    } finally {
      el.remove();
    }
  });
});

describe('UserMessageComponent — fork', () => {
  async function render(message: Message, { enabled = true, canFork = true, summarized = false } = {}) {
    vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
    const rewinder = {
      enabled: false,
      canRewind: () => false,
      isSummarized: () => summarized,
      pendingMessageId: signal<string | null>(null),
    };
    const forker = {
      enabled,
      canFork: vi.fn().mockReturnValue(canFork),
      fork: vi.fn().mockResolvedValue('child'),
      pendingMessageId: signal<string | null>(null),
    };
    TestBed.resetTestingModule();
    await TestBed.configureTestingModule({
      imports: [UserMessageComponent],
      providers: [
        { provide: LocalSettingsService, useValue: { showDebugOutput: signal(false) } },
        { provide: ConversationForkService, useValue: forker },
        { provide: ConversationRewindService, useValue: rewinder },
      ],
    })
      .overrideComponent(UserMessageComponent, { set: { imports: [], schemas: [NO_ERRORS_SCHEMA] } })
      .compileComponents();
    const fixture = TestBed.createComponent(UserMessageComponent);
    fixture.componentRef.setInput('message', message);
    fixture.detectChanges();
    return { el: fixture.nativeElement as HTMLElement, forker };
  }

  const sent: Message = { id: 'msg-s1-2', role: 'user', content: [{ type: 'text', text: 'again' }] };
  const forkButton = (el: HTMLElement) =>
    el.querySelector('button[aria-label="Fork from here"]') as HTMLButtonElement | null;

  it('offers "Fork from here" and hands the message to the fork service', async () => {
    const { el, forker } = await render(sent);

    forkButton(el)!.click();
    expect(forker.fork).toHaveBeenCalledWith(expect.objectContaining({ id: 'msg-s1-2' }));
  });

  it('is disabled while it cannot run and absent with the flag off', async () => {
    expect(forkButton((await render(sent, { canFork: false })).el)?.disabled).toBe(true);
    expect(forkButton((await render(sent, { enabled: false })).el)).toBeNull();
  });

  it('is absent on a message the compaction summary covers', async () => {
    expect(forkButton((await render(sent, { summarized: true })).el)).toBeNull();
  });
});

describe('UserMessageComponent — action row', () => {
  async function render(message: Message) {
    vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
    TestBed.resetTestingModule();
    await TestBed.configureTestingModule({
      imports: [UserMessageComponent],
      providers: [{ provide: LocalSettingsService, useValue: { showDebugOutput: signal(false) } }],
    })
      .overrideComponent(UserMessageComponent, { set: { imports: [], schemas: [NO_ERRORS_SCHEMA] } })
      .compileComponents();
    const fixture = TestBed.createComponent(UserMessageComponent);
    fixture.componentRef.setInput('message', message);
    fixture.detectChanges();
    return fixture;
  }

  const copyButton = (el: HTMLElement) => el.querySelector('button[aria-label="Copy message"]') as HTMLButtonElement | null;

  it('copies what the user typed, not the augmented prompt', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { clipboard: { writeText } });
    const fixture = await render({
      id: 'msg-s1-0',
      role: 'user',
      content: [{ type: 'text', text: 'summarize this\n\n[Attached files: a.pdf]' }],
      metadata: { displayText: 'summarize this' },
    });

    copyButton(fixture.nativeElement)!.click();
    await fixture.whenStable();
    fixture.detectChanges();

    expect(writeText).toHaveBeenCalledWith('summarize this');
    expect(fixture.nativeElement.querySelector('button[aria-label="Copied to clipboard"]')).not.toBeNull();
    vi.unstubAllGlobals();
  });

  it('shows a project watcher run by its schedule prompt, without the blocks in its displayText', async () => {
    const sent = '<watch_state>\n{"seen": []}\n</watch_state>\n\nAnything new?';
    const fixture = await render({
      id: 'msg-s1-0',
      role: 'user',
      content: [{ type: 'text', text: '<project_context>x</project_context>\n\n' + sent }],
      metadata: { displayText: sent },
    });

    expect(fixture.componentInstance.displayText()).toBe('Anything new?');
  });

  it('puts the sent time in the same row as the buttons', async () => {
    const fixture = await render({
      id: 'msg-s1-0',
      role: 'user',
      content: [{ type: 'text', text: 'hello' }],
      createdAt: new Date().toISOString(),
    });

    const button = copyButton(fixture.nativeElement)!;
    expect(button.parentElement?.textContent).toContain('Just now');
  });
});
