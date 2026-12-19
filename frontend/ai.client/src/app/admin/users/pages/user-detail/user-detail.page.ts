import {
  Component,
  ChangeDetectionStrategy,
  inject,
  OnInit,
  signal,
  computed,
  viewChild,
} from '@angular/core';
import { Dialog } from '@angular/cdk/dialog';
import { firstValueFrom } from 'rxjs';
import { ActivatedRoute, Router } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  heroArrowLeft,
  heroUser,
  heroCurrencyDollar,
  heroChartBar,
  heroShieldCheck,
  heroExclamationTriangle,
  heroClock,
} from '@ng-icons/heroicons/outline';
import { UserStateService } from '../../services/user-state.service';
import { QuotaEventSummary } from '../../models';
import { parseIso } from '../../../../utils/date';
import { SpinnerComponent } from '../../../../components/spinner/spinner.component';
import { UserService } from '../../../../auth/user.service';
import { FEATURES } from '../../../../services/features';
import { UserConversationsComponent } from '../../../costs/components/user-conversations.component';
import { UserAccessSectionComponent } from '../../components/user-access-section.component';
import {
  ExtendQuotaDialogComponent,
  ExtendQuotaDialogData,
  ExtendQuotaDialogResult,
} from '../../../quota-requests/components/extend-quota-dialog.component';
import {
  ConfirmationDialogComponent,
  ConfirmationDialogData,
} from '../../../../components/confirmation-dialog/confirmation-dialog.component';
import { UserQuotaExtensionsComponent } from '../../../quota-requests/components/user-quota-extensions.component';
import {
  QuotaRequestsAdminService,
  quotaAdminErrorMessage,
} from '../../../quota-requests/services/quota-requests-admin.service';

