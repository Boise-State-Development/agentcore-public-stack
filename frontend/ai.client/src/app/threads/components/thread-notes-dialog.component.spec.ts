import { Dialog } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { ApplicationRef } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { expectNamedDialog, openInCdkDialog } from '../../../testing/cdk-dialog';
import { ToastService } from '../../services/toast/toast.service';
import { OpenLoop, ThreadNotesView, emptyThreadNotes } from '../thread.models';
import { ThreadsService } from '../threads.service';
import {
  Drafts,
  ThreadNotesDialogComponent,
  ThreadNotesDialogData,
  draftLines,
  loopStatus,
  mergeDrafts,
  notesProblem,
} from './thread-notes-dialog.component';

const LOOP: OpenLoop = {
  id: 'loop-0123456789ab',
  text: 'Reply to Sam about the deadline extension',
  ref: { source: 'gmail', kind: 'mail_thread', id: '18c2a' },
  waitingOn: 'user',
  since: '2026-11-30',
};

const VIEW: ThreadNotesView = {
  notes: { ...emptyThreadNotes(), requests: ['Stop telling me about bot PRs'], talkedThrough: ['Budget email'], openLoops: [LOOP] },
  notesVersion: 3,
};

describe('ThreadNotesDialogComponent', () => {
  let threads: {
    getNotes: ReturnType<typeof vi.fn>;
    putNotes: ReturnType<typeof vi.fn>;
    markLoopDone: ReturnType<typeof vi.fn>;
  };
  let toast: { error: ReturnType<typeof vi.fn> };

  beforeEach(() => {
    TestBed.resetTestingModule();
    threads = {
      getNotes: vi.fn().mockResolvedValue(VIEW),
      putNotes: vi.fn().mockResolvedValue(VIEW),
      markLoopDone: vi.fn(),
    };
    toast = { error: vi.fn() };
    TestBed.configureTestingModule({
      providers: [
        { provide: ThreadsService, useValue: threads },
        { provide: ToastService, useValue: toast },
      ],
    });
  });

  afterEach(() => TestBed.inject(Dialog).closeAll());

  async function open() {
    const opened = await openInCdkDialog<ThreadNotesDialogComponent, ThreadNotesDialogData, true>(ThreadNotesDialogComponent, {
      data: { scope: 'ast-1', title: 'Chief of Staff' },
    });
    await new Promise(resolve => setTimeout(resolve, 0));
    opened.ref.componentRef?.changeDetectorRef.detectChanges();
    return opened;
  }

  function textarea(container: HTMLElement, key: string): HTMLTextAreaElement {
    return container.querySelector(`#notes-${key}`) as HTMLTextAreaElement;
  }

  function saveButton(container: HTMLElement): HTMLButtonElement {
    return [...container.querySelectorAll('button')].find(b => b.textContent?.includes('Save notes')) as HTMLButtonElement;
  }

  it('is a named dialog showing the five sections, one note per line', async () => {
    const { container } = await open();
    expectNamedDialog(container, { name: 'Notes · Chief of Staff' });
    expect(threads.getNotes).toHaveBeenCalledWith('ast-1');
    expect([...container.querySelectorAll('label')].map(l => l.textContent?.trim())).toEqual([
      'For the brief',
      'Talked through',
      'What lands',
      'About you',
      'Requests',
    ]);
    expect(textarea(container, 'requests').value).toBe('Stop telling me about bot PRs');
  });

  it('saves the edited notes under the version it read, and closes', async () => {
    const { container, ref } = await open();
    const closed = vi.fn();
    ref.closed.subscribe(closed);
    const box = textarea(container, 'forTheBrief');
    box.value = 'Room booking Tuesday\n\n  ';
    box.dispatchEvent(new Event('input'));
    saveButton(container).click();
    await new Promise(resolve => setTimeout(resolve, 0));
    expect(threads.putNotes).toHaveBeenCalledWith(
      'ast-1',
      expect.objectContaining({ forTheBrief: ['Room booking Tuesday'], requests: ['Stop telling me about bot PRs'] }),
      3,
    );
    expect(closed).toHaveBeenCalledWith(true);
  });

  it('shows open loops, never editable, and sends them back unchanged when another section is edited', async () => {
    const { container } = await open();
    const section = container.querySelector('section[aria-labelledby="notes-open-loops"]') as HTMLElement;
    expect(section.querySelector('h3')?.textContent?.trim()).toBe('Open loops');
    expect(section.textContent).toContain('Reply to Sam about the deadline extension');
    expect(section.textContent).toContain('Waiting on you · since 2026-11-30');
    expect(section.querySelector('textarea, input')).toBeNull();

    const box = textarea(container, 'requests');
    box.value = 'No bot PRs';
    box.dispatchEvent(new Event('input'));
    saveButton(container).click();
    await new Promise(resolve => setTimeout(resolve, 0));
    const [, sent] = threads.putNotes.mock.calls[0];
    expect(sent.openLoops).toEqual([LOOP]);
    expect(sent.requests).toEqual(['No bot PRs']);
  });

  it('shows no open-loops section when there are none', async () => {
    threads.getNotes.mockResolvedValueOnce({ notes: emptyThreadNotes(), notesVersion: 0 });
    const { container } = await open();
    expect(container.querySelector('section[aria-labelledby="notes-open-loops"]')).toBeNull();
  });

  it('on a stale version, loads the latest copy and says so instead of overwriting it', async () => {
    const newer: ThreadNotesView = { notes: { ...emptyThreadNotes(), requests: ['Swept in overnight'] }, notesVersion: 4 };
    threads.putNotes.mockRejectedValueOnce(new HttpErrorResponse({ status: 409 }));
    const { container, ref } = await open();
    threads.getNotes.mockResolvedValueOnce(newer);
    saveButton(container).click();
    await new Promise(resolve => setTimeout(resolve, 0));
    ref.componentRef?.changeDetectorRef.detectChanges();
    expect(container.textContent).toContain('These notes changed since you opened them');
    expect(textarea(container, 'requests').value).toBe('Swept in overnight');

    saveButton(container).click();
    await new Promise(resolve => setTimeout(resolve, 0));
    expect(threads.putNotes).toHaveBeenLastCalledWith('ast-1', expect.anything(), 4);
  });
});

