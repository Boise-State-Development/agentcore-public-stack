import { ChangeDetectionStrategy, Component, OnInit, computed, inject, signal } from '@angular/core';
import { Dialog } from '@angular/cdk/dialog';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { firstValueFrom } from 'rxjs';
import { FEATURES } from '../services/features';
import { OAuthConsentService } from '../services/oauth-consent/oauth-consent.service';
import { ConnectorStatusService } from '../settings/connectors/services/connector-status.service';
import { UserConnectorsService } from '../settings/connectors/services/user-connectors.service';
import {
  ThreadNotesDialogComponent,
  ThreadNotesDialogData,
  ThreadNotesDialogResult,
} from '../threads/components/thread-notes-dialog.component';
import { ThreadsService } from '../threads/threads.service';
import { AssistantHowItWorksComponent } from './components/assistant-how-it-works.component';
import { AssistantSourcesPickerComponent } from './components/assistant-sources-picker.component';
import {
  DeleteAssistantDialogComponent,
  DeleteAssistantDialogData,
  DeleteAssistantDialogResult,
} from './components/delete-assistant-dialog.component';
import { briefArrival } from './onboarding';
import {
  ABOUT_USER_MAX,
  AssistantSchedule,
  BlueprintScheduleSummary,
  DependentOpenLoop,
  SourceOption,
  browserTimezone,
  cadenceLabel,
  initialPicks,
  selectedRefs,
} from './personal-assistant.models';
import { PersonalAssistantError, PersonalAssistantService } from './personal-assistant.service';

const CARD =
  'rounded-2xl border border-gray-200 bg-white p-5 sm:p-6 dark:border-white/10 dark:bg-gray-900';
const INPUT =
  'mt-2 block w-full rounded-2xl border-0 px-3 py-2 text-sm/6 text-gray-900 ring-1 ring-gray-300 ring-inset focus:ring-2 focus:ring-primary-500 dark:bg-gray-800 dark:text-white dark:ring-white/10';
const PRIMARY =
  'rounded-full bg-primary-accessible px-4 py-2 text-sm/6 font-semibold text-white hover:brightness-95 disabled:cursor-not-allowed disabled:opacity-45';
const SECONDARY =
  'rounded-full border border-gray-300 bg-white px-3 py-1.5 text-sm/6 font-semibold text-gray-900 hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-45 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:hover:bg-gray-700';

/**
 * The assistant's own page, `/assistant` (docs/specs/personal-assistants.md §8.1): the home of the
 * user's assistant and of everything they can change about it. A header that opens its thread, the
 * thread's Notes, name and "about you", Sources, its brief and check-ins (with the blueprint's ones it
 * lacks, to add back, §7, and scheduled runs when they aren't on), a link to its memory, how it
 * works, and Delete (offering the memory export first). These were Settings → Assistant before; they
 * sit with the assistant because the thread, which starts with its first post, can't hold them. The
 * admin's half (instructions, model, required tools) is never shown or editable here. Without an
 * assistant it offers the onboarding.
 */
