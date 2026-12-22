import { Component, DestroyRef, computed, inject, signal, ChangeDetectionStrategy } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router, RouterOutlet } from '@angular/router';
import { filter } from 'rxjs/operators';
import { Title } from '@angular/platform-browser';
import { Sidenav } from './components/sidenav/sidenav';
import { ErrorToastComponent } from './components/error-toast/error-toast.component';
import { ToastComponent } from './components/toast';
import { BackgroundTaskToastsComponent } from './components/background-task-toasts/background-task-toasts.component';
import { SidenavService } from './services/sidenav/sidenav.service';
import { ShellControlsComponent } from './components/shell-controls/shell-controls.component';
import { SessionService } from './auth/session.service';
import { SessionService as SessionListService } from './session/services/session/session.service';
import { DockedPaneService } from './session/services/docked-pane/docked-pane.service';
import { isAdminChromeRoute, isMinimalChromeRoute, isSettingsChromeRoute } from './shared/utils/route-chrome';
import { BrandingService } from '../branding/branding.service';
import { FEATURES } from './services/features';
import { KeyboardShortcutsService } from './components/shortcuts/keyboard-shortcuts.service';

@Component({
  selector: 'app-root',
  imports: [
    RouterOutlet,
    Sidenav,
    ErrorToastComponent,
    ToastComponent,
    BackgroundTaskToastsComponent,
    ShellControlsComponent,
  ],
  templateUrl: './app.html',
  styleUrl: './app.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    '(document:keydown)': 'onDocumentKeydown($event)',
    // Widens the header's reserve for the capsule's search button (styles.css).
    '[class.shell-search-on]': 'conversationSearchOn',
  },
})
export class App {
  protected readonly title = signal('boisestate.ai');
  protected sidenavService = inject(SidenavService);
  private router = inject(Router);
  private session = inject(SessionService);
  private sessionList = inject(SessionListService);
  private dockedPane = inject(DockedPaneService);
  private titleService = inject(Title);
  private branding = inject(BrandingService);
  private shortcuts = inject(KeyboardShortcutsService);
  protected readonly conversationSearchOn = inject(FEATURES).conversationSearch;

  /** Re-read on every completed navigation; the value itself is unused,
   *  it exists so `minimalChrome` recomputes when the route changes. */
  private readonly navigated = toSignal(
    this.router.events.pipe(filter((e) => e instanceof NavigationEnd)),
    { initialValue: null },
  );

  /**
   * True when the active route asks for a stripped shell via
   * `data: { chrome: 'minimal' }`.
   *
   * Declarative on purpose. The older way to do this is an imperative
   * `sidenavService.hide()` in `ngOnInit` paired with `show()` in
   * `ngOnDestroy` (login, first-boot, not-found, agent-form all do it),
   * but that leaves the chrome hidden app-wide if the restore is ever
   * missed. Deriving it from the route means there is nothing to
   * restore: navigate away and the shell comes back on its own.
   */
  protected readonly minimalChrome = computed(() => {
    this.navigated();
    return isMinimalChromeRoute(this.router.routerState.snapshot.root);
  });

  /**
   * True when the active route is inside the admin console.
   *
   * The console keeps the sidenav — the nav inside it is swapped for the
   * admin one — but drops the centred `max-w-7xl` content box. That cap is a
   * reading width for prose; a cost table or a role matrix read inside it
   * while a conversation list it cannot use held 18rem to its left.
   */
  protected readonly adminChrome = computed(() => {
    this.navigated();
    return isAdminChromeRoute(this.router.routerState.snapshot.root);
  });

  /**
   * True inside user settings. Same treatment as the admin console: the
   * sidenav shows the settings nav, and `SettingsPage` owns its own padding,
   * width and small-screen bar.
   */
  protected readonly settingsChrome = computed(() => {
    this.navigated();
    return isSettingsChromeRoute(this.router.routerState.snapshot.root);
  });

  /** Admin and settings: a section nav in the sidenav, and a page that lays itself out. */
  protected readonly sectionChrome = computed(() => this.adminChrome() || this.settingsChrome());

  /**
   * Whether the sidenav and its floating controls are suppressed —
   * either because a page hid them imperatively or because the active
   * route asked for a minimal shell.
   */
  protected readonly chromeHidden = computed(
    () => this.sidenavService.isHidden() || this.minimalChrome(),
  );

  /** True while any pane is docked — an artifact or a .docx preview.
   *  Content reserves right-side space for it (desktop only) so the
   *  fixed panel doesn't occlude chat. The class name is unchanged from
   *  when the artifact pane was the only tenant; the rail is one gutter
   *  whatever is in it, and renaming it would churn seven templates for
   *  no behavioural gain. */
  protected readonly artifactPanelOpen = this.dockedPane.isOpen;

  /** Exposed as a CSS var on the content wrapper so the desktop-only
   *  media-query rules (here and in chat-container) reserve exactly the
   *  user-chosen pane width. */
  protected readonly artifactPaneWidthCss = computed(
    () => `${this.dockedPane.width()}px`,
  );

  constructor() {
    // Set page title from branding config
    this.titleService.setTitle(this.branding.pageTitle);

    // Re-probe the BFF session whenever the tab regains focus. A session
    // that expired while the tab was backgrounded surfaces immediately
    // (redirect to /auth/login) instead of waiting for the next user
    // action to 401. SSR-safe via the document guard.
    if (typeof document !== 'undefined') {
      const destroyRef = inject(DestroyRef);
      const handler = () => {
        if (document.visibilityState === 'visible') {
          this.session.recheck();
          // Surface unread dots from scheduled (server-side) runs that finished
          // while the tab was backgrounded — refetch the list on return, no poll.
          this.sessionList.refreshSessions();
        }
      };
      document.addEventListener('visibilitychange', handler);
      destroyRef.onDestroy(() => document.removeEventListener('visibilitychange', handler));
    }
  }

  /**
   * Every document keydown goes to the shortcut table (`components/shortcuts`):
   * Cmd/Ctrl+K search, Cmd/Ctrl+Shift+O new conversation, Shift+Esc focus the
   * composer, Cmd/Ctrl+Shift+S sidebar, Cmd/Ctrl+Shift+C copy the last
   * response, Cmd/Ctrl+/ this list.
   */
  onDocumentKeydown(event: KeyboardEvent): void {
    this.shortcuts.handle(event, { chromeHidden: this.chromeHidden() });
  }
}
