import {
  Component,
  ChangeDetectionStrategy,
  signal,
  computed,
  inject,
} from '@angular/core';
import { NgTemplateOutlet } from '@angular/common';
import { Dialog } from '@angular/cdk/dialog';
import { firstValueFrom } from 'rxjs';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  heroKey, heroPlus, heroTrash, heroClipboardDocument,
  heroCheck, heroChevronDown, heroChevronUp, heroShieldCheck,
  heroExclamationTriangle, heroCpuChip, heroArrowPath,
  heroCodeBracket, heroCommandLine, heroClock, heroXMark,
  heroWrenchScrewdriver, heroRocketLaunch, heroArrowRight,
  heroCheckCircle, heroSignal,
} from '@ng-icons/heroicons/outline';
import { ToastService } from '../../../services/toast/toast.service';
import { ConfigService } from '../../../services/config.service';
import { ModelService } from '../../../session/services/model/model.service';
import { ApiKeyService, ApiKey, CreateApiKeyResponse } from './api-key.service';
import { parseIso } from '../../../utils/date';
import { SpinnerComponent } from '../../../components/spinner/spinner.component';
import { FEATURES } from '../../../services/features';
import { CodingToolsSetupComponent } from './coding-tools-setup.component';
import {
  ConfirmationDialogComponent,
  ConfirmationDialogData,
} from '../../../components/confirmation-dialog';

type ResponseType = 'non-streaming' | 'streaming';
type ExampleFormat = 'simple' | 'conversation';
type ExampleLanguage = 'curl' | 'python' | 'javascript';
type PageTab = 'start' | 'coding-tools' | 'api';
/** `expiring` is the last two weeks, when the card starts asking for a rotation. */
type KeyState = 'active' | 'expiring' | 'expired';

const DAY_MS = 24 * 60 * 60 * 1000;
const EXPIRING_DAYS = 14;

const FOCUS_RING =
  'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-secondary-accessible dark:focus-visible:outline-secondary-accessible-dark';
const PRIMARY_BUTTON =
  'inline-flex min-h-11 items-center justify-center gap-2 rounded-2xl bg-secondary-accessible px-4 py-2 text-sm/6 font-semibold text-white shadow-xs transition-colors hover:bg-secondary-accessible/90 disabled:cursor-not-allowed disabled:opacity-50 ' +
  FOCUS_RING;
const SECONDARY_BUTTON =
  'inline-flex min-h-11 items-center justify-center gap-2 rounded-2xl border border-gray-300 bg-white px-4 py-2 text-sm/6 font-semibold text-gray-700 transition-colors hover:bg-gray-50 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-200 dark:hover:bg-gray-700 ' +
  FOCUS_RING;
const CARD = 'rounded-lg border border-gray-200 bg-white dark:border-white/10 dark:bg-gray-800';
const INPUT =
  'block w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 placeholder-gray-400 focus:border-secondary-accessible focus:outline-hidden focus:ring-2 focus:ring-secondary-accessible/30 disabled:opacity-50 dark:border-gray-600 dark:bg-gray-900 dark:text-white dark:placeholder-gray-500';