@Component({
  selector: 'app-assistant-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormsModule, RouterLink, AssistantSourcesPickerComponent, AssistantHowItWorksComponent],
  host: { class: 'block' },
  template: `
    <div class="mx-auto flex max-w-3xl flex-col gap-6 px-4 py-8 sm:px-6">
      @if (loading()) {
        <div class="h-16 animate-pulse rounded-2xl bg-gray-200 motion-reduce:animate-none dark:bg-white/10" aria-hidden="true"></div>
        <div class="flex flex-col gap-6" aria-hidden="true">
          @for (row of [1, 2, 3]; track row) {
            <div class="h-40 animate-pulse rounded-2xl bg-gray-200 motion-reduce:animate-none dark:bg-white/10"></div>
          }
        </div>
        <p class="sr-only" role="status">Loading your assistant</p>
      } @else if (loadError()) {
        <p role="alert" class="rounded-2xl border border-state-danger-200 bg-state-danger-50 px-4 py-3 text-sm/6 text-state-danger-800 dark:border-state-danger-900 dark:bg-state-danger-900/20 dark:text-state-danger-300">{{ loadError() }}</p>
      } @else if (assistant(); as a) {
        <header class="flex flex-wrap items-start gap-4">
          <span class="flex size-12 shrink-0 items-center justify-center rounded-full bg-primary-100 text-2xl dark:bg-primary-900/50" aria-hidden="true">{{ a.emoji || '✦' }}</span>
          <div class="min-w-0 flex-1">
            <h1 class="text-2xl/8 font-semibold text-gray-900 dark:text-white">{{ a.name }}</h1>
            @if (a.description) {
              <p class="text-sm/6 text-gray-600 dark:text-gray-400">{{ a.description }}</p>
            }
            @if (nextBrief(); as when) {
              <p class="mt-1 text-sm/6 text-gray-700 dark:text-gray-300" data-testid="next-brief">{{ thread() ? 'Your next brief arrives' : 'Your first brief arrives' }} {{ when }}.</p>
            }
          </div>
          @if (thread(); as t) {
            <a [routerLink]="['/s', t.currentSessionId]" [queryParams]="{ assistantId: t.scope }" [class]="primary">Open thread</a>
          } @else {
            <button type="button" [class]="primary" [disabled]="openingChat()" (click)="startChat()">
              {{ openingChat() ? 'Opening…' : 'Start chatting' }}
            </button>
          }
        </header>
        @if (chatError()) {
          <p role="alert" class="text-sm/6 text-state-danger-700 dark:text-state-danger-400">{{ chatError() }}</p>
        }

        @if (notice(); as n) {
          <div role="status" class="flex items-start justify-between gap-3 rounded-2xl border border-state-info-200 bg-state-info-50 px-4 py-3 text-sm/6 text-state-info-800 dark:border-state-info-900 dark:bg-state-info-900/20 dark:text-state-info-200">
            <p>
              Your assistant was updated by your admin.
              @if (n.removedSources.length) {
                It can no longer use {{ n.removedSources.join(', ') }}, so {{ n.removedSources.length === 1 ? 'that source was' : 'those sources were' }} removed.
              }
            </p>
            <button type="button" (click)="service.dismissNotice()" class="shrink-0 font-semibold underline">Dismiss</button>
          </div>
        }

        <!-- Thread -->
        <section [class]="card" aria-labelledby="assistant-thread-heading">
          <h2 id="assistant-thread-heading" class="text-base/7 font-semibold text-gray-900 dark:text-white">Thread</h2>
          @if (thread(); as t) {
            <p class="text-sm/6 text-gray-600 dark:text-gray-400">
              Everything your assistant sends lands in one thread. Its notes hold what it is tracking for you: open loops, what you asked for, and how its briefs landed.
            </p>
            <div class="mt-3 flex flex-wrap items-center gap-3">
              <a [routerLink]="['/s', t.currentSessionId]" [queryParams]="{ assistantId: t.scope }" [class]="secondary">Open thread</a>
              <button type="button" [class]="secondary" (click)="openNotes()">Notes</button>
            </div>
          } @else {
            <p class="text-sm/6 text-gray-600 dark:text-gray-400">
              Your thread is where you talk with your assistant, and where its briefs and check-ins arrive.
            </p>
          }
          @if (notificationSettings) {
            <p class="mt-3 text-sm/6 text-gray-600 dark:text-gray-400">
              Choose how its posts reach you in <a routerLink="/settings/notifications" class="font-semibold text-primary-700 underline dark:text-primary-300">notification settings</a>.
            </p>
          }
        </section>

        <!-- About you -->
        <section [class]="card" aria-labelledby="assistant-identity-heading">
          <h2 id="assistant-identity-heading" class="text-base/7 font-semibold text-gray-900 dark:text-white">About you</h2>
          <label for="assistant-settings-name" class="mt-3 block text-sm/6 font-medium text-gray-900 dark:text-white">Its name</label>
          <input id="assistant-settings-name" type="text" maxlength="120" [class]="input" [ngModel]="name()" (ngModelChange)="name.set($event)" />
          <label for="assistant-settings-about" class="mt-5 block text-sm/6 font-medium text-gray-900 dark:text-white">{{ a.aboutPrompt || 'What should your assistant know about you?' }}</label>
          <p id="assistant-settings-about-help" class="text-sm/6 text-gray-600 dark:text-gray-400">Your role, the people you work with, what matters right now. Only you and your assistant see it.</p>
          <textarea
            id="assistant-settings-about"
            rows="5"
            [attr.maxlength]="aboutMax"
            aria-describedby="assistant-settings-about-help"
            [class]="input"
            [ngModel]="about()"
            (ngModelChange)="about.set($event)"
          ></textarea>
          <div class="mt-4 flex items-center justify-end gap-3">
            @if (identityMessage()) {
              <p role="status" class="text-sm/6 text-gray-600 dark:text-gray-400">{{ identityMessage() }}</p>
            }
            <button type="button" [class]="primary" [disabled]="!identityChanged() || savingIdentity() || !name().trim()" (click)="saveIdentity()">
              {{ savingIdentity() ? 'Saving…' : 'Save' }}
            </button>
          </div>
        </section>

        <!-- Sources -->
        <section [class]="card" aria-labelledby="assistant-sources-heading">
          <h2 id="assistant-sources-heading" class="text-base/7 font-semibold text-gray-900 dark:text-white">Sources</h2>
          <p class="mb-4 text-sm/6 text-gray-600 dark:text-gray-400">What your assistant may read. Changes take effect on your next message.</p>
          @if (unavailable().length) {
            <p class="mb-4 rounded-2xl border border-state-warning-200 bg-state-warning-50 px-4 py-3 text-sm/6 text-state-warning-800 dark:border-state-warning-900 dark:bg-state-warning-900/20 dark:text-state-warning-200">
              Your account can’t use {{ unavailable().join(', ') }}, so your assistant runs without {{ unavailable().length === 1 ? 'it' : 'them' }}.
            </p>
          }
          @if (sourcesLoading()) {
            <div class="h-40 animate-pulse rounded-2xl bg-gray-200 motion-reduce:animate-none dark:bg-white/10" aria-hidden="true"></div>
            <p class="sr-only" role="status">Loading sources</p>
          } @else if (sourcesError()) {
            <p role="alert" class="text-sm/6 text-state-danger-700 dark:text-state-danger-400">{{ sourcesError() }}</p>
          } @else {
            <app-assistant-sources-picker [options]="options()" [(picks)]="picks" />
            @if (loopWarning(); as w) {
              <div role="alert" class="mt-4 rounded-2xl border border-state-warning-200 bg-state-warning-50 px-4 py-3 text-sm/6 text-state-warning-800 dark:border-state-warning-900 dark:bg-state-warning-900/20 dark:text-state-warning-200">
                <p>{{ w.message }}</p>
                <ul role="list" class="mt-2 list-disc pl-5">
                  @for (loop of w.loops; track loop.id) {
                    <li>{{ loop.text }}</li>
                  }
                </ul>
                <div class="mt-3 flex flex-wrap justify-end gap-2">
                  <button type="button" [class]="secondary" [disabled]="savingSources()" (click)="keepSources()">Keep {{ w.loops.length === 1 ? 'it' : 'them' }} checkable</button>
                  <button type="button" [class]="secondary" [disabled]="savingSources()" (click)="saveSources(true)">Remove anyway</button>
                </div>
              </div>
            }
            <div class="mt-4 flex items-center justify-end gap-3">
              @if (sourcesMessage()) {
                <p role="status" class="text-sm/6 text-gray-600 dark:text-gray-400">{{ sourcesMessage() }}</p>
              }
              <button type="button" [class]="primary" [disabled]="!sourcesChanged() || savingSources()" (click)="saveSources()">
                {{ savingSources() ? 'Saving…' : 'Save sources' }}
              </button>
            </div>
          }
          @if (signIns().length) {
            <h3 class="mt-6 text-sm/6 font-semibold text-gray-900 dark:text-white">Sign-ins</h3>
            <ul role="list" class="mt-2 divide-y divide-gray-100 dark:divide-white/5">
              @for (provider of signIns(); track provider) {
                <li class="flex items-center justify-between gap-3 py-2">
                  <span class="text-sm/6 text-gray-900 dark:text-white">{{ connectors.displayNameFor(provider) }}</span>
                  @if (status.stateFor(provider) === 'connected') {
                    <span class="text-sm/6 font-medium text-state-success-700 dark:text-state-success-300">Signed in</span>
                  } @else {
                    <button type="button" [class]="secondary" (click)="signIn(provider)">Sign in</button>
                  }
                </li>
              }
            </ul>
          }
        </section>

        <!-- Schedules -->
        <section [class]="card" aria-labelledby="assistant-schedules-heading">
          <h2 id="assistant-schedules-heading" class="text-base/7 font-semibold text-gray-900 dark:text-white">Brief and check-ins</h2>
          <p class="text-sm/6 text-gray-600 dark:text-gray-400">They post to your thread. Change times, pause or edit them on the <a routerLink="/schedules" class="font-semibold text-primary-700 underline dark:text-primary-300">Schedules</a> page.</p>
          @if (runsOff()) {
            <div class="mt-3 rounded-2xl border border-state-warning-200 bg-state-warning-50 px-4 py-3 text-sm/6 text-state-warning-800 dark:border-state-warning-900 dark:bg-state-warning-900/20 dark:text-state-warning-200" data-testid="runs-off">
              <p>Scheduled runs aren’t on, so your brief and check-ins can’t run while you’re away.</p>
              <button type="button" [class]="secondary + ' mt-2'" [disabled]="enablingRuns()" (click)="enableRuns()">
                {{ enablingRuns() ? 'Turning on…' : 'Turn on scheduled runs' }}
              </button>
            </div>
          }
          @if (schedules().length) {
            <ul role="list" class="mt-3 divide-y divide-gray-100 dark:divide-white/5">
              @for (s of schedules(); track s.scheduleId) {
                <li class="flex flex-wrap items-center justify-between gap-2 py-3">
                  <div class="min-w-0">
                    <a [routerLink]="['/schedules', s.scheduleId]" class="text-sm/6 font-medium text-gray-900 hover:underline dark:text-white">{{ s.label }}</a>
                    <p class="text-sm/6 text-gray-600 dark:text-gray-400">
                      {{ cadence(s) }} · {{ s.timezone }}@if (s.state !== 'active') { · {{ stateLabel(s.state) }}}
                    </p>
                    @if (s.customized) {
                      <p class="text-xs/5 text-gray-600 dark:text-gray-400">You edited this one, so your admin’s updates leave your wording alone.</p>
                    } @else if (!s.followsBlueprint && s.role) {
                      <p class="text-xs/5 text-gray-600 dark:text-gray-400">Your admin no longer updates this one; it’s yours to keep or delete.</p>
                    }
                  </div>
                </li>
              }
            </ul>
          } @else if (!missing().length) {
            <p class="mt-3 text-sm/6 text-gray-600 dark:text-gray-400">No schedules. Your assistant answers when you write to it.</p>
          }
          @if (missing().length) {
            <h3 class="mt-4 text-sm/6 font-semibold text-gray-900 dark:text-white">Not set up</h3>
            <ul role="list" class="mt-1 divide-y divide-gray-100 dark:divide-white/5">
              @for (m of missing(); track m.id) {
                <li class="flex flex-wrap items-center justify-between gap-2 py-3">
                  <div class="min-w-0">
                    <p class="text-sm/6 font-medium text-gray-900 dark:text-white">{{ m.label }}</p>
                    <p class="text-sm/6 text-gray-600 dark:text-gray-400">{{ cadence(m) }} · {{ timezone }}</p>
                  </div>
                  <button type="button" [class]="secondary" [disabled]="adding() === m.id" (click)="addBack(m)">
                    {{ adding() === m.id ? 'Adding…' : 'Add it back' }}
                  </button>
                </li>
              }
            </ul>
          }
          @if (scheduleMessage()) {
            <p role="status" class="mt-2 text-sm/6 text-gray-600 dark:text-gray-400">{{ scheduleMessage() }}</p>
          }
        </section>

        <!-- Memory -->
        @if (a.personalSpaceId) {
          <section [class]="card" aria-labelledby="assistant-memory-heading">
            <h2 id="assistant-memory-heading" class="text-base/7 font-semibold text-gray-900 dark:text-white">Memory</h2>
            <p class="text-sm/6 text-gray-600 dark:text-gray-400">The people, priorities and preferences your assistant has saved. You can read, change or delete any of it.</p>
            <a [routerLink]="['/memory-spaces', a.personalSpaceId]" class="mt-3 inline-block text-sm/6 font-semibold text-primary-700 underline dark:text-primary-300">Open its memory</a>
          </section>
        }

        <!-- How it works -->
        <section [class]="card" aria-labelledby="assistant-how-heading">
          <h2 id="assistant-how-heading" class="mb-4 text-base/7 font-semibold text-gray-900 dark:text-white">How it works</h2>
          <app-assistant-how-it-works />
        </section>

        <!-- Delete -->
        <section class="rounded-2xl border border-state-danger-200 p-5 sm:p-6 dark:border-state-danger-900" aria-labelledby="assistant-delete-heading">
          <h2 id="assistant-delete-heading" class="text-base/7 font-semibold text-gray-900 dark:text-white">Delete assistant</h2>
          <p class="text-sm/6 text-gray-600 dark:text-gray-400">Removes its memory, schedules and thread. You can set up a new one afterwards.</p>
          @if (deleteError()) {
            <p role="alert" class="mt-2 text-sm/6 text-state-danger-700 dark:text-state-danger-400">{{ deleteError() }}</p>
          }
          <button
            type="button"
            (click)="confirmDelete()"
            [disabled]="deleting()"
            class="mt-3 rounded-full bg-state-danger-600 px-4 py-2 text-sm/6 font-semibold text-white hover:bg-state-danger-700 disabled:cursor-not-allowed disabled:opacity-45"
          >
            {{ deleting() ? 'Deleting…' : 'Delete assistant' }}
          </button>
        </section>
      } @else if (service.offer(); as o) {
        <h1 class="text-2xl/8 font-semibold text-gray-900 dark:text-white">Your personal assistant</h1>
        <section [class]="card">
          <h2 class="text-base/7 font-semibold text-gray-900 dark:text-white">
            @if (o.emoji) {<span aria-hidden="true">{{ o.emoji }} </span>}{{ o.name }}
          </h2>
          @if (o.description) {
            <p class="text-sm/6 text-gray-600 dark:text-gray-400">{{ o.description }}</p>
          }
          <app-assistant-how-it-works class="mt-5" />
          <a routerLink="/assistant/setup" class="mt-5 inline-block rounded-full bg-primary-accessible px-4 py-2 text-sm/6 font-semibold text-white hover:brightness-95">Get started</a>
        </section>
      } @else {
        <h1 class="text-2xl/8 font-semibold text-gray-900 dark:text-white">Your personal assistant</h1>
        <p class="text-sm/6 text-gray-600 dark:text-gray-400">No assistant is offered to you right now.</p>
      }
    </div>
  `,
})
export class AssistantPage implements OnInit {
  protected readonly service = inject(PersonalAssistantService);
  protected readonly status = inject(ConnectorStatusService);
  protected readonly connectors = inject(UserConnectorsService);
  private readonly consent = inject(OAuthConsentService);
  private readonly threads = inject(ThreadsService);
  private readonly dialog = inject(Dialog);
  private readonly features = inject(FEATURES);

