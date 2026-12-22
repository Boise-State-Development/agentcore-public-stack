import { hourLabel } from './personal-assistant.models';

/**
 * What the onboarding teaches (docs/specs/personal-assistants.md §8.1): four short lessons, shown on
 * the Welcome step and again on the assistant's page under "How it works". The words are the
 * client's own and name no deployment, persona or provider (§10). The iOS app says the same four.
 */
export interface AssistantLesson {
  id: 'brief' | 'thread' | 'memory' | 'asks';
  /** An ng-icons name; the component that draws the lessons provides the icons. */
  icon: string;
  title: string;
  text: string;
}

export const ASSISTANT_LESSONS: readonly AssistantLesson[] = [
  {
    id: 'brief',
    icon: 'heroSun',
    title: 'A morning brief and check-ins',
    text: 'Each morning it reads your sources and sends a short brief. During the day it checks in only when something needs you.',
  },
  {
    id: 'thread',
    icon: 'heroChatBubbleLeftRight',
    title: 'One ongoing thread',
    text: 'Everything it sends lands in one thread, like a text conversation. Reply there and it picks up from what you said.',
  },
  {
    id: 'memory',
    icon: 'heroBookOpen',
    title: 'It remembers',
    text: 'It keeps notes on your people, priorities and open loops. You can read, change or delete them at any time.',
  },
  {
    id: 'asks',
    icon: 'heroHandRaised',
    title: 'It asks first',
    // Hedged on purpose: a schedule's `actWithoutAsking` can exempt a call (§7).
    text: 'It reads on its own. Before it sends, changes or deletes anything it asks you, unless that action is already allowed on its schedule.',
  },
];

/** Who decides what, in one line under the lessons. */
export const WHO_DECIDES = 'You choose what it reads. Your admin sets how it behaves.';

/** The sidebar's line under "Create a personal assistant". */
export const CREATE_ASSISTANT_PITCH = 'A morning brief and check-ins in one thread';

interface BriefTiming {
  role?: string | null;
  cadence: string;
  hourLocal?: number | null;
  state?: string;
  nextRunAt?: string | null;
}

function startOfDay(ms: number): number {
  const day = new Date(ms);
  day.setHours(0, 0, 0, 0);
  return day.getTime();
}

/**
 * When the assistant's brief next arrives, in words that finish "Your next brief arrives …":
 * "today at 7:00 AM", "tomorrow at 7:00 AM", "Thursday at 7:00 AM". From the brief schedule's
 * `nextRunAt` when the server gave one, else just "at 7:00 AM" from its hour. `null` when the copy
 * has no active brief, so the caller says nothing rather than promising one.
 */
export function briefArrival(schedules: readonly BriefTiming[] | null | undefined, now = Date.now(), locale?: string): string | null {
  const brief = (schedules ?? []).find(s => s.role === 'brief' && s.cadence !== 'interval');
  if (!brief || (brief.state && brief.state !== 'active')) return null;
  const next = brief.nextRunAt ? Date.parse(brief.nextRunAt) : Number.NaN;
  if (Number.isNaN(next) || next < now) {
    return brief.hourLocal != null ? `at ${hourLabel(brief.hourLocal)}` : null;
  }
  const time = new Date(next).toLocaleTimeString(locale, { hour: 'numeric', minute: '2-digit' });
  const days = Math.round((startOfDay(next) - startOfDay(now)) / 86_400_000);
  if (days <= 0) return `today at ${time}`;
  if (days === 1) return `tomorrow at ${time}`;
  if (days < 7) return `${new Date(next).toLocaleDateString(locale, { weekday: 'long' })} at ${time}`;
  return `${new Date(next).toLocaleDateString(locale, { month: 'short', day: 'numeric' })} at ${time}`;
}

/** The sidebar's line for an assistant whose thread hasn't started: "First brief at 7:00 AM". */
export function firstBriefLine(schedules: readonly BriefTiming[] | null | undefined): string {
  const brief = (schedules ?? []).find(s => s.role === 'brief' && s.cadence !== 'interval');
  if (brief && (!brief.state || brief.state === 'active') && brief.hourLocal != null) {
    return `First brief at ${hourLabel(brief.hourLocal)}`;
  }
  return 'Sources, schedules and memory';
}
