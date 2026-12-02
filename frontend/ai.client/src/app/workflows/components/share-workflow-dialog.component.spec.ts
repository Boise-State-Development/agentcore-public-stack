import { Dialog } from '@angular/cdk/dialog';
import { TestBed } from '@angular/core/testing';
import { of } from 'rxjs';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { expectNamedDialog, openInCdkDialog } from '../../../testing/cdk-dialog';
import { UserApiService } from '../../users/services/user-api.service';
import { WorkflowsApiService } from '../../services/workflows/workflows-api.service';
import { WorkflowShares } from '../../services/workflows/workflow.models';
import { ShareWorkflowDialogComponent, ShareWorkflowDialogData } from './share-workflow-dialog.component';

const REF = { skillId: 'SKL-1', name: 'proposal-review' };

function shares(overrides: Partial<WorkflowShares> = {}): WorkflowShares {
  return { ...REF, sharedWith: [{ email: 'pat@example.com', permission: 'viewer' }], canManage: true, ...overrides };
}

function data(overrides: Partial<ShareWorkflowDialogData> = {}): ShareWorkflowDialogData {
  return { ref: REF, title: 'Proposal review', permission: 'owner', agentNames: ['Generalist', 'Fiscal reader'], ...overrides };
}

describe('ShareWorkflowDialogComponent', () => {
  let api: {
    listShares: ReturnType<typeof vi.fn>;
    share: ReturnType<typeof vi.fn>;
    updateShare: ReturnType<typeof vi.fn>;
    unshare: ReturnType<typeof vi.fn>;
    messageFor: (err: unknown, fallback: string) => string;
  };

  beforeEach(() => {
    api = {
      listShares: vi.fn().mockResolvedValue(shares()),
      share: vi.fn(),
      updateShare: vi.fn(),
      unshare: vi.fn(),
      messageFor: (err, fallback) => (err as { message?: string })?.message ?? fallback,
    };
    TestBed.configureTestingModule({
      providers: [
        { provide: WorkflowsApiService, useValue: api },
        { provide: UserApiService, useValue: { searchUsers: vi.fn(() => of({ users: [] })) } },
      ],
    });
  });

  afterEach(() => TestBed.inject(Dialog).closeAll());

  async function open(d: ShareWorkflowDialogData = data()): Promise<HTMLElement> {
    const { container } = await openInCdkDialog(ShareWorkflowDialogComponent, { data: d });
    await settle();
    return container;
  }

  async function settle(): Promise<void> {
    for (let i = 0; i < 3; i++) {
      await new Promise((resolve) => setTimeout(resolve));
      TestBed.tick();
    }
  }

  function type(container: HTMLElement, text: string): void {
    const input = container.querySelector<HTMLInputElement>('#wf-share-add')!;
    input.value = text;
    input.dispatchEvent(new Event('input'));
    TestBed.tick();
  }

  it('is a named dialog listing who has access', async () => {
    const container = await open();
    expectNamedDialog(container, { name: 'Share Proposal review' });
    expect(api.listShares).toHaveBeenCalledWith(REF);
    const row = container.querySelector('[aria-label="People with access"] li')!;
    expect(row.textContent).toContain('pat@example.com');
    expect(container.querySelector<HTMLSelectElement>('#wf-share-perm-0')!.value).toBe('viewer');
  });

  it('says that sharing doesn’t share the Agents, naming them', async () => {
    const container = await open();
    expect(container.querySelector('[data-testid="wf-share-agents-note"]')!.textContent).toContain('Generalist, Fiscal reader');
  });

  it('adds a typed address at the chosen permission, and redraws from the answer', async () => {
    api.share.mockResolvedValue(
      shares({ sharedWith: [{ email: 'lee@example.com', permission: 'editor' }, { email: 'pat@example.com', permission: 'viewer' }] }),
    );
    const container = await open();
    const permission = container.querySelector<HTMLSelectElement>('#wf-share-permission')!;
    permission.value = 'editor';
    permission.dispatchEvent(new Event('change'));
    type(container, 'Lee@Example.com');
    const add = [...container.querySelectorAll('button')].find((b) => b.textContent!.includes('Add lee@example.com'))!;
    add.click();
    await settle();

    expect(api.share).toHaveBeenCalledWith(REF, ['lee@example.com'], 'editor');
    expect(container.querySelectorAll('[aria-label="People with access"] li').length).toBe(2);
    expect(container.querySelector<HTMLInputElement>('#wf-share-add')!.value).toBe('');
  });

  it('never offers to add someone who already has access', async () => {
    const container = await open();
    type(container, 'pat@example.com');
    expect([...container.querySelectorAll('button')].some((b) => b.textContent!.includes('Add pat@example.com'))).toBe(false);
  });

  it('changes and removes a share', async () => {
    api.updateShare.mockResolvedValue(shares({ sharedWith: [{ email: 'pat@example.com', permission: 'editor' }] }));
    api.unshare.mockResolvedValue(shares({ sharedWith: [] }));
    const container = await open();

    const select = container.querySelector<HTMLSelectElement>('#wf-share-perm-0')!;
    select.value = 'editor';
    select.dispatchEvent(new Event('change'));
    await settle();
    expect(api.updateShare).toHaveBeenCalledWith(REF, 'pat@example.com', 'editor');

    container.querySelector<HTMLButtonElement>('[aria-label="Remove pat@example.com"]')!.click();
    await settle();
    expect(api.unshare).toHaveBeenCalledWith(REF, ['pat@example.com']);
    expect(container.textContent).toContain('Not shared with anyone yet.');
  });

  it('shows the server’s reason when a change fails, and the list as stored', async () => {
    api.share.mockRejectedValue({ message: 'A workflow can be shared with at most 200 people' });
    const container = await open();
    type(container, 'lee@example.com');
    [...container.querySelectorAll('button')].find((b) => b.textContent!.includes('Add lee@example.com'))!.click();
    await settle();

    expect(container.querySelector('[role="alert"]')!.textContent).toContain('at most 200 people');
    expect(api.listShares).toHaveBeenCalledTimes(2);
  });

  it('shows Can edit the list read-only, with no way to change it', async () => {
    api.listShares.mockResolvedValue(shares({ canManage: false }));
    const container = await open(data({ permission: 'editor' }));

    expect(container.querySelector('#wf-share-add')).toBeNull();
    expect(container.querySelector('#wf-share-perm-0')).toBeNull();
    expect(container.textContent).toContain('Only the owner can change who this workflow is shared with.');
    expect(container.querySelector('[aria-label="People with access"] li')!.textContent).toContain('Can use');
  });
});
