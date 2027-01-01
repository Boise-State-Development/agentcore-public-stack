import { ComponentFixture, TestBed } from '@angular/core/testing';
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import ClipboardJS from 'clipboard';
import { installLazyMermaid } from '../../../shared/utils/lazy-mermaid';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { provideMarkdown } from 'ngx-markdown';

import { MessageListComponent } from './message-list.component';
import type { Message } from '../../services/models/message.model';
import { ThreadPostsStateService } from '../../../threads/thread-posts-state.service';
import { ComposerDraftService } from '../../services/session/composer-draft.service';
import type { ThreadView } from '../../../threads/thread.models';
import { HandoffStateService } from '../../services/handoff/handoff-state.service';
import type { HandoffView } from '../../services/handoff/handoff.models';

/**
 * A standing thread's day session in the message list (chief-of-staff-thread.md §4.5, §5.5): its
 * posts placed among the turns by time, an incoming bubble for each answer, typing while a reply
 * is pending, Reply quoting a post into the composer, and the way back to yesterday. Without a
 * thread the list renders none of it.
 */
describe('MessageListComponent — standing thread', () => {
  // The markdown renderer's clipboard and mermaid plugins throw on a missing global, even for
  // text that uses neither; angular.json and app.config supply them in the browser.
  const globals = globalThis as Record<string, unknown>;
  beforeAll(() => {
    globals['ClipboardJS'] = ClipboardJS;
    installLazyMermaid();
  });
  afterAll(() => {
    delete globals['ClipboardJS'];
    delete globals['mermaid'];
  });

  let fixture: ComponentFixture<MessageListComponent>;
  const SESSION = 'day-2';
  const THREAD: ThreadView = { scope: 'ast-1', title: 'Chief of Staff', previousSessionId: 'day-1' };

  function user(index: number, createdAt: string, text = `message ${index}`): Message {
    return { id: `msg-${SESSION}-${index}`, role: 'user', content: [{ type: 'text', text }], createdAt } as unknown as Message;
  }

  function assistant(index: number, createdAt: string, text = `answer ${index}`): Message {
    return { id: `msg-${SESSION}-${index}`, role: 'assistant', content: [{ type: 'text', text }], createdAt } as unknown as Message;
  }

  const POSTS = [
    {
      postId: 'p-brief',
      postedAt: '2026-12-01T14:00:00Z',
      label: 'Morning brief',
      kind: 'brief',
      text: 'Two things today.\n\nThe budget email.',
      parts: ['Two things today.', 'The budget email.'],
      items: [{ key: 'k1', title: 'Budget email', notificationId: 'n-1' }],
      runSessionId: 'headless-run-1',
    },
    {
      postId: 'p-late',
      postedAt: '2026-12-01T18:00:00Z',
      label: 'Watcher',
      kind: 'finding',
      text: 'The room booking moved.',
      items: [],
      runSessionId: 'headless-run-2',
    },
  ];

  function render(messages: Message[], thread: ThreadView | null, loading = false): HTMLElement {
    fixture = TestBed.createComponent(MessageListComponent);
    fixture.componentRef.setInput('messages', messages);
    fixture.componentRef.setInput('sessionId', SESSION);
    fixture.componentRef.setInput('thread', thread);
    fixture.componentRef.setInput('isChatLoading', loading);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  beforeEach(() => {
    TestBed.resetTestingModule();
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe() {}
        disconnect() {}
      },
    );
    TestBed.configureTestingModule({
      imports: [MessageListComponent],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([]), provideMarkdown()],
    });
    TestBed.inject(ThreadPostsStateService).hydrate(SESSION, POSTS);
  });

  afterEach(() => {
    fixture?.destroy();
    vi.restoreAllMocks();
  });

  it('places each post by time: before the turn that carried it, after the turn it arrived in', () => {
    const el = render(
      [user(0, '2026-12-01T15:00:00Z', 'thanks'), assistant(1, '2026-12-01T15:00:05Z', 'On it.')],
      THREAD,
    );
    const order = [...el.querySelectorAll('app-thread-post article, app-user-message, app-assistant-message')].map(
      node => node.getAttribute('id') ?? node.tagName.toLowerCase(),
    );
    expect(order).toEqual(['post-p-brief', 'app-user-message', 'app-assistant-message', 'post-p-late']);
  });

  it("offers first messages under an assistant's hello, until the user writes", () => {
    const hello = { postId: 'p-hello', postedAt: '2026-12-01T14:00:00Z', label: '', kind: 'hello', text: "Hi, I'm Robin.", items: [], runSessionId: '' };
    TestBed.inject(ThreadPostsStateService).hydrate(SESSION, [hello]);
    const starters = (el: HTMLElement) => [...el.querySelectorAll<HTMLButtonElement>('[aria-label="Suggested first messages"] button')];

    let el = render([], THREAD);
    expect(el.querySelector('#post-p-hello')).not.toBeNull();
    expect(el.textContent).not.toContain('How I found this');
    const sent: string[] = [];
    fixture.componentInstance.starterSelected.subscribe(text => sent.push(text));
    starters(el)[0].click();
    expect(sent).toEqual(['What needs my attention today?']);
    fixture.destroy();

    el = render([user(0, '2026-12-01T15:00:00Z', 'hi')], THREAD);
    expect(starters(el)).toEqual([]);
    fixture.destroy();
    el = render([], THREAD, true);
    expect(starters(el)).toEqual([]);
  });

  it("shows a brief's parts as one burst under one label, with its chips and links", () => {
    const el = render([], THREAD);
    const brief = el.querySelector('#post-p-brief') as HTMLElement;
    expect(brief.textContent).toContain('Morning brief');
    expect(brief.querySelectorAll('app-streaming-text').length).toBe(2);
    expect(brief.textContent).toContain('Budget email');
    const how = [...brief.querySelectorAll('a')].find(a => a.textContent?.includes('How I found this'));
    expect(how?.getAttribute('href')).toBe('/s/headless-run-1');
    expect([...brief.querySelectorAll('button')].map(b => b.textContent?.trim())).toEqual(['Reply', 'Useful', 'Not useful']);
    // A post with no inbox rows offers no Useful / Not useful.
    const late = el.querySelector('#post-p-late') as HTMLElement;
    expect([...late.querySelectorAll('button')].map(b => b.textContent?.trim())).toEqual(['Reply']);
  });

  it('labels the day, links to yesterday and shows the posts on a day with no messages yet', () => {
    const el = render([], THREAD);
    expect(el.textContent).toContain('Earlier messages');
    const earlier = [...el.querySelectorAll('a')].find(a => a.textContent?.includes('Earlier messages'));
    expect(earlier?.getAttribute('href')).toBe('/s/day-1');
    expect(el.textContent).not.toContain('No messages yet');
    expect(el.querySelectorAll('app-thread-post').length).toBe(2);
  });

  it('renders an answer as an incoming bubble, and typing while the reply is pending', () => {
    const el = render([user(0, '2026-12-01T15:00:00Z')], THREAD, true);
    expect(el.querySelector('[role="status"]')?.textContent).toContain('Typing');
    expect(el.querySelector('app-pulsating-loader')).toBeNull();
  });

  it('quotes a post into the composer on Reply, keeping the draft', () => {
    const drafts = TestBed.inject(ComposerDraftService);
    const el = render([], THREAD);
    const reply = el.querySelector('#post-p-late button') as HTMLButtonElement;
    reply.click();
    expect(drafts.pending()).toMatchObject({ sessionId: SESSION, text: '> The room booking moved.', quote: true });
  });

  it("draws a post's task card under it, never in the chip strip at the end", () => {
    const card: HandoffView = {
      handoffId: 'task-1',
      sessionId: SESSION,
      kind: 'suggested',
      status: 'open',
      agentId: '',
      agentName: '',
      request: '',
      sourceMessageIndex: -1,
      excerptTokens: 0,
      createdAt: '2026-12-01T18:00:00Z',
      updatedAt: '2026-12-01T18:00:00Z',
      expiresAt: '2999-01-01T00:00:00Z',
      title: 'Ask Facilities to hold the old room',
    };
    TestBed.inject(ThreadPostsStateService).hydrate(SESSION, [
      POSTS[0],
      { ...POSTS[1], taskIds: ['task-1', 'not-loaded'] },
      // A task's started and result messages name its card too; the card isn't drawn again.
      { postId: 'p-started', postedAt: '2026-12-01T18:30:00Z', label: 'Ask Facilities to hold the old room', kind: 'task_started', text: "I've started.", items: [], taskIds: ['task-1'], runSessionId: 'side-1' },
      { postId: 'p-result', postedAt: '2026-12-01T19:00:00Z', label: 'Ask Facilities to hold the old room', kind: 'task_result', text: 'Asked them.', items: [], taskIds: ['task-1'], runSessionId: 'side-1' },
    ]);
    TestBed.inject(HandoffStateService).upsertRow(card);

    const el = render([], THREAD);
    const cards = [...el.querySelectorAll('app-task-card')];
    expect(cards).toHaveLength(1);
    expect(cards[0].querySelector('section')?.id).toBe('task-task-1');
    // It follows the post that offered it.
    expect(cards[0].previousElementSibling?.tagName.toLowerCase()).toBe('app-thread-post');
    expect(cards[0].previousElementSibling?.querySelector('article')?.id).toBe('post-p-late');
    // The task's own messages follow as replies to it, each with a way to open the task.
    for (const id of ['post-p-started', 'post-p-result']) {
      const message = el.querySelector(`#${id}`) as HTMLElement;
      expect(message.querySelector('[data-task-reference]')?.textContent).toContain('Ask Facilities to hold the old room');
      expect(message.closest('app-thread-post')?.nextElementSibling?.tagName.toLowerCase()).not.toBe('app-task-card');
    }
    expect(el.querySelector('app-handoff-suggestion-chip')).toBeNull();
    expect(el.querySelector('app-handoff-row')).toBeNull();
  });

  it('draws nothing for a task no post names yet, before or after it starts', () => {
    const task: HandoffView = {
      handoffId: 'task-added',
      sessionId: SESSION,
      kind: 'suggested',
      status: 'open',
      agentId: '',
      agentName: '',
      request: '',
      sourceMessageIndex: -1,
      excerptTokens: 0,
      createdAt: '2026-12-01T18:00:00Z',
      updatedAt: '2026-12-01T18:00:00Z',
      expiresAt: '2999-01-01T00:00:00Z',
      title: 'Find three venues',
      origin: { source: 'user' },
    };
    const state = TestBed.inject(HandoffStateService);
    state.upsertRow(task);
    const el = render([], THREAD);
    expect(el.querySelector('app-handoff-suggestion-chip')).toBeNull();
    expect(el.querySelector('app-handoff-row')).toBeNull();

    state.upsertRow({ ...task, status: 'running', targetSessionId: 'side-1' });
    fixture.detectChanges();
    expect(el.querySelector('app-handoff-row')).toBeNull();
    expect(el.querySelector('app-task-card')).toBeNull();
  });

  it('renders none of it outside a thread', () => {
    const el = render([user(0, '2026-12-01T15:00:00Z'), assistant(1, '2026-12-01T15:00:05Z')], null, true);
    expect(el.querySelector('app-thread-post')).toBeNull();
    expect(el.textContent).not.toContain('Earlier messages');
    expect(el.querySelector('app-pulsating-loader')).not.toBeNull();
    expect(el.querySelector('.rounded-bl-md')).toBeNull();
  });
});
