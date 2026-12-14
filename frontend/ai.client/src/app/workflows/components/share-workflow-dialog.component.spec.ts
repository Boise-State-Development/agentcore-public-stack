import { Dialog } from '@angular/cdk/dialog';
import { TestBed } from '@angular/core/testing';
import { of } from 'rxjs';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { expectNamedDialog, openInCdkDialog } from '../../../testing/cdk-dialog';
import { UserApiService } from '../../users/services/user-api.service';
import { WorkflowsApiService } from '../../services/workflows/workflows-api.service';
import { WorkflowAgentShare, WorkflowShares } from '../../services/workflows/workflow.models';
import { ShareWorkflowDialogComponent, ShareWorkflowDialogData } from './share-workflow-dialog.component';

const REF = { skillId: 'skl_1', name: 'proposal-review' };

function shares(overrides: Partial<WorkflowShares> = {}): WorkflowShares {
  return { ...REF, sharedWith: [{ email: 'pat@example.com', permission: 'viewer' }], canManage: true, ...overrides };
}

function agent(overrides: Partial<WorkflowAgentShare> = {}): WorkflowAgentShare {
  return {
    agentId: 'AST-home',
    name: 'Reviewer',
    emoji: '🧭',
    runsIn: true,
    steps: [],
    canShare: true,
    visibility: 'SHARED',
    missing: [],
    skills: [],
    ...overrides,
  };
}

/** The workflow's own Agent (the owner's, one person can't use it yet) and a step's Agent someone else owns. */
const AGENTS: WorkflowAgentShare[] = [
  agent({ missing: ['pat@example.com'], skills: ['nsf_review'] }),
  agent({ agentId: 'AST-gen', name: 'Generalist', runsIn: false, steps: ['generalist'], canShare: false, reason: 'not_yours', visibility: undefined }),
];

function data(overrides: Partial<ShareWorkflowDialogData> = {}): ShareWorkflowDialogData {
  return { ref: REF, title: 'Proposal review', permission: 'owner', agentNames: ['Generalist', 'Fiscal reader'], ...overrides };
}

