import { LiveAnnouncer } from '@angular/cdk/a11y';
import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  OnInit,
  afterNextRender,
  computed,
  inject,
  signal,
} from '@angular/core';
import { DialogShellComponent } from '../../components/dialog/dialog-shell.component';
import { ToastService } from '../../services/toast/toast.service';
import {
  OpenLoop,
  THREAD_NOTES_MAX_CHARS,
  THREAD_NOTES_SECTIONS,
  THREAD_NOTE_LINE_MAX_CHARS,
  ThreadNotes,
  ThreadNotesSection,
  ThreadNotesView,
  emptyThreadNotes,
} from '../thread.models';
import { ThreadsService } from '../threads.service';

export interface ThreadNotesDialogData {
  scope: string;
  title: string;
}

/** How a loop reads in the panel: who it waits on, and since or until when. */
export function loopStatus(loop: Pick<OpenLoop, 'waitingOn' | 'since' | 'due'>): string {
  const who = loop.waitingOn === 'user' ? 'Waiting on you' : 'Waiting on them';
  return loop.due ? `${who} · due ${loop.due}` : `${who} · since ${loop.since}`;
}

/** `true` when the notes were saved; `undefined` when the dialog was closed without saving. */
export type ThreadNotesDialogResult = true | undefined;

export type Drafts = Record<ThreadNotesSection, string>;

function toDrafts(notes: ThreadNotes): Drafts {
  return {
    forTheBrief: notes.forTheBrief.join('\n'),
    talkedThrough: notes.talkedThrough.join('\n'),
    whatLands: notes.whatLands.join('\n'),
    aboutUser: notes.aboutUser.join('\n'),
    requests: notes.requests.join('\n'),
  };
}

/**
 * The drafts after the server answered a Done: a section the user hasn't touched since the last
 * read takes the server's copy; one they edited keeps their text, plus any line the server added
 * (the "Marked done" What lands line), so neither their edit nor the record of the Done is lost.
 */
export function mergeDrafts(current: Drafts, baseline: Drafts, server: Drafts): Drafts {
  const merged = { ...current };
  for (const key of Object.keys(current) as ThreadNotesSection[]) {
    if (current[key] === baseline[key]) {
      merged[key] = server[key];
      continue;
    }
    const before = new Set(draftLines(baseline[key]));
    const added = draftLines(server[key]).filter(line => !before.has(line));
    if (added.length) merged[key] = [current[key].trimEnd(), ...added].filter(Boolean).join('\n');
  }
  return merged;
}

/** One section's lines, as the backend keeps them: whitespace collapsed, blank lines dropped. */
export function draftLines(text: string): string[] {
  return text
    .split('\n')
    .map(line => line.split(/\s+/).filter(Boolean).join(' '))
    .filter(Boolean);
}

/** Why the drafts can't be saved, or `null`: the backend's caps (§7.1), checked before sending. */
export function notesProblem(notes: ThreadNotes): string | null {
  let total = 0;
  for (const section of THREAD_NOTES_SECTIONS) {
    const lines = notes[section.key];
    if (lines.length > section.max) return `${section.label} holds at most ${section.max} lines.`;
    for (const line of lines) {
      if (line.length > THREAD_NOTE_LINE_MAX_CHARS) {
        return `A line in ${section.label} is ${line.length} characters; keep each under ${THREAD_NOTE_LINE_MAX_CHARS}.`;
      }
      total += line.length;
    }
  }
  if (total > THREAD_NOTES_MAX_CHARS) return `The notes are ${total} characters; keep them under ${THREAD_NOTES_MAX_CHARS}.`;
  return null;
}

/**
 * The thread's notes (chief-of-staff-thread.md §7.4): its working memory in five sections, one
 * line per note. A save is conditional on the version it read; when the notes changed meanwhile
 * (the nightly sweep, or another tab), the dialog loads the newer copy and says so, rather than
 * overwriting it. An edit reaches the next run and the next day's thread, never today's.
 */