  protected readonly card = CARD;
  protected readonly input = INPUT;
  protected readonly primary = PRIMARY;
  protected readonly secondary = SECONDARY;
  protected readonly aboutMax = ABOUT_USER_MAX;
  protected readonly timezone = browserTimezone();

  protected readonly loading = signal(true);
  protected readonly loadError = signal<string | null>(null);

  protected readonly assistant = this.service.assistant;
  protected readonly notice = computed(() => this.service.state()?.notice ?? null);
  protected readonly schedules = computed<AssistantSchedule[]>(() => this.service.state()?.schedules ?? []);
  protected readonly missing = computed<BlueprintScheduleSummary[]>(() =>
    (this.service.state()?.missingSchedules ?? []).filter(m => !!m.id),
  );
  protected readonly unavailable = computed(() => this.service.state()?.access?.unavailableTools ?? []);
  protected readonly signIns = computed(() => (this.service.state()?.access?.signIns ?? []).map(s => s.providerId));
  /** Settings → Notifications exists under either flag (`settings.routes.ts`). */
  protected readonly notificationSettings = this.features.proactiveRuns || this.features.pushNotifications;
  /** The assistant's standing thread, once setup, Start chatting or a first post has made one. */
  protected readonly thread = computed(() => {
    const id = this.assistant()?.assistantId;
    if (!id || !this.threads.threads.hasValue()) return null;
    return this.threads.threads.value().find(t => t.scope === id) ?? null;
  });
  protected readonly nextBrief = computed(() => briefArrival(this.schedules()));
  /** The server said scheduled runs are off; unknown (`null`) shows nothing. */
  protected readonly runsOff = computed(() => this.service.state()?.scheduledRunsEnabled === false && this.schedules().length > 0);
  protected readonly enablingRuns = signal(false);
  protected readonly openingChat = signal(false);
  protected readonly chatError = signal<string | null>(null);

