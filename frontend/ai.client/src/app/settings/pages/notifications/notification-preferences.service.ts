import { Injectable, computed, inject } from '@angular/core';
import { HttpClient, HttpContext, HttpErrorResponse } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';
import { SUPPRESS_ERROR_TOAST } from '../../../auth/error.interceptor';
import { ConfigService } from '../../../services/config.service';

export type NotificationUrgency = 'now' | 'today' | 'fyi';
export type NotificationChannel = 'bell' | 'push';

/** A daily window in `timezone`. `days` are 0 = Monday … 6 = Sunday, the day a window starts; absent is every day. */
export interface QuietHours {
  start: string;
  end: string;
  days?: number[] | null;
}

/** `GET /users/me/notification-preferences` (proactive-trust §6.1). `version` 0 means nothing is stored yet. */
export interface NotificationPreferences {
  timezone: string;
  quietHours: QuietHours | null;
  nowBreaksThrough: boolean;
  channels: Record<NotificationUrgency, NotificationChannel[]>;
  /** At most this many findings pushed a day, 1–50; `null` (or absent, from an older server) is no limit. */
  dailyPushLimit?: number | null;
  version: number;
  updatedAt: string | null;
}

/** The whole item, replaced. `version` is the one that was read. */
export type NotificationPreferencesUpdate = Omit<NotificationPreferences, 'updatedAt'>;

/** Why a save didn't land: someone saved first (`conflict`), the server refused the values, or it couldn't be reached. */
export class NotificationPreferencesError extends Error {
  constructor(
    readonly code: 'conflict' | 'invalid' | 'unavailable',
    message: string,
  ) {
    super(message);
    this.name = 'NotificationPreferencesError';
  }
}

function errorOf(error: unknown): NotificationPreferencesError {
  if (error instanceof HttpErrorResponse) {
    if (error.status === 409) {
      return new NotificationPreferencesError(
        'conflict',
        'Your notification settings changed in another window. Reload to see them, then save again.',
      );
    }
    if (error.status === 422) {
      return new NotificationPreferencesError('invalid', 'Some of these settings aren’t valid. Check them and try again.');
    }
  }
  return new NotificationPreferencesError('unavailable', 'Couldn’t reach the server. Try again.');
}

/**
 * The signed-in user's notification preferences: quiet hours and where each urgency goes.
 *
 * Read fresh each time Settings → Notifications opens (one view's data, not a list the user comes back
 * to). Errors are shown on the page, so every call opts out of the global toast.
 */
@Injectable({ providedIn: 'root' })
export class NotificationPreferencesService {
  private http = inject(HttpClient);
  private config = inject(ConfigService);

  private readonly url = computed(() => `${this.config.appApiUrl()}/users/me/notification-preferences`);
  private readonly options = { context: new HttpContext().set(SUPPRESS_ERROR_TOAST, true) };

  async load(): Promise<NotificationPreferences> {
    try {
      return await firstValueFrom(this.http.get<NotificationPreferences>(this.url(), this.options));
    } catch (error) {
      throw errorOf(error);
    }
  }

  async save(update: NotificationPreferencesUpdate): Promise<NotificationPreferences> {
    try {
      return await firstValueFrom(this.http.put<NotificationPreferences>(this.url(), update, this.options));
    } catch (error) {
      throw errorOf(error);
    }
  }
}
