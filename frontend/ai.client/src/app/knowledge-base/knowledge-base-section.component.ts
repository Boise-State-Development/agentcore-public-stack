import {
  Component,
  ChangeDetectionStrategy,
  inject,
  input,
  model,
  signal,
  computed,
  effect,
  ElementRef,
  OnDestroy,
  viewChild,
} from '@angular/core';
import { firstValueFrom } from 'rxjs';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  heroArrowDownTray,
  heroArrowPath,
  heroArrowTopRightOnSquare,
  heroDocumentText,
  heroEllipsisVertical,
  heroEye,
  heroFolder,
  heroArrowUpTray,
  heroBookOpen,
  heroCheckCircle,
  heroExclamationTriangle,
  heroGlobeAlt,
  heroLink,
  heroMagnifyingGlass,
  heroPlus,
  heroSparkles,
  heroTrash,
  heroXMark,
} from '@ng-icons/heroicons/outline';
import { Dialog } from '@angular/cdk/dialog';
import { DocumentService, DocumentUploadError } from '../assistants/services/document.service';
import {
  DocumentReplaceService,
  DocumentReplaceTransport,
  REPLACE_POLL_LIMIT_MS,
  fileTooLargeMessage,
  formatFileLimit,
  fileExtension,
  orderReplacementsAdjacent,
} from '../assistants/services/document-replace.service';
import {
  Document,
  DocumentStatus,
  KbUsage,
  PROCESSING_STATUSES,
  STALE_DOCUMENT_THRESHOLD_MS,
} from '../assistants/models/document.model';
import { SpinnerComponent } from '../components/spinner/spinner.component';
import {
  FileSourceBrowserDialogComponent,
  FileSourceBrowserDialogData,
  FileSourceBrowserDialogResult,
  FolderImportResult,
  isFolderImportResult,
} from '../assistants/components/file-source-browser-dialog.component';
import {
  WebSourceDialogComponent,
  WebSourceDialogData,
} from '../assistants/components/web-source-dialog.component';
import {
  ExtractedContentDialogComponent,
  ExtractedContentDialogData,
} from '../assistants/components/extracted-content-dialog.component';
import { FileSourceService } from '../assistants/services/file-source.service';
import { WebSourceService } from '../assistants/services/web-source.service';
import { SyncPolicyService } from '../assistants/services/sync-policy.service';
import { FileSourceConnector } from '../assistants/models/file-source.model';
import { CrawlJob } from '../assistants/models/web-source.model';
import {
  folderConnectorId,
  folderRunSummaryText,
  SyncInterval,
  SyncPolicy,
  SyncSourceType,
} from '../assistants/models/sync-policy.model';
import {
  SyncPolicyControlComponent,
  SyncIntervalSelection,
} from '../assistants/components/sync-policy-control.component';
import {
  ConfirmationDialogComponent,
  ConfirmationDialogData,
} from '../components/confirmation-dialog';
import { UserConnectorsService } from '../settings/connectors/services/user-connectors.service';
import { OAuthConsentService } from '../services/oauth-consent/oauth-consent.service';
import { ToastService } from '../services/toast/toast.service';
import {
  DocumentNotCarried,
  KbUpgradeService,
  UpgradeStatus,
} from './kb-upgrade.service';
import { parseIso } from '../utils/date';
import { FEATURES } from '../services/features';
import { KnowledgeModeLineComponent } from './knowledge-mode-line.component';
import { SettingsCardComponent } from '../components/settings-card/settings-card.component';
import { CdkMenu, CdkMenuItem, CdkMenuTrigger } from '@angular/cdk/menu';
import { ConnectedPosition } from '@angular/cdk/overlay';
import {
  DocumentViewerDialogComponent,
  DocumentViewerDialogData,
} from './document-viewer-dialog.component';
import {
  DocumentSourceKind,
  documentOpenAction,
  documentSourceKind,
} from './document-source';

/** A folder kept in sync from an import checks weekly until its owner changes it, as Save as project does. */
const FOLDER_SYNC_DEFAULT_INTERVAL: SyncInterval = 'weekly';

/**
 * The reusable "Knowledge base" authoring section — device upload, web-crawl
 * dialog, connector import (with OAuth consent), upload progress, document +
 * web-source lists, delete, and per-source sync-policy controls. Extracted from
 * the assistant editor so both the assistant form and the Agent Designer share
 * one implementation (the document pipeline already keys on the record id, and
 * `agentId == assistantId`, so the same `/assistants/{id}/documents` surface
 * backs both).
 *
 * The parent owns record identity: in create mode the record doesn't exist yet,
 * so the first upload/import/crawl mints one via the {@link createDraft}
 * callback. The callback is entity-specific (assistant vs. agent), updates the
 * parent's own state, and returns the new id — which this component then uses
 * for every subsequent call.
 */
@Component({
  selector: 'app-knowledge-base-section',
  templateUrl: './knowledge-base-section.component.html',
  // Block, so a parent's space-y gap (a margin on this element) takes effect.
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    NgIcon,
    SyncPolicyControlComponent,
    SpinnerComponent,
    KnowledgeModeLineComponent,
    SettingsCardComponent,
    CdkMenuTrigger,
    CdkMenu,
    CdkMenuItem,
  ],
  providers: [
    provideIcons({
      heroArrowDownTray,
      heroArrowPath,
      heroArrowTopRightOnSquare,
      heroDocumentText,
      heroEllipsisVertical,
      heroEye,
      heroFolder,
      heroArrowUpTray,
      heroBookOpen,
      heroCheckCircle,
      heroExclamationTriangle,
      heroGlobeAlt,
      heroLink,
      heroMagnifyingGlass,
      heroPlus,
      heroSparkles,
      heroTrash,
      heroXMark,
    }),
  ],
})
export class KnowledgeBaseSectionComponent implements OnDestroy {
  private documentService = inject(DocumentService);
  private fileSourceService = inject(FileSourceService);
  private webSourceService = inject(WebSourceService);
  private syncPolicyService = inject(SyncPolicyService);
  private readonly connectorsService = inject(UserConnectorsService);
  private readonly consentService = inject(OAuthConsentService);
  private readonly dialog = inject(Dialog);
  private readonly toast = inject(ToastService);
  private readonly kbUpgrade = inject(KbUpgradeService);
  protected readonly replace = inject(DocumentReplaceService);
  protected readonly features = inject(FEATURES);

  // ── Inputs ────────────────────────────────────────────────────────────

  /** The parent record's id (assistant/agent). `null` in create mode. */
  readonly entityId = input<string | null>(null);
  /** The requesting user's permission — gates the whole sync surface. */
  readonly userPermission = input<'owner' | 'editor' | 'viewer'>('owner');
  /**
   * Whether {@link userPermission} reflects a resolved value. Edit-mode parents
   * pass `false` until they've loaded the record, so we don't issue the
   * sync-policy list call with the default 'owner' guess (a viewer would 403).
   * Create-mode parents leave it `true` (the user is implicitly the owner).
   */
  readonly permissionResolved = input<boolean>(true);
  /**
   * Mint a persisted record so uploads have a parent to attach to, returning
   * its id. Called on the first content-adding action in create mode. The
   * parent implementation also patches its own form/state from the draft.
   */
  readonly createDraft = input.required<() => Promise<string>>();
  /** Whether the card is unfolded. Two-way: `[(open)]`. */
  readonly open = model(false);

  /**
   * The effective record id. Mirrors {@link entityId} (once non-null) and is
   * also set the moment a draft is minted, so uploads can proceed immediately
   * without waiting for the input to propagate back through change detection.
   */
  private readonly id = signal<string | null>(null);
  /** Guards so each id hydrates its document/sync lists at most once. */
  private hydratedForId: string | null = null;
  private syncHydratedForId: string | null = null;

  readonly mode = computed<'create' | 'edit'>(() => (this.id() ? 'edit' : 'create'));

  /**
   * The knowledge-base mode line ("Sent to the model whole" / "Searched"), for
   * editors of a saved Agent while `features.knowledgeBaseMode` is on. The
   * endpoint is owner/editor only, so a viewer never asks.
   */
  readonly showKnowledgeMode = computed(
    () =>
      this.features.knowledgeBaseMode &&
      this.mode() === 'edit' &&
      this.permissionResolved() &&
      this.userPermission() !== 'viewer',
  );

  /** The effective id (a draft minted mid-session included), for the mode line. */
  protected readonly entityIdForMode = computed(() => this.id());

  /** Changes when a document is added, removed or changes status, so the line re-reads. */
  readonly knowledgeModeKey = computed(() =>
    this.uploadedDocuments()
      .map((d) => `${d.documentId}:${d.status}`)
      .join('|'),
  );

  readonly uploadedDocuments = signal<Document[]>([]);
  readonly isLoadingDocuments = signal<boolean>(false);
  readonly currentUpload = signal<{
    file: File;
    progress: number;
    status: 'uploading' | 'complete' | 'error';
    error?: string;
  } | null>(null);
  readonly pollingDocuments = signal<Set<string>>(new Set());
  /**
   * The loop that owns each document's poll. A replace takes over a poll a
   * reload started, and only the owner may clear the document's polling entry.
   */
  private readonly pollOwners = new Map<string, symbol>();

  /** The list as rendered: a replacement in flight or failed sits right after its original. */
  readonly displayedDocuments = computed(() =>
    orderReplacementsAdjacent(this.uploadedDocuments(), this.replace.replacementLinks()),
  );
  /** One replace (app-wide) or upload at a time — they share the single progress slot. */
  readonly replaceDisabled = computed(
    () => this.replace.inFlight() || this.currentUpload()?.status === 'uploading',
  );
  private readonly replaceInput = viewChild<ElementRef<HTMLInputElement>>('replaceInput');
  /** The document the replace picker was opened for. */
  private replaceTarget: Document | null = null;