@Component({
  selector: 'app-user-detail',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NgIcon, SpinnerComponent, UserConversationsComponent, UserAccessSectionComponent, UserQuotaExtensionsComponent],
  providers: [
    provideIcons({
      heroArrowLeft,
      heroUser,
      heroCurrencyDollar,
      heroChartBar,
      heroShieldCheck,
      heroExclamationTriangle,
      heroClock,
    }),
  ],
  host: {
    class: 'block p-6',
  },
  template: `
    <!-- Back Button -->
    <button
      (click)="goBack()"
      class="flex items-center gap-2 text-gray-600 hover:text-gray-900 mb-6 dark:text-gray-400 dark:hover:text-white"
    >
      <ng-icon name="heroArrowLeft" class="size-5" />
      <span>Back to Users</span>
    </button>

    <!-- Error State -->
    @if (state.hasError()) {
      <div class="mb-6 p-4 bg-state-danger-50 border border-state-danger-200 rounded-sm text-state-danger-800 dark:bg-state-danger-900/20 dark:border-state-danger-800 dark:text-state-danger-200">
        <p>{{ state.error() }}</p>
        <button
          (click)="state.clearError()"
          class="mt-2 text-sm underline hover:no-underline"
        >
          Dismiss
        </button>
      </div>
    }

    @if (state.loading()) {
      <div class="flex items-center justify-center h-64">
        <div class="flex flex-col items-center gap-4">
          <app-spinner size="xl" label="Loading user details" />
          <p class="text-sm text-gray-500 dark:text-gray-400">
            Loading user details...
          </p>
        </div>
      </div>
    }

    @if (user(); as detail) {
      <!-- Profile Header -->
      <div
        class="flex items-start gap-6 p-6 bg-white border border-gray-300 rounded-sm mb-6 dark:bg-gray-800 dark:border-gray-600"
      >
        <!-- Avatar -->
        @if (detail.profile.picture) {
          <img
            [src]="detail.profile.picture"
            [alt]="detail.profile.name"
            class="size-16 rounded-full"
          />
        } @else {
          <div
            class="flex items-center justify-center size-16 rounded-full bg-gray-200 dark:bg-gray-700"
          >
            <ng-icon name="heroUser" class="size-8 text-gray-500" />
          </div>
        }

        <!-- Info -->
        <div class="flex-1">
          <h1 class="text-2xl/9 font-bold">{{ detail.profile.name || 'Unknown User' }}</h1>
          <p class="text-gray-600 dark:text-gray-400">{{ detail.profile.email }}</p>
          <div class="flex items-center gap-4 mt-2 text-sm/6">
            <span class="text-gray-500">ID: {{ detail.profile.userId }}</span>
            <span class="text-gray-500">Domain: {{ detail.profile.emailDomain }}</span>
          </div>
          <div class="flex items-center gap-2 mt-2">
            @for (role of detail.profile.roles; track role) {
              <span
                class="px-2 py-0.5 text-xs bg-state-info-100 text-state-info-800 rounded-xs dark:bg-state-info-900 dark:text-state-info-200"
              >
                {{ role }}
              </span>
            }
          </div>
        </div>

        <!-- Status Badge -->
        <div class="flex max-w-xs flex-col items-end gap-2 text-right">
          <span
            class="px-3 py-1 text-sm rounded-sm"
            [class]="getStatusClass(detail.profile.status)"
          >
            {{ detail.profile.status }}
          </span>
          @if (detail.profile.status !== 'active') {
            <p class="text-sm/6 text-gray-600 dark:text-gray-400">
              Their API key is refused until they are unsuspended. Web sign-in is not affected.
            </p>
          }
        </div>
      </div>

      <!-- Stats Grid -->
      <div class="grid gap-6 md:grid-cols-2 lg:grid-cols-3 mb-6">
        <!-- Cost Summary -->
        <div
          class="p-6 bg-white border border-gray-300 rounded-sm dark:bg-gray-800 dark:border-gray-600"
        >
          <div class="flex items-center gap-2 mb-4">
            <ng-icon name="heroCurrencyDollar" class="size-5 text-state-success-600" />
            <h3 class="font-semibold">Current Month Cost</h3>
          </div>
          <div class="text-3xl font-bold mb-2">
            \${{ detail.costSummary.totalCost.toFixed(2) }}
          </div>
          <div class="space-y-1 text-sm/6 text-gray-600 dark:text-gray-400">
            <div>{{ detail.costSummary.totalRequests }} requests</div>
            <div>
              {{ formatTokens(detail.costSummary.totalInputTokens) }} input /
              {{ formatTokens(detail.costSummary.totalOutputTokens) }} output tokens
            </div>
            @if (detail.costSummary.cacheSavings > 0) {
              <div class="text-state-success-700 dark:text-state-success-400">
                \${{ detail.costSummary.cacheSavings.toFixed(2) }} cache savings
              </div>
            }
          </div>
        </div>

        <!-- Quota Status -->
        <div
          class="p-6 bg-white border border-gray-300 rounded-sm dark:bg-gray-800 dark:border-gray-600"
        >
          <div class="flex items-center gap-2 mb-4">
            <ng-icon name="heroChartBar" class="size-5 text-vendor-microsoft-600" />
            <h3 class="font-semibold">Quota Status</h3>
          </div>
          @if (detail.quotaStatus.tierName) {
            <div class="mb-2">
              <span class="text-lg font-medium">{{ detail.quotaStatus.tierName }}</span>
              <span class="text-sm/6 text-gray-500 ml-2">
                ({{ detail.quotaStatus.matchedBy }})
              </span>
            </div>
            <!-- Progress Bar -->
            <div class="mb-2">
              <div class="flex justify-between text-sm/6 mb-1">
                <span>\${{ detail.quotaStatus.currentUsage.toFixed(2) }}</span>
                <span>{{ detail.quotaStatus.monthlyLimit ? '\$' + detail.quotaStatus.monthlyLimit.toFixed(2) : '\u221E' }}</span>
              </div>
              <div class="h-2 bg-gray-200 rounded-full dark:bg-gray-700">
                <div
                  class="h-2 rounded-full transition-all"
                  [class]="getUsageBarClass(detail.quotaStatus.usagePercentage)"
                  [style.width.%]="getUsageBarWidth(detail.quotaStatus.usagePercentage)"
                ></div>
              </div>
              <div class="text-sm/6 text-gray-500 mt-1">
                {{ detail.quotaStatus.usagePercentage.toFixed(1) }}% used
                @if (detail.quotaStatus.remaining !== undefined && detail.quotaStatus.remaining !== null) {
                  &middot; \${{ detail.quotaStatus.remaining.toFixed(2) }} remaining
                }
              </div>
            </div>
            @if (detail.quotaStatus.hasActiveOverride) {
              <div
                class="flex items-center gap-2 mt-3 p-2 bg-state-warning-50 border border-state-warning-200 rounded-xs dark:bg-state-warning-900/20 dark:border-state-warning-800"
              >
                <ng-icon name="heroShieldCheck" class="size-4 text-state-warning-600" />
                <span class="text-sm/6">
                  Override active: {{ detail.quotaStatus.overrideReason }}
                </span>
              </div>
            }
          } @else {
            <div class="text-gray-500">No quota assigned</div>
          }
          <!-- Extensions on top of the tier (quota-requests spec §6.4). -->
          @if (canExtendQuota()) {
            <app-user-quota-extensions [userId]="detail.profile.userId" />
          }
        </div>

        <!-- Activity -->
        <div
          class="p-6 bg-white border border-gray-300 rounded-sm dark:bg-gray-800 dark:border-gray-600"
        >
          <div class="flex items-center gap-2 mb-4">
            <ng-icon name="heroClock" class="size-5 text-primary-600" />
            <h3 class="font-semibold">Activity</h3>
          </div>
          <div class="space-y-2 text-sm/6">
            <div class="flex justify-between">
              <span class="text-gray-500">Member since:</span>
              <span>{{ formatFullDate(detail.profile.createdAt) }}</span>
            </div>
            <div class="flex justify-between">
              <span class="text-gray-500">Last login:</span>
              <span>{{ formatFullDate(detail.profile.lastLoginAt) }}</span>
            </div>
            @if (detail.costSummary.primaryModel) {
              <div class="flex justify-between">
                <span class="text-gray-500">Primary model:</span>
                <span>{{ detail.costSummary.primaryModel }}</span>
              </div>
            }
          </div>
        </div>
      </div>

      <!-- Recent Events -->
      <div
        class="p-6 bg-white border border-gray-300 rounded-sm dark:bg-gray-800 dark:border-gray-600"
      >
        <div class="flex items-center justify-between mb-4">
          <h3 class="font-semibold">Recent Quota Events</h3>
          <button
            (click)="viewAllEvents()"
            class="text-sm/6 text-primary-accessible hover:underline dark:text-primary-accessible-dark"
          >
            View All
          </button>
        </div>
        @if (detail.recentEvents.length > 0) {
          <div class="space-y-3">
            @for (event of detail.recentEvents; track event.eventId) {
              <div class="flex items-center gap-3 p-3 bg-gray-50 rounded-xs dark:bg-gray-700">
                <ng-icon
                  [name]="getEventIcon(event)"
                  class="size-5"
                  [class]="getEventIconClass(event)"
                />
                <div class="flex-1">
                  <span class="font-medium capitalize">{{ event.eventType }}</span>
                  <span class="text-gray-500 ml-2">
                    at {{ event.percentageUsed.toFixed(0) }}% usage
                  </span>
                </div>
                <span class="text-sm/6 text-gray-500">
                  {{ formatFullDate(event.timestamp) }}
                </span>
              </div>
            }
          </div>
        } @else {
          <div class="text-center py-4 text-gray-500">No recent events</div>
        }
      </div>

      <!--
        Direct access — tools, models and skills granted to this one user beside
        their roles. System admins only: the grant surface is never delegable
        (whoever can write a grant can name themselves), so a users-scope
        delegate sees the page without the section. Also behind the build's
        userGrants flag, which is off until an environment turns the backend
        surface on.
      -->
      @if (canEditAccess()) {
        <div class="mt-6">
          <app-user-access-section [userId]="detail.profile.userId" />
        </div>
      }

      <!--
        Conversations — the cost drill-down. Gated on the *costs* scope, not
        this page's: it is cost data and its drill-down target is
        admin.costs-gated, so a users-only delegate sees the page without the
        section rather than a 403 inside it.
      -->
      @if (canSeeCosts()) {
        <div class="mt-6">
          <app-user-conversations [userId]="detail.profile.userId" />
        </div>
      }

      @if (statusNotice(); as notice) {
        <p role="status" class="mt-6 text-sm/6 text-gray-700 dark:text-gray-300">{{ notice }}</p>
      }

      @if (extendNotice(); as notice) {
        <p role="status" class="mt-6 text-sm/6 text-gray-700 dark:text-gray-300">{{ notice }}</p>
      }

      <!-- Admin Actions -->
      <div class="flex gap-4 mt-6">
        <button
          (click)="createOverride()"
          class="px-4 py-2 bg-primary-accessible text-white rounded-2xl hover:brightness-95"
        >
          Create Override
        </button>
        @if (canExtendQuota()) {
          <button
            (click)="extendQuota()"
            class="px-4 py-2 border border-gray-300 rounded-2xl hover:bg-gray-50 dark:border-gray-600 dark:hover:bg-gray-800"
          >
            Extend Quota
          </button>
        }
        <button
          (click)="assignTier()"
          class="px-4 py-2 border border-gray-300 rounded-sm hover:bg-gray-50 dark:border-gray-600 dark:hover:bg-gray-800"
        >
          Assign Tier
        </button>
        @if (detail.profile.status === 'active') {
          <button
            type="button"
            (click)="setSuspended(true)"
            [disabled]="statusBusy()"
            class="px-4 py-2 border border-state-danger-300 text-state-danger-700 rounded-2xl hover:bg-state-danger-50 disabled:opacity-50 dark:border-state-danger-800 dark:text-state-danger-300 dark:hover:bg-state-danger-900/20"
          >
            Suspend API access
          </button>
        } @else {
          <button
            type="button"
            (click)="setSuspended(false)"
            [disabled]="statusBusy()"
            class="px-4 py-2 border border-gray-300 rounded-2xl hover:bg-gray-50 disabled:opacity-50 dark:border-gray-600 dark:hover:bg-gray-800"
          >
            Unsuspend
          </button>
        }
      </div>
    }
  `,
})
export class UserDetailPage implements OnInit {
  state = inject(UserStateService);
  private route = inject(ActivatedRoute);
  private router = inject(Router);
  private userService = inject(UserService);

