import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AttachSelection } from '../assistants/components/file-source-browser-dialog.component';
import { FileSourceService } from '../assistants/services/file-source.service';
import { AttachmentLimitsService, FileUploadService, PendingUpload } from '../services/file-upload';
import { ToastService } from '../services/toast/toast.service';
import { TaskFiles } from './task-files';

const file = (name: string) => new File(['x'], name, { type: 'application/pdf' });
const DRIVE = {
  connector: { providerId: 'drive', displayName: 'Drive' },
  files: [{ fileId: 'd1', name: 'notes.docx' }],
} as unknown as AttachSelection;
const settle = () => new Promise(resolve => setTimeout(resolve, 0));

describe('TaskFiles', () => {
  const pending = signal<PendingUpload[]>([]);
  const uploadFile = vi.fn();
  const attachToConversation = vi.fn();
  const deleteFile = vi.fn();
  const toast = { error: vi.fn(), warning: vi.fn() };
  let files: TaskFiles;

  beforeEach(() => {
    vi.clearAllMocks();
    pending.set([]);
    uploadFile.mockImplementation(async (_session: string, added: File, composer: string) => {
      const upload = { file: added, uploadId: added.name, status: 'ready', progress: 100, composer } as const;
      pending.update(list => [...list, upload]);
    });
    attachToConversation.mockResolvedValue({ uploadId: 'from-drive', filename: 'notes.docx' });
    deleteFile.mockResolvedValue(undefined);
    TestBed.configureTestingModule({
      providers: [
        {
          provide: FileUploadService,
          useValue: {
            pendingUploadsList: pending,
            presigningFor: () => 0,
            uploadFile,
            deleteFile,
            clearPendingUpload: (id: string) => pending.update(list => list.filter(held => held.uploadId !== id)),
          },
        },
        { provide: FileSourceService, useValue: { attachToConversation } },
        { provide: AttachmentLimitsService, useValue: { filesPerMessage: () => 3 } },
        { provide: ToastService, useValue: toast },
      ],
    });
    files = TestBed.runInInjectionContext(() => new TaskFiles('task-new-'));
  });

  it('puts every file in the one conversation the task will run in, and the next task in another', async () => {
    await files.add([file('a.pdf'), file('b.pdf')]);
    files.importFiles(DRIVE);
    await settle();
    const session = uploadFile.mock.calls[0][0];
    expect(session).toMatch(/^headless-[0-9a-f]{16}$/);
    expect(uploadFile.mock.calls[1][0]).toBe(session);
    expect(attachToConversation).toHaveBeenCalledWith(session, 'drive', 'd1');
    expect([...files.fileIds()].sort()).toEqual(['a.pdf', 'b.pdf', 'from-drive']);

    files.clear();
    expect(files.fileIds()).toEqual([]);
    await files.add([file('c.pdf')]);
    expect(uploadFile.mock.calls[2][0]).not.toBe(session);
  });

  it("leaves another composer's files alone", async () => {
    pending.set([{ file: file('chat.pdf'), uploadId: 'chat', status: 'ready', progress: 100 }]);
    await files.add([file('a.pdf')]);
    expect(files.fileIds()).toEqual(['a.pdf']);
    files.clear();
    expect(pending().map(upload => upload.uploadId)).toEqual(['chat']);
  });

  it('refuses more than a message can carry', async () => {
    await files.add([file('a.pdf'), file('b.pdf')]);
    await files.add([file('c.pdf'), file('d.pdf')]);
    expect(uploadFile).toHaveBeenCalledTimes(2);
    expect(toast.warning).toHaveBeenCalledWith('File Limit', 'A task can take 3 files. You can add 1 more.');
  });

  it('waits for a file on its way, and deletes one taken off meanwhile', async () => {
    let arrive: (value: unknown) => void = () => undefined;
    attachToConversation.mockReturnValue(new Promise(resolve => (arrive = resolve)));
    files.importFiles(DRIVE);
    expect(files.busy()).toBe(true);
    files.remove(files.importing()[0].uploadId);
    expect(files.busy()).toBe(false);
    arrive({ uploadId: 'late' });
    await settle();
    expect(files.fileIds()).toEqual([]);
    expect(deleteFile).toHaveBeenCalledWith('late');
  });

  it('keeps a failed import on screen and tries it again', async () => {
    attachToConversation.mockRejectedValueOnce(new Error('No access'));
    files.importFiles(DRIVE);
    await settle();
    expect(files.importing()[0]).toMatchObject({ status: 'error', error: 'No access' });
    expect(files.busy()).toBe(false);
    files.retry(files.importing()[0]);
    await settle();
    expect(files.importing()).toEqual([]);
    expect(files.fileIds()).toEqual(['from-drive']);
  });
});
