import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
} from '@angular/core';
import { Dialog } from '@angular/cdk/dialog';
import { CdkMenu, CdkMenuItem, CdkMenuTrigger } from '@angular/cdk/menu';
import { ConnectedPosition } from '@angular/cdk/overlay';
import { Router } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  heroArrowTopRightOnSquare,
  heroCheck,
  heroChevronRight,
  heroCloud,
  heroCog6Tooth,
  heroLink,
  heroPaperClip,
  heroPlus,
  heroQueueList,
  heroSparkles,
  heroWrenchScrewdriver,
} from '@ng-icons/heroicons/outline';
import { firstValueFrom } from 'rxjs';
import {
  AttachSelection,
  FileSourceBrowserDialogComponent,
  FileSourceBrowserDialogData,
  FileSourceBrowserDialogResult,
  FolderAttachSelection,
  isFolderAttachSelection,
} from '../../../assistants/components/file-source-browser-dialog.component';
import { FileSourceConnector } from '../../../assistants/models/file-source.model';
import { FileSourceService } from '../../../assistants/services/file-source.service';
import { TooltipDirective } from '../../../components/tooltip';
import { UserConnector } from '../../../settings/connectors/models/user-connector.model';
import { ConnectorStatusService } from '../../../settings/connectors/services/connector-status.service';
import { UserConnectorsService } from '../../../settings/connectors/services/user-connectors.service';
import { OAuthConsentService } from '../../../services/oauth-consent/oauth-consent.service';
import { AttachmentLimitsService } from '../../../services/file-upload';
import { ConversationBindingService } from '../../services/session/conversation-binding.service';
import { SkillCommand, SkillCommandService } from '../../../services/skill/skill-command.service';
import { ToastService } from '../../../services/toast/toast.service';
import { Tool, ToolService, isRetiring } from '../../../services/tool/tool.service';
import { WorkflowStartService } from '../../../services/workflows/workflow-start.service';
import { WorkflowsApiService } from '../../../services/workflows/workflows-api.service';
import { WorkflowSummary } from '../../../services/workflows/workflow.models';
import { MenuKeepOpenItemDirective, MenuToggleItemDirective } from './menu-toggle-item.directive';

/**
 * What a connector row is doing while its switch is not yet settled.
 * `blocked` is the one that is not busy: the browser refused the popup, so the
 * row offers to open it again from a click, which the browser will allow.
 */
type ConnectorPhase = 'initiating' | 'awaiting' | 'blocked' | 'disconnecting';

/**
 * The composer's `+` menu: everything a person can add to the message or
 * change about how it will be answered, in one place.
 *
 * Modelled on the claude.ai composer, with the rows this stack has: files from
 * the device, files from each connected file source (a connector an admin has
 * mapped to a file-source adapter, such as Google Drive), then the three
 * Customize tabs as submenus — Skills to run, Tools to switch on or off, and
 * Connectors as switches too: on runs the consent popup, off disconnects. The
 * sign-in is a user-initiated one, so the conversation never draws a consent
 * card for it; the row carries its progress and a toast its outcome. The
 * `/` and `@` autocompletes stay; this is the discoverable path to the same
 * things.
 *
 * It owns no attachment state. The composer still owns the hidden file input,
 * the upload list and the draft; this component only tells it what was
 * chosen (`pickFromDevice`, `sourceFilesPicked`, `skillPicked`). That keeps
 * the composer's specs, which stub every child, untouched by the services
 * this menu reads.
 *
 * Lists load when the menu opens, not when the composer renders: the file
 * sources call asks AgentCore for each connector's token state, and most
 * composers are never opened here.
 */