  protected readonly name = signal('');
  protected readonly about = signal('');
  protected readonly savingIdentity = signal(false);
  protected readonly identityMessage = signal<string | null>(null);
  protected readonly identityChanged = computed(() => {
    const a = this.assistant();
    return !!a && (this.name().trim() !== a.name || this.about() !== a.aboutUser);
  });

  protected readonly options = signal<SourceOption[]>([]);
  protected readonly picks = signal<Set<string>>(new Set());
  private readonly savedRefs = signal<string[]>([]);
  protected readonly sourcesLoading = signal(false);
  protected readonly sourcesError = signal<string | null>(null);
  protected readonly savingSources = signal(false);
  protected readonly sourcesMessage = signal<string | null>(null);
  /** A save refused because open loops depend on a source it removes (§6.4), until confirmed or undone. */
  protected readonly loopWarning = signal<{ message: string; loops: DependentOpenLoop[] } | null>(null);
  protected readonly sourcesChanged = computed(
    () => selectedRefs(this.options(), this.picks()).join('\n') !== this.savedRefs().join('\n'),
  );

  protected readonly adding = signal<string | null>(null);
  protected readonly scheduleMessage = signal<string | null>(null);
  protected readonly deleting = signal(false);
  protected readonly deleteError = signal<string | null>(null);