  /** Connectors the user can import documents from, surfaced as buttons. */
  readonly fileSources = signal<FileSourceConnector[]>([]);
  /**
   * True while the section is fetching the connector catalog for the first
   * time. Drives the inline skeleton chips so the connector buttons fade in
   * rather than popping into existence after a network round-trip.
   */
  readonly fileSourcesLoading = signal<boolean>(true);

  /** Provider whose consent popup is in flight from a connector button. */
  readonly connectingProviderId = signal<string | null>(null);
  readonly connectPhase = signal<'initiating' | 'awaiting' | null>(null);

  /**
   * True while a web crawl is running for this record. Drives a small
   * "crawling…" badge so the user knows pages will keep appearing for a while
   * after the dialog closes.
   */
  readonly webCrawlActive = signal<boolean>(false);
  private crawlWatcherHandle: ReturnType<typeof setInterval> | null = null;

  // ── KB sync policies ────────────────────────────────────────────────────

  /** Sync policies covering this record's sources. Loaded for owners/editors only. */
  readonly syncPolicies = signal<SyncPolicy[]>([]);
  /** All crawl jobs (any status) — completed crawls are the syncable web sources. */
  readonly webCrawls = signal<CrawlJob[]>([]);
  /**
   * True while the crawl catalog is doing its initial fetch. Mirrors
   * {@link isLoadingDocuments} so both knowledge lists share one loading gate
   * and reveal together.
   */
  readonly isLoadingCrawls = signal<boolean>(false);
  /** Source refs (document/crawl ids) with a sync mutation in flight. */
  readonly syncBusySourceRefs = signal<Set<string>>(new Set());
  /**
   * Documents a folder import just made, by the folder policy scheduled with it.
   * The policy's first run (due at once, spec §11.1) marks each copy with its
   * `syncPolicyId`; until then this keeps the row from offering its own per-file
   * schedule, which would split the folder across two kinds of policy.
   */
  private readonly pendingFolderCover = signal<ReadonlyMap<string, string>>(new Map());

  // ── Knowledge base upgrade (managed-kb-migration, Requirements 21 & 23) ──
  //
  // The whole surface hangs off one server-derived phase. Nothing here decides
  // *whether* an upgrade is available — that judgement needs the record's
  // migration state and a platform flag, neither of which belongs in a
  // component. The client's job is to render honestly and never nag.

  /** Server-derived upgrade state. `null` until read; renders nothing either way. */
  readonly upgradeStatus = signal<UpgradeStatus | null>(null);
  /** True while a start/retry request is in flight. */
  readonly upgradeBusy = signal<boolean>(false);
  /** Locally hidden the moment the user dismisses, before the server confirms. */
  readonly upgradeNoticeHidden = signal<boolean>(false);
  /** Whether the stranded-document list is expanded. Collapsed by default. */
  readonly strandedExpanded = signal<boolean>(false);
  private upgradeHydratedForId: string | null = null;
  private upgradePollHandle: ReturnType<typeof setInterval> | null = null;

  /**
   * The phase to render, or `'none'` for nothing at all.
   *
   * Requirement 23.1: a legacy knowledge base needing no action shows no badge,
   * no banner and no prompt. That is the default here rather than a special
   * case — an unread status is indistinguishable from nothing to say.
   */
  readonly upgradePhase = computed(() => this.upgradeStatus()?.phase ?? 'none');

  // ── Engine (task 16.4, HANDOFF §6) ──────────────────────────────────────
  //
  // The server-derived engine on the upgrade status. The per-document status
  // vocabulary follows it, because a managed knowledge base no longer emits
  // chunking/embedding (PR #900), so its documents must not be described with
  // legacy words. The engine is not shown as a badge: managed is the default
  // for every new knowledge base, so naming it told users nothing they act on.

  /** The engine serving this knowledge base; `classic` until a status is read. */
  readonly kbEngine = computed(() => this.upgradeStatus()?.engine ?? 'classic');

  /** True when this knowledge base is served by the managed backend. */
  readonly isManagedEngine = computed(() => this.kbEngine() === 'managed');

  // ── KB storage usage bar (byte-cap visibility, Requirement 12.11) ────────
  //
  // Managed knowledge bases are byte-capped, so the fleet's managed-storage
  // cost stays bounded — but a cap the user cannot see is a cap they cannot act
  // on. The usage bar makes their consumption visible against the binding cap
  // and turns green→yellow→red as it fills. A legacy KB is uncapped: it shows
  // only what is stored and stays green. Both come back on the documents list
  // (`kbUsage`), so there is no extra round-trip.

  /** Storage usage for this KB, from the documents-list response. `null` until read. */
  readonly kbUsage = signal<KbUsage | null>(null);

  /** Committed + in-flight reserved bytes — what the owner is actually consuming. */
  readonly kbUsedBytes = computed(() => {
    const usage = this.kbUsage();
    if (!usage) return 0;
    return (usage.storedBytes ?? 0) + (usage.reservedBytes ?? 0);
  });

  /** Managed KBs carry a cap; a legacy KB returns `cap: null` (uncapped). */
  readonly kbHasCap = computed(() => (this.kbUsage()?.cap ?? null) !== null);

  /**
   * The knowledge base's per-file limit, from the same documents-list read
   * (`kbUsage.maxFileBytes`). `null` until read — a draft with no record yet —
   * in which case the server's 413 says the number instead.
   */
  readonly maxFileBytes = computed(() => this.kbUsage()?.maxFileBytes ?? null);

  /** "50 MB" for the dropzone copy, or `null` when the limit isn't known yet. */
  readonly maxFileSizeLabel = computed(() => {
    const limit = this.maxFileBytes();
    return limit === null ? null : formatFileLimit(limit);
  });

  /** The dropzone's format line, with the size only once the API has said it. */
  readonly dropzoneHint = computed(() => {
    const label = this.maxFileSizeLabel();
    const types = 'PDF, DOCX, TXT, MD, and other document types';
    // A no-break space keeps "50 MB" on one line, as the old copy's &nbsp; did.
    return label ? `${types} up to ${label.replace(' ', '\u00a0')}` : types;
  });

  /** Show the bar only for an existing record whose usage we have resolved. */
  // The bar visualises stored bytes against a cap — both of which exist only for
  // a managed KB (byte tracking is scoped to managed by Requirement 12.11). A
  // legacy/Classic KB is uncapped and reports zeroed counters, so the bar would
  // read "0 B stored" beside real documents, which reads as a bug to the user.
  // Show it only for the managed engine; the per-document sizes carry the rest.
  readonly showUsageBar = computed(
    () => this.mode() === 'edit' && this.kbUsage()?.engine === 'managed',
  );

  /** Fraction of the cap used, clamped 0–1. 0 for an uncapped KB (no denominator). */
  readonly kbUsageFraction = computed(() => {
    const usage = this.kbUsage();
    if (!usage || usage.cap == null || usage.cap <= 0) return 0;
    return Math.min(this.kbUsedBytes() / usage.cap, 1);
  });

  /** Percent label ("83%"), shown only when there is a cap. */
  readonly kbUsagePercentLabel = computed(() =>
    this.kbHasCap() ? `${Math.round(this.kbUsageFraction() * 100)}%` : '',
  );

  /**
   * Bar colour: green under 75%, yellow 75–<90%, red at 90%+ of the cap. An
   * uncapped legacy KB has no meaningful ratio, so it is always green.
   */
  readonly kbUsageLevel = computed<'green' | 'yellow' | 'red'>(() => {
    if (!this.kbHasCap()) return 'green';
    const fraction = this.kbUsageFraction();
    if (fraction >= 0.9) return 'red';
    if (fraction >= 0.75) return 'yellow';
    return 'green';
  });

  /**
   * Bar fill width. Capped KBs fill to the used fraction (with a 2% floor so a
   * tiny non-zero usage is still visible). An uncapped legacy KB has no
   * denominator, so it renders a small fixed sliver rather than a misleading
   * full or empty bar.
   */
  readonly kbUsageBarWidth = computed(() => {
    if (!this.kbHasCap()) return '8%';
    const used = this.kbUsedBytes();
    if (used <= 0) return '0%';
    return `${Math.max(this.kbUsageFraction() * 100, 2)}%`;
  });

  /** Caption under the bar: "12 MB of 100 MB used", or uncapped "12 MB stored". */
  readonly kbUsageLabel = computed(() => {
    const usage = this.kbUsage();
    if (!usage) return '';
    const used = this.formatBytes(this.kbUsedBytes());
    if (usage.cap == null) return `${used} stored`;
    return `${used} of ${this.formatBytes(usage.cap)} used`;
  });

  /**
   * The user-facing label for a document's processing status, in the vocabulary
   * of the knowledge base's engine (task 16.4, HANDOFF §6).
   *
   * Managed knowledge bases no longer emit `chunking`/`embedding` (PR #900): the
   * managed ingestion consumer writes only `uploading` then `complete`, so the
   * whole indexing wait showed as the literal word "Uploading". Managed therefore
   * reads `uploading → processing → ready` (+ `failed`); legacy assistants keep
   * the finer-grained words they still emit. The word "vector" appears nowhere,
   * per Requirement 23.6.
   *
   * `provisioning` is checked before the engine split and reads the same either
   * way. A born-managed first upload sets it in the same request that declares the
   * knowledge base managed, but the engine here comes from the upgrade-status
   * poll — which may not have caught up yet — so keying this label on the engine
   * would show a first-time author "Uploading" for the minutes their knowledge
   * base is being built. The status itself is unambiguous, so it answers alone.
   */
  statusLabel(docStatus: DocumentStatus): string {
    if (docStatus === 'provisioning') {
      return 'Provisioning knowledge base…';
    }
    if (this.isManagedEngine()) {
      switch (docStatus) {
        case 'complete':
          return 'Ready';
        case 'failed':
          return 'Failed';
        default:
          // `uploading` — and any legacy word a mid-migration record might still
          // carry — reads as the honest "still working on it" on the managed path.
          return 'Processing';
      }
    }
    switch (docStatus) {
      case 'uploading':
        return 'Uploading';
      case 'chunking':
        return 'Chunking';
      case 'embedding':
        return 'Embedding';
      case 'complete':
        return 'Complete';
      case 'failed':
        return 'Failed';
      default:
        return docStatus;
    }
  }

