import { Component, ChangeDetectionStrategy, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  heroDocument,
  heroDocumentText,
  heroTableCells,
  heroCodeBracket,
  heroPhoto,
  heroPresentationChartBar,
  heroArrowTopRightOnSquare,
  heroEye,
} from '@ng-icons/heroicons/outline';
import { MarkdownComponent } from 'ngx-markdown';
import {
  AttachmentLimitsService,
  AttachmentSearchStatusService,
  formatBytes,
  FileUploadService,
  isReferenceDocument,
  largeDocumentChip,
  LARGE_DOCUMENT_CHIP_COPY,
  type LargeDocumentChip,
} from '../../../../../services/file-upload';
import { FEATURES } from '../../../../../services/features';
import { FileAttachmentData } from '../../../../services/models/message.model';
import { FilePreviewStateService } from '../../../../services/file-preview/file-preview-state.service';
import { isPreviewableFilename } from '../../../../services/file-preview/file-preview.model';
import { MarkdownPreviewModalComponent } from './markdown-preview-modal.component';

interface FileTypeStyle {
  icon: string;
  label: string;
  /** Accent color used for the type chip and the icon */
  accent_text: string;
  /** Header strip background tint (subtle) */
  header_bg: string;
}

export const DEFAULT_STYLE: FileTypeStyle = {
  icon: 'heroDocument',
  label: 'FILE',
  accent_text: 'text-gray-600 dark:text-gray-300',
  header_bg: 'bg-gray-50 dark:bg-gray-700/50',
};

export const FILE_TYPE_STYLES: Record<string, FileTypeStyle> = {
  'application/pdf': {
    icon: 'heroDocument',
    label: 'PDF',
    accent_text: 'text-filetype-pdf-700 dark:text-filetype-pdf-300',
    header_bg: 'bg-filetype-pdf-50 dark:bg-filetype-pdf-950/40',
  },
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': {
    icon: 'heroDocumentText',
    label: 'DOCX',
    accent_text: 'text-filetype-doc-700 dark:text-filetype-doc-300',
    header_bg: 'bg-filetype-doc-50 dark:bg-filetype-doc-950/40',
  },
  'text/plain': {
    icon: 'heroDocumentText',
    label: 'TXT',
    accent_text: 'text-gray-600 dark:text-gray-300',
    header_bg: 'bg-gray-50 dark:bg-gray-700/50',
  },
  'text/html': {
    icon: 'heroCodeBracket',
    label: 'HTML',
    accent_text: 'text-filetype-code-700 dark:text-filetype-code-300',
    header_bg: 'bg-filetype-code-50 dark:bg-filetype-code-950/40',
  },
  'text/csv': {
    icon: 'heroTableCells',
    label: 'CSV',
    accent_text: 'text-filetype-sheet-700 dark:text-filetype-sheet-300',
    header_bg: 'bg-filetype-sheet-50 dark:bg-filetype-sheet-950/40',
  },
  'application/vnd.ms-excel': {
    icon: 'heroTableCells',
    label: 'XLS',
    accent_text: 'text-filetype-sheet-700 dark:text-filetype-sheet-300',
    header_bg: 'bg-filetype-sheet-50 dark:bg-filetype-sheet-950/40',
  },
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': {
    icon: 'heroTableCells',
    label: 'XLSX',
    accent_text: 'text-filetype-sheet-700 dark:text-filetype-sheet-300',
    header_bg: 'bg-filetype-sheet-50 dark:bg-filetype-sheet-950/40',
  },
  // filetype-presentation is PowerPoint's orange brand association, which makes
  // the chip readable at a glance. It shares its hue with filetype-code (HTML)
  // under a separate token name, but the label text disambiguates and the two
  // rarely appear in the same conversation.
  'application/vnd.openxmlformats-officedocument.presentationml.presentation': {
    icon: 'heroPresentationChartBar',
    label: 'PPTX',
    accent_text: 'text-filetype-presentation-700 dark:text-filetype-presentation-300',
    header_bg: 'bg-filetype-presentation-50 dark:bg-filetype-presentation-950/40',
  },
  'text/markdown': {
    icon: 'heroDocumentText',
    label: 'MD',
    accent_text: 'text-filetype-markdown-700 dark:text-filetype-markdown-300',
    header_bg: 'bg-filetype-markdown-50 dark:bg-filetype-markdown-950/40',
  },
  'image/png': {
    icon: 'heroPhoto',
    label: 'PNG',
    accent_text: 'text-filetype-image-700 dark:text-filetype-image-300',
    header_bg: 'bg-filetype-image-50 dark:bg-filetype-image-950/40',
  },
  'image/jpeg': {
    icon: 'heroPhoto',
    label: 'JPG',
    accent_text: 'text-filetype-image-700 dark:text-filetype-image-300',
    header_bg: 'bg-filetype-image-50 dark:bg-filetype-image-950/40',
  },
  'image/gif': {
    icon: 'heroPhoto',
    label: 'GIF',
    accent_text: 'text-filetype-image-700 dark:text-filetype-image-300',
    header_bg: 'bg-filetype-image-50 dark:bg-filetype-image-950/40',
  },
  'image/webp': {
    icon: 'heroPhoto',
    label: 'WEBP',
    accent_text: 'text-filetype-image-700 dark:text-filetype-image-300',
    header_bg: 'bg-filetype-image-50 dark:bg-filetype-image-950/40',
  },
  'image/avif': {
    icon: 'heroPhoto',
    label: 'AVIF',
    accent_text: 'text-filetype-image-700 dark:text-filetype-image-300',
    header_bg: 'bg-filetype-image-50 dark:bg-filetype-image-950/40',
  },
};