@Component({
  selector: 'app-thread-notes-dialog',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DialogShellComponent],
  host: { class: 'block' },
  template: `
    <app-dialog-shell
      [title]="'Notes · ' + data.title"
      description="What your thread keeps between days. One note per line. Changes reach the next check-in and tomorrow's thread."
      size="lg"
      (closed)="close()"
    >
      @if (loading()) {
        <div class="flex flex-col gap-4 px-6 py-4" aria-hidden="true">
          @for (section of sections; track section.key) {
            <div class="h-24 rounded-2xl bg-gray-100 animate-pulse motion-reduce:animate-none dark:bg-white/5"></div>
          }
        </div>
        <span class="sr-only" role="status">Loading notes</span>
      } @else if (loadError()) {
        <p class="px-6 py-4 text-sm/6 text-state-danger-700 dark:text-state-danger-400" role="alert">{{ loadError() }}</p>
      } @else {
        <form class="flex flex-col gap-5 px-6 py-4" (submit)="$event.preventDefault(); save()">
          @if (notice()) {
            <p class="rounded-2xl bg-state-warning-50 px-3 py-2 text-sm/6 text-gray-900 dark:bg-state-warning-900/30 dark:text-gray-100" role="status">{{ notice() }}</p>
          }
          @for (section of sections; track section.key; let first = $first) {
            <div class="flex flex-col gap-1">
              <label [attr.for]="'notes-' + section.key" class="text-sm/6 font-medium text-gray-900 dark:text-white">{{ section.label }}</label>
              <p [attr.id]="'notes-' + section.key + '-hint'" class="text-xs/5 text-gray-600 dark:text-gray-400">
                {{ section.hint }} Up to {{ section.max }} lines.
              </p>
              <textarea
                [attr.id]="'notes-' + section.key"
                [attr.aria-describedby]="'notes-' + section.key + '-hint'"
                [attr.cdkFocusInitial]="first ? '' : null"
                rows="3"
                [value]="drafts()[section.key]"
                (input)="edit(section.key, $any($event.target).value)"
                class="block w-full rounded-2xl border-0 bg-white px-3 py-2 text-sm/6 text-gray-900 ring-1 ring-gray-300 ring-inset placeholder:text-gray-500 focus:ring-2 focus:ring-primary-600 focus:ring-inset dark:bg-white/5 dark:text-white dark:ring-white/10"
              ></textarea>
            </div>
          }
          @if (loops().length || closedAny()) {
            <section class="flex flex-col gap-1" aria-labelledby="notes-open-loops">
              <h3 id="notes-open-loops" tabindex="-1" class="text-sm/6 font-medium text-gray-900 outline-none dark:text-white">Open loops</h3>
              <p class="text-xs/5 text-gray-600 dark:text-gray-400">
                Who owes what, each tied to the item it came from. Mark one done when you've handled it; it moves to What lands.
              </p>
              @if (loops().length) {
                <ul class="flex flex-col divide-y divide-gray-200 rounded-2xl ring-1 ring-gray-300 ring-inset dark:divide-white/10 dark:ring-white/10">
                  @for (loop of loops(); track loop.id) {
                    <li class="flex items-center gap-3 px-3 py-2">
                      <div class="min-w-0 flex-1">
                        <p class="text-sm/6 text-gray-900 dark:text-white">{{ loop.text }}</p>
                        <p class="text-xs/5 text-gray-600 dark:text-gray-400">{{ status(loop) }}</p>
                      </div>
                      <button
                        type="button"
                        [attr.id]="'loop-done-' + loop.id"
                        [attr.aria-label]="'Mark done: ' + loop.text"
                        [disabled]="saving()"
                        (click)="markDone(loop)"
                        class="shrink-0 rounded-2xl px-3 py-1.5 text-sm/6 font-medium text-gray-700 ring-1 ring-gray-300 ring-inset hover:bg-gray-100 hover:text-gray-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:opacity-50 dark:text-gray-200 dark:ring-white/10 dark:hover:bg-white/10 dark:hover:text-white"
                      >Done</button>
                    </li>
                  }
                </ul>
              } @else {
                <p class="text-sm/6 text-gray-600 dark:text-gray-400">No open loops.</p>
              }
            </section>
          }
          @if (problem(); as message) {
            <p class="text-sm/6 text-state-danger-700 dark:text-state-danger-400" role="alert">{{ message }}</p>
          }
        </form>
      }
      <div dialogFooter class="flex items-center justify-end gap-3 border-t border-gray-200 px-6 py-4 dark:border-gray-700">
        <button
          type="button"
          (click)="close()"
          class="rounded-2xl px-4 py-2 text-sm/6 font-medium text-gray-600 hover:bg-gray-100 hover:text-gray-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gray-500 dark:text-gray-400 dark:hover:bg-gray-700 dark:hover:text-white"
        >Cancel</button>
        <button
          type="button"
          (click)="save()"
          [disabled]="loading() || saving() || !!loadError() || pendingDone().size > 0"
          class="rounded-2xl bg-primary-accessible px-4 py-2 text-sm/6 font-medium text-white hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:opacity-50"
        >{{ saving() ? 'Saving…' : 'Save notes' }}</button>
      </div>
    </app-dialog-shell>
  `,
})
export class ThreadNotesDialogComponent implements OnInit {
  protected readonly data = inject<ThreadNotesDialogData>(DIALOG_DATA);
  private readonly dialogRef = inject<DialogRef<ThreadNotesDialogResult>>(DialogRef);
  private readonly threads = inject(ThreadsService);
  private readonly toast = inject(ToastService);
  private readonly announcer = inject(LiveAnnouncer);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);

  protected readonly sections = THREAD_NOTES_SECTIONS;
  protected readonly loading = signal(true);
  protected readonly saving = signal(false);
  protected readonly loadError = signal<string | null>(null);
  protected readonly saveError = signal<string | null>(null);
  protected readonly notice = signal<string | null>(null);
  protected readonly drafts = signal<Drafts>(toDrafts(emptyThreadNotes()));
  /**
   * The loops as read: never edited here, and sent back unchanged so a save never closes one.
   * Only Done closes one, through its own route; a Done in flight is already left out.
   */
  protected readonly loops = signal<OpenLoop[]>([]);
  /** Loops marked done whose request hasn't answered; Save waits for them. */
  protected readonly pendingDone = signal<ReadonlySet<string>>(new Set());
  /** A loop was closed here, so the section stays (saying "No open loops") after the last one. */
  protected readonly closedAny = signal(false);
  protected readonly status = loopStatus;
  private version = 0;
  /** The drafts as last read from the server, to tell the user's edits from the server's. */
  private baseline: Drafts = toDrafts(emptyThreadNotes());

  private readonly notes = computed<ThreadNotes>(() => {
    const drafts = this.drafts();
    return {
      openLoops: this.loops(),
      forTheBrief: draftLines(drafts.forTheBrief),
      talkedThrough: draftLines(drafts.talkedThrough),
      whatLands: draftLines(drafts.whatLands),
      aboutUser: draftLines(drafts.aboutUser),
      requests: draftLines(drafts.requests),
    };
  });
  protected readonly problem = computed(() => notesProblem(this.notes()) ?? this.saveError());

  async ngOnInit(): Promise<void> {
    await this.load();
  }

  private async load(): Promise<boolean> {
    this.loading.set(true);
    try {
      const view = await this.threads.getNotes(this.data.scope);
      this.version = view.notesVersion;
      this.baseline = toDrafts(view.notes);
      this.drafts.set(this.baseline);
      this.loops.set(view.notes.openLoops.filter(loop => !this.pendingDone().has(loop.id)));
      this.loadError.set(null);
      return true;
    } catch {
      this.loadError.set("Couldn't load the notes. Close this and try again.");
      return false;
    } finally {
      this.loading.set(false);
    }
  }

  edit(section: ThreadNotesSection, value: string): void {
    this.saveError.set(null);
    this.drafts.update(drafts => ({ ...drafts, [section]: value }));
  }

  async save(): Promise<void> {
    if (this.saving() || this.loading() || notesProblem(this.notes())) return;
    this.saving.set(true);
    this.saveError.set(null);
    this.notice.set(null);
    try {
      await this.threads.putNotes(this.data.scope, this.notes(), this.version);
      this.dialogRef.close(true);
    } catch (error) {
      if (error instanceof HttpErrorResponse && error.status === 409) {
        if (await this.load()) {
          this.notice.set('These notes changed since you opened them. This is the latest copy; make your change again.');
        }
      } else {
        this.saveError.set("Couldn't save the notes. Try again.");
      }
    } finally {
      this.saving.set(false);
    }
  }

  /**
   * Close a loop now, optimistically: it leaves the list at once and focus moves to the next
   * loop's Done (or the section heading). On failure it comes back where it was, with a toast.
   */
  async markDone(loop: OpenLoop): Promise<void> {
    if (this.pendingDone().has(loop.id) || this.saving()) return;
    const index = this.loops().findIndex(candidate => candidate.id === loop.id);
    if (index < 0) return;
    this.pendingDone.update(ids => new Set([...ids, loop.id]));
    this.loops.update(loops => loops.filter(candidate => candidate.id !== loop.id));
    this.closedAny.set(true);
    this.focusAfterRemoval(index);
    try {
      const view = await this.threads.markLoopDone(this.data.scope, loop.id);
      this.pendingDone.update(ids => new Set([...ids].filter(id => id !== loop.id)));
      this.applyServer(view);
      this.announcer.announce(`Marked done: ${loop.text}. Moved to What lands.`);
    } catch {
      this.pendingDone.update(ids => new Set([...ids].filter(id => id !== loop.id)));
      this.loops.update(loops => {
        if (loops.some(candidate => candidate.id === loop.id)) return loops;
        const next = [...loops];
        next.splice(Math.min(index, next.length), 0, loop);
        return next;
      });
      this.toast.error("Couldn't mark that done", 'The loop is back in the list. Try again.');
    }
  }

  /** The server's notes after a Done; an older answer than the copy held is ignored. */
  private applyServer(view: ThreadNotesView): void {
    if (view.notesVersion < this.version) return;
    const server = toDrafts(view.notes);
    this.drafts.update(current => mergeDrafts(current, this.baseline, server));
    this.baseline = server;
    this.version = view.notesVersion;
    this.loops.set(view.notes.openLoops.filter(candidate => !this.pendingDone().has(candidate.id)));
  }

  /** Focus the Done that took the removed one's place, else the one before it, else the heading. */
  private focusAfterRemoval(index: number): void {
    const loops = this.loops();
    const target = loops[Math.min(index, loops.length - 1)];
    afterNextRender(
      () => {
        const root = this.host.nativeElement;
        const button = target ? root.querySelector<HTMLElement>(`#loop-done-${target.id}`) : null;
        (button ?? root.querySelector<HTMLElement>('#notes-open-loops'))?.focus();
      },
      { injector: this.injector },
    );
  }

  close(): void {
    this.dialogRef.close(undefined);
  }
}