  /** Requirement 23.2 — the opt-in card. Only ever for owners and editors. */
  readonly showUpgradeOffer = computed(
    () => this.upgradePhase() === 'available' && (this.upgradeStatus()?.canUpgrade ?? false),
  );

  /** Requirement 23.3 — non-blocking progress; the user may navigate away. */
  readonly showUpgradeProgress = computed(() => this.upgradePhase() === 'in_progress');

  /** Requirement 23.5 — a plain-language failure with a way forward. */
  readonly showUpgradeFailure = computed(() => this.upgradePhase() === 'failed');

  /**
   * Requirement 23.4 — a one-time dismissible notice, never a permanent badge.
   *
   * Gated on the local hide as well as the server's flag so the notice
   * disappears on click rather than on the next poll.
   */
  readonly showUpgradeNotice = computed(
    () =>
      this.upgradePhase() === 'succeeded' &&
      (this.upgradeStatus()?.noticePending ?? false) &&
      !this.upgradeNoticeHidden(),
  );

  /**
   * Documents the upgrade will not carry across (Requirement 21.1).
   *
   * Surfaced alongside the offer — before the user commits — because the
   * decision to retry or accept the loss is theirs to make with the facts in
   * hand. 200 of 1,692 production documents are affected, including 95 whose
   * owners believe the upload worked.
   */
  readonly strandedDocuments = computed<DocumentNotCarried[]>(
    () => this.upgradeStatus()?.documentsNotCarried ?? [],
  );

  /**
   * Whether to show the stranded-document warning at all.
   *
   * Shown with the offer and with a failure, but not during progress: mid-run is
   * the one moment the user can do nothing about it, and a warning you cannot
   * act on is just noise.
   */
  readonly showStrandedDocuments = computed(
    () =>
      this.strandedDocuments().length > 0 &&
      (this.showUpgradeOffer() || this.showUpgradeFailure()),
  );

  /** Human progress text. Falls back to an honest vaguer form when counts are absent. */
  readonly upgradeProgressLabel = computed(() => {
    const progress = this.upgradeStatus()?.progress;
    if (!progress || progress.total <= 0) {
      return 'Upgrading your knowledge base…';
    }
    return `Upgrading — ${progress.completed} of ${progress.total} documents`;
  });

  /** Percentage for the progress bar, clamped so a bad count cannot overflow it. */
  readonly upgradeProgressPercent = computed(() => {
    const progress = this.upgradeStatus()?.progress;
    if (!progress || progress.total <= 0) {
      return 0;
    }
    return Math.min(100, Math.max(0, Math.round((progress.completed / progress.total) * 100)));
  });

  /** Provider whose consent popup was opened from a "Reconnect" affordance. */
  readonly reconnectingProviderId = signal<string | null>(null);

  /**
   * Sync controls are owner/editor-only: the backend edit-gates the whole
   * sync-policy surface, so viewers never see the controls (and we never issue
   * the list call that would 403 for them).
   */
  readonly canManageSync = computed(
    () => this.mode() === 'edit' && this.userPermission() !== 'viewer',
  );

  private readonly policiesBySourceRef = computed(
    () => new Map(this.syncPolicies().map((p) => [p.sourceRef, p])),
  );

  /** Drive folders this knowledge base is kept in step with (assistant-kb-sync spec §11). */
  readonly folderPolicies = computed(() =>
    this.syncPolicies().filter((p) => p.sourceType === 'drive_folder'),
  );
  private readonly folderPoliciesById = computed(
    () => new Map(this.folderPolicies().map((p) => [p.policyId, p])),
  );

  /**
   * Crawls that can carry a sync policy. A `running` crawl is excluded — its
   * page set is still forming — but it still renders in the web-sources list
   * with a progress note.
   */
  readonly syncableCrawlStatuses: ReadonlySet<CrawlJob['status']> = new Set([
    'complete',
    'failed',
  ]);

  /**
   * True once at least one document exists, is uploading, or is still loading.
   * Drives swapping the full drop zone for a compact "Add files" control.
   */
  readonly hasDocuments = computed(
    () =>
      this.uploadedDocuments().length > 0 ||
      this.currentUpload() !== null ||
      this.isLoadingDocuments() ||
      this.isLoadingCrawls(),
  );

  /**
   * Single initial-load gate for the two knowledge lists (Web sources +
   * Uploaded Documents). While true a skeleton stands in for both.
   */
  readonly isLoadingKnowledge = computed(
    () => this.isLoadingDocuments() || this.isLoadingCrawls(),
  );

  /**
   * Varied bar widths (percent) for the knowledge skeleton rows, so the
   * placeholder reads as content rather than a repeating pattern.
   */
  readonly skeletonRows: ReadonlyArray<{ title: number; meta: number }> = [
    { title: 58, meta: 34 },
    { title: 72, meta: 42 },
    { title: 46, meta: 28 },
  ];

  constructor() {
    // Mirror the id input into the effective id (once non-null). `set` is a
    // no-op when the value is unchanged, so this never loops.
    effect(() => {
      const e = this.entityId();
      if (e) {
        this.id.set(e);
      }
    });

    // Hydrate the document + web-source lists when the id first becomes known
    // (edit mode). A draft minted mid-session via ensureId marks itself
    // hydrated first, so this early-returns for it — a brand-new record has
    // nothing to load and would only flash a skeleton. Both loading gates are
    // raised so the lists reveal together; loadDocuments/loadSyncData clear
    // them in their finally blocks.
    effect(() => {
      const id = this.id();
      if (!id || id === this.hydratedForId) {
        return;
      }
      this.hydratedForId = id;
      this.isLoadingDocuments.set(true);
      this.isLoadingCrawls.set(true);
      void this.loadDocuments();
    });

    // Load sync data once the id is known AND the permission is resolved — the
    // sync surface is edit-gated and we must not issue the list call with the
    // default 'owner' guess (a viewer would 403). loadSyncData releases the
    // crawl-loading gate, including on the viewer early-return.
    effect(() => {
      const id = this.id();
      if (!id || !this.permissionResolved() || id === this.syncHydratedForId) {
        return;
      }
      this.syncHydratedForId = id;
      void this.loadSyncData();
    });

    // Resolve the OAuth consent popup for a connector kicked off from a section
    // button. Mirrors the file-source browser dialog's effect so the section
    // can drive the flow without opening the modal first.
    effect(() => {
      const completion = this.consentService.completion();
      if (!completion || !completion.providerId) {
        return;
      }
      // A consent kicked off from a sync-control "Reconnect" affordance: a
      // fresh consent auto-resumes paused_reauth policies server-side, so all
      // that's left here is to refetch and confirm.
      if (completion.providerId === this.reconnectingProviderId()) {
        this.consentService.acknowledgeCompletion();
        this.finishReconnect();
        if (completion.status === 'success') {
          this.toast.success('Reconnected — sync will resume automatically.');
          void this.loadSyncData();
        } else {
          this.toast.error(completion.error ?? 'Could not reconnect the content source.');
        }
        return;
      }
      const connecting = this.connectingProviderId();
      if (completion.providerId !== connecting) {
        return;
      }
      this.consentService.acknowledgeCompletion();
      this.connectingProviderId.set(null);
      this.connectPhase.set(null);
      if (completion.status === 'success') {
        void this.afterConnect(connecting);
      } else {
        this.toast.error(completion.error ?? 'Could not connect the file source.');
      }
    });

    // If the user closes the popup without finishing, the consent service drops
    // the provider from `inFlightProviders` — reset the button state.
    effect(() => {
      const inFlight = this.consentService.inFlightProviders();
      const connecting = this.connectingProviderId();
      if (connecting && this.connectPhase() === 'awaiting' && !inFlight.has(connecting)) {
        this.connectingProviderId.set(null);
        this.connectPhase.set(null);
      }
      const reconnecting = this.reconnectingProviderId();
      if (reconnecting && this.reconnectAwaiting && !inFlight.has(reconnecting)) {
        this.finishReconnect();
      }
    });

    // Read the upgrade status once the id is known AND the permission is
    // resolved. Gated on the permission for the same reason the sync surface is:
    // issuing it with the default 'owner' guess would ask about a control the
    // user may not have. Failure inside loadUpgradeStatus leaves the phase at
    // 'none', which renders nothing — the correct outcome for an optional card.
    effect(() => {
      const id = this.id();
      if (!id || !this.permissionResolved() || id === this.upgradeHydratedForId) {
        return;
      }
      this.upgradeHydratedForId = id;
      void this.loadUpgradeStatus();
    });

    // Load the connectors the user can import documents from (create or edit).
    void this.loadFileSources();
  }

  ngOnDestroy(): void {
    this.stopCrawlWatcher();
    this.stopUpgradePoll();
  }

  // ── Knowledge base upgrade ──────────────────────────────────────────────

  /**
   * Read the upgrade status and start or stop polling to match.
   *
   * The service resolves rather than rejects on failure, so there is no error
   * path here: an unreadable status is `phase: 'none'`, which renders nothing.
   */
  async loadUpgradeStatus(): Promise<void> {
    const id = this.id();
    if (!id) {
      return;
    }
    const status = await this.kbUpgrade.getStatus(id);
    this.upgradeStatus.set(status);
    if (status.phase === 'in_progress') {
      this.startUpgradePoll();
    } else {
      this.stopUpgradePoll();
    }
  }