const TEXT_PREVIEW_MIMES = new Set(['text/plain', 'text/markdown', 'text/csv', 'text/html']);

/** MIME types where the backend can produce a real first-page thumbnail. */
const THUMBNAIL_PREVIEW_MIMES = new Set(['application/pdf']);

/** Skeleton "lines of text" widths (percent), tuned to look like a paragraph. */
const SKELETON_LINE_WIDTHS = [92, 78, 88, 64, 95, 70, 84, 58];

const PRESENTATION_MIME =
  'application/vnd.openxmlformats-officedocument.presentationml.presentation';

/** Bullet-row widths (percent) inside the mock slide. */
const SLIDE_BULLET_WIDTHS = [78, 92, 60];

/**
 * Document-style preview card for a non-image file attachment.
 *
 * Renders an iMessage-inspired "paper" mockup: a tinted header strip with the
 * type chip and accent icon, a white page area showing either a real text
 * excerpt (for txt/md/csv/html) or skeleton lines (for binary docs), a
 * folded top-right corner detail, and a footer with filename + size.
 *
 * Clicking previews the file where we can render one — Markdown in a modal,
 * `.docx` / `.pptx` in the docked pane — and otherwise opens it in a new tab
 * via a short-lived presigned URL.
 */
@Component({
  selector: 'app-file-attachment-badge',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NgIcon, MarkdownComponent, MarkdownPreviewModalComponent],
  providers: [
    provideIcons({
      heroDocument,
      heroDocumentText,
      heroTableCells,
      heroCodeBracket,
      heroPhoto,
      heroPresentationChartBar,
      heroArrowTopRightOnSquare,
      heroEye,
    }),
  ],
  host: { class: 'contents' },
  styles: `
    .corner-fold {
      width: 18px;
      height: 18px;
      background: linear-gradient(225deg, var(--corner-bg, #f3f4f6) 50%, transparent 50%);
      box-shadow: -1px 1px 1px rgb(0 0 0 / 0.05);
    }
    :host-context(.dark) .corner-fold {
      --corner-bg: #374151;
    }

    /* Compact markdown styling for the small in-card preview. The card body
       is only ~128px tall so we shrink everything aggressively and strip the
       margins that the global .message-block prose styles add. */
    .md-card-preview {
      font-size: 9px;
      line-height: 1.45;
      color: rgb(55 65 81);
    }
    :host-context(.dark) .md-card-preview {
      color: rgb(209 213 219);
    }
    .md-card-preview :is(h1, h2, h3, h4, h5, h6) {
      font-weight: 700;
      line-height: 1.25;
      margin: 0 0 2px;
      color: rgb(17 24 39);
    }
    :host-context(.dark) .md-card-preview :is(h1, h2, h3, h4, h5, h6) {
      color: rgb(243 244 246);
    }
    .md-card-preview h1 { font-size: 12px; }
    .md-card-preview h2 { font-size: 11px; }
    .md-card-preview h3,
    .md-card-preview h4,
    .md-card-preview h5,
    .md-card-preview h6 { font-size: 10px; }
    .md-card-preview p { margin: 0 0 4px; }
    .md-card-preview ul,
    .md-card-preview ol {
      margin: 0 0 4px;
      padding-left: 14px;
    }
    .md-card-preview li { margin: 0 0 1px; }
    .md-card-preview code {
      font-size: 8.5px;
      background: rgb(243 244 246);
      padding: 0 2px;
      border-radius: 2px;
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    }
    .md-card-preview pre {
      font-size: 8.5px;
      background: rgb(243 244 246);
      padding: 4px;
      border-radius: 4px;
      overflow: hidden;
      margin: 0 0 4px;
    }
    :host-context(.dark) .md-card-preview code,
    :host-context(.dark) .md-card-preview pre {
      background: rgb(31 41 55);
    }
    .md-card-preview a {
      color: rgb(99 102 241);
      text-decoration: underline;
    }
    .md-card-preview strong { font-weight: 600; }
    .md-card-preview blockquote {
      border-left: 2px solid rgb(209 213 219);
      padding-left: 6px;
      margin: 0 0 4px;
      color: rgb(107 114 128);
    }
  `,
  template: `
    <button
      type="button"
      (click)="openFile()"
      class="group flex w-60 shrink-0 flex-col overflow-hidden rounded-xl border border-gray-200 bg-white text-left shadow-sm transition-all hover:-translate-y-0.5 hover:shadow-md focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:border-gray-700 dark:bg-gray-800"
      [attr.aria-label]="actionLabel() + ' ' + attachment().filename"
    >
      <!-- Header strip -->
      <div
        class="flex items-center justify-between border-b border-gray-200 px-3 py-2 dark:border-gray-700"
        [class]="style().header_bg"
      >
        <!-- The accent colour goes on this wrapper, not on the two children.
             A text-<colour> utility placed directly on an <ng-icon> does not
             paint it -- the component's own host rule outranks a plain class,
             so the chip icon rendered black in both themes while the label
             beside it, carrying the identical class, came out correctly.
             ng-icon *does* inherit, so colouring the parent reaches both. -->
        <div class="flex items-center gap-2" [class]="style().accent_text">
          <ng-icon [name]="style().icon" class="size-4" aria-hidden="true" />
          <span class="text-[10px] font-bold tracking-wider">
            {{ style().label }}
          </span>
        </div>
        <!-- The affordance has to be legible at rest, not on hover. A card
             that only reveals what it does when the pointer is over it says
             nothing to someone reading the thread, and nothing at all on a
             touch screen. For anything the pane can render we therefore
             spell it out — eye + "Preview", the same pairing the generated
             file's download card uses, so the two read as one feature, and
             it takes the file type's own accent so the strip reads as one
             unit. Deliberately the same colour and weight as the type chip
             rather than a dimmed version: the accent already measures
             3.37:1 on its own light-mode tint, so anything held further back
             would be worse than a label that is itself under AA.
             Everything else keeps the quieter hover hint, because "opens in
             a new tab" is a weaker promise not worth the ink. -->
        @if (isPanePreviewable()) {
          <span
            class="flex items-center gap-1 text-[10px] font-bold tracking-wider"
            [class]="style().accent_text"
          >
            <ng-icon name="heroEye" class="size-3.5" aria-hidden="true" />
            PREVIEW
          </span>
        } @else {
          <ng-icon
            name="heroArrowTopRightOnSquare"
            class="size-4 text-gray-400 opacity-0 transition-opacity group-hover:opacity-100"
            aria-hidden="true"
          />
        }
      </div>

      <!-- Paper page area -->
      <div class="relative h-32 overflow-hidden bg-white dark:bg-gray-900/40">
        <!-- Folded corner. Suppressed for decks: the fold reads as a sheet of
             paper, which fights the stacked-slides metaphor below. -->
        @if (!isPresentation()) {
          <div
            class="corner-fold absolute right-0 top-0"
            aria-hidden="true"
          ></div>
        }

        @if (isPresentation()) {
          <!-- Mock slide deck: two offset slides behind a 16:9 front slide
               carrying a title bar and bullet rows. Signals "presentation"
               at a glance, where the generic paragraph skeleton read as prose.
               Purely decorative — the real slide text needs a server-side
               unzip of ppt/slides/slide1.xml, which is not wired up. -->
          <div class="flex h-full items-center justify-center" aria-hidden="true">
            <div class="relative aspect-video h-[86px]">
              <div
                class="absolute -right-2 -top-2 size-full rounded-md border border-gray-200 bg-gray-100 dark:border-gray-700 dark:bg-gray-800"
              ></div>
              <div
                class="absolute -right-1 -top-1 size-full rounded-md border border-gray-200 bg-gray-50 dark:border-gray-700 dark:bg-gray-800/80"
              ></div>
              <div
                class="relative flex size-full flex-col rounded-md border border-gray-200 bg-white p-2.5 shadow-sm dark:border-gray-600 dark:bg-gray-800"
              >
                <div class="h-1.5 w-3/5 rounded-full bg-filetype-presentation-600/80"></div>
                <div class="mt-1.5 h-px w-2/5 bg-filetype-presentation-300 dark:bg-filetype-presentation-900"></div>
                <div class="mt-2 space-y-1.5">
                  @for (width of slideBulletWidths; track $index) {
                    <div class="flex items-center gap-1.5">
                      <div class="size-1 shrink-0 rounded-full bg-filetype-presentation-400/70"></div>
                      <div
                        class="h-1 rounded-full bg-gray-200 dark:bg-gray-600"
                        [style.width.%]="width"
                      ></div>
                    </div>
                  }
                </div>
              </div>
            </div>
          </div>
        } @else if (thumbnailUrl(); as url) {
          <img
            [src]="url"
            [alt]="'First page of ' + attachment().filename"
            class="size-full object-cover object-top"
            loading="lazy"
            decoding="async"
            (load)="onThumbnailLoaded()"
            (error)="onThumbnailError()"
          />
        } @else if (snippetState() === 'ready' && hasSnippet()) {
          @if (isMarkdown()) {
            <div class="md-card-preview h-full overflow-hidden px-3 py-2">
              <markdown [data]="truncatedSnippet()" />
            </div>
          } @else {
            <pre
              class="m-0 max-h-full overflow-hidden whitespace-pre-wrap break-words px-3 py-2 font-mono text-[9px] leading-snug text-gray-700 dark:text-gray-300"
            >{{ truncatedSnippet() }}</pre>
          }
        } @else {
          <div class="space-y-1.5 px-3 py-2.5" aria-hidden="true">
            @for (width of skeletonWidths; track $index) {
              <div
                class="h-1.5 rounded-full bg-gray-200 dark:bg-gray-700"
                [style.width.%]="width"
              ></div>
            }
          </div>
        }

        <!-- Bottom fade for long text. Suppressed when a thumbnail is shown
             so the rendered page edge stays crisp, and for decks, where the
             slide is fully visible and a fade would just dim its lower edge. -->
        @if (!thumbnailUrl() && !isPresentation()) {
          <div
            class="pointer-events-none absolute inset-x-0 bottom-0 h-6 bg-gradient-to-t from-white to-transparent dark:from-gray-900/40"
            aria-hidden="true"
          ></div>
        }
      </div>

      <!-- Footer -->
      <div class="min-w-0 border-t border-gray-100 px-3 py-2 dark:border-gray-700/60">
        <p class="truncate text-sm font-medium text-gray-900 dark:text-white">
          {{ attachment().filename }}
        </p>
        <p class="text-xs text-gray-500 dark:text-gray-400">
          {{ formattedSize() }}
        </p>
        <!-- A large document is attached by reference: the model reads the
             parts it needs through document_read, not the whole file. Shown
             while it is being prepared and after; the SPA classifies on size
             alone, the same thresholds the backend's is_reference_document
             uses. With the attachments KB it follows the search index:
             indexing, then searchable. -->
        @if (isReference()) {
          <p
            class="mt-1 inline-flex items-center rounded-full bg-gray-100 px-2 py-0.5 text-[11px] font-medium text-gray-700 dark:bg-gray-700 dark:text-gray-200"
            data-testid="reference-chip"
            [attr.data-chip]="chip()"
          >
            {{ chipCopy().full }}
          </p>
        }
      </div>
    </button>

    @if (markdownModalOpen()) {
      <app-markdown-preview-modal
        [uploadId]="attachment().uploadId"
        [filename]="attachment().filename"
        (close)="markdownModalOpen.set(false)"
      />
    }
  `,
})
export class FileAttachmentBadgeComponent {
  readonly attachment = input.required<FileAttachmentData>();