describe('ThreadNotesDialogComponent: Done on an open loop', () => {
  const SECOND: OpenLoop = { ...LOOP, id: 'loop-ba9876543210', text: 'Send Jordan the room booking', ref: { ...LOOP.ref, id: '9f0b1' } };
  const TWO: ThreadNotesView = {
    notes: { ...emptyThreadNotes(), whatLands: ['Thu Dec 3: approved the deploy'], openLoops: [LOOP, SECOND] },
    notesVersion: 3,
  };
  const AFTER: ThreadNotesView = {
    notes: {
      ...emptyThreadNotes(),
      whatLands: ['Thu Dec 3: approved the deploy', 'Fri Dec 4: Marked done: Reply to Sam about the deadline extension'],
      openLoops: [SECOND],
    },
    notesVersion: 4,
  };
  let threads: {
    getNotes: ReturnType<typeof vi.fn>;
    putNotes: ReturnType<typeof vi.fn>;
    markLoopDone: ReturnType<typeof vi.fn>;
  };
  let toast: { error: ReturnType<typeof vi.fn> };

  beforeEach(() => {
    TestBed.resetTestingModule();
    threads = {
      getNotes: vi.fn().mockResolvedValue(TWO),
      putNotes: vi.fn().mockResolvedValue(AFTER),
      markLoopDone: vi.fn().mockResolvedValue(AFTER),
    };
    toast = { error: vi.fn() };
    TestBed.configureTestingModule({
      providers: [
        { provide: ThreadsService, useValue: threads },
        { provide: ToastService, useValue: toast },
      ],
    });
  });

  afterEach(() => TestBed.inject(Dialog).closeAll());

  async function open() {
    const opened = await openInCdkDialog<ThreadNotesDialogComponent, ThreadNotesDialogData, true>(ThreadNotesDialogComponent, {
      data: { scope: 'ast-1', title: 'Chief of Staff' },
    });
    await settle(opened);
    return opened;
  }

  async function settle(opened: { ref: { componentRef: { changeDetectorRef: { detectChanges(): void } } | null } }) {
    await new Promise(resolve => setTimeout(resolve, 0));
    opened.ref.componentRef?.changeDetectorRef.detectChanges();
    TestBed.inject(ApplicationRef).tick();
  }

  function doneButtons(container: HTMLElement): HTMLButtonElement[] {
    return [...container.querySelectorAll<HTMLButtonElement>('section[aria-labelledby="notes-open-loops"] button')];
  }

  it('gives each loop a labelled Done button reachable by keyboard', async () => {
    const { container } = await open();
    const buttons = doneButtons(container);
    expect(buttons.map(b => b.textContent?.trim())).toEqual(['Done', 'Done']);
    expect(buttons.map(b => b.getAttribute('aria-label'))).toEqual([
      'Mark done: Reply to Sam about the deadline extension',
      'Mark done: Send Jordan the room booking',
    ]);
    expect(buttons.every(b => b.type === 'button' && !b.disabled && b.tabIndex === 0)).toBe(true);
  });

  it('removes the loop at once, moves focus to the next Done, and takes the server\'s What lands line', async () => {
    let answer!: (view: ThreadNotesView) => void;
    threads.markLoopDone.mockReturnValueOnce(new Promise<ThreadNotesView>(resolve => (answer = resolve)));
    const opened = await open();
    const { container } = opened;
    doneButtons(container)[0].click();
    await settle(opened);

    expect(threads.markLoopDone).toHaveBeenCalledWith('ast-1', LOOP.id);
    // Optimistic: gone before the server answers, and Save waits for the answer.
    expect(container.textContent).not.toContain('Reply to Sam about the deadline extension');
    expect(document.activeElement?.id).toBe(`loop-done-${SECOND.id}`);
    const save = [...container.querySelectorAll('button')].find(b => b.textContent?.includes('Save notes'))!;
    expect(save.disabled).toBe(true);

    answer(AFTER);
    await settle(opened);
    expect((container.querySelector('#notes-whatLands') as HTMLTextAreaElement).value).toBe(
      'Thu Dec 3: approved the deploy\nFri Dec 4: Marked done: Reply to Sam about the deadline extension',
    );
    expect(save.disabled).toBe(false);

    // A later save goes under the version Done wrote, so it never 409s on the user's own Done.
    save.click();
    await settle(opened);
    expect(threads.putNotes).toHaveBeenCalledWith('ast-1', expect.objectContaining({ openLoops: [SECOND] }), 4);
  });

  it('keeps an unsaved edit to What lands and adds the Done line to it', async () => {
    const opened = await open();
    const box = opened.container.querySelector('#notes-whatLands') as HTMLTextAreaElement;
    box.value = 'Thu Dec 3: approved the deploy\nMy own line';
    box.dispatchEvent(new Event('input'));
    doneButtons(opened.container)[0].click();
    await settle(opened);
    expect(box.value).toBe('Thu Dec 3: approved the deploy\nMy own line\nFri Dec 4: Marked done: Reply to Sam about the deadline extension');
  });

  it('focuses the section heading after the last loop closes, and says there are none', async () => {
    const one: ThreadNotesView = { notes: { ...emptyThreadNotes(), openLoops: [LOOP] }, notesVersion: 1 };
    threads.getNotes.mockResolvedValueOnce(one);
    threads.markLoopDone.mockResolvedValueOnce({ notes: { ...emptyThreadNotes(), whatLands: ['Fri Dec 4: Marked done: x'] }, notesVersion: 2 });
    const opened = await open();
    doneButtons(opened.container)[0].click();
    await settle(opened);
    expect(document.activeElement?.id).toBe('notes-open-loops');
    expect(opened.container.textContent).toContain('No open loops.');
  });

  it('puts the loop back where it was and toasts when the server refuses', async () => {
    threads.markLoopDone.mockRejectedValueOnce(new HttpErrorResponse({ status: 503 }));
    const opened = await open();
    doneButtons(opened.container)[0].click();
    await settle(opened);
    expect(toast.error).toHaveBeenCalledWith("Couldn't mark that done", 'The loop is back in the list. Try again.');
    expect(doneButtons(opened.container).map(b => b.getAttribute('aria-label'))).toEqual([
      'Mark done: Reply to Sam about the deadline extension',
      'Mark done: Send Jordan the room booking',
    ]);
    const save = [...opened.container.querySelectorAll('button')].find(b => b.textContent?.includes('Save notes'))!;
    expect(save.disabled).toBe(false);
  });
});