  user = computed(() => this.state.selectedUser());

  private features = inject(FEATURES);

  /** Whether the viewer may see cost data (system_admin or the admin.costs scope). */
  canSeeCosts = computed(() => this.userService.hasAdminScope('admin.costs'));

  /** Whether the Direct access section is offered: build flag on, and a system admin. */
  canEditAccess = computed(() => this.features.userGrants && this.userService.isAdmin());

  /** Extend quota and the extensions line: build flag on, and the quota-requests scope. */
  canExtendQuota = computed(
    () => this.features.quotaRequests && this.userService.hasAdminScope('admin.quota_requests'),
  );

  private dialog = inject(Dialog);
  private quotaRequests = inject(QuotaRequestsAdminService);
  private quotaExtensions = viewChild(UserQuotaExtensionsComponent);
  readonly extendNotice = signal<string | null>(null);
  readonly statusNotice = signal<string | null>(null);
  readonly statusBusy = signal(false);

  ngOnInit(): void {
    const userId = this.route.snapshot.paramMap.get('userId');
    if (userId) {
      this.state.loadUserDetail(userId);
    }
  }

  goBack(): void {
    this.state.clearSelection();
    this.router.navigate(['/admin/users']);
  }

  createOverride(): void {
    const userId = this.user()?.profile.userId;
    if (userId) {
      this.router.navigate(['/admin/quota/overrides/new'], {
        queryParams: { userId },
      });
    }
  }

