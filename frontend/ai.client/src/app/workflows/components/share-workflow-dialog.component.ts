import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  inject,
  signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  heroChevronDown,
  heroInformationCircle,
  heroLink,
  heroMagnifyingGlass,
  heroPlus,
  heroTrash,
} from '@ng-icons/heroicons/outline';
import { Subject, catchError, debounceTime, distinctUntilChanged, of, switchMap } from 'rxjs';

import { DialogShellComponent } from '../../components/dialog/dialog-shell.component';
import { UserApiService } from '../../users/services/user-api.service';
import { UserSearchResult } from '../../assistants/models/assistant.model';
import { WorkflowsApiService } from '../../services/workflows/workflows-api.service';
import { workflowLinkFor } from '../../services/workflows/workflow-link';
import {
  WorkflowAgentShare,
  WorkflowPermission,
  WorkflowRef,
  WorkflowShareEntry,
  WorkflowSharePermission,
  WorkflowShares,
} from '../../services/workflows/workflow.models';

/** Good enough to tell an address from a half-typed name: the backend is the authority. */
const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export interface ShareWorkflowDialogData {
  ref: WorkflowRef;
  title: string;
  /** What a starter reads about the workflow (#2787), shown under the title; absent or empty for none. */
  description?: string;
  /** The caller's permission: the owner manages shares, Can edit sees them read-only. */
  permission: WorkflowPermission;
  /**
   * The names of the workflow's Agents, for the note Can edit reads (and an older server's owner):
   * the owner's own dialog lists them from the server instead (§11.2).
   */
  agentNames: string[];
}

/** Nothing to hand back: every change is saved as it is made. `undefined` is the only close. */
export type ShareWorkflowDialogResult = void;

/**
 * Share a workflow (docs/specs/workflow-designer.md §11.1): **Can use** opens, previews and starts it;
 * **Can edit** also saves changes to it. Sharing and deleting stay the owner's.
 *
 * Unlike the Agent dialog, each add, change and removal is saved at once and the list redrawn from
 * the server's answer, so there is no Save to forget and nothing to diff. The share is on the
 * workflow's skill, so a hand-built skill with several workflows shares them all; the designer's own
 * skill holds one.
 *
 * A workflow share alone shares none of its Agents, and someone who can't use one can't run it
 * (§11.2). So the owner's dialog lists every Agent the workflow uses, from the server, and every one
 * of the owner's own Agents is sent when people are added, and shared at Can use with everyone the
 * workflow is then shared with, in the same request. There is no opt-out (#2862): leaving one out only
 * gives people a workflow that fails at that step. Nobody can be added until that list has loaded once,
 * so an add can never go out without its Agents. A notice under the add field says what adding does,
 * with the count, before anyone is added, in a live region so it is heard when it appears. One that
 * someone on the list can't use yet offers Share with them. An Agent someone else owns is named with
 * whom to ask, and is never sent. Sharing an Agent also lets people use the owner's skills bound to it, so the row says
 * which. Can edit sees no list, only a note naming the Agents.
 */