  private readonly fileUploadService = inject(FileUploadService);
  private readonly attachmentLimits = inject(AttachmentLimitsService);
  private readonly filePreview = inject(FilePreviewStateService);
  /** Present only while the deployment has the attachments KB. */
  private readonly searchStatus = inject(FEATURES).attachmentKb ? inject(AttachmentSearchStatusService) : null;

  protected readonly skeletonWidths = SKELETON_LINE_WIDTHS;
  protected readonly slideBulletWidths = SLIDE_BULLET_WIDTHS;

  protected readonly snippetState = signal<'idle' | 'loading' | 'ready' | 'error'>('idle');
  private readonly snippet = signal<string>('');
  protected readonly markdownModalOpen = signal(false);

  /** Presigned URL for a real first-page thumbnail (PDFs today). null on
      unsupported types or render failure — caller falls back to skeleton. */
  protected readonly thumbnailUrl = signal<string | null>(null);

  /** True while a re-minted thumbnail URL is unproven; see `onThumbnailError`. */
  private readonly thumbnailReminted = signal(false);

  protected readonly formattedSize = computed(() => formatBytes(this.attachment().sizeBytes));

  protected readonly style = computed<FileTypeStyle>(
    () => FILE_TYPE_STYLES[this.attachment().mimeType] ?? DEFAULT_STYLE,
  );

