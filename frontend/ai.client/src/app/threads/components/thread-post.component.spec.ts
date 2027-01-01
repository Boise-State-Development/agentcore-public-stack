import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { provideRouter } from '@angular/router';
import { provideMarkdown } from 'ngx-markdown';
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import ClipboardJS from 'clipboard';
import { installLazyMermaid } from '../../shared/utils/lazy-mermaid';
import { NotificationsService } from '../../services/notifications/notifications.service';
import { TasksService } from '../tasks.service';
import { ThreadPost } from '../thread.models';
import { ThreadPostComponent } from './thread-post.component';

const POST: ThreadPost = {
  postId: 'p-1',
  postedAt: '2026-12-01T14:00:00Z',
  label: 'Watcher',
  kind: 'finding',
  text: 'Two items need you.',
  items: [
    { key: 'k1', title: 'Budget email', urgency: 'now', notificationId: 'n-1' },
    { key: 'k2', title: 'Room booking', notificationId: 'n-2' },
  ],
  runSessionId: 'headless-run',
};

describe('ThreadPostComponent', () => {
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

  const openTask = vi.fn();
  let notifications: { notifications: ReturnType<typeof signal>; setFeedbackById: ReturnType<typeof vi.fn> };

  beforeEach(() => {
    TestBed.resetTestingModule();
    openTask.mockClear();
    notifications = {
      notifications: signal([{ notificationId: 'n-1', feedback: 'useful' }]),
      setFeedbackById: vi.fn().mockResolvedValue(true),
    };
    TestBed.configureTestingModule({
      imports: [ThreadPostComponent],
      providers: [provideRouter([]), provideMarkdown(), { provide: NotificationsService, useValue: notifications }, { provide: TasksService, useValue: { openTask } }],
    });
  });

  function render(post: ThreadPost = POST) {
    const fixture = TestBed.createComponent(ThreadPostComponent);
    fixture.componentRef.setInput('post', post);
    fixture.detectChanges();
    return fixture;
  }

  function button(el: HTMLElement, name: string): HTMLButtonElement {
    return [...el.querySelectorAll('button')].find(b => b.textContent?.trim() === name) as HTMLButtonElement;
  }

  it('shows the label, the chips with urgency spoken, and the run behind it', () => {
    const el = render().nativeElement as HTMLElement;
    expect(el.querySelector('article')?.getAttribute('aria-label')).toBe('Message from Watcher');
    expect(el.querySelector('ul[aria-label="What it found"]')?.textContent).toContain('Urgent: ');
    expect([...el.querySelectorAll('a')].find(a => a.textContent?.includes('How I found this'))?.getAttribute('href')).toBe(
      '/s/headless-run',
    );
  });

  it("shows the bell's mark, and marks every item's row; a second press clears it", async () => {
    const fixture = render();
    const el = fixture.nativeElement as HTMLElement;
    expect(button(el, 'Useful').getAttribute('aria-pressed')).toBe('true');

    button(el, 'Not useful').click();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(notifications.setFeedbackById.mock.calls).toEqual([
      ['n-1', 'not_useful'],
      ['n-2', 'not_useful'],
    ]);
    expect(button(el, 'Not useful').getAttribute('aria-pressed')).toBe('true');

    button(el, 'Not useful').click();
    await fixture.whenStable();
    expect(notifications.setFeedbackById).toHaveBeenLastCalledWith('n-2', null);
  });

  it('goes back and says so when the server refuses', async () => {
    notifications.setFeedbackById.mockResolvedValue(false);
    const fixture = render();
    const el = fixture.nativeElement as HTMLElement;
    button(el, 'Not useful').click();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(button(el, 'Useful').getAttribute('aria-pressed')).toBe('true');
    expect(el.textContent).toContain("Couldn't save that");
  });

  it('replies on Reply and on a swipe right, never on a scroll', () => {
    const fixture = render();
    const replies = vi.fn();
    fixture.componentInstance.replyTo.subscribe(replies);
    const el = fixture.nativeElement as HTMLElement;
    button(el, 'Reply').click();
    expect(replies).toHaveBeenCalledTimes(1);

    const swipe = fixture.componentInstance;
    const touch = (x: number, y: number) => ({ pointerType: 'touch', pointerId: 1, clientX: x, clientY: y }) as PointerEvent;
    swipe.onPointerDown(touch(10, 10));
    swipe.onPointerMove(touch(90, 14));
    swipe.onPointerEnd();
    expect(replies).toHaveBeenCalledTimes(2);

    swipe.onPointerDown(touch(10, 10));
    swipe.onPointerMove(touch(30, 120));
    swipe.onPointerMove(touch(90, 120));
    swipe.onPointerEnd();
    expect(replies).toHaveBeenCalledTimes(2);
  });

  it('shows a waiting card with Review and no feedback', async () => {
    const fixture = render({ ...POST, kind: 'waiting', text: 'Waiting for you: approve a reply', items: [] });
    const el = fixture.nativeElement as HTMLElement;
    // The bubble's markdown is drawn a moment later.
    await vi.waitFor(() => expect(el.querySelector('app-streaming-text')?.textContent).toContain('Waiting for you'));
    expect(el.textContent).toContain('Waiting for you: approve a reply');
    expect([...el.querySelectorAll('a')].map(a => a.textContent?.trim())).toEqual(['Review']);
    expect(button(el, 'Useful')).toBeUndefined();
    expect(el.querySelector('[data-waiting-dot]')).toBeTruthy();
  });

  it('says a wait with no text and no label is waiting', async () => {
    const fixture = render({ ...POST, kind: 'waiting', label: '', text: '', items: [] });
    const el = fixture.nativeElement as HTMLElement;
    // The bubble's markdown is drawn a moment later.
    await vi.waitFor(() => expect(el.querySelector('app-streaming-text')?.textContent).toContain('Waiting for you'));
    expect(el.textContent).toContain('Waiting for you.');
  });

  describe("a task's own messages", () => {
    const STARTED: ThreadPost = {
      postId: 'p-started',
      postedAt: '2026-12-01T15:00:00Z',
      label: 'Reply to Finance with the cost-center code?',
      kind: 'task_started',
      text: "I've started.",
      items: [],
      taskIds: ['h1'],
      runSessionId: 'side-1',
    };
    const OPENED = { taskId: 'h1', title: 'Reply to Finance with the cost-center code?', sessionId: 'side-1' };

    it('shows a started message as a reply to the task: its title above the bubble, opening the task', () => {
      const el = render(STARTED).nativeElement as HTMLElement;
      expect(el.querySelector('article')?.getAttribute('aria-label')).toBe('Task started: Reply to Finance with the cost-center code?');
      const reference = el.querySelector('[data-task-reference]') as HTMLButtonElement;
      reference.click();
      expect(openTask).toHaveBeenLastCalledWith(OPENED);
      expect(reference.textContent?.trim()).toBe('Reply to Finance with the cost-center code?');
      expect(reference.getAttribute('aria-label')).toBe('About the task: Reply to Finance with the cost-center code?');
      expect(reference.querySelector('.truncate')).not.toBeNull();
      // The reference comes before the bubble, and stands in for the plain label.
      expect(reference.compareDocumentPosition(el.querySelector('app-streaming-text')!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(el.querySelector('article > span')).toBeNull();
      expect(el.querySelectorAll('app-streaming-text')).toHaveLength(1);
      // It opens the task, not a run that found something.
      button(el, 'Open task').click();
      expect(openTask).toHaveBeenCalledTimes(2);
      expect(el.textContent).not.toContain('How I found this');
    });

    it('takes no Useful or Not useful on a started message, even if it carried inbox rows', () => {
      const el = render({ ...STARTED, items: [{ title: 'Budget email', notificationId: 'n-1' }] }).nativeElement as HTMLElement;
      expect(button(el, 'Useful')).toBeUndefined();
      expect(button(el, 'Not useful')).toBeUndefined();
      expect(button(el, 'Reply')).toBeDefined();
    });

    it('shows a result the same way, and it can be rated when it has inbox rows', () => {
      const el = render({
        ...STARTED,
        postId: 'p-result',
        kind: 'task_result',
        text: 'Here is the draft.',
        items: [{ title: 'Draft ready', notificationId: 'n-1' }],
      }).nativeElement as HTMLElement;
      expect(el.querySelector('article')?.getAttribute('aria-label')).toBe('Task update: Reply to Finance with the cost-center code?');
      button(el, 'Open task').click();
      expect(openTask).toHaveBeenCalledWith(OPENED);
      expect(el.textContent).not.toContain('How I found this');
      expect(button(el, 'Useful')).toBeDefined();
    });

    it('names the task without a link when the post has no conversation to open', () => {
      const el = render({ ...STARTED, runSessionId: undefined }).nativeElement as HTMLElement;
      const reference = el.querySelector('[data-task-reference]') as HTMLElement;
      expect(reference.tagName).toBe('P');
      expect(reference.textContent).toContain('Reply to Finance with the cost-center code?');
      expect(el.querySelector('a')).toBeNull();
    });

    it('renders a kind it does not know as a finding', () => {
      const el = render({ ...STARTED, kind: 'task_paused' }).nativeElement as HTMLElement;
      expect(el.querySelector('[data-task-reference]')).toBeNull();
      expect(el.querySelector('article')?.getAttribute('aria-label')).toBe('Message from Reply to Finance with the cost-center code?');
      const how = [...el.querySelectorAll('a')].find(a => a.textContent?.includes('How I found this'));
      expect(how?.getAttribute('href')).toBe('/s/side-1');
    });
  });
});