@Component({
  selector: 'app-composer-add-menu',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    CdkMenu,
    CdkMenuItem,
    CdkMenuTrigger,
    MenuKeepOpenItemDirective,
    MenuToggleItemDirective,
    NgIcon,
    TooltipDirective,
  ],
  providers: [
    provideIcons({
      heroArrowTopRightOnSquare,
      heroCheck,
      heroChevronRight,
      heroCloud,
      heroCog6Tooth,
      heroLink,
      heroPaperClip,
      heroPlus,
      heroQueueList,
      heroSparkles,
      heroWrenchScrewdriver,
    }),
  ],
  host: { class: 'contents' },
  templateUrl: './composer-add-menu.component.html',
})
export class ComposerAddMenuComponent {
  private readonly dialog = inject(Dialog);
  private readonly router = inject(Router);
  private readonly toast = inject(ToastService);
  private readonly fileSourceService = inject(FileSourceService);
  private readonly skillCommands = inject(SkillCommandService);
  private readonly toolService = inject(ToolService);
  private readonly connectorsService = inject(UserConnectorsService);
  private readonly connectorStatus = inject(ConnectorStatusService);
  private readonly consentService = inject(OAuthConsentService);
  private readonly binding = inject(ConversationBindingService);
  private readonly attachmentLimits = inject(AttachmentLimitsService);
  private readonly workflowsApi = inject(WorkflowsApiService);
  private readonly workflowStart = inject(WorkflowStartService);

  /** How many more files the message can take; zero disables the file rows. */
  readonly remainingFiles = input<number>(this.attachmentLimits.filesPerMessage());
  /**
   * How many more folders the message can take (drive-folder spec §4.5). Zero,
   * the default, hides "Attach this folder" in the browser: a composer that
   * cannot send folders never offers one.
   */
  readonly remainingFolders = input<number>(0);
  /** Offer the Skills submenu. Off where the composer hides `/` commands too. */
  readonly showSkills = input<boolean>(true);
  /**
   * Files and nothing else: no tools or connectors, which a standing thread and a task take from
   * their Agent (chief-of-staff-thread.md §9.12).
   */
  readonly filesOnly = input<boolean>(false);
  /** The whole trigger, e.g. while dictating. */
  readonly disabled = input<boolean>(false);
  /**
   * Offer the Workflows submenu (workflow-designer.md §8.3): the composer decides, from
   * `features.workflows` and where several Agents may be handed work. Off by default.
   */
  readonly showWorkflows = input<boolean>(false);
  /** The conversation a picked workflow's sheet opens in; none starts a new conversation. */
  readonly sessionId = input<string | null>(null);

  /** Open the device file picker (the composer owns the hidden input). */
  readonly pickFromDevice = output<void>();
  /** Files chosen from a connected file source, for the composer to attach. */
  readonly sourceFilesPicked = output<AttachSelection>();
  /** A whole folder chosen in the browser, for the composer to attach as one item. */
  readonly sourceFolderPicked = output<FolderAttachSelection>();
  /** A skill to write into the message as its `/command`. */
  readonly skillPicked = output<SkillCommand>();

  protected readonly open = signal(false);

  // --- File sources -----------------------------------------------------------

  protected readonly fileSources = signal<FileSourceConnector[]>([]);
  private fileSourcesLoaded = false;

  // --- Project ----------------------------------------------------------------

  /**
   * The project this conversation runs in, or null. A project's tools and skills
   * are set on the project for everyone in it, and the member's own Customize
   * choices do not reach its turns, so "Manage" goes to the project's pages.
   */
  protected readonly project = this.binding.boundProject;
  protected readonly manageToolsPath = computed(() => {
    const project = this.project();
    return project ? `/projects/${project.projectId}/tools` : '/customize/tools';
  });
  protected readonly manageSkillsPath = computed(() => {
    const project = this.project();
    return project ? `/projects/${project.projectId}/skills` : '/customize/skills';
  });

  // --- Skills -----------------------------------------------------------------

  protected readonly skills = this.skillCommands.commands;
  protected readonly skillsLocked = this.skillCommands.agentLocked;

  // --- Workflows --------------------------------------------------------------

  /** Saved workflows the caller can start, theirs first, each that still parses. */
  protected readonly workflows = signal<WorkflowSummary[]>([]);
  protected readonly workflowsLoading = signal(false);
  protected readonly workflowsFailed = signal(false);

  // --- Tools ------------------------------------------------------------------

  /** Every tool the picker would show, by name. */
  protected readonly tools = computed<Tool[]>(() =>
    [...this.toolService.visibleTools()].sort((a, b) => a.displayName.localeCompare(b.displayName)),
  );
  protected readonly toolsLocked = this.toolService.agentLocked;

  // --- Connectors -------------------------------------------------------------