  /** A direct extension for this user (spec §6.4): the grant form with the user fixed. */
  async extendQuota(): Promise<void> {
    const profile = this.user()?.profile;
    if (!profile) return;
    this.extendNotice.set(null);
    let policy;
    try {
      policy = await this.quotaRequests.getPolicy();
    } catch (error) {
      this.extendNotice.set(quotaAdminErrorMessage(error, 'The quota request settings could not be loaded.'));
      return;
    }
    const ref = this.dialog.open<ExtendQuotaDialogResult, ExtendQuotaDialogData>(ExtendQuotaDialogComponent, {
      data: {
        mode: 'direct',
        policy,
        user: { userId: profile.userId, email: profile.email, name: profile.name },
      },
    });
    const result = await firstValueFrom(ref.closed);
    if (result?.kind !== 'created') return;
    this.extendNotice.set('Quota extended. They have been notified.');
    await this.quotaExtensions()?.reload();
  }

  /**
   * Suspend or unsuspend the user (GitHub issue #797). Suspending blocks their
   * API key on every key route; it keeps the key, so unsuspending brings it back.
   */
  async setSuspended(suspended: boolean): Promise<void> {
    const profile = this.user()?.profile;
    if (!profile || this.statusBusy()) return;
    const who = profile.name || profile.email;
    const ref = this.dialog.open<boolean>(ConfirmationDialogComponent, {
      data: (suspended
        ? {
            title: `Suspend API access for ${who}?`,
            message:
              'Their API key stops working at once, for scripts and coding tools alike. The key is kept, so unsuspending brings it back. Web sign-in is not affected: disable the account in your identity provider to end that.',
            confirmText: 'Suspend',
            cancelText: 'Cancel',
            destructive: true,
          }
        : {
            title: `Unsuspend ${who}?`,
            message: 'Their existing API key works again until it expires.',
            confirmText: 'Unsuspend',
            cancelText: 'Cancel',
          }) satisfies ConfirmationDialogData,
    });
    if ((await firstValueFrom(ref.closed)) !== true) return;

    this.statusNotice.set(null);
    this.statusBusy.set(true);
    try {
      await this.state.setSelectedUserSuspended(suspended);
      this.statusNotice.set(suspended ? 'API access suspended.' : 'API access restored.');
    } catch {
      this.statusNotice.set(
        suspended ? 'Could not suspend this user. Please try again.' : 'Could not unsuspend this user. Please try again.',
      );
    } finally {
      this.statusBusy.set(false);
    }
  }