  async ngOnInit(): Promise<void> {
    try {
      await this.service.load();
      this.resetIdentity();
    } catch (err) {
      this.loadError.set(err instanceof Error ? err.message : 'Couldn’t load your assistant.');
    } finally {
      this.loading.set(false);
    }
    if (this.assistant()) await this.loadSources();
    const providers = this.signIns();
    if (providers.length) {
      this.connectors.ensureLoaded();
      void this.status.ensure(providers);
    }
  }

  protected async startChat(): Promise<void> {
    this.openingChat.set(true);
    this.chatError.set(null);
    try {
      await this.service.openThread();
    } catch (err) {
      this.chatError.set(err instanceof Error ? err.message : 'Couldn’t open the chat.');
    } finally {
      this.openingChat.set(false);
    }
  }

  protected cadence(s: Parameters<typeof cadenceLabel>[0]): string {
    return cadenceLabel(s);
  }

  protected stateLabel(state: string): string {
    return state === 'paused' ? 'Paused' : state.charAt(0).toUpperCase() + state.slice(1);
  }

  private resetIdentity(): void {
    const a = this.assistant();
    this.name.set(a?.name ?? '');
    this.about.set(a?.aboutUser ?? '');
  }

  /** `quiet` re-reads behind the list already shown, with no skeleton. */
  private async loadSources(quiet = false): Promise<void> {
    if (!quiet) this.sourcesLoading.set(true);
    this.sourcesError.set(null);
    try {
      const listing = await this.service.sources();
      this.options.set(listing.sources);
      const picks = initialPicks(listing.sources, 'settings');
      this.picks.set(picks);
      this.savedRefs.set(selectedRefs(listing.sources, picks));
    } catch (err) {
      this.sourcesError.set(err instanceof Error ? err.message : 'Couldn’t load your sources.');
    } finally {
      this.sourcesLoading.set(false);
    }
  }