  protected readonly hasSnippet = computed(() => this.snippet().trim().length > 0);

  protected readonly isReference = computed(() =>
    isReferenceDocument(this.attachment().mimeType, this.attachment().sizeBytes, this.attachmentLimits.limits()),
  );

  /** What the large-document chip says: read on demand, indexing, or searchable. */
  protected readonly chip = computed<LargeDocumentChip>(() =>
    this.searchStatus ? largeDocumentChip(this.searchStatus.statusFor(this.attachment().uploadId)) : 'read-on-demand',
  );

  protected readonly chipCopy = computed(() => LARGE_DOCUMENT_CHIP_COPY[this.chip()]);

  protected readonly isMarkdown = computed(() => this.attachment().mimeType === 'text/markdown');

  protected readonly isPresentation = computed(
    () => this.attachment().mimeType === PRESENTATION_MIME,
  );

  /** Whether clicking opens the docked preview pane rather than a new tab.
   *  Keyed off the filename, the same gate the generated-file download card
   *  uses, so the two surfaces can never disagree about what is previewable. */
  protected readonly isPanePreviewable = computed(() =>
    isPreviewableFilename(this.attachment().filename),
  );

  /** What the click will do, for the button's accessible name. */
  protected readonly actionLabel = computed(() =>
    this.isPanePreviewable() || this.isMarkdown() ? 'Preview' : 'Open',
  );