  assignTier(): void {
    const userId = this.user()?.profile.userId;
    if (userId) {
      this.router.navigate(['/admin/quota/assignments/new'], {
        queryParams: { userId, type: 'direct_user' },
      });
    }
  }

  viewAllEvents(): void {
    const userId = this.user()?.profile.userId;
    if (userId) {
      this.router.navigate(['/admin/quota/events'], {
        queryParams: { userId },
      });
    }
  }

  formatTokens(tokens: number): string {
    if (tokens >= 1_000_000) {
      return `${(tokens / 1_000_000).toFixed(1)}M`;
    } else if (tokens >= 1_000) {
      return `${(tokens / 1_000).toFixed(1)}K`;
    }
    return tokens.toString();
  }

  formatFullDate(isoString: string): string {
    if (!isoString) {
      return 'Never';
    }
    const date = parseIso(isoString);
    if (isNaN(date.getTime())) {
      return 'Never';
    }
    return date.toLocaleString();
  }

  getStatusClass(status: string): string {
    switch (status) {
      case 'active':
        return 'bg-state-success-100 text-state-success-800 dark:bg-state-success-900 dark:text-state-success-200';
      case 'suspended':
        return 'bg-state-danger-100 text-state-danger-800 dark:bg-state-danger-900 dark:text-state-danger-200';
      default:
        return 'bg-gray-100 text-gray-800 dark:bg-gray-700 dark:text-gray-200';
    }
  }

  getUsageBarClass(percentage: number): string {
    if (percentage >= 90) {
      return 'bg-state-danger-500';
    } else if (percentage >= 80) {
      return 'bg-state-warning-500';
    }
    return 'bg-state-success-500';
  }

  getUsageBarWidth(percentage: number): number {
    return Math.min(percentage, 100);
  }

  getEventIcon(event: QuotaEventSummary): string {
    return event.eventType === 'block' ? 'heroExclamationTriangle' : 'heroChartBar';
  }

  getEventIconClass(event: QuotaEventSummary): string {
    switch (event.eventType) {
      case 'block':
        return 'text-state-danger-500';
      case 'warning':
        return 'text-state-warning-500';
      default:
        return 'text-state-info-500';
    }
  }
}
