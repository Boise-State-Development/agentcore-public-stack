import { Dialog } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { expectNamedDialog, openInCdkDialog } from '../../../testing/cdk-dialog';
import { ThreadNotesView, emptyThreadNotes } from '../thread.models';
import { ThreadsService } from '../threads.service';
import { ThreadNotesDialogComponent, ThreadNotesDialogData, draftLines, notesProblem } from './thread-notes-dialog.component';

const VIEW: ThreadNotesView = {
  notes: { ...emptyThreadNotes(), requests: ['Stop telling me about bot PRs'], talkedThrough: ['Budget email'] },
  notesVersion: 3,
};

describe('ThreadNotesDialogComponent', () => {
  let threads: { getNotes: ReturnType<typeof vi.fn>; putNotes: ReturnType<typeof vi.fn> };

  beforeEach(() => {
    TestBed.resetTestingModule();
    threads = { getNotes: vi.fn().mockResolvedValue(VIEW), putNotes: vi.fn().mockResolvedValue(VIEW) };
    TestBed.configureTestingModule({ providers: [{ provide: ThreadsService, useValue: threads }] });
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