  protected readonly connectors = computed<UserConnector[]>(
    () => this.connectorsService.connectorsResource.value() ?? [],
  );

  /** The list itself is still on its way: draw placeholder rows, not "none". */
  protected readonly connectorsLoading = computed(
    () => this.connectorsService.connectorsResource.isLoading() && this.connectors().length === 0,
  );

  /**
   * What a connector row is in the middle of, keyed by provider. `initiating`
   * is the consent request in flight, `awaiting` the popup open, `disconnecting`
   * the delete in flight. Absent means idle: the row shows its cached state.
   */
  protected readonly connectorPhases = signal<Record<string, ConnectorPhase>>({});

  /**
   * The menu opens upward from the composer's leading edge: the composer sits
   * at the bottom of the viewport, and this control at its left end.
   */
  protected readonly menuPositions: ConnectedPosition[] = [
    { originX: 'start', originY: 'top', overlayX: 'start', overlayY: 'bottom', offsetY: -8 },
    { originX: 'start', originY: 'bottom', overlayX: 'start', overlayY: 'top', offsetY: 8 },
  ];

  /** Submenus fly out to the right of their row, flipping left when cramped. */
  protected readonly submenuPositions: ConnectedPosition[] = [
    { originX: 'end', originY: 'bottom', overlayX: 'start', overlayY: 'bottom', offsetX: 4 },
    { originX: 'start', originY: 'bottom', overlayX: 'end', overlayY: 'bottom', offsetX: -4 },
    { originX: 'end', originY: 'top', overlayX: 'start', overlayY: 'top', offsetX: 4 },
    { originX: 'start', originY: 'top', overlayX: 'end', overlayY: 'top', offsetX: -4 },
  ];

  constructor() {
    // Connection badges: probe once the connector list is known and the menu
    // is open. `ensure` skips providers it already knows, so reopening the
    // menu costs nothing.
    effect(() => {
      if (!this.open()) return;
      const ids = this.connectors().map((c) => c.providerId);
      if (ids.length > 0) void this.connectorStatus.ensure(ids);
    });

    // The consent popup reports back through the shared consent service (the
    // `/oauth-complete` landing page postMessages it), the same signal the
    // Connectors page and the file-source browser listen to. Only a provider
    // this menu switched on is ours to acknowledge; `ConnectorStatusService`
    // flips the badge on success by itself.
    effect(() => {
      const completion = this.consentService.completion();
      if (!completion?.providerId) return;
      const phase = this.connectorPhases()[completion.providerId];
      if (phase !== 'awaiting' && phase !== 'blocked') return;
      this.consentService.acknowledgeCompletion();
      this.clearPhase(completion.providerId);
      if (completion.status !== 'success') {
        this.toast.error('Could not connect', completion.error ?? 'The sign-in did not complete.');
        return;
      }
      // The menu may have closed while the person was in the popup; the
      // toast is how they learn it worked.
      const name = this.connectors().find((c) => c.providerId === completion.providerId)?.displayName;
      this.toast.success(`${name ?? 'Connector'} connected.`);
    });

    // A popup closed without finishing drops out of `inFlightProviders`; the
    // row goes back to its switch rather than staying "Awaiting consent".
    effect(() => {
      const inFlight = this.consentService.inFlightProviders();
      for (const [id, phase] of Object.entries(this.connectorPhases())) {
        if (phase === 'awaiting' && !inFlight.has(id)) this.clearPhase(id);
      }
    });
  }

  protected onOpened(): void {
    this.open.set(true);
    void this.loadFileSources();
    if (this.filesOnly()) return;
    void this.skillCommands.load();
    void this.toolService.ensureLoaded();
    this.connectorsService.ensureLoaded();
    if (this.showWorkflows()) void this.loadWorkflows();
  }

  protected onClosed(): void {
    this.open.set(false);
  }

  // --- Files ------------------------------------------------------------------

  protected pickDevice(): void {
    if (this.remainingFiles() <= 0) {
      this.warnFileLimit();
      return;
    }
    this.pickFromDevice.emit();
  }

