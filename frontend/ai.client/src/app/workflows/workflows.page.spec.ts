import { provideHttpClient } from '@angular/common/http';
import { Dialog } from '@angular/cdk/dialog';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { of } from 'rxjs';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { WorkflowsPage } from './workflows.page';
import { WorkflowDocument, WorkflowSummary } from './workflow.models';
import { ShareWorkflowDialogComponent } from './components/share-workflow-dialog.component';
import { ViewMode } from '../services/local-settings.service';
import { WorkflowStartService } from '../services/workflows/workflow-start.service';
import { WorkflowsApiService } from '../services/workflows/workflows-api.service';

function summary(overrides: Partial<WorkflowSummary>): WorkflowSummary {
  return { skillId: 'SKL', skillName: 'Carrier', name: 'review', isOwned: true, designerMade: true, title: 'Review', version: 1, stepCount: 2, ...overrides };
}

const text = (el: Element) => el.textContent!.replace(/\s+/g, ' ').trim();

describe('WorkflowsPage', () => {
  let list: ReturnType<typeof vi.fn>;
  let start: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    localStorage.clear();
    start = vi.fn().mockResolvedValue('new-session');
    TestBed.configureTestingModule({
      imports: [WorkflowsPage],
      providers: [provideRouter([]), provideHttpClient(), { provide: WorkflowStartService, useValue: { start } }],
    });
    list = vi.spyOn(TestBed.inject(WorkflowsApiService), 'listQuietly') as unknown as ReturnType<typeof vi.fn>;
  });

  afterEach(() => localStorage.clear());

  async function settle(fixture: ReturnType<typeof TestBed.createComponent<WorkflowsPage>>): Promise<void> {
    for (let i = 0; i < 3; i++) {
      await new Promise((resolve) => setTimeout(resolve));
      await fixture.whenStable();
      fixture.detectChanges();
    }
  }

  /** The page in a layout, set the way the toggle stores it, before the settings service reads it. */
  async function mount(mode?: ViewMode) {
    if (mode) localStorage.setItem('workflows-view-mode', mode);
    const fixture = TestBed.createComponent(WorkflowsPage);
    fixture.detectChanges();
    await settle(fixture);
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  async function render(mode?: ViewMode): Promise<HTMLElement> {
    return (await mount(mode)).el;
  }

  describe('list view', () => {
    // Yours first is the list call's order (`sortOwnedFirst`, tested with the service); the page keeps it.
    it('lists every workflow in the list’s order, each opening its designer', async () => {
      list.mockResolvedValue([
        summary({ skillId: 'S1', title: 'My review', stepCount: 4, version: 2 }),
        summary({ skillId: 'S2', title: 'Granted review', isOwned: false, stepCount: 3, version: 4 }),
      ]);
      const el = await render('list');

      expect(el.querySelector('[data-testid="wf-grid"]')).toBeNull();
      const links = [...el.querySelectorAll<HTMLAnchorElement>('[data-testid="wf-list"] h3 a')];
      expect(links.map((a) => a.textContent!.trim())).toEqual(['My review', 'Granted review']);
      expect(links[0].getAttribute('href')).toBe('/workflows/S1/review');
      expect(el.textContent).toContain('4 steps · version 2');
    });

    it('shows a description under the title as plain text, and nothing for a row without one (#2787)', async () => {
      list.mockResolvedValue([
        summary({ skillId: 'S1', title: 'Described', description: 'Reviews a draft. <b>Not</b> an official review.' }),
        summary({ skillId: 'S2', title: 'Bare' }),
        summary({ skillId: 'S3', title: 'Blank', description: '   ' }),
      ]);
      const el = await render('list');

      const rows = [...el.querySelectorAll('[data-testid="wf-list"] li')];
      const shown = rows.map((li) => li.querySelector('[data-testid="wf-row-description"]'));
      expect(shown[0]!.textContent!.trim()).toBe('Reviews a draft. <b>Not</b> an official review.');
      // Text, never markup: the tag is shown, not rendered.
      expect(shown[0]!.querySelector('b')).toBeNull();
      expect(shown[0]!.classList.contains('break-words')).toBe(true);
      // Under the title, before the meta line.
      expect(rows[0].querySelector('h3')!.nextElementSibling).toBe(shown[0]);
      expect(shown.slice(1)).toEqual([null, null]);
    });

    it('marks each shared workflow Can use or Can edit, and names who shared it', async () => {
      list.mockResolvedValue([
        summary({ skillId: 'S1', title: 'Mine' }),
        summary({ skillId: 'S2', title: 'Edit me', isOwned: false, permission: 'editor', sharedBy: 'Pat' }),
        summary({ skillId: 'S3', title: 'Use me', isOwned: false, permission: 'viewer' }),
        summary({ skillId: 'S4', title: 'Old server', isOwned: false }),
      ]);
      const el = await render('list');

      const rows = [...el.querySelectorAll('[data-testid="wf-list"] li')].map(text);
      expect(rows[0]).not.toMatch(/Can (use|edit)/);
      expect(rows[1]).toContain('shared by Pat');
      expect(rows[1]).toContain('Can edit');
      expect(rows[2]).toContain('Can use');
      expect(rows[3]).toContain('Can use');
    });

    it('offers Start on every row, whatever the permission, and starts through the composer’s path', async () => {
      list.mockResolvedValue([
        summary({ skillId: 'S1', title: 'Mine' }),
        summary({ skillId: 'S2', title: 'Edit me', isOwned: false, permission: 'editor' }),
        summary({ skillId: 'S3', name: 'use-me', title: 'Use me', isOwned: false, permission: 'viewer' }),
      ]);
      const el = await render('list');

      const starts = [...el.querySelectorAll<HTMLButtonElement>('[data-testid="wf-row-start"]')];
      // The accessible name follows the visible label, plus the title for screen readers.
      expect(starts.map(text)).toEqual(['Start Mine', 'Start Edit me', 'Start Use me']);
      expect(starts.map((b) => b.querySelector('.sr-only')!.textContent!.trim())).toEqual(['Mine', 'Edit me', 'Use me']);
      expect(starts.every((b) => !b.hasAttribute('aria-label'))).toBe(true);
      // A 44px target, since a near miss lands on the row's link.
      expect(starts.every((b) => b.classList.contains('min-h-11'))).toBe(true);

      starts[2].click();
      expect(start).toHaveBeenCalledWith({ skillId: 'S3', name: 'use-me' });
    });

    it('turns every Start off while one is opening its conversation', async () => {
      let opened!: (id: string | null) => void;
      start.mockReturnValue(new Promise<string | null>((resolve) => (opened = resolve)));
      list.mockResolvedValue([summary({ skillId: 'S1', title: 'Mine' }), summary({ skillId: 'S2', title: 'Other' })]);
      const { fixture, el } = await mount('list');
      const starts = () => [...el.querySelectorAll<HTMLButtonElement>('[data-testid="wf-row-start"]')];

      starts()[0].click();
      fixture.detectChanges();
      expect(starts().map((b) => b.disabled)).toEqual([true, true]);
      // The busy state is in the accessible name too.
      expect(text(starts()[0])).toBe('Opening… Mine');

      opened(null);
      await settle(fixture);
      expect(starts().map((b) => b.disabled)).toEqual([false, false]);
      expect(start).toHaveBeenCalledTimes(1);
    });

    it('opens the designer for owner and Can edit, and the read-only view for Can use', async () => {
      list.mockResolvedValue([
        summary({ skillId: 'S1', title: 'Mine' }),
        summary({ skillId: 'S2', title: 'Edit me', isOwned: false, permission: 'editor' }),
        summary({ skillId: 'S3', title: 'Use me', isOwned: false, permission: 'viewer' }),
        summary({ skillId: 'S4', title: 'Old server', isOwned: false }),
      ]);
      const el = await render('list');

      const rows = [...el.querySelectorAll('[data-testid="wf-list"] li')];
      expect(rows.map((li) => li.querySelector('a')!.getAttribute('href'))).toEqual([
        '/workflows/S1/review',
        '/workflows/S2/review',
        '/workflows/S3/review',
        '/workflows/S4/review',
      ]);
      const labels = rows.map((li) => li.querySelector('[data-testid="wf-row-open"]')!.textContent!.trim());
      expect(labels).toEqual(['Open', 'Open', 'View', 'View']);
    });
  });

  describe('grid view', () => {
    it('is the default: cards in a 1, 2, then 3 column grid, each with the one workflow glyph', async () => {
      list.mockResolvedValue([summary({ skillId: 'S1', title: 'Mine' }), summary({ skillId: 'S2', title: 'Other', isOwned: false })]);
      const el = await render();

      const grid = el.querySelector('[data-testid="wf-grid"]')!;
      expect(grid.className).toContain('grid-cols-1');
      expect(grid.className).toContain('sm:grid-cols-2');
      expect(grid.className).toContain('lg:grid-cols-3');
      expect(el.querySelector('[data-testid="wf-list"]')).toBeNull();
      const cards = [...el.querySelectorAll('[data-testid="wf-card"]')];
      expect(cards.map((card) => card.querySelector('h3')!.textContent!.trim())).toEqual(['Mine', 'Other']);
      expect(cards.every((card) => card.querySelector('ng-icon[name="heroRectangleGroup"]'))).toBe(true);
      expect(cards[0].querySelector('a')!.getAttribute('href')).toBe('/workflows/S1/review');
    });

    it('shows the description in two lines, or the step line when there is none', async () => {
      list.mockResolvedValue([
        summary({ skillId: 'S1', title: 'Described', description: 'Reviews a <i>draft</i>.' }),
        summary({ skillId: 'S2', title: 'Bare', stepCount: 3, version: 2 }),
      ]);
      const el = await render();

      const [described, bare] = [...el.querySelectorAll('[data-testid="wf-card"]')];
      const description = described.querySelector('[data-testid="wf-row-description"]')!;
      expect(description.textContent!.trim()).toBe('Reviews a <i>draft</i>.');
      expect(description.querySelector('i')).toBeNull();
      expect(description.classList).toContain('line-clamp-2');
      expect(text(described)).not.toContain('2 steps');
      expect(bare.querySelector('[data-testid="wf-row-description"]')).toBeNull();
      expect(text(bare)).toContain('3 steps · version 2');
    });

    it('labels yours "Yours" and shared ones by permission, never private or shared', async () => {
      list.mockResolvedValue([
        summary({ skillId: 'S1', title: 'Mine' }),
        summary({ skillId: 'S2', title: 'Edit me', isOwned: false, permission: 'editor' }),
        summary({ skillId: 'S3', title: 'Use me', isOwned: false, permission: 'viewer' }),
      ]);
      const el = await render();

      const labels = [...el.querySelectorAll('[data-testid="wf-card-access"]')].map(text);
      expect(labels).toEqual(['Yours', 'Can edit', 'Can use']);
      expect(labels.join(' ')).not.toMatch(/private|shared/i);
    });

    it('offers Start, Open or View, and Share only to the owner and Can edit', async () => {
      list.mockResolvedValue([
        summary({ skillId: 'S1', title: 'Mine' }),
        summary({ skillId: 'S2', title: 'Edit me', isOwned: false, permission: 'editor' }),
        summary({ skillId: 'S3', title: 'Use me', isOwned: false, permission: 'viewer' }),
      ]);
      const el = await render();

      const cards = [...el.querySelectorAll('[data-testid="wf-card"]')];
      const opens = cards.map((card) => card.querySelector<HTMLAnchorElement>('[data-testid="wf-row-open"]')!);
      expect(opens.map(text)).toEqual(['Open Mine', 'Open Edit me', 'View Use me']);
      expect(opens.map((a) => a.querySelector('ng-icon')!.getAttribute('name'))).toEqual(['heroPencilSquare', 'heroPencilSquare', 'heroEye']);
      expect(opens.map((a) => a.getAttribute('href'))).toEqual(['/workflows/S1/review', '/workflows/S2/review', '/workflows/S3/review']);
      expect(cards.map((card) => !!card.querySelector('[data-testid="wf-row-share"]'))).toEqual([true, true, false]);
      expect(cards.map((card) => text(card.querySelector('[data-testid="wf-row-start"]')!))).toEqual(['Start Mine', 'Start Edit me', 'Start Use me']);
      // Nothing the page can't do: no delete, pin or duplicate.
      expect(el.querySelector('ng-icon[name="heroTrash"], ng-icon[name="heroDocumentDuplicate"]')).toBeNull();
      // Every icon action is a 44px target.
      const actions = [...el.querySelectorAll('[data-testid="wf-row-start"], [data-testid="wf-row-open"], [data-testid="wf-row-share"]')];
      expect(actions.every((a) => a.classList.contains('size-11'))).toBe(true);
    });

    it('starts through the composer’s path, and turns every Start off meanwhile', async () => {
      let opened!: (id: string | null) => void;
      start.mockReturnValue(new Promise<string | null>((resolve) => (opened = resolve)));
      list.mockResolvedValue([summary({ skillId: 'S1', name: 'mine', title: 'Mine' }), summary({ skillId: 'S2', title: 'Other' })]);
      const { fixture, el } = await mount();
      const starts = () => [...el.querySelectorAll<HTMLButtonElement>('[data-testid="wf-row-start"]')];

      starts()[0].click();
      fixture.detectChanges();
      expect(start).toHaveBeenCalledWith({ skillId: 'S1', name: 'mine' });
      expect(starts().map((b) => b.disabled)).toEqual([true, true]);
      expect(text(starts()[0])).toBe('Opening… Mine');

      opened(null);
      await settle(fixture);
      expect(starts().map((b) => b.disabled)).toEqual([false, false]);
    });

    const document = {
      workflow: {
        steps: [
          { kind: 'agent', agent: { name: 'Skeptic' } },
          { kind: 'prompt', agent: { name: 'Haiku' } },
          { kind: 'agent', agent: { name: 'Skeptic' } },
        ],
      },
    } as unknown as WorkflowDocument;

    it('opens an owner’s Share dialog at once, reading nothing: the dialog lists the Agents itself', async () => {
      const open = vi.spyOn(TestBed.inject(Dialog), 'open').mockReturnValue({ closed: of(undefined) } as never);
      const get = vi.spyOn(TestBed.inject(WorkflowsApiService), 'get');
      list.mockResolvedValue([summary({ skillId: 'S1', name: 'mine', title: 'Mine', description: 'Reads it.' })]);
      const { fixture, el } = await mount();

      const button = el.querySelector<HTMLButtonElement>('[data-testid="wf-row-share"]')!;
      button.click();
      await settle(fixture);

      expect(get).not.toHaveBeenCalled();
      expect(open).toHaveBeenCalledWith(ShareWorkflowDialogComponent, {
        data: { ref: { skillId: 'S1', name: 'mine' }, title: 'Mine', description: 'Reads it.', permission: 'owner', agentNames: [] },
        restoreFocus: button,
      });
    });

    it('reads the workflow first for Can edit, saying it is opening, and keeps the button focusable', async () => {
      const open = vi.spyOn(TestBed.inject(Dialog), 'open').mockReturnValue({ closed: of(undefined) } as never);
      let read!: (doc: WorkflowDocument) => void;
      const get = vi
        .spyOn(TestBed.inject(WorkflowsApiService), 'get')
        .mockReturnValue(new Promise<WorkflowDocument>((resolve) => (read = resolve)));
      list.mockResolvedValue([summary({ skillId: 'S2', name: 'edit-me', title: 'Edit me', description: 'Reads it.', isOwned: false, permission: 'editor' })]);
      const { fixture, el } = await mount();

      const button = el.querySelector<HTMLButtonElement>('[data-testid="wf-row-share"]')!;
      button.focus();
      button.click();
      fixture.detectChanges();
      expect(get).toHaveBeenCalledWith({ skillId: 'S2', name: 'edit-me' });
      expect(button.querySelector('.sr-only')!.textContent!.trim()).toBe('Opening… Edit me');
      expect(button.getAttribute('aria-disabled')).toBe('true');
      // Never disabled, so it keeps focus for the dialog to hand back.
      expect(button.disabled).toBe(false);
      expect(window.document.activeElement).toBe(button);

      // A second click while the first is reading is ignored.
      button.click();
      expect(get).toHaveBeenCalledTimes(1);

      read(document);
      await settle(fixture);
      expect(open).toHaveBeenCalledTimes(1);
      expect(open).toHaveBeenCalledWith(ShareWorkflowDialogComponent, {
        data: { ref: { skillId: 'S2', name: 'edit-me' }, title: 'Edit me', description: 'Reads it.', permission: 'editor', agentNames: ['Skeptic'] },
        restoreFocus: button,
      });
      expect(button.hasAttribute('aria-disabled')).toBe(false);
      expect(button.querySelector('.sr-only')!.textContent!.trim()).toBe('Share Edit me');
    });

    it('still opens Can edit’s Share when the workflow can’t be read, without the Agents', async () => {
      const open = vi.spyOn(TestBed.inject(Dialog), 'open').mockReturnValue({ closed: of(undefined) } as never);
      vi.spyOn(TestBed.inject(WorkflowsApiService), 'get').mockRejectedValue(new Error('offline'));
      list.mockResolvedValue([summary({ skillId: 'S2', title: 'Edit me', isOwned: false, permission: 'editor' })]);
      const { fixture, el } = await mount();

      el.querySelector<HTMLButtonElement>('[data-testid="wf-row-share"]')!.click();
      await settle(fixture);

      expect(open).toHaveBeenCalledTimes(1);
      expect((open.mock.calls[0][1] as { data: { agentNames: string[]; permission: string } }).data).toMatchObject({ agentNames: [], permission: 'editor' });
    });

    it('hands focus back to the Share button when the dialog closes', async () => {
      // The real dialog, with its share list never answering: only the focus round trip matters here.
      vi.spyOn(TestBed.inject(WorkflowsApiService), 'listShares').mockReturnValue(new Promise(() => undefined));
      const open = vi.spyOn(TestBed.inject(Dialog), 'open');
      list.mockResolvedValue([summary({ skillId: 'S1', title: 'Mine' })]);
      const { fixture, el } = await mount();

      const button = el.querySelector<HTMLButtonElement>('[data-testid="wf-row-share"]')!;
      button.focus();
      button.click();
      await settle(fixture);
      const ref = open.mock.results[0].value as { close(): void };
      expect(window.document.activeElement).not.toBe(button);

      ref.close();
      await settle(fixture);
      expect(window.document.activeElement).toBe(button);
    });

    it('treats a shared workflow from an older server (no permission) as Can use: View, no Share', async () => {
      list.mockResolvedValue([summary({ skillId: 'S4', title: 'Old server', isOwned: false })]);
      const el = await render();

      const card = el.querySelector('[data-testid="wf-card"]')!;
      expect(text(card.querySelector('[data-testid="wf-row-open"]')!)).toBe('View Old server');
      expect(card.querySelector('[data-testid="wf-row-share"]')).toBeNull();
      expect(text(card.querySelector('[data-testid="wf-card-access"]')!)).toBe('Can use');
    });

    it('points a Can use card’s head link at the same route the designer opens read-only', async () => {
      list.mockResolvedValue([summary({ skillId: 'S3', name: 'use-me', title: 'Use me', isOwned: false, permission: 'viewer' })]);
      const el = await render();
      const card = el.querySelector('[data-testid="wf-card"]')!;
      expect(card.querySelector('a')!.getAttribute('href')).toBe('/workflows/S3/use-me');
    });
  });

  describe('filters and layout', () => {
    it('shows All, Mine or Shared with me, with the note on what sharing means', async () => {
      list.mockResolvedValue([
        summary({ skillId: 'S1', title: 'Mine' }),
        summary({ skillId: 'S2', title: 'Granted', isOwned: false }),
      ]);
      const { fixture, el } = await mount();
      const pills = [...el.querySelectorAll<HTMLButtonElement>('[data-testid="wf-filters"] [role="radio"]')];
      const titles = () => [...el.querySelectorAll('[data-testid="wf-card"] h3')].map(text);

      expect(pills.map(text)).toEqual(['All', 'Mine', 'Shared with me']);
      expect(pills.map((p) => p.getAttribute('aria-checked'))).toEqual(['true', 'false', 'false']);
      expect(titles()).toEqual(['Mine', 'Granted']);

      pills[1].click();
      fixture.detectChanges();
      expect(titles()).toEqual(['Mine']);
      expect(pills[1].getAttribute('aria-checked')).toBe('true');
      expect(el.textContent).not.toContain('Shared by a person');

      pills[2].click();
      fixture.detectChanges();
      expect(titles()).toEqual(['Granted']);
      expect(el.textContent).toContain('Shared by a person or granted to a role you have.');
    });

    it('filters the list view too, and keeps the filter across a layout switch', async () => {
      list.mockResolvedValue([
        summary({ skillId: 'S1', title: 'Mine' }),
        summary({ skillId: 'S2', title: 'Granted', isOwned: false }),
      ]);
      const { fixture, el } = await mount('list');
      const rowTitles = () => [...el.querySelectorAll('[data-testid="wf-list"] h3')].map(text);
      const cardTitles = () => [...el.querySelectorAll('[data-testid="wf-card"] h3')].map(text);
      const pills = () => [...el.querySelectorAll<HTMLButtonElement>('[data-testid="wf-filters"] [role="radio"]')];
      const layouts = () => [...el.querySelectorAll<HTMLButtonElement>('[data-testid="wf-layout"] [role="radio"]')];

      expect(rowTitles()).toEqual(['Mine', 'Granted']);
      pills()[2].click();
      fixture.detectChanges();
      expect(rowTitles()).toEqual(['Granted']);

      layouts()[0].click();
      fixture.detectChanges();
      expect(cardTitles()).toEqual(['Granted']);
      expect(pills()[2].getAttribute('aria-checked')).toBe('true');

      pills()[1].click();
      layouts()[1].click();
      fixture.detectChanges();
      expect(rowTitles()).toEqual(['Mine']);
    });

    it('says so when a filter shows nothing', async () => {
      list.mockResolvedValue([summary({ skillId: 'S1', title: 'Mine' })]);
      const { fixture, el } = await mount();
      el.querySelectorAll<HTMLButtonElement>('[data-testid="wf-filters"] [role="radio"]')[2].click();
      fixture.detectChanges();
      expect(el.textContent).toContain('No workflows here.');
      expect(el.querySelector('[data-testid="wf-card"]')).toBeNull();
    });

    it('switches to the list and remembers it on this device', async () => {
      list.mockResolvedValue([summary({ skillId: 'S1', title: 'Mine' })]);
      const { fixture, el } = await mount();
      const radios = [...el.querySelectorAll<HTMLButtonElement>('[data-testid="wf-layout"] [role="radio"]')];
      expect(radios.map((r) => r.querySelector('.sr-only')!.textContent!.trim())).toEqual(['Grid view', 'List view']);
      expect(radios.map((r) => r.getAttribute('aria-checked'))).toEqual(['true', 'false']);

      radios[1].click();
      fixture.detectChanges();
      expect(el.querySelector('[data-testid="wf-list"]')).not.toBeNull();
      expect(el.querySelector('[data-testid="wf-grid"]')).toBeNull();
      expect(localStorage.getItem('workflows-view-mode')).toBe('list');
    });

    it('offers no layout or filter until there are workflows', async () => {
      list.mockResolvedValue([]);
      const el = await render();
      expect(el.querySelector('[data-testid="wf-layout"]')).toBeNull();
      expect(el.querySelector('[data-testid="wf-filters"]')).toBeNull();
    });
  });

  for (const mode of ['grid', 'list'] as const) {
    it(`offers no Start on a workflow whose file can’t be read, and says why (${mode})`, async () => {
      list.mockResolvedValue([summary({ title: undefined, stepCount: undefined, version: undefined, problem: 'a step reads itself' })]);
      const el = await render(mode);
      expect(el.querySelector('[data-testid="wf-row-start"]')).toBeNull();
      expect(el.querySelector('[data-testid="wf-row-share"]')).toBeNull();
      expect(el.textContent).toContain('Can’t be read: a step reads itself');
    });
  }

  it('offers New, from blank or the template', async () => {
    list.mockResolvedValue([]);
    const el = await render();
    const hrefs = [...el.querySelectorAll<HTMLAnchorElement>('a')].map((a) => a.getAttribute('href'));
    expect(hrefs).toContain('/workflows/new');
    expect(hrefs).toContain('/workflows/new?template=proposal-review');
    expect(el.textContent).toContain('No workflows yet');
    expect(el.textContent).not.toMatch(/share/i);
  });

  it('shows the kept list at once on a return visit, and refreshes it behind that copy', async () => {
    list.mockResolvedValue([summary({ title: 'My review' })]);
    const first = TestBed.createComponent(WorkflowsPage);
    first.detectChanges();
    await settle(first);
    first.destroy();

    let answer!: (value: WorkflowSummary[]) => void;
    list.mockReturnValue(new Promise<WorkflowSummary[]>((resolve) => (answer = resolve)));
    const again = TestBed.createComponent(WorkflowsPage);
    again.detectChanges();
    const el = again.nativeElement as HTMLElement;
    expect(el.textContent).not.toContain('Loading workflows');
    expect(el.textContent).toContain('My review');
    expect(list).toHaveBeenCalledTimes(2);

    answer([summary({ title: 'My review, renamed' })]);
    await settle(again);
    expect(el.textContent).toContain('My review, renamed');
  });

  for (const [mode, shape] of [
    ['grid', 'cards'],
    ['list', 'rows'],
  ] as const) {
    it(`shows skeleton ${shape} on first load in the ${mode} view, hidden from screen readers, with a loading status`, async () => {
      list.mockReturnValue(new Promise<WorkflowSummary[]>(() => undefined));
      localStorage.setItem('workflows-view-mode', mode);
      const fixture = TestBed.createComponent(WorkflowsPage);
      fixture.detectChanges();
      const el = fixture.nativeElement as HTMLElement;

      expect(el.querySelector('[role="status"]')?.textContent?.trim()).toBe('Loading workflows…');
      const skeleton = el.querySelector('[data-testid="wf-skeleton"]')!;
      expect(skeleton.getAttribute('aria-hidden')).toBe('true');
      expect(skeleton.classList).toContain('animate-pulse');
      expect(skeleton.classList).toContain('motion-reduce:animate-none');
      expect(skeleton.querySelectorAll('li').length).toBe(3);
      expect(!!skeleton.querySelector('ul.grid')).toBe(mode === 'grid');
      const titleBar = skeleton.querySelector('li .h-3\\.5');
      expect(titleBar?.className).toContain('rounded-sm');
      expect(titleBar?.className).toContain('w-2/5');
      expect(el.querySelectorAll('li a').length).toBe(0);
    });
  }
});