describe('ShareWorkflowDialogComponent', () => {
  let api: {
    listShares: ReturnType<typeof vi.fn>;
    share: ReturnType<typeof vi.fn>;
    shareAgents: ReturnType<typeof vi.fn>;
    updateShare: ReturnType<typeof vi.fn>;
    unshare: ReturnType<typeof vi.fn>;
    messageFor: (err: unknown, fallback: string) => string;
  };

  beforeEach(() => {
    api = {
      listShares: vi.fn().mockResolvedValue(shares()),
      share: vi.fn(),
      shareAgents: vi.fn(),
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

  it('shows the workflow’s description first in the scrolling body, never the fixed header, as plain text (#2787)', async () => {
    const container = await open(data({ description: 'Reviews a draft. <i>Not</i> an official review.' }));
    const shown = container.querySelector('[data-testid="wf-share-description"]')!;

    expect(shown.textContent!.trim()).toBe('Reviews a draft. <i>Not</i> an official review.');
    expect(shown.querySelector('i')).toBeNull();
    // In the header, 600 characters left a 320px phone no room for the form; the body scrolls.
    const body = shown.closest('.overflow-y-auto')!;
    expect(body).not.toBeNull();
    expect(body.contains(container.querySelector('#wf-share-add'))).toBe(true);
    expect(shown.compareDocumentPosition(container.querySelector('#wf-share-add')!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(body.contains(container.querySelector('h2'))).toBe(false);
    // A long link wraps rather than running under the close button.
    expect(shown.classList.contains('break-words')).toBe(true);
    // The header keeps its one short line as the dialog's description.
    expectNamedDialog(container, { name: 'Share Proposal review', description: /^\s*Choose who can use this workflow, and who can also change it\.\s*$/ });
  });

  it('shows no description without one, and keeps its own line as the accessible description', async () => {
    for (const description of [undefined, '', '  ']) {
      const container = await open(data({ description }));
      expect(container.querySelector('[data-testid="wf-share-description"]')).toBeNull();
      expectNamedDialog(container, { name: 'Share Proposal review', description: /^\s*Choose who can use this workflow/ });
      TestBed.inject(Dialog).closeAll();
    }
  });

  it('names the Agents people need when the server lists none, and promises no Agent share', async () => {
    const container = await open();
    const note = container.querySelector('[data-testid="wf-share-agents-note"]')!.textContent!;
    expect(note).toContain('Generalist, Fiscal reader');
    expect(note).not.toContain('doesn’t share');
    // With no list from the server there is nothing the dialog would share, so no notice says it will.
    expect(container.querySelector('[data-testid="wf-share-agents-notice"]')).toBeNull();
    expect(container.querySelector('#wf-share-add')!.hasAttribute('aria-describedby')).toBe(false);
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

    expect(api.share).toHaveBeenCalledWith(REF, ['lee@example.com'], 'editor', []);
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
    // Can edit shares nobody, so nothing tells them adding people shares Agents.
    expect(container.querySelector('[data-testid="wf-share-agents-notice"]')).toBeNull();
    expect(container.querySelector('[data-testid="wf-share-agents"]')).toBeNull();
    expect(container.querySelector('[data-testid="wf-share-agents-note"]')!.textContent).toContain('Generalist, Fiscal reader');
  });

  describe('the link (#2789)', () => {
    const LINK = `${window.location.origin}/?workflow=skl_1/proposal-review`;
    let writeText: ReturnType<typeof vi.fn>;

    beforeEach(() => {
      writeText = vi.fn().mockResolvedValue(undefined);
      vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    });
    afterEach(() => vi.unstubAllGlobals());

    function copyButton(container: HTMLElement): HTMLButtonElement {
      return container.querySelector<HTMLButtonElement>('[data-testid="wf-share-link"] button')!;
    }

    it('shows the workflow’s link, labelled, read-only', async () => {
      const container = await open();
      const input = container.querySelector<HTMLInputElement>('#wf-share-link')!;
      expect(input.value).toBe(LINK);
      expect(input.readOnly).toBe(true);
      expect(container.querySelector('label[for="wf-share-link"]')!.textContent).toContain('Link to this workflow');
      expect(copyButton(container).textContent!.trim()).toBe('Copy');
    });

    it('copies the link, says so, and reads Copy again after a moment', async () => {
      const container = await open();
      vi.useFakeTimers();
      try {
        copyButton(container).click();
        await vi.waitFor(() => expect(writeText).toHaveBeenCalledWith(LINK));
        await Promise.resolve();
        TestBed.tick();
        expect(copyButton(container).textContent!.trim()).toBe('Copied');
        expect(container.querySelector('p.sr-only[aria-live="polite"]')!.textContent).toContain('Link copied.');
        vi.advanceTimersByTime(2000);
        TestBed.tick();
        expect(copyButton(container).textContent!.trim()).toBe('Copy');
      } finally {
        vi.useRealTimers();
      }
    });

    it('is there for Can edit too, who can’t change the people', async () => {
      api.listShares.mockResolvedValue(shares({ canManage: false }));
      const container = await open(data({ permission: 'editor' }));
      expect(container.querySelector<HTMLInputElement>('#wf-share-link')!.value).toBe(LINK);
      expect(container.textContent).toContain('You can still copy the link below.');
      copyButton(container).click();
      await settle();
      expect(writeText).toHaveBeenCalledWith(LINK);
    });

    it('says plainly when the browser refuses the copy', async () => {
      writeText.mockRejectedValue(new Error('NotAllowedError'));
      const container = await open();
      copyButton(container).click();
      await settle();
      expect(container.querySelector('[role="alert"]')!.textContent).toContain('The link couldn’t be copied.');
      expect(container.textContent).not.toContain('NotAllowedError');
    });

    it('with no Clipboard API, says to copy it by hand, and focusing the field selects it all', async () => {
      vi.stubGlobal('navigator', { ...navigator, clipboard: undefined });
      const container = await open();
      copyButton(container).click();
      TestBed.tick();
      expect(container.querySelector('[role="alert"]')!.textContent).toContain('Select it and copy it instead.');

      const input = container.querySelector<HTMLInputElement>('#wf-share-link')!;
      input.dispatchEvent(new Event('focus'));
      expect([input.selectionStart, input.selectionEnd]).toEqual([0, LINK.length]);
    });

    it('a copy after a refused one clears the message', async () => {
      writeText.mockRejectedValueOnce(new Error('NotAllowedError'));
      const container = await open();
      copyButton(container).click();
      await settle();
      expect(container.querySelector('[role="alert"]')).not.toBeNull();

      copyButton(container).click();
      await settle();
      expect(container.querySelector('[role="alert"]')).toBeNull();
      expect(copyButton(container).textContent!.trim()).toBe('Copied');
    });

    it('a second copy restarts the 2 s, and is announced again', async () => {
      const container = await open();
      const live = () => container.querySelector('p.sr-only[aria-live="polite"]')!.textContent;
      vi.useFakeTimers();
      try {
        const copy = async () => {
          copyButton(container).click();
          await Promise.resolve();
          await Promise.resolve();
          TestBed.tick();
        };
        await copy();
        const first = live();
        vi.advanceTimersByTime(1500);
        await copy();
        // A live region reads changes only: the second copy must not write the same text.
        expect(live()).not.toBe(first);
        expect(live()!.trim()).toBe('Link copied.');
        vi.advanceTimersByTime(1000);
        TestBed.tick();
        expect(copyButton(container).textContent!.trim()).toBe('Copied');
        vi.advanceTimersByTime(1000);
        TestBed.tick();
        expect(copyButton(container).textContent!.trim()).toBe('Copy');
      } finally {
        vi.useRealTimers();
      }
    });

    it('closing clears the pending timer', async () => {
      const container = await open();
      const set = vi.spyOn(globalThis, 'setTimeout');
      const clear = vi.spyOn(globalThis, 'clearTimeout');
      try {
        copyButton(container).click();
        await vi.waitFor(() => expect(set.mock.calls.some((call) => call[1] === 2000)).toBe(true));
        const handle = set.mock.results[set.mock.calls.findIndex((call) => call[1] === 2000)].value;
        clear.mockClear();
        TestBed.inject(Dialog).closeAll();
        await settle();
        expect(clear).toHaveBeenCalledWith(handle);
      } finally {
        set.mockRestore();
        clear.mockRestore();
      }
    });
  });

  describe('the Agents it uses (§11.2)', () => {
    beforeEach(() => api.listShares.mockResolvedValue(shares({ agents: AGENTS })));

    function rows(container: HTMLElement): HTMLElement[] {
      return [...container.querySelectorAll<HTMLElement>('[data-testid="wf-share-agents"] li')];
    }

    it('lists each Agent with its part, who can’t use it, and the skills sharing it exposes', async () => {
      const container = await open();
      const [home, gen] = rows(container);

      expect(home.textContent).toContain('Reviewer');
      expect(home.textContent).toContain('The workflow runs in it');
      expect(home.textContent).toContain('1 person here can’t use it yet.');
      expect(home.textContent).toContain('your skill nsf_review');
      expect(gen.textContent).toContain('Step generalist');
      expect(gen.textContent).toContain('Ask its owner');
      // The list replaces the note that names the Agents.
      expect(container.querySelector('[data-testid="wf-share-agents-note"]')).toBeNull();
    });

    it('is information only: no checkbox, label or other control to opt an Agent out (#2862)', async () => {
      api.listShares.mockResolvedValue(shares({ agents: [agent(), AGENTS[1]] }));
      const container = await open();
      const section = container.querySelector('[data-testid="wf-share-agents"]')!;

      expect(section.querySelectorAll('input, label, select').length).toBe(0);
      expect(section.querySelectorAll('button').length).toBe(0);
      expect(section.textContent).not.toMatch(/tick/i);
      // Nothing makes a row look clickable.
      for (const row of rows(container)) expect(row.className).not.toMatch(/hover:|cursor-pointer/);
    });

    it('shares every Agent the owner can share with each person added, at either permission, never another’s (#2862)', async () => {
      const mine = agent({ agentId: 'AST-step', name: 'Fiscal reader', runsIn: false, steps: ['fiscal'] });
      const list = [...AGENTS, mine];
      api.listShares.mockResolvedValue(shares({ agents: list }));
      api.share.mockResolvedValue(shares({ agents: list }));
      const container = await open();

      type(container, 'lee@example.com');
      [...container.querySelectorAll('button')].find((b) => b.textContent!.includes('Add lee@example.com'))!.click();
      await settle();
      expect(api.share).toHaveBeenLastCalledWith(REF, ['lee@example.com'], 'viewer', ['AST-home', 'AST-step']);
      expect(container.querySelector('p.sr-only[aria-live="polite"]')!.textContent).toBe(
        'lee@example.com added with Can use, and 2 of its 3 Agents shared with them.',
      );

      const permission = container.querySelector<HTMLSelectElement>('#wf-share-permission')!;
      permission.value = 'editor';
      permission.dispatchEvent(new Event('change'));
      type(container, 'kim@example.com');
      [...container.querySelectorAll('button')].find((b) => b.textContent!.includes('Add kim@example.com'))!.click();
      await settle();
      expect(api.share).toHaveBeenLastCalledWith(REF, ['kim@example.com'], 'editor', ['AST-home', 'AST-step']);
      expect(api.share.mock.calls.every((call) => !(call[3] as string[]).includes('AST-gen'))).toBe(true);
    });

    it('sends no Agent when every one is someone else’s, and says none can be shared from here', async () => {
      const theirs = AGENTS[1];
      api.listShares.mockResolvedValue(shares({ agents: [theirs] }));
      api.share.mockResolvedValue(shares({ agents: [theirs] }));
      const container = await open();

      expect(container.querySelector('[data-testid="wf-share-agents-notice"]')!.textContent!.trim()).toBe(
        'Sharing this workflow can’t share its Agent from here. The list below says why.',
      );
      expect(rows(container)[0].textContent).toContain('Ask its owner');
      type(container, 'lee@example.com');
      [...container.querySelectorAll('button')].find((b) => b.textContent!.includes('Add lee@example.com'))!.click();
      await settle();
      expect(api.share).toHaveBeenLastCalledWith(REF, ['lee@example.com'], 'viewer', []);
      expect(container.querySelector('p.sr-only[aria-live="polite"]')!.textContent).not.toContain('Agent');
    });

    function addButton(container: HTMLElement, email: string): HTMLButtonElement {
      return [...container.querySelectorAll('button')].find((b) => b.textContent!.includes(`Add ${email}`))!;
    }

    function pressEnter(container: HTMLElement): void {
      container.querySelector('#wf-share-add')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
      TestBed.tick();
    }

    it('adds nobody before the list has answered, then adds with its Agents and focuses the field (#2862)', async () => {
      let answer!: (value: WorkflowShares) => void;
      api.listShares.mockReturnValue(new Promise<WorkflowShares>((resolve) => (answer = resolve)));
      api.share.mockResolvedValue(shares({ agents: AGENTS }));
      const container = await open();
      const input = container.querySelector<HTMLInputElement>('#wf-share-add')!;

      expect(input.disabled).toBe(true);
      // A pasted address and Enter (or the Add button) must not beat the GET.
      type(container, 'lee@example.com');
      pressEnter(container);
      expect(addButton(container, 'lee@example.com').disabled).toBe(true);
      addButton(container, 'lee@example.com').click();
      await settle();
      expect(api.share).not.toHaveBeenCalled();
      // Focus waits on the dialog, never the page body.
      expect(document.activeElement).not.toBe(document.body);
      // The live region is already there, empty, so the notice is read when it arrives.
      const live = container.querySelector('[data-testid="wf-share-agents-live"]')!;
      expect(live.getAttribute('aria-live')).toBe('polite');
      expect(live.textContent!.trim()).toBe('');

      answer(shares({ agents: AGENTS }));
      await settle();
      expect(input.disabled).toBe(false);
      expect(document.activeElement).toBe(input);
      expect(live.querySelector('[data-testid="wf-share-agents-notice"]')).not.toBeNull();
      pressEnter(container);
      await settle();
      expect(api.share).toHaveBeenCalledTimes(1);
      expect(api.share).toHaveBeenLastCalledWith(REF, ['lee@example.com'], 'viewer', ['AST-home']);
    });

    it('after a failed load says why nobody can be added, and Try again enables the field (#2862)', async () => {
      api.listShares.mockRejectedValueOnce({ message: 'Service unavailable' });
      api.share.mockResolvedValue(shares({ agents: AGENTS }));
      const container = await open();
      const input = container.querySelector<HTMLInputElement>('#wf-share-add')!;

      expect(input.disabled).toBe(true);
      expect(container.querySelector('[role="alert"]')!.textContent).toContain('Service unavailable');
      const blocked = container.querySelector('[data-testid="wf-share-add-blocked"]')!;
      expect(blocked.textContent).toContain('People can be added once the list loads');
      type(container, 'lee@example.com');
      pressEnter(container);
      await settle();
      expect(api.share).not.toHaveBeenCalled();

      const retry = blocked.querySelector('button')!;
      expect(retry.textContent!.trim()).toBe('Try again');
      retry.focus();
      retry.click();
      await settle();
      expect(api.listShares).toHaveBeenCalledTimes(2);
      expect(container.querySelector('[data-testid="wf-share-add-blocked"]')).toBeNull();
      expect(container.querySelector('[role="alert"]')).toBeNull();
      expect(input.disabled).toBe(false);
      // The button that held focus is gone; focus goes to the field, not the body.
      expect(document.activeElement).toBe(input);
      pressEnter(container);
      await settle();
      expect(api.share).toHaveBeenLastCalledWith(REF, ['lee@example.com'], 'viewer', ['AST-home']);
    });

    it('a retry that fails again keeps the field off and the button, with focus, in place', async () => {
      api.listShares.mockRejectedValueOnce({ message: 'Service unavailable' }).mockRejectedValueOnce({ message: 'Service unavailable' });
      const container = await open();
      const retry = container.querySelector<HTMLButtonElement>('[data-testid="wf-share-add-blocked"] button')!;
      retry.focus();
      retry.click();
      await settle();
      expect(container.querySelector('[data-testid="wf-share-add-blocked"] button')).toBe(retry);
      expect(document.activeElement).toBe(retry);
      expect(container.querySelector<HTMLInputElement>('#wf-share-add')!.disabled).toBe(true);
      expect(api.listShares).toHaveBeenCalledTimes(2);
    });

    it('sends an Agent that only a later answer lists (#2862)', async () => {
      const step = agent({ agentId: 'AST-step', name: 'Fiscal reader', runsIn: false, steps: ['fiscal'] });
      api.listShares.mockResolvedValue(shares({ agents: [agent()] }));
      api.share.mockResolvedValue(shares({ agents: [agent(), step] }));
      const container = await open();

      type(container, 'lee@example.com');
      addButton(container, 'lee@example.com').click();
      await settle();
      expect(api.share).toHaveBeenLastCalledWith(REF, ['lee@example.com'], 'viewer', ['AST-home']);
      type(container, 'kim@example.com');
      addButton(container, 'kim@example.com').click();
      await settle();
      expect(api.share).toHaveBeenLastCalledWith(REF, ['kim@example.com'], 'viewer', ['AST-home', 'AST-step']);
    });

    it('a retry after a failed add sends the Agents again', async () => {
      api.share.mockRejectedValueOnce({ message: 'Try again later' }).mockResolvedValueOnce(shares({ agents: AGENTS }));
      const container = await open();

      type(container, 'lee@example.com');
      addButton(container, 'lee@example.com').click();
      await settle();
      expect(container.querySelector('[role="alert"]')!.textContent).toContain('Try again later');
      addButton(container, 'lee@example.com').click();
      await settle();
      expect(api.share).toHaveBeenCalledTimes(2);
      for (const call of api.share.mock.calls) expect(call).toEqual([REF, ['lee@example.com'], 'viewer', ['AST-home']]);
    });

    it('announces how many of its Agents were shared when some are someone else’s', async () => {
      api.share.mockResolvedValue(shares({ agents: AGENTS }));
      const container = await open();
      type(container, 'lee@example.com');
      addButton(container, 'lee@example.com').click();
      await settle();
      expect(container.querySelector('p.sr-only[aria-live="polite"]')!.textContent).toBe(
        'lee@example.com added with Can use, and 1 of its 2 Agents shared with them.',
      );
    });

    describe('the notice, before anyone is added (#2862)', () => {
      function notice(container: HTMLElement): string | undefined {
        return container.querySelector('[data-testid="wf-share-agents-notice"]')?.textContent?.trim();
      }

      it('gives the real count, and is the add field’s description so a screen reader hears it', async () => {
        const four = [0, 1, 2, 3].map((i) => agent({ agentId: `AST-${i}`, name: `Agent ${i}` }));
        api.listShares.mockResolvedValue(shares({ sharedWith: [], agents: four }));
        const container = await open();

        expect(api.share).not.toHaveBeenCalled();
        expect(notice(container)).toBe('Sharing this workflow also shares its 4 Agents at Can use.');
        const input = container.querySelector('#wf-share-add')!;
        const described = container.querySelector(`#${input.getAttribute('aria-describedby')}`)!;
        expect(described.textContent!.trim()).toBe(notice(container));
        // Plain words carry it; the icon is decoration.
        expect(described.querySelector('ng-icon')!.getAttribute('aria-hidden')).toBe('true');
        expect(rows(container)[0].textContent).toContain('Yours. Shared with people you add.');
      });

      it('reads right for one Agent', async () => {
        api.listShares.mockResolvedValue(shares({ agents: [agent()] }));
        const container = await open();
        expect(notice(container)).toBe('Sharing this workflow also shares its Agent at Can use.');
      });

      it('says how many of them it shares when some are someone else’s', async () => {
        api.listShares.mockResolvedValue(shares({ agents: AGENTS }));
        let container = await open();
        expect(notice(container)).toBe(
          'Sharing this workflow also shares 1 of its 2 Agents at Can use. The list below says why.',
        );
        TestBed.inject(Dialog).closeAll();

        api.listShares.mockResolvedValue(shares({ agents: [agent(), AGENTS[1], { ...AGENTS[1], agentId: 'AST-x' }] }));
        container = await open();
        expect(notice(container)).toBe(
          'Sharing this workflow also shares 1 of its 3 Agents at Can use. The list below says why.',
        );
      });

      it('is absent, with no empty list, for a workflow that uses no Agent', async () => {
        api.listShares.mockResolvedValue(shares({ agents: [] }));
        const container = await open(data({ agentNames: [] }));
        expect(notice(container)).toBeUndefined();
        expect(container.querySelector('[data-testid="wf-share-agents"]')).toBeNull();
        expect(container.querySelector('[data-testid="wf-share-agents-note"]')).toBeNull();
        expect(container.querySelector('#wf-share-add')!.hasAttribute('aria-describedby')).toBe(false);
      });

      it('uses the colour tokens, light and dark, with no built-in palette', async () => {
        api.listShares.mockResolvedValue(shares({ agents: [agent()] }));
        const container = await open();
        const shown = container.querySelector('[data-testid="wf-share-agents-notice"]')!;
        expect(shown.className).toContain('text-state-info-800');
        expect(shown.className).toContain('dark:text-state-info-300');
        expect(shown.className).not.toMatch(/\b(blue|sky|indigo|red|amber|green)-\d/);
        // Wraps rather than overflows at 320px.
        expect(shown.querySelector('span')!.classList.contains('min-w-0')).toBe(true);
      });
    });

    it('shares an Agent with the people who can’t use it yet', async () => {
      api.shareAgents.mockResolvedValue(shares({ agents: [agent(), AGENTS[1]] }));
      const container = await open();
      container.querySelector<HTMLButtonElement>('[aria-label="Share Reviewer with 1 person"]')!.click();
      await settle();

      expect(api.shareAgents).toHaveBeenCalledWith(REF, ['AST-home']);
      expect(rows(container)[0].textContent).toContain('Everyone here can use it.');
      expect(container.querySelector('[aria-label="Share Reviewer with 1 person"]')).toBeNull();
    });
  });
});