@Component({
  selector: 'app-share-workflow-dialog',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DialogShellComponent, NgIcon],
  providers: [provideIcons({ heroChevronDown, heroInformationCircle, heroLink, heroMagnifyingGlass, heroPlus, heroTrash })],
  host: { class: 'block' },
  template: `
    <app-dialog-shell
      [title]="'Share ' + data.title"
      description="Choose who can use this workflow, and who can also change it."
      (closed)="close()"
    >
      <!--
        The workflow's description (#2787) opens the body, which scrolls, never the header, which does not:
        600 characters in the header left no room for the form on a 320px phone.
      -->
      @if (description) {
        <p
          class="mb-4 rounded-2xl bg-gray-50 px-3 py-2 text-sm/6 break-words text-gray-700 dark:bg-white/5 dark:text-gray-300"
          data-testid="wf-share-description"
        >
          {{ description }}
        </p>
      }
      @if (!canManage()) {
        <p class="rounded-2xl border border-gray-200 bg-gray-50 px-4 py-3 text-sm/6 text-gray-600 dark:border-gray-700 dark:bg-white/5 dark:text-gray-400">
          Only the owner can change who this workflow is shared with. You can still copy the link below.
        </p>
      } @else {
        <section>
          <h3 class="text-sm/6 font-semibold text-gray-900 dark:text-white">Add people</h3>
          <div class="mt-2 flex gap-2">
            <div class="relative min-w-0 flex-1">
              <ng-icon
                name="heroMagnifyingGlass"
                class="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-gray-500 dark:text-gray-400"
                aria-hidden="true"
              />
              <label for="wf-share-add" class="sr-only">Add people by name or email</label>
              <input
                id="wf-share-add"
                type="text"
                cdkFocusInitial
                autocomplete="off"
                [value]="query()"
                (input)="onQuery($any($event.target).value)"
                (keydown.enter)="$event.preventDefault(); addTyped()"
                [disabled]="busy() || !listed()"
                [attr.aria-describedby]="agentNotice() ? 'wf-share-agents-notice' : null"
                placeholder="Name or email address"
                class="block w-full rounded-2xl border border-gray-300 bg-white py-2 pr-3 pl-9 text-sm/6 text-gray-900 placeholder:text-gray-500 focus:border-primary-500 focus:ring-2 focus:ring-primary-500 focus:outline-none disabled:opacity-60 dark:border-gray-600 dark:bg-gray-900 dark:text-white dark:placeholder:text-gray-400"
              />
            </div>
            <div class="relative inline-flex shrink-0">
              <label for="wf-share-permission" class="sr-only">Permission for people you add</label>
              <select
                id="wf-share-permission"
                [value]="newPermission()"
                (change)="newPermission.set($any($event.target).value)"
                class="appearance-none rounded-2xl border border-gray-300 bg-white py-2 pr-9 pl-3 text-sm/6 text-gray-900 focus:border-primary-500 focus:ring-2 focus:ring-primary-500 focus:outline-none dark:border-gray-600 dark:bg-gray-900 dark:text-white"
              >
                <option value="viewer">Can use</option>
                <option value="editor">Can edit</option>
              </select>
              <ng-icon
                name="heroChevronDown"
                class="pointer-events-none absolute top-1/2 right-3 size-4 -translate-y-1/2 text-gray-500 dark:text-gray-400"
                aria-hidden="true"
              />
            </div>
          </div>
          <p class="mt-1 text-xs/5 text-gray-600 dark:text-gray-400">
            Can use opens, previews and starts it. Can edit also saves changes to it.
          </p>
          <!--
            Adding waits for the list (#2862): without it the add would go out with no Agents. A failed
            load says why the field is off and offers a retry, rather than leaving a dead field.
          -->
          @if (loaded() && !listed()) {
            <div class="mt-2 flex flex-wrap items-center gap-x-3 gap-y-2 text-xs/5 text-gray-600 dark:text-gray-400" data-testid="wf-share-add-blocked">
              <p class="min-w-0 flex-1">People can be added once the list loads, so the workflow’s Agents are shared with them too.</p>
              <button
                type="button"
                (click)="retryLoad()"
                [attr.aria-disabled]="retrying() || null"
                class="shrink-0 rounded-2xl border border-gray-300 bg-white px-3 py-1 text-xs/5 font-semibold text-gray-900 hover:bg-gray-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 aria-disabled:opacity-60 dark:border-gray-600 dark:bg-gray-900 dark:text-white dark:hover:bg-gray-800"
              >
                {{ retrying() ? 'Trying again…' : 'Try again' }}
              </button>
            </div>
          }
          <!--
            What adding someone also does (#2862), said before anyone is added. Plain text in a polite
            live region that is always there, so the notice is read out when the list's answer inserts it;
            and the add field's description, so it is heard again on coming back to the field.
          -->
          <div aria-live="polite" data-testid="wf-share-agents-live">
            @if (agentNotice(); as notice) {
              <p
                id="wf-share-agents-notice"
                class="mt-2 flex items-start gap-2 rounded-2xl border border-state-info-200 bg-state-info-50 px-3 py-2 text-xs/5 text-state-info-800 dark:border-state-info-800 dark:bg-state-info-900/20 dark:text-state-info-300"
                data-testid="wf-share-agents-notice"
              >
                <ng-icon name="heroInformationCircle" class="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                <span class="min-w-0">{{ notice }}</span>
              </p>
            }
          </div>

          @if (query().trim().length > 0) {
            <div class="mt-2 overflow-hidden rounded-2xl border border-gray-200 bg-white dark:border-gray-700 dark:bg-gray-900">
              @if (typedEmails().length; as count) {
                <button
                  type="button"
                  (click)="addTyped()"
                  [disabled]="busy() || !listed()"
                  class="flex w-full items-center gap-2.5 px-4 py-2.5 text-left text-sm/6 text-gray-900 hover:bg-gray-50 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary-500 disabled:opacity-60 dark:text-white dark:hover:bg-gray-800 dark:focus-visible:outline-primary-accessible-dark"
                >
                  <ng-icon name="heroPlus" class="size-4 shrink-0 text-primary-accessible dark:text-primary-accessible-dark" aria-hidden="true" />
                  <span class="truncate">Add {{ count === 1 ? typedEmails()[0] : count + ' email addresses' }}</span>
                </button>
              }
              @if (searching()) {
                <p class="px-4 py-2.5 text-sm/6 text-gray-600 dark:text-gray-400" role="status">Searching for people…</p>
              } @else if (results().length) {
                <ul class="max-h-48 divide-y divide-gray-200 overflow-y-auto dark:divide-gray-700" role="listbox" aria-label="Matching people">
                  @for (person of results(); track person.userId) {
                    <li>
                      <button
                        type="button"
                        role="option"
                        [attr.aria-selected]="hasAccess(person.email)"
                        [disabled]="hasAccess(person.email) || busy() || !listed()"
                        (click)="add([person.email])"
                        class="flex w-full items-center justify-between gap-3 px-4 py-2.5 text-left text-sm/6 hover:bg-gray-50 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-60 dark:hover:bg-gray-800 dark:focus-visible:outline-primary-accessible-dark"
                      >
                        <span class="min-w-0 flex-1">
                          <span class="block truncate font-medium text-gray-900 dark:text-white">{{ person.name }}</span>
                          <span class="block truncate text-xs/5 text-gray-600 dark:text-gray-400">{{ person.email }}</span>
                        </span>
                        @if (hasAccess(person.email)) {
                          <span class="shrink-0 text-xs/5 text-gray-600 dark:text-gray-400">Already has access</span>
                        }
                      </button>
                    </li>
                  }
                </ul>
              } @else if (!typedEmails().length && query().trim().length >= 2) {
                <p class="px-4 py-3 text-sm/6 text-gray-600 dark:text-gray-400">
                  Nobody by that name. Type a full email address to add someone who hasn’t signed in yet.
                </p>
              }
            </div>
          }
        </section>
      }

      <section [class.mt-6]="canManage()">
        <div class="flex items-baseline justify-between gap-3">
          <h3 class="text-sm/6 font-semibold text-gray-900 dark:text-white">People with access</h3>
          @if (loaded()) {
            <span class="text-xs/5 text-gray-600 tabular-nums dark:text-gray-400">{{ shares().length }}</span>
          }
        </div>

        @if (!loaded()) {
          <ul aria-hidden="true" class="mt-2 overflow-hidden rounded-2xl border border-gray-200 dark:border-gray-700">
            <li class="flex items-center gap-3 px-4 py-2.5">
              <div class="h-3 flex-1 animate-pulse rounded-sm bg-gray-200 motion-reduce:animate-none dark:bg-gray-700"></div>
              <div class="h-7 w-24 shrink-0 animate-pulse rounded-2xl bg-gray-100 motion-reduce:animate-none dark:bg-gray-800"></div>
            </li>
          </ul>
          <span class="sr-only" role="status">Loading who this workflow is shared with…</span>
        } @else if (!shares().length) {
          <p class="mt-2 rounded-2xl border border-dashed border-gray-300 px-4 py-5 text-center text-sm/6 text-gray-600 dark:border-gray-700 dark:text-gray-400">
            Not shared with anyone yet.
          </p>
        } @else {
          <ul class="mt-2 max-h-56 divide-y divide-gray-200 overflow-y-auto rounded-2xl border border-gray-200 dark:divide-gray-700 dark:border-gray-700" aria-label="People with access">
            @for (entry of shares(); track entry.email) {
              <li class="flex items-center gap-3 px-4 py-2.5">
                <p class="min-w-0 flex-1 truncate text-sm/6 text-gray-900 dark:text-white">{{ entry.email }}</p>
                @if (canManage()) {
                  <div class="relative inline-flex shrink-0">
                    <label class="sr-only" [attr.for]="'wf-share-perm-' + $index">Permission for {{ entry.email }}</label>
                    <select
                      [id]="'wf-share-perm-' + $index"
                      [value]="entry.permission"
                      [disabled]="busy()"
                      (change)="setPermission(entry, $any($event.target).value)"
                      class="appearance-none rounded-2xl border border-gray-300 bg-white py-1 pr-8 pl-2.5 text-xs/5 text-gray-900 focus:border-primary-500 focus:ring-2 focus:ring-primary-500 focus:outline-none disabled:opacity-60 dark:border-gray-600 dark:bg-gray-900 dark:text-white"
                    >
                      <option value="viewer">Can use</option>
                      <option value="editor">Can edit</option>
                    </select>
                    <ng-icon
                      name="heroChevronDown"
                      class="pointer-events-none absolute top-1/2 right-2.5 size-3.5 -translate-y-1/2 text-gray-500 dark:text-gray-400"
                      aria-hidden="true"
                    />
                  </div>
                  <button
                    type="button"
                    (click)="remove(entry)"
                    [disabled]="busy()"
                    [attr.aria-label]="'Remove ' + entry.email"
                    class="flex size-8 shrink-0 items-center justify-center rounded-2xl text-gray-500 hover:bg-state-danger-50 hover:text-state-danger-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-state-danger-500 disabled:opacity-60 dark:text-gray-400 dark:hover:bg-state-danger-900/20 dark:hover:text-state-danger-400"
                  >
                    <ng-icon name="heroTrash" class="size-4" aria-hidden="true" />
                  </button>
                } @else {
                  <span class="shrink-0 text-xs/5 text-gray-600 dark:text-gray-400">
                    {{ entry.permission === 'editor' ? 'Can edit' : 'Can use' }}
                  </span>
                }
              </li>
            }
          </ul>
        }

        @if (!agents().length && data.agentNames.length) {
          <p class="mt-3 flex items-start gap-2 text-xs/5 text-gray-600 dark:text-gray-400" data-testid="wf-share-agents-note">
            <ng-icon name="heroInformationCircle" class="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            <span>
              People need each of its Agents ({{ agentList() }}) to run it. Someone who can’t use one of them
              sees that step blocked until they remove it or the Agent’s owner shares it.
            </span>
          </p>
        }
      </section>

      @if (canManage() && agents().length) {
        <section class="mt-6" aria-labelledby="wf-share-agents-heading" data-testid="wf-share-agents">
          <h3 id="wf-share-agents-heading" class="text-sm/6 font-semibold text-gray-900 dark:text-white">Agents it uses</h3>
          <p class="mt-1 text-xs/5 text-gray-600 dark:text-gray-400">People need each of these to run the workflow.</p>
          <!-- Information only (#2862): no control in a row except Share with them, and no hover. -->
          <ul class="mt-2 divide-y divide-gray-200 rounded-2xl border border-gray-200 dark:divide-gray-700 dark:border-gray-700">
            @for (agent of agents(); track agent.agentId) {
              <li class="flex items-start gap-3 px-4 py-3">
                <div class="min-w-0 flex-1">
                  <p class="truncate text-sm/6 font-medium text-gray-900 dark:text-white">
                    @if (agent.emoji) {<span aria-hidden="true">{{ agent.emoji }} </span>}{{
                      agent.name || (agent.canShare ? 'Untitled Agent' : 'An Agent you can’t open')
                    }}
                  </p>
                  <p class="text-xs/5 text-gray-600 dark:text-gray-400">{{ roleOf(agent) }}</p>
                  <p class="text-xs/5" [class]="agent.missing.length || !agent.canShare ? 'text-state-warning-800 dark:text-state-warning-300' : 'text-gray-600 dark:text-gray-400'">
                    {{ statusOf(agent) }}
                  </p>
                  @if (agent.canShare && agent.skills.length) {
                    <p class="text-xs/5 text-gray-600 dark:text-gray-400">
                      Sharing it also lets people use your {{ agent.skills.length === 1 ? 'skill' : 'skills' }} {{ agent.skills.join(', ') }}.
                    </p>
                  }
                </div>
                @if (agent.canShare && agent.missing.length) {
                  <button
                    type="button"
                    (click)="shareAgent(agent)"
                    [disabled]="busy()"
                    [attr.aria-label]="'Share ' + (agent.name || 'this Agent') + ' with ' + peopleCount(agent.missing.length)"
                    class="shrink-0 rounded-2xl border border-gray-300 bg-white px-3 py-1 text-xs/5 font-semibold text-gray-900 hover:bg-gray-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:opacity-60 dark:border-gray-600 dark:bg-gray-900 dark:text-white dark:hover:bg-gray-800"
                  >
                    Share with them
                  </button>
                }
              </li>
            }
          </ul>
        </section>
      }

      <!-- The link (#2789): like an Agent's, it opens a new conversation, here with the run sheet up. -->
      <section class="mt-6" data-testid="wf-share-link">
        <h3 class="text-sm/6 font-semibold text-gray-900 dark:text-white">Link</h3>
        <p class="mt-1 text-xs/5 text-gray-600 dark:text-gray-400">
          Opens a new conversation with this workflow ready to start. Only people who can use the workflow can open it.
        </p>
        <div class="mt-2 flex gap-2">
          <label for="wf-share-link" class="sr-only">Link to this workflow</label>
          <input
            id="wf-share-link"
            type="text"
            readonly
            [value]="link"
            (focus)="$any($event.target).select()"
            class="min-w-0 flex-1 rounded-2xl border border-gray-300 bg-gray-50 px-3 py-2 text-sm/6 text-gray-600 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-900 dark:text-gray-300"
          />
          <button
            type="button"
            (click)="copyLink()"
            class="inline-flex min-h-11 shrink-0 items-center gap-2 rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 font-medium text-gray-700 hover:bg-gray-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-200 dark:hover:bg-gray-700"
          >
            <ng-icon name="heroLink" class="size-4" aria-hidden="true" />
            {{ copied() ? 'Copied' : 'Copy' }}
          </button>
        </div>
      </section>

      @if (error(); as message) {
        <p role="alert" class="mt-4 rounded-2xl border border-state-danger-200 bg-state-danger-50 px-4 py-2 text-sm/6 text-state-danger-800 dark:border-state-danger-800/60 dark:bg-state-danger-900/20 dark:text-state-danger-300">
          {{ message }}
        </p>
      }
      <p class="sr-only" aria-live="polite">{{ announcement() }}</p>

      <div dialogFooter class="flex justify-end border-t border-gray-200 px-6 py-4 dark:border-gray-700">
        <button
          type="button"
          (click)="close()"
          class="rounded-2xl bg-primary-accessible px-4 py-2 text-sm/6 font-semibold text-white hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:focus-visible:outline-primary-accessible-dark"
        >
          Done
        </button>
      </div>
    </app-dialog-shell>
  `,
})
export class ShareWorkflowDialogComponent {
  protected readonly data = inject<ShareWorkflowDialogData>(DIALOG_DATA);
  /** The workflow's description (#2787), plain text; empty for none. */
  protected readonly description = (this.data.description ?? '').trim();
  private readonly dialogRef = inject<DialogRef<ShareWorkflowDialogResult>>(DialogRef);
  private readonly workflows = inject(WorkflowsApiService);
  private readonly users = inject(UserApiService);

