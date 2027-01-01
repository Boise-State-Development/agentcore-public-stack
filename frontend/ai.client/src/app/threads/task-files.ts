import { DestroyRef, computed, inject, signal } from '@angular/core';
import { v4 as uuidv4 } from 'uuid';
import { AttachSelection } from '../assistants/components/file-source-browser-dialog.component';
import { FileSourceConnector, ImportFileRef } from '../assistants/models/file-source.model';
import { FileSourceService } from '../assistants/services/file-source.service';
import {
  AttachmentLimitsService,
  FileMetadata,
  FileUploadService,
  PendingUpload,
  isPermanentUploadRefusal,
} from '../services/file-upload';
import { ToastService } from '../services/toast/toast.service';

/** The id a task's conversation has; app-api mints the same shape (`_TASK_SESSION_RE`). */
function newTaskSessionId(): string {
  return `headless-${uuidv4().replaceAll('-', '').slice(0, 16)}`;
}

/**
 * The files for one task that hasn't started (chief-of-staff-thread.md §9.12). Made in an injection
 * context by whoever starts the task, so they outlive the field they are shown on.
 *
 * They are uploaded straight to the conversation the task will run in, whose id is made here with
 * the first one. app-api starts the task there, so its tools find them as that conversation's own
 * and nothing is copied. `clear()` after a start, so the next task gets a conversation of its own.
 */
export class TaskFiles {
  private readonly service = inject(FileUploadService);
  private readonly sources = inject(FileSourceService);
  private readonly limits = inject(AttachmentLimitsService);
  private readonly toast = inject(ToastService);

  private sessionId: string | null = null;
  private readonly requests = new Map<string, { connector: FileSourceConnector; file: ImportFileRef }>();

  readonly uploads = computed(() =>
    this.service.pendingUploadsList().filter(upload => upload.composer === this.composer),
  );
  readonly imported = signal<FileMetadata[]>([]);
  readonly importing = signal<PendingUpload[]>([]);
  readonly hasCards = computed(() => this.uploads().length + this.imported().length + this.importing().length > 0);
  /** Every file here or on its way. */
  private readonly count = computed(
    () =>
      this.uploads().length +
      this.imported().length +
      this.importing().length +
      this.service.presigningFor(this.composer),
  );
  readonly remaining = computed(() => Math.max(0, this.limits.filesPerMessage() - this.count()));

  /** The files to start the task with. */
  readonly fileIds = computed(() => [
    ...this.imported().map(file => file.uploadId),
    ...this.uploads().flatMap(upload => (upload.status === 'ready' ? [upload.uploadId] : [])),
  ]);
  /** A file is still on its way, so the task can't start yet. */
  readonly busy = computed(
    () =>
      this.service.presigningFor(this.composer) > 0 ||
      [...this.uploads(), ...this.importing()].some(
        upload => upload.status === 'uploading' || upload.status === 'completing',
      ),
  );

  /** `composer` keeps these uploads apart from every other composer's (`PendingUpload.composer`). */
  constructor(readonly composer: string) {
    inject(DestroyRef).onDestroy(() => this.clear());
  }

  /** Let go of every file: the task has them now, or was given up. */
  clear(): void {
    for (const upload of this.uploads()) this.service.clearPendingUpload(upload.uploadId);
    this.requests.clear();
    this.imported.set([]);
    this.importing.set([]);
    this.sessionId = null;
  }

  remove(uploadId: string): void {
    this.requests.delete(uploadId);
    this.importing.update(list => list.filter(upload => upload.uploadId !== uploadId));
    this.imported.update(list => list.filter(file => file.uploadId !== uploadId));
    this.service.clearPendingUpload(uploadId);
  }

  retry(upload: PendingUpload): void {
    const request = this.requests.get(upload.uploadId);
    this.remove(upload.uploadId);
    if (request) void this.importOne(request.connector, request.file);
    else void this.add([upload.file]);
  }

  importFiles({ connector, files }: AttachSelection): void {
    if (!this.hasRoomFor(files.length)) return;
    for (const file of files) void this.importOne(connector, file);
  }

  async add(files: File[]): Promise<void> {
    if (!files.length || !this.hasRoomFor(files.length)) return;
    this.sessionId ??= newTaskSessionId();
    const sessionId = this.sessionId;
    await Promise.all(
      files.map(async file => {
        try {
          await this.service.uploadFile(sessionId, file, this.composer);
        } catch (error) {
          this.toast.error('Upload Failed', `${file.name}: ${error instanceof Error ? error.message : 'Try again.'}`);
        }
      }),
    );
  }

  private async importOne(connector: FileSourceConnector, file: ImportFileRef): Promise<void> {
    this.sessionId ??= newTaskSessionId();
    const uploadId = `source:${uuidv4()}`;
    const card: PendingUpload = {
      file: new File([], file.name),
      uploadId,
      status: 'uploading',
      progress: 0,
      statusLabel: `Adding from ${connector.displayName}…`,
    };
    this.requests.set(uploadId, { connector, file });
    this.importing.update(list => [...list, card]);
    try {
      const attached = await this.sources.attachToConversation(this.sessionId, connector.providerId, file.fileId);
      if (!this.requests.delete(uploadId)) {
        // Taken off while app-api was fetching it, which stored it anyway.
        void this.service.deleteFile(attached.uploadId).catch(() => undefined);
        return;
      }
      this.importing.update(list => list.filter(upload => upload.uploadId !== uploadId));
      this.imported.update(list => [...list, attached]);
    } catch (error) {
      const failed: PendingUpload = {
        ...card,
        status: 'error',
        error: error instanceof Error ? error.message : 'Could not add the file',
        permanent: isPermanentUploadRefusal(error),
      };
      this.importing.update(list => list.map(upload => (upload.uploadId === uploadId ? failed : upload)));
    }
  }

  private hasRoomFor(wanted: number): boolean {
    const remaining = this.remaining();
    if (wanted <= remaining) return true;
    this.toast.warning('File Limit', `A task can take ${this.limits.filesPerMessage()} files. You can add ${remaining} more.`);
    return false;
  }
}