  /** Cap chars so very long unbroken lines don't blow out the card. */
  protected readonly truncatedSnippet = computed(() => {
    const raw = this.snippet();
    return raw.length > 600 ? raw.slice(0, 600) : raw;
  });

  constructor() {
    // A large document follows its search index (one poll per upload, shared
    // with the composer card).
    effect(() => {
      const service = this.searchStatus;
      if (!service || !this.isReference()) return;
      const id = this.attachment().uploadId;
      untracked(() => service.track(id));
    });
    effect(() => {
      const att = this.attachment();
      if (TEXT_PREVIEW_MIMES.has(att.mimeType)) {
        this.loadSnippet(att.uploadId);
      }
      if (THUMBNAIL_PREVIEW_MIMES.has(att.mimeType)) {
        this.loadThumbnail(att.uploadId);
      }
    });
  }

  private async loadSnippet(uploadId: string): Promise<void> {
    this.snippetState.set('loading');
    try {
      const response = await this.fileUploadService.getTextSnippet(uploadId);
      this.snippet.set(response.snippet);
      this.snippetState.set('ready');
    } catch {
      this.snippetState.set('error');
    }
  }

  private async loadThumbnail(uploadId: string): Promise<void> {
    const result = await this.fileUploadService.getThumbnailWhenRendered(uploadId);
    this.thumbnailUrl.set(result.status === 'ready' ? result.response.url : null);
  }

  /**
   * The thumbnail failed to load. Its presigned URL only lives ~10 minutes and
   * the `<img>` is lazy, so a card scrolled back into view later in a long
   * conversation asks S3 with a dead signature. Re-mint once, then fall back
   * to the skeleton rather than leaving a broken image in the card.
   */
  protected onThumbnailError(): void {
    if (this.thumbnailReminted()) {
      this.thumbnailUrl.set(null);
      return;
    }
    this.thumbnailReminted.set(true);
    this.thumbnailUrl.set(null);
    void this.loadThumbnail(this.attachment().uploadId);
  }

  /** A URL that rendered is proven good, so it earns a fresh retry budget. */
  protected onThumbnailLoaded(): void {
    this.thumbnailReminted.set(false);
  }

  protected async openFile(): Promise<void> {
    if (this.isMarkdown()) {
      this.markdownModalOpen.set(true);
      return;
    }
    // An uploaded .docx/.pptx gets the same docked pane as a generated one.
    // Falling through to the presigned URL would just hand the browser an
    // OOXML file it cannot render, which downloads it instead of showing it.
    if (this.isPanePreviewable()) {
      const att = this.attachment();
      this.filePreview.open({ uploadId: att.uploadId, filename: att.filename });
      return;
    }
    try {
      const response = await this.fileUploadService.getPreviewUrl(this.attachment().uploadId);
      window.open(response.url, '_blank', 'noopener,noreferrer');
    } catch {
      // Silent failure — the broken link state is rare and the message stream
      // surfaces backend errors separately.
    }
  }
}