  protected async saveIdentity(): Promise<void> {
    const a = this.assistant();
    if (!a) return;
    const body: { name?: string; aboutUser?: string } = {};
    if (this.name().trim() !== a.name) body.name = this.name().trim();
    if (this.about() !== a.aboutUser) body.aboutUser = this.about();
    if (!Object.keys(body).length) return;
    this.savingIdentity.set(true);
    this.identityMessage.set(null);
    try {
      await this.service.update(body);
      this.resetIdentity();
      this.identityMessage.set('Saved.');
      if (body.name) this.threads.refresh();
    } catch (err) {
      this.identityMessage.set(err instanceof Error ? err.message : 'Couldn’t save.');
    } finally {
      this.savingIdentity.set(false);
    }
  }

  protected async saveSources(confirmOpenLoops = false): Promise<void> {
    const refs = selectedRefs(this.options(), this.picks());
    this.savingSources.set(true);
    this.sourcesMessage.set(null);
    this.loopWarning.set(null);
    try {
      await this.service.update(confirmOpenLoops ? { sources: refs, confirmOpenLoops } : { sources: refs });
      this.sourcesMessage.set('Saved. Your next message uses these sources.');
      // Re-read the list: a loop source's read tool may have joined or left the required ones.
      await this.loadSources(true);
      const providers = this.signIns();
      if (providers.length) {
        this.connectors.ensureLoaded();
        void this.status.ensure(providers);
      }
    } catch (err) {
      if (err instanceof PersonalAssistantError && err.openLoops.length) {
        this.loopWarning.set({ message: err.message, loops: err.openLoops });
      } else {
        this.sourcesMessage.set(err instanceof Error ? err.message : 'Couldn’t save your sources.');
      }
    } finally {
      this.savingSources.set(false);
    }
  }