  /**
   * Opt in to the upgrade (Requirement 23.2).
   *
   * Optimistically moves to `in_progress` so the card responds immediately, then
   * reconciles from the server. A refusal restores the real state rather than
   * leaving a spinner over a knowledge base that never enrolled.
   */
  async startUpgrade(): Promise<void> {
    const id = this.id();
    if (!id || this.upgradeBusy()) {
      return;
    }
    this.upgradeBusy.set(true);
    try {
      const result = await this.kbUpgrade.start(id);
      this.toast.success(result.message);
      await this.loadUpgradeStatus();
    } catch (err: unknown) {
      this.toast.error(err instanceof Error ? err.message : 'Could not start the upgrade.');
      // Re-read rather than guess: the refusal may itself have been "already
      // running", in which case the truthful phase is not the one we started at.
      await this.loadUpgradeStatus();
    } finally {
      this.upgradeBusy.set(false);
    }
  }

  /** Restart a failed upgrade (Requirement 23.5). Never a dead end. */
  async retryUpgrade(): Promise<void> {
    const id = this.id();
    if (!id || this.upgradeBusy()) {
      return;
    }
    this.upgradeBusy.set(true);
    try {
      const result = await this.kbUpgrade.retry(id);
      this.toast.success(result.message);
      await this.loadUpgradeStatus();
    } catch (err: unknown) {
      this.toast.error(err instanceof Error ? err.message : 'Could not restart the upgrade.');
      await this.loadUpgradeStatus();
    } finally {
      this.upgradeBusy.set(false);
    }
  }

  /**
   * Dismiss the one-time success notice (Requirement 23.4).
   *
   * Hidden locally first so the click feels instant; the server call only stops
   * it coming back on the next load, and is allowed to fail quietly.
   */
  async dismissUpgradeNotice(): Promise<void> {
    const id = this.id();
    this.upgradeNoticeHidden.set(true);
    if (id) {
      await this.kbUpgrade.dismissNotice(id);
    }
  }

  toggleStrandedDocuments(): void {
    this.strandedExpanded.update((open) => !open);
  }

  /**
   * Group heading for a stranded document (Requirement 21.4).
   *
   * The two failure kinds get different words because they need different
   * actions from the user.
   */
  strandedHeading(kind: DocumentNotCarried['kind']): string {
    switch (kind) {
      case 'unsupported_format':
        return 'Cannot be read by this platform';
      case 'processing_failure':
        return 'Could not be processed';
      case 'being_removed':
        return 'Currently being removed';
      default:
        return 'Still being processed';
    }
  }

  /**
   * Poll while an upgrade runs.
   *
   * Deliberately a plain interval rather than anything cleverer: the upgrade
   * takes minutes and the page must stay usable throughout, so a slow refresh
   * of one small payload is the whole requirement. Cleared in ngOnDestroy —
   * without that, navigating away leaves a timer polling a dead component.
   */
  private startUpgradePoll(): void {
    if (this.upgradePollHandle) {
      return;
    }
    this.upgradePollHandle = setInterval(() => {
      void this.loadUpgradeStatus();
    }, 15000);
  }

  private stopUpgradePoll(): void {
    if (this.upgradePollHandle) {
      clearInterval(this.upgradePollHandle);
      this.upgradePollHandle = null;
    }
  }

  /**
   * Ensure a persisted record exists so documents have a parent to attach to.
   * In create mode the parent has no record yet, so a draft is minted via the
   * {@link createDraft} callback (which also patches the parent's state) and
   * its id is adopted locally. Returns the id; throws if draft creation fails.
   */
  private async ensureId(): Promise<string> {
    const existing = this.id();
    if (existing) {
      return existing;
    }
    const minted = await this.createDraft()();
    // A brand-new draft has nothing to hydrate — mark it done so the hydrate
    // effects skip it (no skeleton flash, no eager sync list on an empty record).
    this.hydratedForId = minted;
    this.syncHydratedForId = minted;
    this.id.set(minted);
    return minted;
  }

  /**
   * The one path a file takes, whether it was picked or dropped: the knowledge
   * base's per-file size gate, a record for it to hang off, then the upload.
   *
   * Returns false when the file never reached the upload — too large, or the
   * draft record could not be minted. The reason is already in
   * {@link currentUpload}, which is a single slot, so a caller holding more
   * files must stop rather than overwrite a message nobody has read yet.
   */
  private async acceptFile(file: File): Promise<boolean> {
    // The knowledge base's per-file limit, from the API. Unknown (a draft with no
    // record yet) leaves it to the server, whose 413 carries the same sentence.
    const maxFileBytes = this.maxFileBytes();
    if (maxFileBytes !== null && file.size > maxFileBytes) {
      this.currentUpload.set({
        file,
        progress: 0,
        status: 'error',
        error: fileTooLargeMessage(maxFileBytes, file.size),
      });
      return false;
    }

    // Ensure we have a record id (create draft if in create mode)
    let recordId: string;
    try {
      recordId = await this.ensureId();
    } catch (error) {
      const errorMessage = error instanceof Error ? error.message : 'Failed to create record';
      this.currentUpload.set({
        file,
        progress: 0,
        status: 'error',
        error: errorMessage,
      });
      return false;
    }

    // Upload the document
    await this.uploadDocument(file, recordId);
    return true;
  }

  async onFileSelected(event: Event): Promise<void> {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];

    if (!file) {
      return;
    }

    await this.acceptFile(file);