  /**
   * Open the file-source browser on one connector. The browser handles
   * consent itself when the connector is not connected yet, and comes back
   * with the files to attach; the composer imports them.
   */
  protected async openSource(source: FileSourceConnector): Promise<void> {
    if (this.remainingFiles() <= 0) {
      this.warnFileLimit();
      return;
    }
    const ref = this.dialog.open<FileSourceBrowserDialogResult, FileSourceBrowserDialogData>(
      FileSourceBrowserDialogComponent,
      {
        data: {
          connector: source,
          mode: 'attach',
          maxFiles: this.remainingFiles(),
          allowFolder: this.remainingFolders() > 0,
        },
      },
    );
    const result = await firstValueFrom(ref.closed);
    // Consent may have landed while the dialog was open; the row's state is
    // only decoration, but a stale "Not connected" would send the person
    // through the browser's connect prompt a second time.
    void this.loadFileSources(true);
    if (isFolderAttachSelection(result)) {
      this.sourceFolderPicked.emit(result);
    } else if (result && 'files' in result && result.files.length > 0) {
      this.sourceFilesPicked.emit(result);
    }
  }

  private async loadFileSources(refresh = false): Promise<void> {
    if (this.fileSourcesLoaded && !refresh) return;
    try {
      this.fileSources.set(await this.fileSourceService.listFileSources());
      this.fileSourcesLoaded = true;
    } catch {
      // No row is the honest state when the catalog cannot be read: the
      // device picker still works, and the next open tries again.
      this.fileSources.set([]);
    }
  }

  private warnFileLimit(): void {
    this.toast.warning(
      'File limit',
      `Maximum ${this.attachmentLimits.filesPerMessage()} files per message. Remove one to add another.`,
    );
  }

  // --- Skills -----------------------------------------------------------------

  protected pickSkill(command: SkillCommand): void {
    this.skillPicked.emit(command);
  }

  // --- Workflows --------------------------------------------------------------

  /** Re-read on every open: a workflow saved in another tab, or just shared, shows at once. */
  private async loadWorkflows(): Promise<void> {
    this.workflowsLoading.set(true);
    this.workflowsFailed.set(false);
    try {
      this.workflows.set((await this.workflowsApi.list()).filter((w) => !w.problem));
    } catch {
      this.workflowsFailed.set(true);
    } finally {
      this.workflowsLoading.set(false);
    }
  }

  /**
   * Open the workflow's sheet in this conversation (or a new one when there is none yet), on the
   * Agent this composer is bound to. On an Agent's page with nothing sent or attached yet there is
   * no conversation, and the new one must still be the Agent's: its result is merged by a turn there.
   */
  protected pickWorkflow(workflow: WorkflowSummary): void {
    const sessionId = this.sessionId();
    const assistantId = this.binding.boundAgentId();
    void this.workflowStart.start(
      { skillId: workflow.skillId, name: workflow.name },
      { ...(sessionId ? { sessionId } : {}), ...(assistantId ? { assistantId } : {}) },
    );
  }

  // --- Tools ------------------------------------------------------------------

  protected isToolOn(tool: Tool): boolean {
    return this.toolService.isToolShownEnabled(tool);
  }

  /**
   * Why a row cannot be flipped: an Agent dictates the set, an admin pinned
   * the tool, or it is retiring and off (it may still be turned off, never
   * on). Same rules as the Customize page, which `ToolService.toggleTool`
   * enforces again underneath.
   */
  protected toolDisabled(tool: Tool): boolean {
    if (this.toolsLocked()) return true;
    if (tool.alwaysOn) return true;
    return isRetiring(tool) && !tool.isEnabled;
  }

  protected toggleTool(tool: Tool): void {
    void this.toolService.toggleTool(tool.toolId).catch((err: unknown) => {
      const message = err instanceof Error ? err.message : 'Please try again.';
      this.toast.error('Could not update the tool', message);
    });
  }

  // --- Connectors -------------------------------------------------------------

  protected connectorStateLabel(connector: UserConnector): string {
    switch (this.connectorPhases()[connector.providerId]) {
      case 'initiating':
        return 'Starting…';
      case 'awaiting':
        return 'Awaiting consent';
      case 'blocked':
        return 'Pop-up blocked';
      case 'disconnecting':
        return 'Disconnecting…';
      default:
        break;
    }
    switch (this.connectorStatus.stateFor(connector.providerId)) {
      case 'connected':
        return 'Connected';
      case 'disconnected':
        return 'Not connected';
      default:
        return '';
    }
  }