  /** Back out of a removal open loops depend on: the picks go back to what is saved. */
  protected keepSources(): void {
    this.loopWarning.set(null);
    this.picks.set(initialPicks(this.options(), 'settings'));
  }

  protected signIn(providerId: string): void {
    void this.consent.startUserConsent(providerId);
  }

  /** The thread's own Notes dialog, as its top bar opens it (chief-of-staff-thread.md §7.4). */
  protected openNotes(): void {
    const a = this.assistant();
    if (!a) return;
    this.dialog.open<ThreadNotesDialogResult, ThreadNotesDialogData>(ThreadNotesDialogComponent, {
      data: { scope: a.assistantId, title: a.name || 'Thread' },
    });
  }

  protected async enableRuns(): Promise<void> {
    this.enablingRuns.set(true);
    this.scheduleMessage.set(null);
    try {
      await this.service.enableScheduledRuns();
      this.scheduleMessage.set('Scheduled runs are on.');
    } catch (err) {
      this.scheduleMessage.set(err instanceof Error ? err.message : 'Scheduled runs couldn’t be turned on.');
    } finally {
      this.enablingRuns.set(false);
    }
  }

  protected async addBack(schedule: BlueprintScheduleSummary): Promise<void> {
    if (!schedule.id) return;
    this.adding.set(schedule.id);
    this.scheduleMessage.set(null);
    try {
      const result = await this.service.addSchedule(schedule.id, this.timezone);
      this.scheduleMessage.set(
        result.scheduledRunsEnabled === false
          ? `Added ${schedule.label}. Turn on scheduled runs so it can run while you’re away.`
          : `Added ${schedule.label}.`,
      );
    } catch (err) {
      this.scheduleMessage.set(err instanceof Error ? err.message : 'Couldn’t add the schedule.');
    } finally {
      this.adding.set(null);
    }
  }

  protected async confirmDelete(): Promise<void> {
    const a = this.assistant();
    if (!a) return;
    const ref = this.dialog.open<DeleteAssistantDialogResult, DeleteAssistantDialogData>(DeleteAssistantDialogComponent, {
      data: { name: a.name, personalSpaceId: a.personalSpaceId },
    });
    if ((await firstValueFrom(ref.closed)) !== true) return;
    this.deleting.set(true);
    this.deleteError.set(null);
    try {
      await this.service.remove();
      this.threads.refresh();
    } catch (err) {
      this.deleteError.set(err instanceof Error ? err.message : 'Couldn’t delete your assistant.');
    } finally {
      this.deleting.set(false);
    }
  }
}