    // Clear the input to allow re-selecting the same file
    input.value = '';
  }

  /**
   * Dropping files anywhere in the section uploads them instead of letting the
   * browser navigate the tab to the file it was handed, which took the form,
   * and any unsaved edits, with it.
   *
   * Bound to both `dragenter` and `dragover`. Cancelling their default is what
   * makes the section a drop target at all; without it `drop` never fires and
   * the browser opens the PDF.
   */
  onDragOver(event: DragEvent): void {
    event.preventDefault();
    event.stopPropagation();
  }

  async onDrop(event: DragEvent): Promise<void> {
    event.preventDefault();
    event.stopPropagation();

    const files = event.dataTransfer?.files;
    if (!files || files.length === 0) {
      return;
    }

    // One at a time: `currentUpload` is a single progress slot, so parallel
    // uploads would race over one progress bar. A refused file ends the run
    // with its message still on screen instead of buried under the next file's.
    for (const file of Array.from(files)) {
      if (!(await this.acceptFile(file))) {
        return;
      }
    }
  }

  /**
   * Load the connectors the user can import documents from. The feature is
   * optional — on any error (not configured, no access) just surface no
   * connector buttons rather than blocking the editor.
   */
  private async loadFileSources(): Promise<void> {
    this.fileSourcesLoading.set(true);
    try {
      this.fileSources.set(await this.fileSourceService.listFileSources());
    } catch {
      this.fileSources.set([]);
    } finally {
      this.fileSourcesLoading.set(false);
    }
  }

  /**
   * Click handler for a connector button: browse when the source is already
   * connected; otherwise kick off the OAuth consent flow in place so the user
   * doesn't have to open the modal just to connect.
   */
  async openOrConnect(source: FileSourceConnector): Promise<void> {
    if (source.connected) {
      await this.openFileSourceBrowser(source);
      return;
    }
    await this.connectFileSource(source);
  }

  /**
   * Start the OAuth consent popup for a not-yet-connected file source. On
   * success the browser modal opens automatically — see the completion effect
   * → `afterConnect`. Mirrors the dialog's `connect()` path.
   */
  private async connectFileSource(source: FileSourceConnector): Promise<void> {
    this.connectingProviderId.set(source.providerId);
    this.connectPhase.set('initiating');
    try {
      const result = await this.connectorsService.initiateConsent(source.providerId);
      if (result.connected) {
        // Already connected upstream — skip the popup and go straight to browse.
        this.connectingProviderId.set(null);
        this.connectPhase.set(null);
        await this.afterConnect(source.providerId);
        return;
      }
      if (!result.authorizationUrl) {
        this.connectingProviderId.set(null);
        this.connectPhase.set(null);
        this.toast.error('Unexpected response from the server.');
        return;
      }
      void this.consentService.startUserConsent(source.providerId, result.authorizationUrl);
      this.connectPhase.set('awaiting');
    } catch (error) {
      this.connectingProviderId.set(null);
      this.connectPhase.set(null);
      const message =
        error instanceof Error ? error.message : 'Could not start the connect flow.';
      this.toast.error(message);
    }
  }

  /**
   * After a successful consent, refresh the file-source list (so the connector
   * now reports `connected: true`) and open the browser modal straight into it
   * so the user can pick files without a second click.
   */
  private async afterConnect(providerId: string): Promise<void> {
    await this.loadFileSources();
    const updated = this.fileSources().find((s) => s.providerId === providerId);
    if (updated?.connected) {
      await this.openFileSourceBrowser(updated);
    }
  }

  /**
   * Open the file-source browser so the user can import documents from a
   * connector (Google Drive, etc.). When `connector` is given the browser
   * opens straight into it. Ensures a draft record exists first — imported
   * documents need a parent. On close, any imported documents are merged into
   * the list and polled like a device upload.
   */
  async openFileSourceBrowser(connector?: FileSourceConnector): Promise<void> {
    let recordId: string;
    try {
      recordId = await this.ensureId();
    } catch (error) {
      const message = error instanceof Error ? error.message : 'Failed to create record';
      this.toast.error(message);
      return;
    }

    const dialogRef = this.dialog.open<FileSourceBrowserDialogResult, FileSourceBrowserDialogData>(
      FileSourceBrowserDialogComponent,
      {
        data: { target: recordId, connector, allowFolderImport: true },
        hasBackdrop: false,
      },
    );

    const result = await firstValueFrom(dialogRef.closed);
    const imported = isFolderImportResult(result) ? result.documents : Array.isArray(result) ? result : [];
    if (isFolderImportResult(result)) {
      this.announceFolderImport(result.folderImport);
      if (result.folderImport.keepInSync) {
        await this.keepFolderInSync(recordId, result);
      }
    } else if (imported.length > 0) {
      this.toast.success(`Importing ${imported.length} file${imported.length === 1 ? '' : 's'}…`);
    }
    if (imported.length > 0) {
      // The new rows go in at once, each with its own spinner, so the list grows
      // by exactly what was added instead of waiting on a round-trip. The reload
      // then starts polling them through to 'complete', like a device upload.
      this.addDocuments(imported);
      this.open.set(true);
      await this.loadDocuments();
    }
  }

  /**
   * Open the web-source dialog so the user can attach a URL (single page or a
   * bounded crawl). Mirrors {@link openFileSourceBrowser} — ensures a draft
   * record exists, opens the dialog, then on close merges the pre-created root
   * document into the list and starts the crawl watcher so additional pages
   * surface as the crawler discovers them.
   */
  async openWebSourceDialog(): Promise<void> {
    let recordId: string;
    try {
      recordId = await this.ensureId();
    } catch (error) {
      const message = error instanceof Error ? error.message : 'Failed to create record';
      this.toast.error(message);
      return;
    }

    const dialogRef = this.dialog.open<Document[] | undefined, WebSourceDialogData>(
      WebSourceDialogComponent,
      {
        data: { target: recordId },
        hasBackdrop: false,
      },
    );

    const imported = await firstValueFrom(dialogRef.closed);
    if (imported && imported.length > 0) {
      this.toast.success('Crawling web content…');
      await this.loadDocuments();
      this.startCrawlWatcher();
      // Surface the new crawl in the web-sources list right away (it shows as
      // running until the watcher sees it finish).
      void this.loadSyncData();
    }
  }

  /**
   * Poll active crawls for this record every few seconds. While any are
   * `running` we surface newly-discovered pages via {@link discoverNewDocuments}
   * — an *incremental* merge that appends only the new rows. Stops itself once
   * the server reports no active crawls.
   */
  private startCrawlWatcher(): void {
    this.webCrawlActive.set(true);
    this.stopCrawlWatcher();
    const tick = async (): Promise<void> => {
      const recordId = this.id();
      if (!recordId) {
        this.stopCrawlWatcher();
        return;
      }
      try {
        const active = await this.webSourceService.listActiveCrawls(recordId);
        if (active.length === 0) {
          this.webCrawlActive.set(false);
          this.stopCrawlWatcher();
          // Catch any pages that completed in the gap between the previous tick
          // and the server reporting "no crawls running".
          await this.discoverNewDocuments();
          // The crawl just went terminal — refresh the web-sources list so its
          // row flips from "Crawling…" to a syncable source.
          void this.loadSyncData();
          return;
        }
        await this.discoverNewDocuments();
      } catch {
        // Network blip — keep polling; the watcher is non-critical.
      }
    };
    this.crawlWatcherHandle = setInterval(() => void tick(), 5000);
  }

  private stopCrawlWatcher(): void {
    if (this.crawlWatcherHandle !== null) {
      clearInterval(this.crawlWatcherHandle);
      this.crawlWatcherHandle = null;
    }
  }

  /**
   * Fetch the record's documents and append only the IDs we don't already have
   * to the local list — does NOT replace existing rows. Used by the crawl
   * watcher so each new page slides in when it appears.
   */
  private async discoverNewDocuments(): Promise<void> {
    const recordId = this.id();
    if (!recordId) {
      return;
    }
    try {
      const response = await this.documentService.listDocuments(recordId);
      this.kbUsage.set(response.kbUsage ?? null);
      const existing = new Set(this.uploadedDocuments().map((doc) => doc.documentId));
      const newDocs = response.documents.filter((doc) => !existing.has(doc.documentId));
      if (newDocs.length === 0) {
        return;
      }
      this.uploadedDocuments.update((docs) => [...docs, ...newDocs]);
      for (const doc of newDocs) {
        if (
          PROCESSING_STATUSES.includes(doc.status) &&
          !this.isDocumentStale(doc) &&
          !this.pollingDocuments().has(doc.documentId) &&
          // A replacement in flight is polled by the replace itself.
          !this.replace.isBusy(doc.documentId)
        ) {
          this.startPollingDocument(doc.documentId, recordId);
        }
      }
    } catch (error) {
      console.error('Error discovering new documents:', error);
    }
  }

  async uploadDocument(file: File, recordId: string): Promise<void> {
    // Set initial upload state
    this.currentUpload.set({
      file,
      progress: 0,
      status: 'uploading',
    });

    let documentId: string | undefined;

    try {
      // Step 1: Request presigned URL
      const uploadUrlResponse = await this.documentService.requestUploadUrl(recordId, file);
      documentId = uploadUrlResponse.documentId;

      // Step 2: Upload to S3 with progress tracking
      await this.documentService.uploadToS3(uploadUrlResponse.uploadUrl, file, (progress) => {
        this.currentUpload.update((current) => {
          if (!current) return current;
          return { ...current, progress };
        });
      });

      // Step 3: Mark upload as complete
      this.currentUpload.set({
        file,
        progress: 100,
        status: 'complete',
      });

      // Step 4: Reload documents list to get the new document
      await this.loadDocuments();

      // Step 5: Start polling for document processing status
      this.startPollingDocument(uploadUrlResponse.documentId, recordId);

      // Clear upload state after a short delay, but only if the slot is still
      // this file's: a drop of several files starts the next upload immediately,
      // so an unguarded clear would blank the next file's progress mid-upload
      // and re-enable "Replace with a newer version" while it runs.
      setTimeout(() => {
        if (this.currentUpload()?.file === file) {
          this.currentUpload.set(null);
        }
      }, 2000);
    } catch (error) {
      const errorMessage =
        error instanceof DocumentUploadError
          ? error.message
          : error instanceof Error
            ? error.message
            : 'Upload failed';

      this.currentUpload.set({
        file,
        progress: this.currentUpload()?.progress || 0,
        status: 'error',
        error: errorMessage,
      });

      // Report the failure to the backend so the DynamoDB record is marked as
      // 'failed' instead of stuck in 'uploading'. This prevents infinite
      // polling on page refresh.
      if (documentId) {
        const details =
          error instanceof DocumentUploadError ? JSON.stringify(error.details) : undefined;
        this.documentService.reportUploadFailure(recordId, documentId, errorMessage, details);
      }
    }
  }

  /**
   * Check if a document in a processing state is stale (updatedAt too old).
   * Matches the backend's 10-minute threshold so the frontend can skip polling
   * for documents that the backend will auto-fail on next fetch.
   */
  private isDocumentStale(doc: Document): boolean {
    try {
      const updatedAt = parseIso(doc.updatedAt).getTime();
      return Date.now() - updatedAt > STALE_DOCUMENT_THRESHOLD_MS;
    } catch {
      return true; // Can't parse timestamp — treat as stale
    }
  }

  async loadDocuments(): Promise<void> {
    const recordId = this.id();
    if (!recordId) {
      return;
    }

    // No `isLoadingDocuments.set(true)` here. The skeleton is for the first load
    // only, which the hydrate effect raises; a refresh after an upload or import
    // swaps the rows in place. Raising it again turned the whole list into a
    // skeleton on every import and back, and the card jumped twice.
    try {
      const response = await this.documentService.listDocuments(recordId);
      this.uploadedDocuments.set(response.documents);
      this.kbUsage.set(response.kbUsage ?? null);

      // Start polling for any documents that are still processing (and not stale)
      for (const doc of response.documents) {
        if (PROCESSING_STATUSES.includes(doc.status)) {
          // Skip polling for stale documents — the backend will auto-fail them
          // on the next fetch, so just let the current status show until refresh
          if (this.isDocumentStale(doc)) {
            continue;
          }
          // Only start polling if not already polling, and leave a replacement
          // in flight to the replace's own poll.
          if (!this.pollingDocuments().has(doc.documentId) && !this.replace.isBusy(doc.documentId)) {
            this.startPollingDocument(doc.documentId, recordId);
          }
        }
      }
    } catch (error) {
      console.error('Error loading documents:', error);
      // Don't show error to user, just log it
    } finally {
      this.isLoadingDocuments.set(false);
    }
  }

  /**
   * Open the extracted-content panel for a document (§5.41, task 16.2).
   *
   * The assistant answers from what the knowledge base extracted, not from the file's
   * original layout, and on the managed engine those can differ badly — a
   * column-structured flowchart is flattened at ingestion. This is where an owner sees
   * the difference instead of inferring it from a wrong answer.
   */
  async viewExtractedContent(doc: Document): Promise<void> {
    const recordId = this.id();
    if (!recordId) {
      return;
    }
    this.dialog.open<void, ExtractedContentDialogData>(ExtractedContentDialogComponent, {
      data: {
        target: recordId,
        documentId: doc.documentId,
        filename: doc.filename,
      },
      hasBackdrop: false,
    });
  }

  async downloadDocument(documentId: string): Promise<void> {    const recordId = this.id();
    if (!recordId) {
      return;
    }

    try {
      const response = await this.documentService.getDownloadUrl(recordId, documentId);
      window.open(response.downloadUrl, '_blank', 'noopener,noreferrer');
    } catch (error) {
      const message = error instanceof Error ? error.message : 'Failed to get download URL.';
      this.toast.error(message);
    }
  }

  async deleteDocument(documentId: string): Promise<void> {
    if (!this.id() || !this.uploadedDocuments().some((doc) => doc.documentId === documentId)) {
      return;
    }
    try {
      await this.removeDocument(documentId);
      this.replace.forget(documentId);
    } catch (error) {
      const message = error instanceof Error ? error.message : 'Failed to delete document.';
      this.toast.error(message);
    }
  }

  /**
   * Delete a document, optimistically. Restores the row and rethrows on failure;
   * the caller decides what to tell the user. Shared by the Delete button and the
   * replace flow's removal of the old version.
   */
  private async removeDocument(documentId: string): Promise<void> {
    const recordId = this.id();
    if (!recordId) {
      throw new Error('Failed to delete document.');
    }

    // Optimistic UI: drop the row immediately so the click feels instant
    // instead of waiting on the DELETE + full document-list reload. Soft-delete
    // is idempotent and almost always succeeds; on the rare failure we restore
    // the row.
    const previousDocs = this.uploadedDocuments();
    this.uploadedDocuments.update((docs) => docs.filter((doc) => doc.documentId !== documentId));
    // Drop from the polling set too so the row's spinner indicator doesn't
    // briefly reappear on the next poll tick before the GET 404s.
    this.pollingDocuments.update((set) => {
      const newSet = new Set(set);
      newSet.delete(documentId);
      return newSet;
    });

    try {
      await this.documentService.deleteDocument(recordId, documentId);
      // The backend cascades sync policies with their source — mirror that
      // locally so a covering policy's control disappears with the row.
      const covering = this.syncPolicyFor(documentId);
      if (covering) {
        this.removePolicy(covering.policyId);
      }
    } catch (error) {
      this.uploadedDocuments.set(previousDocs);
      throw error;
    }
  }

  // ── Replace with a newer version ────────────────────────────────────────

  /**
   * Whether a row offers Replace: a settled device upload. Imported and web
   * documents are kept fresh by their source, and a device upload over one would
   * drop its sync link, so they never offer it.
   */
  canReplace(doc: Document): boolean {
    return (doc.status === 'complete' || doc.status === 'failed') && !doc.sourceConnectorId;
  }

  /** Open the replace picker for a document, limited to the original's file type. */
  startReplace(doc: Document): void {
    if (this.replaceDisabled()) {
      return;
    }
    this.replaceTarget = doc;
    const input = this.replaceInput()?.nativeElement;
    if (!input) {
      return;
    }
    // Set imperatively: a bound [accept] would not update before this synchronous click.
    input.accept = fileExtension(doc.filename);
    input.value = '';
    input.click();
  }

  async onReplaceFilePicked(event: Event): Promise<void> {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    input.value = '';
    const target = this.replaceTarget;
    this.replaceTarget = null;
    const recordId = this.id();
    if (!target || !file || !recordId) {
      return;
    }
    await this.replace.replace(target, file, this.replaceTransport(recordId), this.maxFileBytes());
  }

  private replaceTransport(recordId: string): DocumentReplaceTransport {
    return {
      requestUploadUrl: (file) =>
        this.documentService.requestUploadUrl(recordId, file, { suppressErrorToast: true }),
      uploadToS3: async (uploadUrl, file) => {
        this.currentUpload.set({ file, progress: 0, status: 'uploading' });
        try {
          await this.documentService.uploadToS3(uploadUrl, file, (progress) => {
            this.currentUpload.update((current) => (current ? { ...current, progress } : current));
          });
        } catch (error) {
          this.currentUpload.set({
            file,
            progress: this.currentUpload()?.progress || 0,
            status: 'error',
            error: error instanceof Error ? error.message : 'Upload failed',
          });
          throw error;
        }
        this.currentUpload.set({ file, progress: 100, status: 'complete' });
        setTimeout(() => {
          if (this.currentUpload()?.file === file) {
            this.currentUpload.set(null);
          }
        }, 2000);
      },
      reportUploadFailure: (documentId, message, details) =>
        this.documentService.reportUploadFailure(recordId, documentId, message, details),
      refresh: () => this.loadDocuments(),
      waitForTerminal: async (documentId) => {
        // Claim the poll first so the reload below doesn't start a second one,
        // and take it over from any poll a reload started during the upload:
        // that loop stops quietly and can no longer cancel this one.
        const token = Symbol(documentId);
        this.pollOwners.set(documentId, token);
        const owned = () => this.pollOwners.get(documentId) === token;
        this.pollingDocuments.update((set) => new Set(set).add(documentId));
        try {
          await this.loadDocuments();
          return await this.documentService.pollDocumentStatus(
            recordId,
            documentId,
            (document) => {
              this.uploadedDocuments.update((docs) =>
                docs.map((doc) => (doc.documentId === documentId ? document : doc)),
              );
            },
            REPLACE_POLL_LIMIT_MS,
            undefined,
            undefined,
            () => !owned() || !this.pollingDocuments().has(documentId),
          );
        } catch (error) {
          if (
            error instanceof DocumentUploadError &&
            ['POLL_TIMEOUT', 'POLL_CANCELLED', 'DOCUMENT_NOT_FOUND'].includes(error.code)
          ) {
            return null;
          }
          throw error;
        } finally {
          if (owned()) {
            this.pollOwners.delete(documentId);
            this.pollingDocuments.update((set) => {
              const next = new Set(set);
              next.delete(documentId);
              return next;
            });
          }
          await this.loadDocuments();
        }
      },
      deleteDocument: (documentId) => this.removeDocument(documentId),
    };
  }

  /**
   * Remove a web source: the crawl record, every page it added to the
   * knowledge base, and any sync policy covering it. Confirmed first — unlike
   * a single document this can take dozens of pages with it, so the dialog
   * names the count.
   */
  async removeWebSource(crawl: CrawlJob): Promise<void> {
    const recordId = this.id();
    if (!recordId) {
      return;
    }

    const pages = crawl.fetchedCount;
    const pageCount = `${pages} page${pages === 1 ? '' : 's'}`;
    const dialogRef = this.dialog.open<boolean, ConfirmationDialogData>(
      ConfirmationDialogComponent,
      {
        data: {
          title: 'Remove web source',
          message:
            `${crawl.rootUrl} and the ${pageCount} it added will be removed from ` +
            `this knowledge base, along with any sync schedule on it. ` +
            `This cannot be undone.`,
          confirmText: 'Remove',
          destructive: true,
        },
      },
    );
    if ((await firstValueFrom(dialogRef.closed)) !== true) {
      return;
    }

    // Optimistic, like deleteDocument: drop the source and its pages up front
    // so the click lands immediately, and restore both lists if the call fails
    // (a still-running crawl is refused with a 409).
    const previousCrawls = this.webCrawls();
    const previousDocuments = this.uploadedDocuments();
    const pageDocuments = previousDocuments.filter((doc) => this.isPageOf(doc, crawl));

    this.webCrawls.update((crawls) => crawls.filter((c) => c.crawlId !== crawl.crawlId));
    this.uploadedDocuments.update((docs) => docs.filter((doc) => !this.isPageOf(doc, crawl)));
    // Stop polling any page still mid-processing, so its spinner can't
    // reappear on the next tick before the GET starts 404ing.
    this.pollingDocuments.update((set) => {
      const next = new Set(set);
      for (const doc of pageDocuments) {
        next.delete(doc.documentId);
      }
      return next;
    });

    try {
      await this.webSourceService.deleteCrawl(recordId, crawl.crawlId);
      // The backend cascades the sync policy with its source — mirror that
      // locally so the control disappears with the row.
      const covering = this.syncPolicyFor(crawl.crawlId);
      if (covering) {
        this.removePolicy(covering.policyId);
      }
      this.toast.success('Web source removed.');
    } catch (error) {
      this.webCrawls.set(previousCrawls);
      this.uploadedDocuments.set(previousDocuments);
      const message = error instanceof Error ? error.message : 'Failed to remove web source.';
      this.toast.error(message);
    }
  }

  /**
   * Whether a document is one of the pages a crawl produced. Mirrors the
   * backend's rule (a `web` document whose source URL sits under the crawl
   * root) so the optimistic removal matches what the server actually deletes.
   */
  private isPageOf(doc: Document, crawl: CrawlJob): boolean {
    return (
      doc.sourceConnectorId === 'web' && !!doc.sourceFileId?.startsWith(crawl.rootUrl)
    );
  }

  // ── KB sync policy actions ──────────────────────────────────────────────

  /** True while the reconnect consent popup is open (guards the abort effect). */
  private reconnectAwaiting = false;
  /** Source ref whose row is busy because of an in-flight reconnect. */
  private reconnectSourceRef: string | null = null;

  /**
   * Load sync policies + the crawl catalog for owners/editors. Best-effort: the
   * sync surface is secondary to the document editor, so a failure logs and
   * leaves the controls at their previous state instead of blocking.
   */
  private async loadSyncData(): Promise<void> {
    const recordId = this.id();
    if (!recordId || !this.canManageSync()) {
      // Viewers (and create mode) never load crawls — release the gate so the
      // document list can reveal.
      this.isLoadingCrawls.set(false);
      return;
    }
    try {
      const [policies, crawls] = await Promise.allSettled([
        this.syncPolicyService.listPolicies(recordId),
        this.webSourceService.listCrawls(recordId),
      ]);
      if (policies.status === 'fulfilled') {
        this.syncPolicies.set(policies.value);
      } else {
        console.error('Error loading sync policies:', policies.reason);
      }
      if (crawls.status === 'fulfilled') {
        this.webCrawls.set(crawls.value);
      } else {
        console.error('Error loading web sources:', crawls.reason);
      }
    } finally {
      this.isLoadingCrawls.set(false);
    }
  }

  syncPolicyFor(sourceRef: string): SyncPolicy | null {
    return this.policiesBySourceRef().get(sourceRef) ?? null;
  }

  /**
   * The folder schedule that keeps a document in sync, if one does: the one the
   * server marked it with, or the one a folder import just scheduled for it.
   */
  folderPolicyFor(doc: Document): SyncPolicy | null {
    const policyId = doc.syncPolicyId ?? this.pendingFolderCover().get(doc.documentId);
    return policyId ? (this.folderPoliciesById().get(policyId) ?? null) : null;
  }

  folderLabel(policy: SyncPolicy): string {
    return policy.sourceName || 'Drive folder';
  }

  folderRunText(policy: SyncPolicy): string | null {
    return folderRunSummaryText(policy.lastRunSummary);
  }

  /** The file source behind a folder schedule, by name ("" when it is no longer offered). */
  folderConnectorName(policy: SyncPolicy): string {
    const providerId = folderConnectorId(policy.sourceRef);
    return this.fileSources().find((s) => s.providerId === providerId)?.displayName ?? '';
  }

  /**
   * "Keep in sync" on a folder import: schedule the folder (spec §11). Its first
   * run is due at once and adopts the copies the import just made, so the import
   * plus this policy is the same shape Save as project leaves. A folder already
   * on a schedule keeps the one it has. The import itself has already happened,
   * so a failure here is said on its own and never undoes it.
   */
  private async keepFolderInSync(recordId: string, result: FolderImportResult): Promise<void> {
    const folder = result.folderImport;
    const sourceRef = `${folder.connectorId}:${folder.folderId}`;
    let policy = this.syncPolicyFor(sourceRef);
    if (!policy) {
      try {
        policy = await this.syncPolicyService.createPolicy(recordId, {
          sourceType: 'drive_folder',
          sourceRef,
          interval: FOLDER_SYNC_DEFAULT_INTERVAL,
          sourceName: folder.folderPath || folder.folderName,
        });
        this.upsertPolicy(policy);
      } catch (error) {
        this.toastSyncError(error, `The files were imported, but ${folder.folderName} could not be kept in sync.`);
        void this.loadSyncData();
        return;
      }
    }
    const policyId = policy.policyId;
    if (result.documents.length > 0) {
      this.pendingFolderCover.update((map) => {
        const next = new Map(map);
        for (const doc of result.documents) next.set(doc.documentId, policyId);
        return next;
      });
    }
  }

  /**
   * Turning a folder's sync off deletes its schedule, and only another folder
   * import can make one again, so it asks first. The files stay.
   */
  async onFolderIntervalSelected(policy: SyncPolicy, selection: SyncIntervalSelection): Promise<void> {
    if (selection === 'manual') {
      await this.stopFolderSync(policy);
      return;
    }
    await this.onSyncIntervalSelected('drive_folder', policy.sourceRef, selection);
  }

  /** Remove a folder's schedule after confirming; its files stay as ordinary imports. */
  async stopFolderSync(policy: SyncPolicy): Promise<void> {
    const ref = this.dialog.open<boolean, ConfirmationDialogData>(ConfirmationDialogComponent, {
      data: {
        title: 'Stop syncing this folder?',
        message: `The files from “${this.folderLabel(policy)}” stay in this knowledge base, but changes in the folder will no longer reach it.`,
        confirmText: 'Stop syncing',
        cancelText: 'Keep syncing',
        destructive: true,
      },
    });
    if ((await firstValueFrom(ref.closed)) !== true) {
      // The control may already show "Don't auto-sync"; put the schedule back in view.
      this.syncPolicies.update((list) => [...list]);
      return;
    }
    await this.onSyncIntervalSelected('drive_folder', policy.sourceRef, 'manual');
    if (this.syncPolicyFor(policy.sourceRef)) {
      return;
    }
    this.pendingFolderCover.update((map) => new Map([...map].filter(([, id]) => id !== policy.policyId)));
    // The server unmarks the folder's files; re-read them so each offers its own schedule again.
    await this.loadDocuments();
  }

  isSyncBusy(sourceRef: string): boolean {
    return this.syncBusySourceRefs().has(sourceRef);
  }

  /**
   * A document is a syncable Drive-import source when it carries import
   * provenance from a real connector. Web pages carry the sentinel connector id
   * 'web' — those sync at the crawl level, not per page.
   */
  isDriveSyncable(doc: Document): boolean {
    return !!doc.sourceFileId && !!doc.sourceConnectorId && doc.sourceConnectorId !== 'web';
  }

  isCrawlSyncable(crawl: CrawlJob): boolean {
    return this.syncableCrawlStatuses.has(crawl.status);
  }

  /** Provider display name for a document's reconnect affordance. */
  reconnectLabelForDocument(doc: Document): string {
    const provider = this.fileSources().find((s) => s.providerId === doc.sourceConnectorId);
    return provider?.displayName ?? '';
  }

  async onSyncIntervalSelected(
    sourceType: SyncSourceType,
    sourceRef: string,
    selection: SyncIntervalSelection,
  ): Promise<void> {
    const recordId = this.id();
    if (!recordId) {
      return;
    }
    const existing = this.syncPolicyFor(sourceRef);
    this.setSyncBusy(sourceRef, true);
    try {
      if (selection === 'manual') {
        if (existing) {
          await this.syncPolicyService.deletePolicy(recordId, existing.policyId);
          this.removePolicy(existing.policyId);
        }
      } else if (existing) {
        this.upsertPolicy(
          await this.syncPolicyService.updatePolicy(recordId, existing.policyId, {
            interval: selection,
          }),
        );
      } else {
        this.upsertPolicy(
          await this.syncPolicyService.createPolicy(recordId, {
            sourceType,
            sourceRef,
            interval: selection,
          }),
        );
      }
    } catch (error) {
      this.toastSyncError(error, 'Could not update sync settings.');
      // A duplicate/not-found conflict means our local view is stale — converge.
      void this.loadSyncData();
    } finally {
      this.setSyncBusy(sourceRef, false);
    }
  }

  async onSyncPause(sourceRef: string): Promise<void> {
    await this.patchSyncState(sourceRef, 'paused_user');
  }

  async onSyncResume(sourceRef: string): Promise<void> {
    await this.patchSyncState(sourceRef, 'active');
  }

  private async patchSyncState(
    sourceRef: string,
    state: 'active' | 'paused_user',
  ): Promise<void> {
    const recordId = this.id();
    const existing = this.syncPolicyFor(sourceRef);
    if (!recordId || !existing) {
      return;
    }
    this.setSyncBusy(sourceRef, true);
    try {
      this.upsertPolicy(
        await this.syncPolicyService.updatePolicy(recordId, existing.policyId, { state }),
      );
    } catch (error) {
      this.toastSyncError(
        error,
        state === 'active' ? 'Could not resume sync.' : 'Could not pause sync.',
      );
      void this.loadSyncData();
    } finally {
      this.setSyncBusy(sourceRef, false);
    }
  }

  async onSyncRunNow(sourceRef: string): Promise<void> {
    const recordId = this.id();
    const existing = this.syncPolicyFor(sourceRef);
    if (!recordId || !existing) {
      return;
    }
    this.setSyncBusy(sourceRef, true);
    try {
      this.upsertPolicy(await this.syncPolicyService.runNow(recordId, existing.policyId));
      this.toast.success('Sync requested — it will run within about 15 minutes.');
    } catch (error) {
      // 429 (cooldown) and 409 (not active) both carry a user-appropriate
      // detail message from the server — surface it as-is.
      this.toastSyncError(error, 'Could not request a sync.');
    } finally {
      this.setSyncBusy(sourceRef, false);
    }
  }

  /**
   * "Reconnect <provider>" for a paused_reauth policy. Runs the same OAuth
   * consent popup as the connector buttons; the backend's consent-complete hook
   * flips the paused policies back to active, so on success we only refetch.
   * Reconnect is a Drive-source affair — web crawls fetch anonymously and can
   * never enter paused_reauth.
   */
  async onSyncReconnect(sourceRef: string): Promise<void> {
    const providerId =
      this.syncPolicyFor(sourceRef)?.sourceType === 'drive_folder'
        ? folderConnectorId(sourceRef)
        : this.uploadedDocuments().find((d) => d.documentId === sourceRef)?.sourceConnectorId;
    if (!providerId || providerId === 'web') {
      this.toast.error('This source cannot be reconnected from here.');
      return;
    }
    this.reconnectingProviderId.set(providerId);
    this.reconnectSourceRef = sourceRef;
    this.setSyncBusy(sourceRef, true);
    try {
      const result = await this.connectorsService.initiateConsent(providerId);
      if (result.connected) {
        // The vault thinks the token is fine (provider-side revocations are
        // invisible to it) — no consent popup will open, so the resume hook
        // won't fire. Refetch and tell the user what actually happened.
        this.finishReconnect();
        await this.loadSyncData();
        if (this.syncPolicyFor(sourceRef)?.state === 'paused_reauth') {
          this.toast.error(
            'The connection still needs to be re-authorized. Disconnect and reconnect it under Settings → Connectors, then sync will resume.',
          );
        } else {
          this.toast.success('Reconnected — sync will resume automatically.');
        }
        return;
      }
      if (!result.authorizationUrl) {
        this.finishReconnect();
        this.toast.error('Unexpected response from the server.');
        return;
      }
      void this.consentService.startUserConsent(providerId, result.authorizationUrl);
      this.reconnectAwaiting = true;
    } catch (error) {
      this.finishReconnect();
      const message =
        error instanceof Error ? error.message : 'Could not start the reconnect flow.';
      this.toast.error(message);
    }
  }

  /** Reset all reconnect bookkeeping (success, failure, or aborted popup). */
  private finishReconnect(): void {
    this.reconnectingProviderId.set(null);
    this.reconnectAwaiting = false;
    if (this.reconnectSourceRef) {
      this.setSyncBusy(this.reconnectSourceRef, false);
      this.reconnectSourceRef = null;
    }
  }

  private setSyncBusy(sourceRef: string, busy: boolean): void {
    this.syncBusySourceRefs.update((set) => {
      const next = new Set(set);
      if (busy) {
        next.add(sourceRef);
      } else {
        next.delete(sourceRef);
      }
      return next;
    });
  }

  private upsertPolicy(policy: SyncPolicy): void {
    this.syncPolicies.update((list) => {
      const exists = list.some((p) => p.policyId === policy.policyId);
      return exists
        ? list.map((p) => (p.policyId === policy.policyId ? policy : p))
        : [...list, policy];
    });
  }

  private removePolicy(policyId: string): void {
    this.syncPolicies.update((list) => list.filter((p) => p.policyId !== policyId));
  }

  private toastSyncError(error: unknown, fallback: string): void {
    const message = error instanceof Error && error.message ? error.message : fallback;
    this.toast.error(message);
  }

  async startPollingDocument(documentId: string, recordId: string): Promise<void> {
    // Add to polling set
    const token = Symbol(documentId);
    this.pollOwners.set(documentId, token);
    // A replace taking over this document's poll stops this loop without a trace.
    const superseded = () => this.pollOwners.get(documentId) !== token;
    this.pollingDocuments.update((set) => new Set(set).add(documentId));

    try {
      await this.documentService.pollDocumentStatus(
        recordId,
        documentId,
        (document) => {
          // Update the document in the list
          this.uploadedDocuments.update((docs) =>
            docs.map((doc) => (doc.documentId === documentId ? document : doc)),
          );
        },
        undefined,
        undefined,
        undefined,
        // Deleting a row already drops it from this set, so this turns that into
        // real cancellation instead of a display-only flag. Before it, deleting a
        // document mid-upload left the loop asking about a row that no longer
        // existed until its 404 tolerance ran out — five "Not found" dialogs.
        () => superseded() || !this.pollingDocuments().has(documentId),
      );

      // Polling completed - reload full list to ensure consistency
      await this.loadDocuments();
    } catch (error) {
      if (superseded()) {
        // Taken over: the new owner keeps the row up to date.
        return;
      }
      // Handle document/record deletion gracefully
      if (
        error instanceof DocumentUploadError &&
        (error.code === 'DOCUMENT_NOT_FOUND' || error.code === 'POLL_CANCELLED')
      ) {
        // Cancelled or gone. Both are ordinary outcomes, not faults: the row has
        // already been removed from the list by whoever cancelled it, and a reload
        // here would race the optimistic delete and flash the row back.
        this.uploadedDocuments.update((docs) =>
          docs.filter((doc) => doc.documentId !== documentId),
        );
      } else {
        console.error('Error polling document status:', error);
        // Reload list anyway to get current state
        await this.loadDocuments();
      }
    } finally {
      // Remove from polling set, unless another poll now owns the document
      if (!superseded()) {
        this.pollOwners.delete(documentId);
        this.pollingDocuments.update((set) => {
          const newSet = new Set(set);
          newSet.delete(documentId);
          return newSet;
        });
      }
    }
  }

  // ── Folder imports ──────────────────────────────────────────────────────

  /** Put documents the server just created at the top of the list, once each. */
  private addDocuments(docs: Document[]): void {
    this.uploadedDocuments.update((current) => {
      const known = new Set(current.map((d) => d.documentId));
      return [...docs.filter((d) => !known.has(d.documentId)), ...current];
    });
  }

  /** Say what a folder import did, including what it passed over and why. */
  private announceFolderImport(r: {
    documents: Document[];
    alreadyImported: number;
    skippedType: number;
    truncated: boolean;
    folderName: string;
  }): void {
    const n = r.documents.length;
    const notes: string[] = [];
    if (r.alreadyImported) notes.push(`${r.alreadyImported} already here`);
    if (r.skippedType) notes.push(`${r.skippedType} of a type it can't read`);
    const tail = notes.length ? ` (${notes.join(', ')})` : '';
    if (n === 0) {
      this.toast.info(`Nothing new to import from ${r.folderName}${tail}.`);
      return;
    }
    const more = r.truncated ? ' The folder holds more; import it again to continue.' : '';
    this.toast.success(`Importing ${n} file${n === 1 ? '' : 's'} from ${r.folderName}${tail}.${more}`);
  }

  // ── Document list: search, filter and opening ───────────────────────────

  /** The row menu opens under its button, right edges aligned, so it stays inside the card. */
  readonly rowMenuPositions: ConnectedPosition[] = [
    { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 4 },
    { originX: 'end', originY: 'top', overlayX: 'end', overlayY: 'bottom', offsetY: -4 },
  ];

  /** Above this many documents the list gets a search box and filters. */
  readonly searchThreshold = 6;
  readonly documentQuery = signal('');
  readonly documentFilter = signal<DocumentSourceKind | 'attention' | 'all'>('all');

  private readonly connectorNames = computed(() => {
    const names = new Map<string, string>();
    for (const source of this.fileSources()) names.set(source.providerId, source.displayName);
    return names;
  });

  private readonly connectorIcons = computed(() => {
    const icons = new Map<string, string>();
    for (const source of this.fileSources()) if (source.iconData) icons.set(source.providerId, source.iconData);
    return icons;
  });

  /** The filter chips worth showing: only kinds the list actually holds. */
  readonly documentFilters = computed(() => {
    const docs = this.uploadedDocuments();
    const kinds = new Set(docs.map((d) => documentSourceKind(d)));
    const chips: { value: DocumentSourceKind | 'attention' | 'all'; label: string }[] = [{ value: 'all', label: 'All' }];
    if (kinds.has('upload')) chips.push({ value: 'upload', label: 'Uploaded' });
    if (kinds.has('connector')) {
      const names = new Set(
        docs
          .filter((d) => documentSourceKind(d) === 'connector')
          .map((d) => this.connectorNames().get(d.sourceConnectorId ?? '') ?? 'Connected'),
      );
      chips.push({ value: 'connector', label: names.size === 1 ? [...names][0] : 'Connected sources' });
    }
    if (kinds.has('web')) chips.push({ value: 'web', label: 'Web pages' });
    if (docs.some((d) => d.status === 'failed' || d.removedFromSource)) {
      chips.push({ value: 'attention', label: 'Needs attention' });
    }
    return chips.length > 2 ? chips : [];
  });

  readonly filteredDocuments = computed(() => {
    const q = this.documentQuery().trim().toLowerCase();
    const filter = this.documentFilter();
    return this.displayedDocuments().filter((doc) => {
      if (q && !doc.filename.toLowerCase().includes(q) && !(doc.sourceFileId ?? '').toLowerCase().includes(q)) {
        return false;
      }
      if (filter === 'all') return true;
      if (filter === 'attention') return doc.status === 'failed' || !!doc.removedFromSource;
      return documentSourceKind(doc) === filter;
    });
  });

  readonly isFilteringDocuments = computed(
    () => !!this.documentQuery().trim() || this.documentFilter() !== 'all',
  );

  onDocumentQuery(event: Event): void {
    this.documentQuery.set((event.target as HTMLInputElement).value);
  }

  clearDocumentFilters(): void {
    this.documentQuery.set('');
    this.documentFilter.set('all');
  }

  /** What "Open" does for a row. See `documentOpenAction`. */
  openAction(doc: Document) {
    return documentOpenAction(doc, this.connectorNames().get(doc.sourceConnectorId ?? ''));
  }

  sourceIcon(doc: Document): string | null {
    return documentSourceKind(doc) === 'connector'
      ? (this.connectorIcons().get(doc.sourceConnectorId ?? '') ?? null)
      : null;
  }

  sourceKind(doc: Document): DocumentSourceKind {
    return documentSourceKind(doc);
  }

  /** The row's primary action for a document that is not a link out. */
  async openDocument(doc: Document): Promise<void> {
    const action = this.openAction(doc);
    if (action.kind === 'view') {
      const recordId = this.id();
      if (!recordId) return;
      this.dialog.open<void, DocumentViewerDialogData>(DocumentViewerDialogComponent, {
        data: { target: recordId, documentId: doc.documentId, filename: doc.filename, format: action.format },
      });
      return;
    }
    if (action.kind === 'file') {
      await this.downloadDocument(doc.documentId);
    }
  }

  /** The card's folded line: what the knowledge base holds, and anything to act on. */
  readonly cardSummary = computed(() => {
    const docs = this.uploadedDocuments();
    const crawls = this.webCrawls().length;
    if (this.isLoadingKnowledge()) return 'Loading…';
    if (!docs.length && !crawls && !this.currentUpload()) {
      return 'No documents. Add files, web pages or a folder for this agent to answer from.';
    }
    const parts = [`${docs.length} ${docs.length === 1 ? 'document' : 'documents'}`];
    if (crawls) parts.push(`${crawls} ${crawls === 1 ? 'web source' : 'web sources'}`);
    const folders = this.folderPolicies().length;
    if (folders) parts.push(`${folders} synced ${folders === 1 ? 'folder' : 'folders'}`);
    const processing = docs.filter((d) => PROCESSING_STATUSES.includes(d.status)).length;
    if (processing) parts.push(`${processing} processing`);
    const failed = docs.filter((d) => d.status === 'failed').length;
    if (failed) parts.push(`${failed} failed`);
    return parts.join(' · ');
  });

  formatBytes(bytes: number): string {
    if (bytes === 0) return '0 B';
    const k = 1024;
    const sizes = ['B', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return `${parseFloat((bytes / Math.pow(k, i)).toFixed(1))} ${sizes[i]}`;
  }
}