  protected isConnected(connector: UserConnector): boolean {
    return this.connectorStatus.stateFor(connector.providerId) === 'connected';
  }

  /** A row mid-flight is not a switch until the flight lands. */
  protected connectorBusy(connector: UserConnector): boolean {
    const phase = this.connectorPhases()[connector.providerId];
    return phase !== undefined && phase !== 'blocked';
  }

  /** No status probe has answered yet: the row is a skeleton, not a switch. */
  protected connectorProbing(connector: UserConnector): boolean {
    return !this.connectorStatus.isKnown(connector.providerId);
  }

  protected connectorBlocked(connector: UserConnector): boolean {
    return this.connectorPhases()[connector.providerId] === 'blocked';
  }

  /**
   * The switch: on runs the consent popup, off disconnects.
   *
   * No confirmation on the way off, unlike the Connectors page: a switch is
   * its own confirmation, and a disconnect is reversible by switching it back
   * on. The page's longer note about revoking the app at the provider still
   * applies and lives there.
   */
  protected toggleConnector(connector: UserConnector): void {
    if (this.connectorBusy(connector) || this.connectorProbing(connector)) return;
    if (this.isConnected(connector)) {
      void this.disconnect(connector);
    } else {
      void this.connect(connector);
    }
  }

  private async connect(connector: UserConnector): Promise<void> {
    const id = connector.providerId;
    this.setPhase(id, 'initiating');
    try {
      const result = await this.connectorsService.initiateConsent(id);
      if (result.connected) {
        this.clearPhase(id);
        this.connectorStatus.markConnected(id);
        return;
      }
      if (!result.authorizationUrl) {
        this.clearPhase(id);
        this.toast.error('Could not connect', 'Unexpected response from the server.');
        return;
      }
      // Awaited only for its answer: with a URL in hand the popup opens
      // before the first await inside, so a click-started open stays one.
      const opened = await this.consentService.startUserConsent(id, result.authorizationUrl);
      if (opened) {
        this.setPhase(id, 'awaiting');
      } else if (this.consentService.isBlocked(id)) {
        this.setPhase(id, 'blocked');
      } else {
        this.clearPhase(id);
        this.toast.error('Could not connect', 'Could not start the sign-in.');
      }
    } catch (err: unknown) {
      this.clearPhase(id);
      const detail = (err as { error?: { detail?: string } })?.error?.detail;
      this.toast.error('Could not connect', detail ?? 'Could not start the sign-in.');
    }
  }

  /**
   * Open the sign-in again after the browser blocked it. The first attempt
   * opened the popup after a network round trip, which can cost the click its
   * permission to open one; this runs straight from a click, with the URL the
   * first attempt stored, so the browser lets it through.
   */
  protected retrySignIn(connector: UserConnector): void {
    const id = connector.providerId;
    void this.consentService.openConsentPopup(id).then((opened) => {
      if (opened) this.setPhase(id, 'awaiting');
    });
  }

  private async disconnect(connector: UserConnector): Promise<void> {
    const id = connector.providerId;
    this.setPhase(id, 'disconnecting');
    try {
      await this.connectorsService.disconnect(id);
      this.connectorStatus.markDisconnected(id);
      this.toast.success(`${connector.displayName} disconnected.`);
    } catch (err: unknown) {
      const detail = (err as { error?: { detail?: string } })?.error?.detail;
      this.toast.error('Could not disconnect', detail ?? 'Please try again.');
    } finally {
      this.clearPhase(id);
    }
  }

  private setPhase(id: string, phase: ConnectorPhase): void {
    this.connectorPhases.update((phases) => ({ ...phases, [id]: phase }));
  }

  private clearPhase(id: string): void {
    this.connectorPhases.update((phases) => {
      if (!(id in phases)) return phases;
      const next = { ...phases };
      delete next[id];
      return next;
    });
  }

  // --- Navigation -------------------------------------------------------------

  protected go(path: string): void {
    void this.router.navigate([path]);
  }
}
