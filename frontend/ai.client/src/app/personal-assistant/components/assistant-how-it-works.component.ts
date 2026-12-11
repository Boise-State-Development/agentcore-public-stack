import { ChangeDetectionStrategy, Component } from '@angular/core';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { heroBookOpen, heroChatBubbleLeftRight, heroHandRaised, heroSun } from '@ng-icons/heroicons/outline';
import { ASSISTANT_LESSONS, WHO_DECIDES } from '../onboarding';

/**
 * The four things the onboarding teaches about a personal assistant (docs/specs/personal-assistants.md
 * §8.1): the brief and check-ins, the thread, memory, and asking first. Drawn on the onboarding's
 * Welcome step and on the assistant's page, from one list, so the two never drift.
 */
@Component({
  selector: 'app-assistant-how-it-works',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NgIcon],
  viewProviders: [provideIcons({ heroBookOpen, heroChatBubbleLeftRight, heroHandRaised, heroSun })],
  host: { class: 'block' },
  template: `
    <ul role="list" class="grid gap-x-6 gap-y-5 sm:grid-cols-2">
      @for (lesson of lessons; track lesson.id) {
        <li class="flex gap-3">
          <span
            class="flex size-9 shrink-0 items-center justify-center rounded-full bg-primary-100 text-primary-800 dark:bg-primary-900/50 dark:text-primary-100"
            aria-hidden="true"
          >
            <ng-icon [name]="lesson.icon" class="size-5" />
          </span>
          <div class="min-w-0">
            <p class="text-sm/6 font-semibold text-gray-900 dark:text-white">{{ lesson.title }}</p>
            <p class="text-sm/6 text-gray-600 dark:text-gray-400">{{ lesson.text }}</p>
          </div>
        </li>
      }
    </ul>
    <p class="mt-5 text-sm/6 font-medium text-gray-900 dark:text-white">{{ whoDecides }}</p>
  `,
})
export class AssistantHowItWorksComponent {
  protected readonly lessons = ASSISTANT_LESSONS;
  protected readonly whoDecides = WHO_DECIDES;
}