@Component({
  selector: 'app-api-keys',
  imports: [NgIcon, NgTemplateOutlet, SpinnerComponent, CodingToolsSetupComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  providers: [
    provideIcons({
      heroKey, heroPlus, heroTrash, heroClipboardDocument,
      heroCheck, heroChevronDown, heroChevronUp, heroShieldCheck,
      heroExclamationTriangle, heroCpuChip, heroArrowPath,
      heroCodeBracket, heroCommandLine, heroClock, heroXMark,
      heroWrenchScrewdriver, heroRocketLaunch, heroArrowRight,
      heroCheckCircle, heroSignal,
    }),
  ],
  host: {
    class: 'block',
    // Coming back from a terminal is when a first request has just been made.
    '(window:focus)': 'onWindowFocus()',
  },
  template: `
    <div class="flex flex-col gap-6">
      <header>
        <h2 class="text-lg/7 font-semibold text-gray-900 dark:text-white">API Keys</h2>
        <p class="mt-1 text-sm/6 text-gray-500 dark:text-gray-400">
          {{ gatewayEnabled
            ? 'One key for the chat API and for coding tools like Claude Code and Codex.'
            : 'Programmatic access to the chat API.' }}
        </p>
      </header>

      <!-- ── Key card ─────────────────────────────────────────────── -->
      <section aria-labelledby="api-key-card-title" data-testid="api-key-card">
        <h3 id="api-key-card-title" class="sr-only">Your API key</h3>
        @if (loading()) {
          <span role="status" class="sr-only">Loading your API key</span>
          <div [class]="card + ' animate-pulse p-5 motion-reduce:animate-none'" aria-hidden="true">
            <div class="flex items-center gap-4">
              <div class="size-12 rounded-lg bg-gray-200 dark:bg-gray-700"></div>
              <div class="flex-1">
                <div class="h-5 w-40 rounded-xs bg-gray-200 dark:bg-gray-700"></div>
                <div class="mt-2 h-4 w-64 rounded-xs bg-gray-200 dark:bg-gray-700"></div>
              </div>
            </div>
            <div class="mt-5 h-2 w-full rounded-full bg-gray-200 dark:bg-gray-700"></div>
          </div>
        } @else if (createdKeySecret(); as secret) {
          <!-- The one moment the secret exists in the page. -->
          <div class="rounded-lg border border-state-success-300 bg-state-success-50 p-5 dark:border-state-success-700/50 dark:bg-state-success-950/30" data-testid="api-key-reveal">
            <div class="flex items-start gap-3">
              <ng-icon name="heroShieldCheck" class="mt-0.5 size-6 shrink-0 text-state-success-700 dark:text-state-success-400" aria-hidden="true" />
              <div class="min-w-0 flex-1">
                <p class="text-base/7 font-semibold text-state-success-900 dark:text-state-success-100">Your new key is ready</p>
                <p class="text-sm/6 text-state-success-800 dark:text-state-success-200">Copy it now and keep it somewhere safe. You won't be able to see it again.</p>
                <div class="mt-3 flex flex-col gap-2 sm:flex-row sm:items-stretch">
                  <code class="block min-w-0 flex-1 break-all rounded-lg border border-state-success-200 bg-white px-3 py-2.5 font-mono text-sm/6 text-gray-900 select-all dark:border-state-success-800 dark:bg-gray-900 dark:text-gray-100">{{ secret }}</code>
                  <button type="button" (click)="copyToClipboard(secret, 'secret')" [class]="primaryButton" aria-label="Copy API key">
                    <ng-icon [name]="copiedField() === 'secret' ? 'heroCheck' : 'heroClipboardDocument'" class="size-4" aria-hidden="true" />
                    {{ copiedField() === 'secret' ? 'Copied' : 'Copy key' }}
                  </button>
                </div>
                <div class="mt-4 flex flex-wrap items-center gap-2">
                  <span class="text-sm/6 font-medium text-state-success-900 dark:text-state-success-100">Next:</span>
                  @if (gatewayEnabled) {
                    <button type="button" (click)="finishCreate('coding-tools')" [class]="secondaryButton">
                      <ng-icon name="heroWrenchScrewdriver" class="size-4" aria-hidden="true" /> Set up a coding tool
                    </button>
                  }
                  <button type="button" (click)="finishCreate('api')" [class]="secondaryButton">
                    <ng-icon name="heroCodeBracket" class="size-4" aria-hidden="true" /> Call the API from code
                  </button>
                  <button type="button" (click)="closeCreateDialog()" class="min-h-11 rounded-2xl px-3 text-sm/6 font-medium text-state-success-800 hover:underline dark:text-state-success-200 {{ focusRing }}">
                    Done
                  </button>
                </div>
              </div>
            </div>
          </div>
        } @else if (showCreateDialog()) {
          <form [class]="card + ' p-5'" (submit)="$event.preventDefault(); createKey()" data-testid="api-key-create-form">
            <div class="flex items-start justify-between gap-3">
              <div>
                <label for="key-name" class="text-base/7 font-semibold text-gray-900 dark:text-white">Name your key</label>
                <p class="text-sm/6 text-gray-500 dark:text-gray-400">A name helps you recognise it later, like "laptop" or "grading-script". It lasts 90 days.</p>
              </div>
              <button type="button" (click)="closeCreateDialog()" class="inline-flex size-11 shrink-0 items-center justify-center rounded-lg text-gray-400 hover:bg-gray-100 hover:text-gray-600 dark:hover:bg-gray-700 dark:hover:text-gray-200 {{ focusRing }}" aria-label="Cancel creating a key">
                <ng-icon name="heroXMark" class="size-5" aria-hidden="true" />
              </button>
            </div>
            <div class="mt-3 flex flex-col gap-2 sm:flex-row">
              <input id="key-name" type="text" placeholder="e.g. laptop" autocomplete="off"
                [value]="newKeyName()" (input)="newKeyName.set($any($event.target).value)"
                [disabled]="creating()" [class]="input + ' sm:flex-1'" />
              <button type="submit" [disabled]="!newKeyName().trim() || creating()" [class]="primaryButton">
                @if (creating()) {
                  <app-spinner size="sm" variant="on-solid" label="Generating" /> Generating…
                } @else {
                  Generate key
                }
              </button>
            </div>
          </form>
        } @else if (apiKey(); as key) {
          <div [class]="card + ' p-5 ' + keyCardBorder()">
            <div class="flex flex-col gap-4 sm:flex-row sm:items-start">
              <div class="flex min-w-0 flex-1 items-start gap-4">
                <div class="flex size-12 shrink-0 items-center justify-center rounded-lg {{ keyIconTile() }}">
                  <ng-icon name="heroKey" class="size-6" aria-hidden="true" />
                </div>
                <div class="min-w-0">
                  <div class="flex flex-wrap items-center gap-2">
                    <p class="truncate text-base/7 font-semibold text-gray-900 dark:text-white" data-testid="api-key-name">{{ key.name }}</p>
                    <span class="inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs/5 font-medium {{ statusPill() }}" data-testid="api-key-status">
                      <span class="size-1.5 rounded-full {{ statusDot() }}" aria-hidden="true"></span>
                      {{ statusLabel() }}
                    </span>
                  </div>
                  <p class="mt-0.5 text-sm/6 text-gray-500 dark:text-gray-400">
                    Created {{ formatDay(key.created_at) }}
                    <span aria-hidden="true">·</span>
                    @if (key.last_used_at) {
                      Last used {{ relativeTime(key.last_used_at) }}
                    } @else {
                      Not used yet
                    }
                  </p>
                </div>
              </div>
              <div class="flex shrink-0 items-center gap-2">
                <button type="button" (click)="handleCreateClick()" [class]="keyState() === 'active' ? secondaryButton : primaryButton" data-testid="api-key-rotate">
                  @if (keyState() === 'expired') {
                    <ng-icon name="heroPlus" class="size-4" aria-hidden="true" /> Create new key
                  } @else {
                    <ng-icon name="heroArrowPath" class="size-4" aria-hidden="true" /> Rotate key
                  }
                </button>
                <button type="button" (click)="deleteKey()" [disabled]="deleting()"
                  class="inline-flex size-11 items-center justify-center rounded-2xl text-gray-400 transition-colors hover:bg-state-danger-50 hover:text-state-danger-600 disabled:cursor-not-allowed disabled:opacity-50 dark:hover:bg-state-danger-950/30 dark:hover:text-state-danger-400 {{ focusRing }}"
                  [attr.aria-label]="'Delete key ' + key.name">
                  @if (deleting()) {
                    <app-spinner size="md" variant="danger" label="Deleting" />
                  } @else {
                    <ng-icon name="heroTrash" class="size-5" aria-hidden="true" />
                  }
                </button>
              </div>
            </div>

            <!-- Lifetime bar: how much of the 90 days is left. -->
            <div class="mt-5">
              <div class="flex items-baseline justify-between gap-3 text-xs/5">
                <span class="font-medium text-gray-700 dark:text-gray-300" data-testid="api-key-days-left">
                  @if (keyState() === 'expired') {
                    Expired {{ formatDay(key.expires_at) }}
                  } @else {
                    {{ daysLeft() }} of {{ lifetimeDays() }} days left
                  }
                </span>
                @if (keyState() !== 'expired') {
                  <span class="text-gray-500 dark:text-gray-400">Expires {{ formatDay(key.expires_at) }}</span>
                }
              </div>
              <div class="mt-1.5 h-2 w-full overflow-hidden rounded-full bg-gray-100 dark:bg-white/10"
                role="progressbar" aria-label="Key lifetime remaining"
                [attr.aria-valuenow]="daysLeft()" aria-valuemin="0" [attr.aria-valuemax]="lifetimeDays()"
                [attr.aria-valuetext]="daysLeft() + ' days left'">
                <div class="h-full rounded-full transition-[width] duration-500 ease-out motion-reduce:transition-none {{ barColor() }}" [style.width.%]="lifePercent()"></div>
              </div>
              @if (keyState() === 'expiring') {
                <p class="mt-3 flex items-start gap-2 text-sm/6 text-state-warning-800 dark:text-state-warning-200">
                  <ng-icon name="heroClock" class="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                  Rotate it before {{ formatDay(key.expires_at) }}. On that day every tool and script using this key stops working.
                </p>
              } @else if (keyState() === 'expired') {
                <p class="mt-3 flex items-start gap-2 text-sm/6 text-state-danger-700 dark:text-state-danger-300">
                  <ng-icon name="heroExclamationTriangle" class="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                  This key no longer works. Create a new one to keep going.
                </p>
              }
            </div>
          </div>
        } @else {
          <div [class]="card + ' flex flex-col items-start gap-4 p-6 sm:flex-row sm:items-center'" data-testid="api-key-empty">
            <div class="flex size-12 shrink-0 items-center justify-center rounded-lg bg-secondary-50 text-secondary-accessible dark:bg-secondary-900/30 dark:text-secondary-accessible-dark">
              <ng-icon name="heroKey" class="size-6" aria-hidden="true" />
            </div>
            <div class="min-w-0 flex-1">
              <p class="text-base/7 font-semibold text-gray-900 dark:text-white">You don't have an API key yet</p>
              <p class="text-sm/6 text-gray-500 dark:text-gray-400">
                {{ gatewayEnabled
                  ? 'Create one to use your models from Claude Code, Codex, an SDK or your own scripts.'
                  : 'Create one to call the chat API from your own scripts and apps.' }}
                It lasts 90 days.
              </p>
            </div>
            <button type="button" (click)="handleCreateClick()" [class]="primaryButton" data-testid="api-key-create">
              <ng-icon name="heroPlus" class="size-4" aria-hidden="true" /> Create API key
            </button>
          </div>
        }
      </section>

      <!-- ── Tabs ─────────────────────────────────────────────────── -->
      <div>
        <div role="tablist" aria-label="API key guides" (keydown)="onTabKeydown($event)"
          class="flex gap-6 overflow-x-auto border-b border-gray-200 dark:border-white/10">
          @for (t of tabs(); track t.id) {
            <button type="button" role="tab"
              [id]="'api-keys-view-' + t.id"
              [attr.aria-selected]="tab() === t.id"
              [attr.aria-controls]="tab() === t.id ? 'api-keys-panel-' + t.id : null"
              [tabindex]="tab() === t.id ? 0 : -1"
              (click)="selectTab(t.id)"
              [class]="(tab() === t.id
                ? 'border-secondary-accessible text-gray-900 dark:border-secondary-accessible-dark dark:text-white'
                : 'border-transparent text-gray-500 hover:border-gray-300 hover:text-gray-700 dark:text-gray-400 dark:hover:border-gray-500 dark:hover:text-gray-200')
                + ' -mb-px inline-flex min-h-11 shrink-0 items-center gap-2 border-b-2 px-1 py-3 text-sm/6 font-medium whitespace-nowrap transition-colors ' + focusRing">
              <ng-icon [name]="t.icon" class="size-4" aria-hidden="true" /> {{ t.label }}
              @if (t.id === 'start' && setupComplete()) {
                <ng-icon name="heroCheckCircle" class="size-4 text-state-success-600 dark:text-state-success-400" aria-hidden="true" />
                <span class="sr-only">(done)</span>
              }
            </button>
          }
        </div>

        <div class="pt-6">
          @switch (tab()) {
            @case ('start') {
              <div id="api-keys-panel-start" role="tabpanel" aria-labelledby="api-keys-view-start" class="flex flex-col gap-6">
                <ol role="list" [class]="card + ' divide-y divide-gray-100 dark:divide-white/5'" data-testid="get-started-steps">
                  <!-- 1. Create -->
                  <li class="flex gap-4 p-5">
                    <ng-container [ngTemplateOutlet]="stepMarker" [ngTemplateOutletContext]="{ $implicit: 1, done: hasUsableKey() }" />
                    <div class="min-w-0 flex-1">
                      <p class="text-sm/6 font-semibold text-gray-900 dark:text-white">Create your key</p>
                      @if (hasUsableKey()) {
                        <p class="text-sm/6 text-gray-500 dark:text-gray-400">Done. Your key "{{ apiKey()!.name }}" is active for {{ daysLeft() }} more days.</p>
                      } @else {
                        <p class="text-sm/6 text-gray-500 dark:text-gray-400">Use the button on the card above. You'll see the key once, right after you create it, so have somewhere ready to paste it.</p>
                      }
                    </div>
                  </li>
                  <!-- 2. Choose -->
                  <li class="flex gap-4 p-5">
                    <ng-container [ngTemplateOutlet]="stepMarker" [ngTemplateOutletContext]="{ $implicit: 2, done: firstUseSeen() }" />
                    <div class="min-w-0 flex-1">
                      <p class="text-sm/6 font-semibold text-gray-900 dark:text-white">Choose where you'll use it</p>
                      <div [class]="gatewayEnabled ? 'mt-3 grid gap-3 sm:grid-cols-2' : 'mt-3 grid gap-3'">
                        @if (gatewayEnabled) {
                          <button type="button" (click)="selectTab('coding-tools')" class="group flex items-start gap-3 rounded-lg border border-gray-200 p-4 text-left transition-colors hover:border-secondary-accessible hover:bg-secondary-50/50 dark:border-white/10 dark:hover:border-secondary-accessible-dark dark:hover:bg-secondary-900/10 {{ focusRing }}" data-testid="choose-coding-tools">
                            <ng-icon name="heroWrenchScrewdriver" class="mt-0.5 size-5 shrink-0 text-secondary-accessible dark:text-secondary-accessible-dark" aria-hidden="true" />
                            <span class="min-w-0 flex-1">
                              <span class="block text-sm/6 font-semibold text-gray-900 dark:text-white">A coding tool</span>
                              <span class="block text-sm/6 text-gray-500 dark:text-gray-400">Claude Code, Codex, OpenCode, Cursor, Cline, Continue or an SDK. Copy-paste settings for each.</span>
                            </span>
                            <ng-icon name="heroArrowRight" class="mt-0.5 size-4 shrink-0 text-gray-400 transition-transform group-hover:translate-x-0.5 motion-reduce:transition-none" aria-hidden="true" />
                          </button>
                        }
                        <button type="button" (click)="selectTab('api')" class="group flex items-start gap-3 rounded-lg border border-gray-200 p-4 text-left transition-colors hover:border-secondary-accessible hover:bg-secondary-50/50 dark:border-white/10 dark:hover:border-secondary-accessible-dark dark:hover:bg-secondary-900/10 {{ focusRing }}" data-testid="choose-api">
                          <ng-icon name="heroCodeBracket" class="mt-0.5 size-5 shrink-0 text-secondary-accessible dark:text-secondary-accessible-dark" aria-hidden="true" />
                          <span class="min-w-0 flex-1">
                            <span class="block text-sm/6 font-semibold text-gray-900 dark:text-white">Your own code</span>
                            <span class="block text-sm/6 text-gray-500 dark:text-gray-400">A ready-to-run request in cURL, Python or JavaScript, built for the model you pick.</span>
                          </span>
                          <ng-icon name="heroArrowRight" class="mt-0.5 size-4 shrink-0 text-gray-400 transition-transform group-hover:translate-x-0.5 motion-reduce:transition-none" aria-hidden="true" />
                        </button>
                      </div>
                    </div>
                  </li>
                  <!-- 3. First request -->
                  <li class="flex gap-4 p-5" data-testid="first-request-step">
                    <ng-container [ngTemplateOutlet]="stepMarker" [ngTemplateOutletContext]="{ $implicit: 3, done: firstUseSeen() }" />
                    <div class="min-w-0 flex-1">
                      <p class="text-sm/6 font-semibold text-gray-900 dark:text-white">Make your first request</p>
                      @if (firstUseSeen()) {
                        <p class="text-sm/6 text-state-success-700 dark:text-state-success-400">Your key works. Its last request was {{ relativeTime(apiKey()!.last_used_at!) }}.</p>
                      } @else if (hasUsableKey()) {
                        <p class="text-sm/6 text-gray-500 dark:text-gray-400">Send one request with your key and this step ticks itself off. We check again whenever you come back to this tab.</p>
                        <button type="button" (click)="checkForFirstUse()" [disabled]="checking()" [class]="secondaryButton + ' mt-3'">
                          @if (checking()) {
                            <app-spinner size="sm" label="Checking" /> Checking…
                          } @else {
                            <ng-icon name="heroSignal" class="size-4" aria-hidden="true" /> Check now
                          }
                        </button>
                      } @else {
                        <p class="text-sm/6 text-gray-500 dark:text-gray-400">Once you have a key, this step ticks itself off when your first request arrives.</p>
                      }
                    </div>
                  </li>
                </ol>

                <section aria-labelledby="good-to-know">
                  <h3 id="good-to-know" class="text-sm/6 font-semibold text-gray-900 dark:text-white">Good to know</h3>
                  <ul role="list" class="mt-3 grid gap-3 sm:grid-cols-2">
                    @for (fact of facts; track fact.title) {
                      <li [class]="card + ' flex gap-3 p-4'">
                        <ng-icon [name]="fact.icon" class="mt-0.5 size-5 shrink-0 text-gray-400 dark:text-gray-500" aria-hidden="true" />
                        <div class="text-sm/6">
                          <p class="font-semibold text-gray-900 dark:text-white">{{ fact.title }}</p>
                          <p class="text-gray-600 dark:text-gray-300">{{ fact.text }}</p>
                        </div>
                      </li>
                    }
                  </ul>
                </section>
              </div>
            }

            @case ('coding-tools') {
              <app-coding-tools-setup id="api-keys-panel-coding-tools" role="tabpanel" aria-labelledby="api-keys-view-coding-tools" [baseUrl]="apiBaseUrl()" [modelIds]="availableModelIds()" />
            }

            @case ('api') {
              <div id="api-keys-panel-api" role="tabpanel" aria-labelledby="api-keys-view-api"
                class="grid grid-cols-1 gap-6 lg:grid-cols-[20rem_minmax(0,1fr)]">
                <!-- Controls -->
                <div [class]="card + ' flex flex-col gap-5 self-start p-5'">
                  <div>
                    <h3 class="text-base/7 font-semibold text-gray-900 dark:text-white">Usage Examples</h3>
                    <p class="text-sm/6 text-gray-500 dark:text-gray-400">Pick a model and options; the code updates as you go.</p>
                  </div>

                  <div>
                    <label for="model-select" class="block text-xs/5 font-medium text-gray-700 dark:text-gray-300">Model</label>
                    @if (modelService.modelsLoading()) {
                      <div class="mt-1 h-10 animate-pulse rounded-lg bg-gray-100 motion-reduce:animate-none dark:bg-gray-700" aria-hidden="true"></div>
                      <span role="status" class="sr-only">Loading models</span>
                    } @else if (availableModels().length) {
                      <select id="model-select" (change)="selectedModelId.set($any($event.target).value)" [class]="input + ' mt-1'">
                        @for (model of availableModels(); track model.id) {
                          <option [value]="model.modelId" [selected]="model.modelId === selectedModelForExample()">{{ model.modelName }} · {{ model.providerName }}</option>
                        }
                      </select>
                      <div class="mt-1.5 flex items-center gap-1.5">
                        <code class="min-w-0 flex-1 truncate font-mono text-xs/5 text-gray-500 dark:text-gray-400" data-testid="selected-model-id">{{ selectedModelForExample() }}</code>
                        <button type="button" (click)="copyToClipboard(selectedModelForExample(), 'model-id')"
                          class="inline-flex shrink-0 items-center gap-1 rounded-lg px-2 py-1 text-xs/5 font-medium text-secondary-accessible hover:bg-gray-100 dark:text-secondary-accessible-dark dark:hover:bg-gray-700 {{ focusRing }}"
                          aria-label="Copy model ID">
                          <ng-icon [name]="copiedField() === 'model-id' ? 'heroCheck' : 'heroClipboardDocument'" class="size-3.5" aria-hidden="true" />
                          {{ copiedField() === 'model-id' ? 'Copied' : 'Copy ID' }}
                        </button>
                      </div>
                      <p class="mt-1 text-xs/5 text-gray-500 dark:text-gray-400">{{ availableModels().length }} model{{ availableModels().length === 1 ? '' : 's' }} available to you.</p>
                    } @else {
                      <p class="mt-1 text-sm/6 text-gray-500 dark:text-gray-400">No models are available to your role yet.</p>
                    }
                  </div>

                  <fieldset>
                    <legend class="text-xs/5 font-medium text-gray-700 dark:text-gray-300">Response</legend>
                    <div class="mt-1 grid grid-cols-2 gap-1 rounded-lg bg-gray-100 p-1 dark:bg-gray-900">
                      @for (opt of responseOptions; track opt.id) {
                        <label class="relative">
                          <input type="radio" name="response-type" class="peer sr-only" [value]="opt.id"
                            [checked]="selectedResponseType() === opt.id" (change)="selectedResponseType.set(opt.id)" />
                          <span class="flex min-h-9 cursor-pointer items-center justify-center rounded-md px-2 text-sm/6 font-medium text-gray-600 transition-colors peer-checked:bg-white peer-checked:text-gray-900 peer-checked:shadow-xs peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-secondary-accessible dark:text-gray-400 dark:peer-checked:bg-gray-700 dark:peer-checked:text-white">{{ opt.label }}</span>
                        </label>
                      }
                    </div>
                    <p class="mt-1.5 text-xs/5 text-gray-500 dark:text-gray-400">{{ responseHint() }}</p>
                  </fieldset>

                  <fieldset>
                    <legend class="text-xs/5 font-medium text-gray-700 dark:text-gray-300">Messages</legend>
                    <div class="mt-1 grid grid-cols-2 gap-1 rounded-lg bg-gray-100 p-1 dark:bg-gray-900">
                      @for (opt of formatOptions; track opt.id) {
                        <label class="relative">
                          <input type="radio" name="example-format" class="peer sr-only" [value]="opt.id"
                            [checked]="selectedFormat() === opt.id" (change)="selectedFormat.set(opt.id)" />
                          <span class="flex min-h-9 cursor-pointer items-center justify-center rounded-md px-2 text-sm/6 font-medium text-gray-600 transition-colors peer-checked:bg-white peer-checked:text-gray-900 peer-checked:shadow-xs peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-secondary-accessible dark:text-gray-400 dark:peer-checked:bg-gray-700 dark:peer-checked:text-white">{{ opt.label }}</span>
                        </label>
                      }
                    </div>
                    <p class="mt-1.5 text-xs/5 text-gray-500 dark:text-gray-400">{{ formatHint() }}</p>
                  </fieldset>

                  <div class="border-t border-gray-100 pt-4 dark:border-white/5">
                    <button type="button" (click)="optionalParamsExpanded.set(!optionalParamsExpanded())"
                      class="flex w-full items-center justify-between rounded-lg text-sm/6 font-medium text-gray-700 hover:text-gray-900 dark:text-gray-300 dark:hover:text-white {{ focusRing }}"
                      [attr.aria-expanded]="optionalParamsExpanded()" aria-controls="optional-params">
                      Optional parameters
                      <ng-icon [name]="optionalParamsExpanded() ? 'heroChevronUp' : 'heroChevronDown'" class="size-4 text-gray-400" aria-hidden="true" />
                    </button>
                    @if (optionalParamsExpanded()) {
                      <div id="optional-params" class="mt-3 flex flex-col gap-3">
                        <div class="grid grid-cols-2 gap-3">
                          <div>
                            <label for="param-temperature" class="block text-xs/5 font-medium text-gray-700 dark:text-gray-300">Temperature</label>
                            <input id="param-temperature" type="text" inputmode="decimal" placeholder="0.7" aria-describedby="param-temperature-hint"
                              [value]="paramTemperature()" (input)="paramTemperature.set($any($event.target).value)" [class]="input + ' mt-1 font-mono'" />
                            <p id="param-temperature-hint" class="mt-0.5 text-xs/4 text-gray-500 dark:text-gray-400">0.0 – 1.0</p>
                          </div>
                          <div>
                            <label for="param-max-tokens" class="block text-xs/5 font-medium text-gray-700 dark:text-gray-300">Max tokens</label>
                            <input id="param-max-tokens" type="text" inputmode="numeric" placeholder="4096" aria-describedby="param-max-tokens-hint"
                              [value]="paramMaxTokens()" (input)="paramMaxTokens.set($any($event.target).value)" [class]="input + ' mt-1 font-mono'" />
                            <p id="param-max-tokens-hint" class="mt-0.5 text-xs/4 text-gray-500 dark:text-gray-400">1 – model max</p>
                          </div>
                        </div>
                        <div>
                          <label for="param-top-p" class="block text-xs/5 font-medium text-gray-700 dark:text-gray-300">Top P</label>
                          <input id="param-top-p" type="text" inputmode="decimal" placeholder="(default)" aria-describedby="param-top-p-hint"
                            [value]="paramTopP()" (input)="paramTopP.set($any($event.target).value)" [class]="input + ' mt-1 font-mono'" />
                          <p id="param-top-p-hint" class="mt-0.5 text-xs/4 text-gray-500 dark:text-gray-400">Nucleus sampling, 0.0 – 1.0</p>
                        </div>
                        <div>
                          <label for="param-system-prompt" class="block text-xs/5 font-medium text-gray-700 dark:text-gray-300">System prompt</label>
                          <textarea id="param-system-prompt" rows="3" placeholder="(none)"
                            [value]="paramSystemPrompt()" (input)="paramSystemPrompt.set($any($event.target).value)" [class]="input + ' mt-1 resize-y'"></textarea>
                        </div>
                      </div>
                    }
                  </div>
                </div>

                <!-- Code -->
                <div class="flex min-w-0 flex-col gap-3 lg:sticky lg:top-6 lg:self-start">
                  <div class="overflow-hidden rounded-lg border border-gray-700 shadow-sm">
                    <div class="flex flex-wrap items-center justify-between gap-2 bg-gray-800 px-2 py-1.5">
                      <div role="tablist" aria-label="Language" (keydown)="onLanguageKeydown($event)" class="flex gap-1">
                        @for (lang of languages; track lang.id) {
                          <button type="button" role="tab" [id]="'api-lang-' + lang.id"
                            [attr.aria-selected]="selectedLanguage() === lang.id" [tabindex]="selectedLanguage() === lang.id ? 0 : -1"
                            aria-controls="api-code-panel" (click)="selectedLanguage.set(lang.id)"
                            [class]="(selectedLanguage() === lang.id ? 'bg-gray-700 text-white' : 'text-gray-400 hover:text-white')
                              + ' inline-flex min-h-9 items-center gap-1.5 rounded-md px-3 text-xs/5 font-medium transition-colors ' + focusRing">
                            <ng-icon [name]="lang.icon" class="size-3.5" aria-hidden="true" /> {{ lang.label }}
                          </button>
                        }
                      </div>
                      <button type="button" (click)="copyToClipboard(codeExample(), 'code')"
                        class="inline-flex min-h-9 items-center gap-1.5 rounded-md px-3 text-xs/5 font-medium text-secondary-accessible-dark hover:bg-gray-700 {{ focusRing }}"
                        [attr.aria-label]="'Copy ' + currentLanguageLabel() + ' example'">
                        <ng-icon [name]="copiedField() === 'code' ? 'heroCheck' : 'heroClipboardDocument'" class="size-3.5" aria-hidden="true" />
                        {{ copiedField() === 'code' ? 'Copied' : 'Copy' }}
                      </button>
                    </div>
                    <div id="api-code-panel" role="tabpanel" [attr.aria-labelledby]="'api-lang-' + selectedLanguage()">
                      <div class="flex items-center gap-2 border-y border-gray-800 bg-gray-900 px-4 py-2 font-mono text-xs/5">
                        <span class="rounded-sm bg-state-success-900/60 px-1.5 py-0.5 font-semibold text-state-success-300">POST</span>
                        <span class="min-w-0 truncate text-gray-300">{{ apiBaseUrl() }}/chat/api-converse</span>
                      </div>
                      <pre class="max-h-[70dvh] overflow-auto bg-gray-950 p-4 text-sm/6"><code class="font-mono text-gray-300" data-testid="api-code-example">{{ codeExample() }}</code></pre>
                    </div>
                  </div>
                  <p class="text-xs/5 text-gray-500 dark:text-gray-400">
                    Replace <code class="rounded-xs bg-gray-100 px-1 font-mono text-gray-900 dark:bg-gray-800 dark:text-gray-100">YOUR_API_KEY</code> with your key, or read it from an environment variable so it never lands in your code.
                  </p>
                </div>
              </div>
            }
          }
        </div>
      </div>

      <span class="sr-only" aria-live="polite">{{ copiedField() ? 'Copied' : '' }}</span>
    </div>

    <ng-template #stepMarker let-n let-done="done">
      @if (done) {
        <span class="flex size-8 shrink-0 items-center justify-center rounded-full bg-state-success-600 text-white dark:bg-state-success-500" aria-hidden="true">
          <ng-icon name="heroCheck" class="size-4" />
        </span>
        <span class="sr-only">Step {{ n }}, done:</span>
      } @else {
        <span class="flex size-8 shrink-0 items-center justify-center rounded-full border-2 border-gray-300 text-sm/6 font-semibold text-gray-500 dark:border-gray-600 dark:text-gray-400" aria-hidden="true">{{ n }}</span>
        <span class="sr-only">Step {{ n }}:</span>
      }
    </ng-template>
  `,
})
export class ApiKeysPage {
  private toast = inject(ToastService);
  private apiKeyService = inject(ApiKeyService);
  private configService = inject(ConfigService);
  readonly modelService = inject(ModelService);
  /** The "Use with coding tools" tab; backend: API_KEY_GATEWAY_ENABLED (`/v1` 404s while off). */
  readonly gatewayEnabled = inject(FEATURES).apiKeyGateway;

  private dialog = inject(Dialog);

  protected readonly focusRing = FOCUS_RING;
  protected readonly primaryButton = PRIMARY_BUTTON;
  protected readonly secondaryButton = SECONDARY_BUTTON;
  protected readonly card = CARD;
  protected readonly input = INPUT;

  /** Coding tools only while the gateway is on; Get started always leads. */
  readonly tabs = computed(() => [
    { id: 'start' as const, label: 'Get started', icon: 'heroRocketLaunch' },
    ...(this.gatewayEnabled
      ? [{ id: 'coding-tools' as const, label: 'Coding tools', icon: 'heroWrenchScrewdriver' }]
      : []),
    { id: 'api' as const, label: 'API examples', icon: 'heroCodeBracket' },
  ]);
  readonly tab = signal<PageTab>('start');
  /** Once the user picks a tab, loading the key never moves them. */
  private tabChosen = false;

  readonly showCreateDialog = signal(false);
  readonly newKeyName = signal('');
  readonly createdKeySecret = signal<string | null>(null);
  readonly copiedField = signal<string | null>(null);
  readonly checking = signal(false);

  readonly responseOptions = [
    { id: 'non-streaming' as const, label: 'Complete' },
    { id: 'streaming' as const, label: 'Streaming' },
  ];
  readonly formatOptions = [
    { id: 'simple' as const, label: 'Single' },
    { id: 'conversation' as const, label: 'Conversation' },
  ];
  readonly responseHint = computed(() =>
    this.selectedResponseType() === 'streaming'
      ? 'Server-Sent Events as the model writes. Best for chat UIs.'
      : 'One JSON response when the model finishes. Best for scripts.',
  );
  readonly formatHint = computed(() =>
    this.selectedFormat() === 'conversation'
      ? 'Sends earlier turns so the model has the context.'
      : 'One question, no history.',
  );

  readonly facts = [
    { icon: 'heroClock', title: 'Lasts 90 days', text: 'Rotate it before it expires; the old key stops working the moment you create a new one.' },
    { icon: 'heroCpuChip', title: 'Counts against your quota', text: 'API and coding-tool use share your monthly limit with the web app.' },
    { icon: 'heroShieldCheck', title: 'Treat it like a password', text: 'Never commit it to source control or paste it into a shared document.' },
    { icon: 'heroKey', title: 'Send it on every request', text: 'Put it in the X-API-Key header (coding tools use Authorization: Bearer).' },
  ];

  readonly selectedModelId = signal('');
  readonly selectedResponseType = signal<ResponseType>('non-streaming');
  readonly selectedFormat = signal<ExampleFormat>('simple');
  readonly selectedLanguage = signal<ExampleLanguage>('curl');
  readonly optionalParamsExpanded = signal(false);
  readonly paramTemperature = signal('');
  readonly paramMaxTokens = signal('');
  readonly paramTopP = signal('');
  readonly paramSystemPrompt = signal('');

  readonly apiKey = signal<ApiKey | null>(null);
  readonly loading = signal(false);
  readonly creating = signal(false);
  readonly deleting = signal(false);

  readonly isExpired = computed(() => {
    const key = this.apiKey();
    if (!key) return false;
    return parseIso(key.expires_at).getTime() < Date.now();
  });

  readonly daysLeft = computed(() => {
    const key = this.apiKey();
    if (!key) return 0;
    return Math.max(0, Math.ceil((parseIso(key.expires_at).getTime() - Date.now()) / DAY_MS));
  });
  readonly lifetimeDays = computed(() => {
    const key = this.apiKey();
    if (!key) return 90;
    const days = Math.round(
      (parseIso(key.expires_at).getTime() - parseIso(key.created_at).getTime()) / DAY_MS,
    );
    return days > 0 ? days : 90;
  });
  readonly lifePercent = computed(() =>
    Math.min(100, Math.max(0, (this.daysLeft() / this.lifetimeDays()) * 100)),
  );
  readonly keyState = computed<KeyState>(() => {
    if (this.isExpired()) return 'expired';
    return this.daysLeft() <= EXPIRING_DAYS ? 'expiring' : 'active';
  });
  readonly hasUsableKey = computed(() => !!this.apiKey() && !this.isExpired());
  readonly firstUseSeen = computed(() => this.hasUsableKey() && !!this.apiKey()?.last_used_at);
  readonly setupComplete = this.firstUseSeen;

  readonly statusLabel = computed(() => {
    const state = this.keyState();
    if (state === 'expired') return 'Expired';
    if (state === 'expiring') return `Expires in ${this.daysLeft()} day${this.daysLeft() === 1 ? '' : 's'}`;
    return 'Active';
  });
  readonly statusPill = computed(() => ({
    active: 'bg-state-success-50 text-state-success-800 dark:bg-state-success-900/30 dark:text-state-success-300',
    expiring: 'bg-state-warning-50 text-state-warning-800 dark:bg-state-warning-900/30 dark:text-state-warning-300',
    expired: 'bg-state-danger-50 text-state-danger-700 dark:bg-state-danger-900/30 dark:text-state-danger-300',
  })[this.keyState()]);
  readonly statusDot = computed(() => ({
    active: 'bg-state-success-500',
    expiring: 'bg-state-warning-500',
    expired: 'bg-state-danger-500',
  })[this.keyState()]);
  readonly barColor = this.statusDot;
  readonly keyIconTile = computed(() => ({
    active: 'bg-secondary-50 text-secondary-accessible dark:bg-secondary-900/30 dark:text-secondary-accessible-dark',
    expiring: 'bg-state-warning-50 text-state-warning-700 dark:bg-state-warning-900/30 dark:text-state-warning-300',
    expired: 'bg-state-danger-50 text-state-danger-600 dark:bg-state-danger-900/30 dark:text-state-danger-400',
  })[this.keyState()]);
  readonly keyCardBorder = computed(() => ({
    active: '',
    expiring: 'border-state-warning-300! dark:border-state-warning-700/60!',
    expired: 'border-state-danger-300! dark:border-state-danger-800/60!',
  })[this.keyState()]);

  constructor() {
    this.loadKey();
  }

  private loadKey(): void {
    this.loading.set(true);
    this.apiKeyService.getKey().subscribe({
      next: (key: ApiKey | null) => {
        this.apiKey.set(key);
        this.loading.set(false);
        // Someone whose key already works came for a guide, not the checklist.
        if (!this.tabChosen && key?.last_used_at && parseIso(key.expires_at).getTime() > Date.now()) {
          this.tab.set(this.gatewayEnabled ? 'coding-tools' : 'api');
        }
      },
      error: () => this.loading.set(false),
    });
  }

  selectTab(id: PageTab): void {
    this.tabChosen = true;
    this.tab.set(id);
  }

  /** WAI-ARIA tabs: arrows move and select, Home/End jump. */
  onTabKeydown(event: KeyboardEvent): void {
    const ids = this.tabs().map((t) => t.id);
    const at = ids.indexOf(this.tab());
    let next: number;
    if (event.key === 'ArrowRight') next = (at + 1) % ids.length;
    else if (event.key === 'ArrowLeft') next = (at - 1 + ids.length) % ids.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = ids.length - 1;
    else return;
    event.preventDefault();
    this.selectTab(ids[next]);
    document.getElementById('api-keys-view-' + ids[next])?.focus();
  }

  onLanguageKeydown(event: KeyboardEvent): void {
    if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
    const ids = this.languages.map((l) => l.id);
    const step = event.key === 'ArrowRight' ? 1 : -1;
    const next = ids[(ids.indexOf(this.selectedLanguage()) + step + ids.length) % ids.length];
    event.preventDefault();
    this.selectedLanguage.set(next);
    document.getElementById('api-lang-' + next)?.focus();
  }

  onWindowFocus(): void {
    if (this.hasUsableKey() && !this.apiKey()?.last_used_at) this.checkForFirstUse(true);
  }

  /** Re-reads the key without the skeleton, and celebrates the first request it finds. */
  checkForFirstUse(quiet = false): void {
    if (this.checking()) return;
    this.checking.set(!quiet);
    const wasUnused = !this.apiKey()?.last_used_at;
    this.apiKeyService.getKey().subscribe({
      next: (key: ApiKey | null) => {
        this.apiKey.set(key);
        this.checking.set(false);
        if (wasUnused && key?.last_used_at) {
          this.toast.success('Your key works', 'We saw its first request.');
        } else if (!quiet) {
          this.toast.info('No requests yet', 'Send one with your key, then check again.');
        }
      },
      error: () => this.checking.set(false),
    });
  }

  /** Leaves the reveal for the guide the user picked. */
  finishCreate(next: PageTab): void {
    this.closeCreateDialog();
    this.selectTab(next);
  }

  readonly availableModels = computed(() => this.modelService.availableModels());
  readonly availableModelIds = computed(() => this.availableModels().map((m) => m.modelId));

  readonly selectedModelForExample = computed(() => {
    const id = this.selectedModelId();
    const models = this.availableModels();
    if (id) return id;
    return models.length > 0 ? models[0].modelId : 'us.anthropic.claude-sonnet-4-20250514-v1:0';
  });

  readonly languages = [
    { id: 'curl' as const, label: 'cURL', icon: 'heroCommandLine' },
    { id: 'python' as const, label: 'Python', icon: 'heroCodeBracket' },
    { id: 'javascript' as const, label: 'JavaScript', icon: 'heroCodeBracket' },
  ];

  readonly currentLanguageLabel = computed(() =>
    this.languages.find(l => l.id === this.selectedLanguage())?.label ?? ''
  );

  readonly apiBaseUrl = computed(() => {
    // The generated snippets are for EXTERNAL callers, so they need an
    // absolute, copy-pasteable base URL. In production `appApiUrl` is the
    // relative `/api` prefix (same-origin BFF, fronted by CloudFront's
    // `/api/*` behavior) — a relative value can't be pasted into curl, and
    // dropping it entirely points callers at the SPA origin where POST is
    // rejected with CloudFront 403. So resolve a relative/empty value against
    // the current origin; leave an already-absolute URL (local dev's
    // `http://localhost:8000`) untouched.
    const appApiUrl = (this.configService.appApiUrl() ?? '').replace(/\/+$/, '');
    if (/^https?:\/\//i.test(appApiUrl)) {
      return appApiUrl;
    }
    return window.location.origin + appApiUrl;
  });

  readonly codeExample = computed(() => {
    const model = this.selectedModelForExample();
    const streaming = this.selectedResponseType() === 'streaming';
    const conversation = this.selectedFormat() === 'conversation';
    const lang = this.selectedLanguage();
    const baseUrl = this.apiBaseUrl();
    const opts = {
      temperature: this.paramTemperature().trim(),
      maxTokens: this.paramMaxTokens().trim(),
      topP: this.paramTopP().trim(),
      systemPrompt: this.paramSystemPrompt().trim(),
    };
    if (lang === 'curl') return this.buildCurlExample(model, conversation, streaming, opts, baseUrl);
    if (lang === 'python') return this.buildPythonExample(model, conversation, streaming, opts, baseUrl);
    return this.buildJsExample(model, conversation, streaming, opts, baseUrl);
  });

  /** Replacing a working key breaks every tool that uses it, so that asks first. */
  async handleCreateClick(): Promise<void> {
    const current = this.apiKey();
    if (current && !this.isExpired()) {
      const ok = await this.confirm({
        title: 'Rotate your API key?',
        message: `Creating a new key deletes "${current.name}" right away. Every tool and script using it stops working until you give it the new key.`,
        confirmText: 'Create new key',
        destructive: true,
      });
      if (!ok) return;
    }
    this.openCreateDialog();
  }

  openCreateDialog(): void {
    this.showCreateDialog.set(true);
    this.newKeyName.set('');
    this.createdKeySecret.set(null);
    // The form renders on the next tick; put the cursor in its only field.
    setTimeout(() => document.getElementById('key-name')?.focus());
  }

  closeCreateDialog(): void {
    this.showCreateDialog.set(false);
    this.newKeyName.set('');
    this.createdKeySecret.set(null);
  }

  createKey(): void {
    const name = this.newKeyName().trim();
    if (!name || this.creating()) return;
    this.creating.set(true);
    this.apiKeyService.createKey(name).subscribe({
      next: (res: CreateApiKeyResponse) => {
        this.apiKey.set({
          key_id: res.key_id,
          name: res.name,
          created_at: res.created_at,
          expires_at: res.expires_at,
          last_used_at: null,
        });
        this.createdKeySecret.set(res.key);
        this.creating.set(false);
        this.toast.success('API key created', `Copy "${name}" now; it won't be shown again.`);
      },
      error: () => {
        this.creating.set(false);
        this.toast.error('Failed to create API key.');
      },
    });
  }

  async deleteKey(): Promise<void> {
    const key = this.apiKey();
    if (!key || this.deleting()) return;
    const ok = await this.confirm({
      title: 'Delete your API key?',
      message: `"${key.name}" stops working immediately, in every tool and script that uses it. This can't be undone.`,
      confirmText: 'Delete key',
      destructive: true,
    });
    if (!ok) return;
    this.deleting.set(true);
    this.apiKeyService.deleteKey(key.key_id).subscribe({
      next: () => {
        this.apiKey.set(null);
        this.deleting.set(false);
        this.toast.success('Key Deleted', `API key "${key.name}" has been removed.`);
      },
      error: () => {
        this.deleting.set(false);
        this.toast.error('Failed to delete API key.');
      },
    });
  }

  copyToClipboard(text: string, field: string = 'secret'): void {
    navigator.clipboard.writeText(text).then(() => {
      this.copiedField.set(field);
      setTimeout(() => this.copiedField.set(null), 2000);
    });
  }

  formatDay(dateStr: string): string {
    return parseIso(dateStr).toLocaleDateString(undefined, {
      month: 'short', day: 'numeric', year: 'numeric',
    });
  }

  /** "just now", "5 minutes ago", "3 days ago"; past a month, the date. */
  relativeTime(dateStr: string): string {
    const seconds = Math.round((Date.now() - parseIso(dateStr).getTime()) / 1000);
    if (seconds < 60) return 'just now';
    const units: [number, Intl.RelativeTimeFormatUnit][] = [
      [60 * 60, 'minute'],
      [24 * 60 * 60, 'hour'],
      [30 * 24 * 60 * 60, 'day'],
    ];
    const rtf = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' });
    let divisor = 60;
    for (const [limit, unit] of units) {
      if (seconds < limit) return rtf.format(-Math.floor(seconds / divisor), unit);
      divisor = limit;
    }
    return 'on ' + this.formatDay(dateStr);
  }

  private async confirm(data: ConfirmationDialogData): Promise<boolean> {
    const ref = this.dialog.open<boolean>(ConfirmationDialogComponent, { data });
    return (await firstValueFrom(ref.closed)) === true;
  }

  private buildOptionalFields(prefix: string, opts: { temperature: string; maxTokens: string; topP: string; systemPrompt: string }, format: 'json' | 'python' | 'js'): string {
    const lines: string[] = [];
    if (opts.temperature && opts.temperature !== '0.7') {
      const key = format === 'json' ? '"temperature"' : 'temperature';
      lines.push(`${prefix}${key}: ${opts.temperature}`);
    }
    if (opts.maxTokens && opts.maxTokens !== '4096') {
      const key = format === 'json' ? '"max_tokens"' : format === 'js' ? 'max_tokens' : '"max_tokens"';
      lines.push(`${prefix}${key}: ${opts.maxTokens}`);
    }
    if (opts.topP) {
      const key = format === 'json' ? '"top_p"' : format === 'js' ? 'top_p' : '"top_p"';
      lines.push(`${prefix}${key}: ${opts.topP}`);
    }
    if (opts.systemPrompt) {
      const escaped = opts.systemPrompt.replace(/\\/g, '\\\\').replace(/"/g, '\\"');
      const key = format === 'json' ? '"system_prompt"' : format === 'js' ? 'system_prompt' : '"system_prompt"';
      lines.push(`${prefix}${key}: "${escaped}"`);
    }
    return lines.length ? ',\n' + lines.join(',\n') : '';
  }

  private buildCurlExample(model: string, conversation: boolean, streaming: boolean, opts: { temperature: string; maxTokens: string; topP: string; systemPrompt: string }, baseUrl: string): string {
    const messages = conversation
      ? `[
      {"role": "user", "content": "What is quantum computing?"},
      {"role": "assistant", "content": "Quantum computing uses quantum bits..."},
      {"role": "user", "content": "How does it differ from classical computing?"}
    ]`
      : `[
      {"role": "user", "content": "Hello, what can you help me with?"}
    ]`;
    const streamFlag = streaming ? `,\n    "stream": true` : '';
    const optFields = this.buildOptionalFields('    ', opts, 'json');
    const curlStream = streaming ? ' \\\n  --no-buffer' : '';
    return `curl -X POST "${baseUrl}/chat/api-converse"${curlStream} \\
  -H "Content-Type: application/json" \\
  -H "X-API-Key: YOUR_API_KEY" \\
  -d '{
    "model_id": "${model}",
    "messages": ${messages}${streamFlag}${optFields}
  }'`;
  }

  private buildPythonExample(model: string, conversation: boolean, streaming: boolean, opts: { temperature: string; maxTokens: string; topP: string; systemPrompt: string }, baseUrl: string): string {
    const messages = conversation
      ? `[
        {"role": "user", "content": "What is quantum computing?"},
        {"role": "assistant", "content": "Quantum computing uses quantum bits..."},
        {"role": "user", "content": "How does it differ from classical computing?"},
    ]`
      : `[
        {"role": "user", "content": "Hello, what can you help me with?"},
    ]`;

    const optLines: string[] = [];
    if (opts.temperature && opts.temperature !== '0.7') optLines.push(`    "temperature": ${opts.temperature},`);
    if (opts.maxTokens && opts.maxTokens !== '4096') optLines.push(`    "max_tokens": ${opts.maxTokens},`);
    if (opts.topP) optLines.push(`    "top_p": ${opts.topP},`);
    if (opts.systemPrompt) {
      const escaped = opts.systemPrompt.replace(/\\/g, '\\\\').replace(/"/g, '\\"');
      optLines.push(`    "system_prompt": "${escaped}",`);
    }
    const optBlock = optLines.length ? '\n' + optLines.join('\n') : '';

    if (streaming) {
      return `import requests
import json

url = "${baseUrl}/chat/api-converse"
headers = {
    "Content-Type": "application/json",
    "X-API-Key": "YOUR_API_KEY",
}
payload = {
    "model_id": "${model}",
    "messages": ${messages},
    "stream": True,${optBlock}
}

with requests.post(url, json=payload, headers=headers, stream=True) as resp:
    resp.raise_for_status()
    for line in resp.iter_lines(decode_unicode=True):
        if line.startswith("data: "):
            event = json.loads(line[6:])
            # Text content arrives in content_block_delta events
            if event.get("type") == "text":
                print(event["text"], end="", flush=True)
            # Reasoning models emit reasoning_delta events
            elif event.get("text") and "reasoning" in str(event):
                print(f"[thinking] {event['text']}", end="")`;
    }
    return `import requests

url = "${baseUrl}/chat/api-converse"
headers = {
    "Content-Type": "application/json",
    "X-API-Key": "YOUR_API_KEY",
}
payload = {
    "model_id": "${model}",
    "messages": ${messages},${optBlock}
}

response = requests.post(url, json=payload, headers=headers)
response.raise_for_status()
data = response.json()

print(data["content"])

# For reasoning models, the thinking process is also available:
if data.get("reasoning"):
    print(f"Reasoning: {data['reasoning']}")

# Token usage
if data.get("usage"):
    u = data["usage"]
    print(f"Tokens — in: {u.get('inputTokens')}, out: {u.get('outputTokens')}")`;
  }

  private buildJsExample(model: string, conversation: boolean, streaming: boolean, opts: { temperature: string; maxTokens: string; topP: string; systemPrompt: string }, baseUrl: string): string {
    const messages = conversation
      ? `[
      { role: "user", content: "What is quantum computing?" },
      { role: "assistant", content: "Quantum computing uses quantum bits..." },
      { role: "user", content: "How does it differ from classical computing?" },
    ]`
      : `[
      { role: "user", content: "Hello, what can you help me with?" },
    ]`;

    const optLines: string[] = [];
    if (opts.temperature && opts.temperature !== '0.7') optLines.push(`    temperature: ${opts.temperature},`);
    if (opts.maxTokens && opts.maxTokens !== '4096') optLines.push(`    max_tokens: ${opts.maxTokens},`);
    if (opts.topP) optLines.push(`    top_p: ${opts.topP},`);
    if (opts.systemPrompt) {
      const escaped = opts.systemPrompt.replace(/\\/g, '\\\\').replace(/"/g, '\\"');
      optLines.push(`    system_prompt: "${escaped}",`);
    }
    const optBlock = optLines.length ? '\n' + optLines.join('\n') : '';

    if (streaming) {
      return `const response = await fetch("${baseUrl}/chat/api-converse", {
  method: "POST",
  headers: {
    "Content-Type": "application/json",
    "X-API-Key": "YOUR_API_KEY",
  },
  body: JSON.stringify({
    model_id: "${model}",
    messages: ${messages},
    stream: true,${optBlock}
  }),
});

const reader = response.body.getReader();
const decoder = new TextDecoder();
let buffer = "";

while (true) {
  const { done, value } = await reader.read();
  if (done) break;
  buffer += decoder.decode(value, { stream: true });

  // Parse SSE events from the buffer
  const lines = buffer.split("\\n");
  buffer = lines.pop() ?? "";

  for (const line of lines) {
    if (line.startsWith("event: ")) {
      const eventType = line.slice(7);
      // Handle event types: message_start, content_block_delta,
      // reasoning_delta, message_stop, metadata, done
    }
    if (line.startsWith("data: ")) {
      const data = JSON.parse(line.slice(6));
      if (data.text) process.stdout.write(data.text);
    }
  }
}`;
    }
    return `const response = await fetch("${baseUrl}/chat/api-converse", {
  method: "POST",
  headers: {
    "Content-Type": "application/json",
    "X-API-Key": "YOUR_API_KEY",
  },
  body: JSON.stringify({
    model_id: "${model}",
    messages: ${messages},${optBlock}
  }),
});

const data = await response.json();
console.log(data.content);

// For reasoning models, the thinking process is also available:
if (data.reasoning) {
  console.log("Reasoning:", data.reasoning);
}

// Token usage
if (data.usage) {
  console.log(\`Tokens — in: \${data.usage.inputTokens}, out: \${data.usage.outputTokens}\`);
}`;
  }
}