  protected readonly query = signal('');
  protected readonly results = signal<UserSearchResult[]>([]);
  protected readonly searching = signal(false);
  protected readonly newPermission = signal<WorkflowSharePermission>('viewer');

  protected readonly shares = signal<WorkflowShareEntry[]>([]);
  protected readonly loaded = signal(false);
  /**
   * The server has answered with the list (and its Agents) at least once. Adding waits for it (#2862):
   * before then, or after a failed load, which Agents to send is unknown.
   */
  protected readonly listed = signal(false);
  protected readonly retrying = signal(false);
  /** The owner's own reading of the answer, once loaded; until then, what the caller said. */
  protected readonly canManage = signal(this.data.permission === 'owner');
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly announcement = signal('');

  /** The share link (#2789), the same for everyone who can open this dialog. */
  protected readonly link = workflowLinkFor(this.data.ref, typeof window !== 'undefined' ? window.location.origin : '');
  protected readonly copied = signal(false);
  /** The one timer that turns Copied back into Copy: a second copy restarts it, closing clears it. */
  private copiedTimer: ReturnType<typeof setTimeout> | undefined;
  private readonly destroyRef = inject(DestroyRef);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);
  private destroyed = false;

  protected readonly agentList = computed(() => this.data.agentNames.join(', '));

  /** Every Agent the workflow uses, as the server lists them for its owner (§11.2). */
  protected readonly agents = signal<WorkflowAgentShare[]>([]);
  /** The owner's own Agents: every one is shared, at Can use, with each person added (#2862). */
  private readonly shareable = computed(() => this.agents().filter((agent) => agent.canShare));

  /** What adding someone also shares, with the real counts; empty when the workflow uses no Agent. */
  protected readonly agentNotice = computed(() => {
    const total = this.agents().length;
    const count = this.shareable().length;
    if (!total) return '';
    const its = (n: number) => (n === 1 ? 'its Agent' : `its ${n} Agents`);
    if (count === total) return `Sharing this workflow also shares ${its(count)} at Can use.`;
    if (!count) {
      return `Sharing this workflow can’t share ${its(total)} from here. The list below says why.`;
    }
    return `Sharing this workflow also shares ${count} of its ${total} Agents at Can use. The list below says why.`;
  });

  /** Addresses typed into the field, comma-separated runs included; all of them must parse. */
  protected readonly typedEmails = computed(() => {
    const raw = this.query().trim();
    if (!raw) return [];
    const parts = raw.split(/[,;\s]+/).map((part) => part.trim().toLowerCase()).filter(Boolean);
    const valid = parts.filter((part) => EMAIL_PATTERN.test(part) && !this.hasAccess(part));
    return valid.length === parts.length ? valid : [];
  });

  private readonly queries = new Subject<string>();

  constructor() {
    this.queries
      .pipe(
        debounceTime(250),
        distinctUntilChanged(),
        switchMap((q) => {
          if (q.length < 2 || EMAIL_PATTERN.test(q)) return of({ users: [] as UserSearchResult[] });
          this.searching.set(true);
          return this.users.searchUsers(q, 10).pipe(catchError(() => of({ users: [] as UserSearchResult[] })));
        }),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe((response) => {
        this.searching.set(false);
        this.results.set(response.users ?? []);
      });
    this.destroyRef.onDestroy(() => {
      this.destroyed = true;
      clearTimeout(this.copiedTimer);
    });
    void this.load();
  }

  protected onQuery(value: string): void {
    this.query.set(value);
    this.queries.next(value.trim());
  }

  protected hasAccess(email: string): boolean {
    const normalized = email.trim().toLowerCase();
    return this.shares().some((entry) => entry.email === normalized);
  }

  protected addTyped(): void {
    if (!this.listed()) return;
    const emails = this.typedEmails();
    if (emails.length) void this.add(emails);
    else if (this.query().trim()) this.error.set('That doesn’t look like an email address.');
  }

  protected async add(emails: string[]): Promise<void> {
    // Never add without the Agents: until the list has answered, which ones to send is unknown.
    if (!this.listed()) return;
    const permission = this.newPermission();
    const label = permission === 'editor' ? 'Can edit' : 'Can use';
    const agentIds = this.shareable().map((agent) => agent.agentId);
    const total = this.agents().length;
    const done = await this.apply(
      () => this.workflows.share(this.data.ref, emails, permission, agentIds),
      'People couldn’t be added. Try again.',
    );
    if (!done) return;
    this.query.set('');
    this.queries.next('');
    this.results.set([]);
    const which =
      agentIds.length === total ? (total === 1 ? 'its Agent' : 'its Agents') : `${agentIds.length} of its ${total} Agents`;
    const agents = agentIds.length ? `, and ${which} shared with them` : '';
    this.announcement.set(`${emails.length === 1 ? emails[0] : emails.length + ' people'} added with ${label}${agents}.`);
  }

  /** Share one of the owner's Agents with everyone the workflow is already shared with. */
  protected async shareAgent(agent: WorkflowAgentShare): Promise<void> {
    const count = agent.missing.length;
    const done = await this.apply(
      () => this.workflows.shareAgents(this.data.ref, [agent.agentId]),
      'That Agent couldn’t be shared. Try again.',
    );
    if (done) this.announcement.set(`${agent.name || 'The Agent'} shared with ${this.peopleCount(count)}.`);
  }

  protected roleOf(agent: WorkflowAgentShare): string {
    const steps = agent.steps.length ? `${agent.steps.length === 1 ? 'Step' : 'Steps'} ${agent.steps.join(', ')}` : '';
    if (agent.runsIn) return steps ? `The workflow runs in it. ${steps}` : 'The workflow runs in it';
    return steps;
  }

  protected statusOf(agent: WorkflowAgentShare): string {
    if (agent.reason === 'not_yours') return 'Someone else’s Agent. Ask its owner to share it with these people.';
    if (agent.reason === 'project') return 'A project’s Agent. Only the project’s members can use it.';
    if (agent.reason === 'personal') return 'Your personal assistant. Only you can use it.';
    if (agent.reason === 'unavailable') return 'You can’t open this Agent, so it can’t be shared from here.';
    if (agent.missing.length) return `${this.peopleCount(agent.missing.length)} here can’t use it yet.`;
    if (agent.visibility === 'PUBLIC') return 'Everyone can use it.';
    return this.shares().length ? 'Everyone here can use it.' : 'Yours. Shared with people you add.';
  }

  protected peopleCount(count: number): string {
    return count === 1 ? '1 person' : `${count} people`;
  }

  protected async setPermission(entry: WorkflowShareEntry, permission: WorkflowSharePermission): Promise<void> {
    if (entry.permission === permission) return;
    const done = await this.apply(
      () => this.workflows.updateShare(this.data.ref, entry.email, permission),
      'That permission couldn’t be changed. Try again.',
    );
    if (done) this.announcement.set(`${entry.email} now ${permission === 'editor' ? 'can edit' : 'can use'} this workflow.`);
  }

  protected async remove(entry: WorkflowShareEntry): Promise<void> {
    const done = await this.apply(
      () => this.workflows.unshare(this.data.ref, [entry.email]),
      'That person couldn’t be removed. Try again.',
    );
    if (done) this.announcement.set(`${entry.email} no longer has access.`);
  }

  protected close(): void {
    this.dialogRef.close();
  }

  protected copyLink(): void {
    const refused = 'The link couldn’t be copied. Select it and copy it instead.';
    // No Clipboard API (plain http on a LAN address, some webviews): say so rather than do nothing.
    if (typeof navigator === 'undefined' || !navigator.clipboard) {
      this.error.set(refused);
      return;
    }
    navigator.clipboard
      .writeText(this.link)
      .then(() => {
        this.error.set(null);
        this.copied.set(true);
        // A live region announces a change, so a second copy must not write the same text: alternate
        // a trailing no-break space, which a screen reader doesn't read.
        this.announcement.update((now) => (now === 'Link copied.' ? 'Link copied.\u00a0' : 'Link copied.'));
        clearTimeout(this.copiedTimer);
        this.copiedTimer = setTimeout(() => this.copied.set(false), 2000);
      })
      .catch(() => this.error.set(refused));
  }

  /** Load the list again after a failed load; the button stays put so focus stays on it. */
  protected async retryLoad(): Promise<void> {
    if (this.retrying()) return;
    this.retrying.set(true);
    this.error.set(null);
    try {
      await this.load();
    } finally {
      this.retrying.set(false);
    }
  }

  private async load(): Promise<void> {
    try {
      this.adopt(await this.workflows.listShares(this.data.ref));
      this.focusAddField();
    } catch (err) {
      this.error.set(this.workflows.messageFor(err, 'Who has this workflow couldn’t be loaded.'));
    } finally {
      this.loaded.set(true);
    }
  }

  /**
   * The add field is disabled until the list loads, so the dialog opens with focus on its container
   * (CDK's fallback when `cdkFocusInitial` can't take it). Once the field is enabled, move focus there,
   * but only if nobody has moved it on: still on the container, or on the body because the Try again
   * button that held it is gone.
   */
  private focusAddField(): void {
    if (this.destroyed || !this.canManage()) return;
    afterNextRender(
      () => {
        const active = document.activeElement;
        const container = this.host.nativeElement.closest('.cdk-dialog-container');
        if (active && active !== document.body && active !== container) return;
        this.host.nativeElement.querySelector<HTMLInputElement>('#wf-share-add')?.focus();
      },
      { injector: this.injector },
    );
  }

  /** Run one change, redraw from the server's answer, and say why when it fails. */
  private async apply(call: () => Promise<WorkflowShares>, fallback: string): Promise<boolean> {
    if (this.busy()) return false;
    this.busy.set(true);
    this.error.set(null);
    try {
      this.adopt(await call());
      return true;
    } catch (err) {
      this.error.set(this.workflows.messageFor(err, fallback));
      // A failed change may have half-landed (a dropped connection): show what is stored.
      try {
        this.adopt(await this.workflows.listShares(this.data.ref));
      } catch {
        /* the error above already says something went wrong */
      }
      return false;
    } finally {
      this.busy.set(false);
    }
  }

  private adopt(shares: WorkflowShares): void {
    this.shares.set(shares.sharedWith);
    this.canManage.set(shares.canManage);
    const agents = shares.agents ?? [];
    this.agents.set(agents);
    this.listed.set(true);
  }
}
