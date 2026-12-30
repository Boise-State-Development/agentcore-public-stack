import { ChangeDetectionStrategy, Component, OnInit, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { ConnectorStatusService } from '../settings/connectors/services/connector-status.service';
import { UserConnectorsService } from '../settings/connectors/services/user-connectors.service';
import { FEATURES } from '../services/features';
import { OAuthConsentService } from '../services/oauth-consent/oauth-consent.service';
import { ThreadsService } from '../threads/threads.service';
import { AssistantHowItWorksComponent } from './components/assistant-how-it-works.component';
import { AssistantSourcesPickerComponent } from './components/assistant-sources-picker.component';
import { briefArrival } from './onboarding';
import {
  ABOUT_USER_MAX,
  AssistantState,
  SourceOption,
  browserTimezone,
  cadenceLabel,
  defaultBriefHour,
  hourLabel,
  initialPicks,
  selectedRefs,
} from './personal-assistant.models';
import { PersonalAssistantService } from './personal-assistant.service';

type Step = 'welcome' | 'about' | 'sources' | 'brief' | 'ready';

const HOURS = Array.from({ length: 24 }, (_, hour) => hour);
const INPUT =
  'mt-2 block w-full rounded-2xl border-0 px-3 py-2 text-sm/6 text-gray-900 ring-1 ring-gray-300 ring-inset focus:ring-2 focus:ring-primary-500 dark:bg-gray-800 dark:text-white dark:ring-white/10';
const PRIMARY =
  'rounded-full bg-primary-accessible px-4 py-2 text-sm/6 font-semibold text-white hover:brightness-95 disabled:cursor-not-allowed disabled:opacity-45';
const QUIET =
  'rounded-full px-4 py-2 text-sm/6 font-semibold text-gray-700 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-white/10';
const SECONDARY =
  'rounded-full border border-gray-300 bg-white px-3 py-1.5 text-sm/6 font-semibold text-gray-900 hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-45 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:hover:bg-gray-700';

/**
 * The personal assistant's onboarding (docs/specs/personal-assistants.md §8.1), opened from the
 * sidebar's "Create a personal assistant". It teaches what the assistant is while it collects what
 * the assistant needs:
 *
 * 1. **Welcome**: the offered blueprint and four lessons (brief and check-ins, the thread, memory,
 *    asking first).
 * 2. **About you**: its name and the blueprint's question.
 * 3. **Sources**: what it may read.
 * 4. **Brief and check-ins**: the brief's hour in the browser's time zone, then `POST /assistant`.
 * 5. **Ready**: when the first brief arrives, the sign-ins the sources need, scheduled runs if they
 *    aren't on, and **Chat with** it, which opens the thread its hello started (§8.2).
 *
 * Nothing is written until step 4's button. The web asks for no notification permission here.
 */
@Component({
  selector: 'app-assistant-setup-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormsModule, RouterLink, AssistantSourcesPickerComponent, AssistantHowItWorksComponent],
  host: { class: 'block' },
  template: `
    <div class="mx-auto max-w-2xl px-4 py-8 sm:px-6">
      @if (loading()) {
        <div class="animate-pulse motion-reduce:animate-none" aria-hidden="true">
          <div class="h-8 w-2/3 rounded-sm bg-gray-200 dark:bg-white/10"></div>
          <div class="mt-3 h-4 w-full rounded-sm bg-gray-200 dark:bg-white/10"></div>
          <div class="mt-8 h-32 rounded-2xl bg-gray-200 dark:bg-white/10"></div>
        </div>
        <p class="sr-only" role="status">Loading your assistant</p>
      } @else if (loadError()) {
        <p role="alert" class="rounded-2xl border border-state-danger-200 bg-state-danger-50 px-4 py-3 text-sm/6 text-state-danger-800 dark:border-state-danger-900 dark:bg-state-danger-900/20 dark:text-state-danger-300">
          {{ loadError() }}
        </p>
      } @else if (step() === 'ready' && done(); as result) {
        <!-- 5. Ready -->
        <h1 class="text-2xl/8 font-semibold text-gray-900 dark:text-white">
          @if (result.assistant?.emoji; as emoji) {<span aria-hidden="true">{{ emoji }} </span>}{{ result.assistant?.name }} is ready
        </h1>
        <p class="mt-2 text-sm/6 text-gray-600 dark:text-gray-400">
          @if (firstBrief(); as when) {
            Say hello now, or wait for your first brief, which arrives {{ when }}. Both are in one thread, in the sidebar under your assistant’s name.
          } @else {
            Say hello now. You’ll find your thread in the sidebar under your assistant’s name.
          }
        </p>

        @if (result.scheduledRunsEnabled === false) {
          <div class="mt-5 rounded-2xl border border-state-warning-200 bg-state-warning-50 px-4 py-3 text-sm/6 text-state-warning-800 dark:border-state-warning-900 dark:bg-state-warning-900/20 dark:text-state-warning-200">
            <p>Your brief and check-ins are set up, but scheduled runs aren’t on yet, so they can’t run while you’re away.</p>
            <button type="button" [class]="secondary + ' mt-2'" [disabled]="enablingRuns()" (click)="enableRuns()">
              {{ enablingRuns() ? 'Turning on…' : 'Turn on scheduled runs' }}
            </button>
            @if (runsError()) {
              <p role="alert" class="mt-2">{{ runsError() }}</p>
            }
          </div>
        } @else if (runsJustEnabled()) {
          <p role="status" class="mt-5 text-sm/6 text-state-success-700 dark:text-state-success-300">Scheduled runs are on.</p>
        }

        <h2 class="mt-8 text-base/7 font-semibold text-gray-900 dark:text-white">Sign in to your sources</h2>
        @if (signIns().length) {
          <p class="text-sm/6 text-gray-600 dark:text-gray-400">
            Your assistant reads these as you. Sign in now, or later from its page.
          </p>
          <ul role="list" class="mt-3 divide-y divide-gray-100 rounded-2xl border border-gray-200 bg-white dark:divide-white/5 dark:border-white/10 dark:bg-gray-900">
            @for (provider of signIns(); track provider) {
              <li class="flex items-center justify-between gap-3 px-4 py-3">
                <span class="text-sm/6 font-medium text-gray-900 dark:text-white">{{ connectors.displayNameFor(provider) }}</span>
                @if (status.stateFor(provider) === 'connected') {
                  <span class="text-sm/6 font-medium text-state-success-700 dark:text-state-success-300">Signed in</span>
                } @else {
                  <button type="button" (click)="signIn(provider)" [class]="secondary">Sign in</button>
                }
              </li>
            }
          </ul>
        } @else {
          <p class="text-sm/6 text-gray-600 dark:text-gray-400">Nothing to sign in to.</p>
        }

        @if (features.pushNotifications) {
          <h2 class="mt-8 text-base/7 font-semibold text-gray-900 dark:text-white">On your phone</h2>
          <p class="text-sm/6 text-gray-600 dark:text-gray-400">
            Sign in to the mobile app and it offers to notify you when your brief arrives or your assistant needs an answer.
          </p>
        }

        @if (chatError()) {
          <p role="alert" class="mt-6 text-sm/6 text-state-danger-700 dark:text-state-danger-400">{{ chatError() }}</p>
        }
        <div class="mt-8 flex items-center justify-end gap-3">
          <a routerLink="/assistant" [class]="quiet">Settings</a>
          <button type="button" [class]="primary" [disabled]="openingChat()" (click)="openChat()">
            {{ openingChat() ? 'Opening…' : 'Chat with ' + (result.assistant?.name || 'your assistant') }}
          </button>
        </div>
      } @else if (offer(); as o) {
        @if (step() === 'welcome') {
          <!-- 1. Welcome -->
          <p class="text-sm/6 font-medium text-primary-700 dark:text-primary-300">Personal assistant</p>
          <h1 class="mt-1 text-2xl/8 font-semibold text-gray-900 dark:text-white">Create your personal assistant</h1>
          <p class="mt-2 text-sm/6 text-gray-600 dark:text-gray-400">
            It reads the sources you choose, sends you a morning brief, and checks in when something changes. Here’s how it works.
          </p>

          <div class="mt-6 flex items-start gap-3 rounded-2xl border border-gray-200 bg-white p-4 dark:border-white/10 dark:bg-gray-900">
            <span class="flex size-10 shrink-0 items-center justify-center rounded-full bg-primary-100 text-lg dark:bg-primary-900/50" aria-hidden="true">{{ o.emoji || '✦' }}</span>
            <div class="min-w-0">
              <p class="text-sm/6 font-semibold text-gray-900 dark:text-white">{{ o.name }}</p>
              @if (o.description) {
                <p class="text-sm/6 text-gray-600 dark:text-gray-400">{{ o.description }}</p>
              }
            </div>
          </div>

          <app-assistant-how-it-works class="mt-6" />

          <div class="mt-8 flex items-center justify-between gap-3">
            <a routerLink="/" [class]="quiet">Not now</a>
            <button type="button" (click)="next()" [class]="primary">Get started</button>
          </div>
        } @else {
          <p class="text-sm/6 font-medium text-primary-700 dark:text-primary-300">Step {{ stepNumber() }} of 3</p>

          @switch (step()) {
            @case ('about') {
              <!-- 2. About you -->
              <h1 class="mt-1 text-2xl/8 font-semibold text-gray-900 dark:text-white">About you</h1>
              <p class="mt-2 text-sm/6 text-gray-600 dark:text-gray-400">
                This is where its memory starts. It adds what it learns as you work together, and you can read or change that later.
              </p>
              <label for="assistant-name" class="mt-6 block text-sm/6 font-medium text-gray-900 dark:text-white">Its name</label>
              <input id="assistant-name" type="text" maxlength="120" [ngModel]="name()" (ngModelChange)="name.set($event)" [class]="input" />
              <label for="assistant-about" class="mt-6 block text-sm/6 font-medium text-gray-900 dark:text-white">
                {{ o.aboutPrompt || 'What should your assistant know about you?' }}
              </label>
              <p id="assistant-about-help" class="text-sm/6 text-gray-600 dark:text-gray-400">Your role, the people you work with, what matters right now. Only you and your assistant see it.</p>
              <textarea
                id="assistant-about"
                rows="6"
                [attr.maxlength]="aboutMax"
                aria-describedby="assistant-about-help assistant-about-count"
                [ngModel]="about()"
                (ngModelChange)="about.set($event)"
                [class]="input"
              ></textarea>
              <p id="assistant-about-count" class="mt-1 text-right text-xs/5 text-gray-600 dark:text-gray-400">{{ about().length }} / {{ aboutMax }}</p>
            }
            @case ('sources') {
              <!-- 3. Sources -->
              <h1 class="mt-1 text-2xl/8 font-semibold text-gray-900 dark:text-white">What may it read?</h1>
              <p class="mt-2 mb-4 text-sm/6 text-gray-600 dark:text-gray-400">
                It reads only what you tick, and required sources are always on. Some sources ask you to sign in, which you’ll do at the end. You can change these later.
              </p>
              @if (sourcesLoading()) {
                <div class="h-40 animate-pulse rounded-2xl bg-gray-200 motion-reduce:animate-none dark:bg-white/10" aria-hidden="true"></div>
                <p class="sr-only" role="status">Loading sources</p>
              } @else {
                <app-assistant-sources-picker [options]="options()" [(picks)]="picks" />
              }
            }
            @case ('brief') {
              <!-- 4. Brief and check-ins -->
              <h1 class="mt-1 text-2xl/8 font-semibold text-gray-900 dark:text-white">Your brief and check-ins</h1>
              <p class="mt-2 text-sm/6 text-gray-600 dark:text-gray-400">
                They post to your thread. A check-in stays quiet unless it finds something you should see.
              </p>
              @if (hasBrief()) {
                <label for="assistant-brief-hour" class="mt-6 block text-sm/6 font-medium text-gray-900 dark:text-white">When should your morning brief arrive?</label>
                <select
                  id="assistant-brief-hour"
                  [ngModel]="briefHour()"
                  (ngModelChange)="briefHour.set(+$event)"
                  class="mt-2 block w-48 rounded-2xl border-0 py-2 pl-3 pr-10 text-sm/6 text-gray-900 ring-1 ring-gray-300 ring-inset focus:ring-2 focus:ring-primary-500 dark:bg-gray-800 dark:text-white dark:ring-white/10"
                >
                  @for (hour of hours; track hour) {
                    <option [value]="hour">{{ hourText(hour) }}</option>
                  }
                </select>
              }
              @if (o.schedules?.length) {
                <ul role="list" class="mt-5 divide-y divide-gray-100 rounded-2xl border border-gray-200 bg-white text-sm/6 dark:divide-white/5 dark:border-white/10 dark:bg-gray-900">
                  @for (s of o.schedules; track s.id ?? s.label) {
                    <li class="flex flex-wrap items-baseline justify-between gap-x-3 px-4 py-3">
                      <span class="font-medium text-gray-900 dark:text-white">{{ s.role === 'brief' ? 'Brief' : 'Check-in' }}</span>
                      <span class="text-gray-600 dark:text-gray-400">
                        {{ s.role === 'brief' && hasBrief() ? cadence({ cadence: s.cadence, hourLocal: briefHour(), weekday: s.weekday }) : cadence(s) }}
                      </span>
                    </li>
                  }
                </ul>
                <p class="mt-3 text-sm/6 text-gray-600 dark:text-gray-400">Times are in {{ timezone }}. Change, pause or delete them later on the Schedules page.</p>
              } @else {
                <p class="mt-5 text-sm/6 text-gray-600 dark:text-gray-400">Your assistant has no schedules yet; it answers when you write to it.</p>
              }
            }
          }

          @if (error()) {
            <p role="alert" class="mt-6 rounded-2xl border border-state-danger-200 bg-state-danger-50 px-4 py-3 text-sm/6 text-state-danger-800 dark:border-state-danger-900 dark:bg-state-danger-900/20 dark:text-state-danger-300">
              {{ error() }}
            </p>
          }

          <div class="mt-8 flex items-center justify-between gap-3">
            <button type="button" (click)="back()" [disabled]="saving()" [class]="quiet">Back</button>
            @if (step() === 'brief') {
              <button type="button" (click)="setUp()" [disabled]="saving()" [class]="primary">
                {{ saving() ? 'Creating…' : 'Create assistant' }}
              </button>
            } @else {
              <button type="button" (click)="next()" [disabled]="step() === 'sources' && sourcesLoading()" [class]="primary">Next</button>
            }
          </div>
        }
      } @else if (service.assistant(); as a) {
        <h1 class="text-2xl/8 font-semibold text-gray-900 dark:text-white">You already have an assistant</h1>
        <p class="mt-2 text-sm/6 text-gray-700 dark:text-gray-300">
          {{ a.name }} is set up. <a routerLink="/assistant" class="font-semibold text-primary-700 underline dark:text-primary-300">Open its page</a> to change what it reads or when it checks in.
        </p>
      } @else {
        <p class="text-sm/6 text-gray-700 dark:text-gray-300">No assistant is offered to you right now.</p>
      }
    </div>
  `,
})
export class AssistantSetupPage implements OnInit {
  protected readonly service = inject(PersonalAssistantService);
  protected readonly status = inject(ConnectorStatusService);
  protected readonly connectors = inject(UserConnectorsService);
  protected readonly features = inject(FEATURES);
  private readonly consent = inject(OAuthConsentService);
  private readonly threads = inject(ThreadsService);

  protected readonly input = INPUT;
  protected readonly primary = PRIMARY;
  protected readonly quiet = QUIET;
  protected readonly secondary = SECONDARY;
  protected readonly aboutMax = ABOUT_USER_MAX;
  protected readonly hours = HOURS;
  protected readonly timezone = browserTimezone();

  protected readonly loading = signal(true);
  protected readonly loadError = signal<string | null>(null);
  protected readonly step = signal<Step>('welcome');
  protected readonly name = signal('');
  protected readonly about = signal('');
  protected readonly options = signal<SourceOption[]>([]);
  protected readonly picks = signal<Set<string>>(new Set());
  protected readonly sourcesLoading = signal(false);
  private sourcesLoaded = false;
  protected readonly briefHour = signal(7);
  protected readonly saving = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly done = signal<AssistantState | null>(null);
  protected readonly enablingRuns = signal(false);
  protected readonly runsError = signal<string | null>(null);
  protected readonly runsJustEnabled = signal(false);
  protected readonly openingChat = signal(false);
  protected readonly chatError = signal<string | null>(null);

  protected readonly offer = computed(() => this.service.offer());
  protected readonly hasBrief = computed(() =>
    (this.offer()?.schedules ?? []).some(s => s.role === 'brief' && s.cadence !== 'interval'),
  );
  protected readonly stepNumber = computed(() => ({ welcome: 0, about: 1, sources: 2, brief: 3, ready: 3 })[this.step()]);
  protected readonly signIns = computed(() => (this.done()?.access?.signIns ?? []).map(s => s.providerId));
  protected readonly firstBrief = computed(() => briefArrival(this.done()?.schedules));

  async ngOnInit(): Promise<void> {
    try {
      await this.service.load();
      const offer = this.offer();
      if (offer) {
        this.name.set(offer.name);
        this.briefHour.set(defaultBriefHour(offer));
      }
    } catch (err) {
      this.loadError.set(err instanceof Error ? err.message : 'Couldn’t load your assistant. Try again.');
    } finally {
      this.loading.set(false);
    }
  }

  protected hourText(hour: number): string {
    return hourLabel(hour);
  }

  protected cadence(s: Parameters<typeof cadenceLabel>[0]): string {
    return cadenceLabel(s);
  }

  protected async next(): Promise<void> {
    this.error.set(null);
    if (this.step() === 'welcome') {
      this.step.set('about');
    } else if (this.step() === 'about') {
      this.step.set('sources');
      await this.loadSources();
    } else if (this.step() === 'sources') {
      this.step.set('brief');
    }
  }

  protected back(): void {
    this.error.set(null);
    this.step.update(step => (step === 'brief' ? 'sources' : step === 'sources' ? 'about' : 'welcome'));
  }

  private async loadSources(): Promise<void> {
    if (this.sourcesLoaded) return;
    this.sourcesLoading.set(true);
    try {
      const listing = await this.service.sources();
      this.options.set(listing.sources);
      this.picks.set(initialPicks(listing.sources, 'setup'));
      this.sourcesLoaded = true;
    } catch (err) {
      this.error.set(err instanceof Error ? err.message : 'Couldn’t load your sources.');
    } finally {
      this.sourcesLoading.set(false);
    }
  }

  protected async setUp(): Promise<void> {
    const offer = this.offer();
    if (!offer) return;
    this.saving.set(true);
    this.error.set(null);
    try {
      const result = await this.service.setUp({
        blueprintId: offer.blueprintId,
        name: this.name().trim() || undefined,
        aboutUser: this.about(),
        sources: selectedRefs(this.options(), this.picks()),
        brief: this.hasBrief() ? { hourLocal: this.briefHour() } : undefined,
        timezone: this.timezone,
      });
      this.done.set(result);
      this.step.set('ready');
      const providers = (result.access?.signIns ?? []).map(s => s.providerId);
      if (providers.length) {
        this.connectors.ensureLoaded();
        void this.status.ensure(providers);
      }
      // Setup started the thread with its hello, so the sidebar can show it.
      this.threads.refresh();
    } catch (err) {
      this.error.set(err instanceof Error ? err.message : 'Your assistant couldn’t be set up.');
    } finally {
      this.saving.set(false);
    }
  }

  /** The popup's completion marks the provider signed in (`ConnectorStatusService`). */
  protected signIn(providerId: string): void {
    void this.consent.startUserConsent(providerId);
  }

  protected async openChat(): Promise<void> {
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

  protected async enableRuns(): Promise<void> {
    this.enablingRuns.set(true);
    this.runsError.set(null);
    try {
      await this.service.enableScheduledRuns();
      this.done.update(state => (state ? { ...state, scheduledRunsEnabled: true } : state));
      this.runsJustEnabled.set(true);
    } catch (err) {
      this.runsError.set(err instanceof Error ? err.message : 'Scheduled runs couldn’t be turned on.');
    } finally {
      this.enablingRuns.set(false);
    }
  }
}