describe('mergeDrafts', () => {
  const blank: Drafts = { forTheBrief: '', talkedThrough: '', whatLands: '', aboutUser: '', requests: '' };

  it('takes the server copy of an untouched section and keeps an edited one, plus the lines the server added', () => {
    const baseline = { ...blank, whatLands: 'a', requests: 'r' };
    const current = { ...baseline, whatLands: 'a\nmine  \n' };
    const server = { ...baseline, whatLands: 'a\nb', requests: 'r\nswept' };
    expect(mergeDrafts(current, baseline, server)).toEqual({ ...blank, whatLands: 'a\nmine\nb', requests: 'r\nswept' });
  });
});

describe('loopStatus', () => {
  it('says who the loop waits on, and its due day when it has one', () => {
    expect(loopStatus({ waitingOn: 'other', since: '2026-11-30' })).toBe('Waiting on them · since 2026-11-30');
    expect(loopStatus({ waitingOn: 'user', since: '2026-11-30', due: '2026-12-05' })).toBe('Waiting on you · due 2026-12-05');
  });
});

describe('notes drafts', () => {
  it('keep a line per note, whitespace collapsed, blanks dropped', () => {
    expect(draftLines('  a   b \n\n c\n')).toEqual(['a b', 'c']);
  });

  it('are refused in words past a cap, before the server sees them', () => {
    expect(notesProblem(emptyThreadNotes())).toBeNull();
    expect(notesProblem({ ...emptyThreadNotes(), requests: Array(11).fill('x') })).toBe('Requests holds at most 10 lines.');
    expect(notesProblem({ ...emptyThreadNotes(), aboutUser: ['y'.repeat(301)] })).toContain('keep each under 300');
    expect(notesProblem({ ...emptyThreadNotes(), talkedThrough: Array(20).fill('z'.repeat(299)), whatLands: ['w'.repeat(100)] })).toContain('keep them under 6000');
  });
});
