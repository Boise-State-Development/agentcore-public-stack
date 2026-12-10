import { provideHttpClient } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { WorkflowsPage } from './workflows.page';
import { WorkflowSummary } from './workflow.models';
import { WorkflowStartService } from '../services/workflows/workflow-start.service';
import { WorkflowsApiService } from '../services/workflows/workflows-api.service';

function summary(overrides: Partial<WorkflowSummary>): WorkflowSummary {
  return { skillId: 'SKL', skillName: 'Carrier', name: 'review', isOwned: true, designerMade: true, title: 'Review', version: 1, stepCount: 2, ...overrides };
}

describe('WorkflowsPage', () => {
  let list: ReturnType<typeof vi.fn>;
  let start: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    start = vi.fn().mockResolvedValue('new-session');
    TestBed.configureTestingModule({
      imports: [WorkflowsPage],
      providers: [provideRouter([]), provideHttpClient(), { provide: WorkflowStartService, useValue: { start } }],
    });
    list = vi.spyOn(TestBed.inject(WorkflowsApiService), 'listQuietly') as unknown as ReturnType<typeof vi.fn>;
  });

  async function settle(fixture: ReturnType<typeof TestBed.createComponent<WorkflowsPage>>): Promise<void> {
    for (let i = 0; i < 3; i++) {
      await new Promise((resolve) => setTimeout(resolve));
      await fixture.whenStable();
      fixture.detectChanges();
    }
  }

  async function render(): Promise<HTMLElement> {
    const fixture = TestBed.createComponent(WorkflowsPage);
    fixture.detectChanges();
    await settle(fixture);
    return fixture.nativeElement as HTMLElement;
  }

  it('lists yours first, then the ones you can use, each opening its designer', async () => {
    list.mockResolvedValue([
      summary({ skillId: 'S2', title: 'Granted review', isOwned: false, stepCount: 3, version: 4 }),
      summary({ skillId: 'S1', title: 'My review', stepCount: 4, version: 2 }),
    ]);
    const el = await render();

    const headings = [...el.querySelectorAll('h2')].map((h) => h.textContent!.replace(/\s+/g, ' ').trim());
    expect(headings).toEqual(['Yours 1', 'Shared with you 1']);
    const links = [...el.querySelectorAll<HTMLAnchorElement>('li a')];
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
    const el = await render();

    const rows = [...el.querySelectorAll('li')];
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
    const el = await render();

    const rows = [...el.querySelectorAll('li')].map((li) => li.textContent!.replace(/\s+/g, ' ').trim());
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
    const el = await render();

    const starts = [...el.querySelectorAll<HTMLButtonElement>('[data-testid="wf-row-start"]')];
    // The accessible name follows the visible label, plus the title for screen readers.
    expect(starts.map((b) => b.textContent!.replace(/\s+/g, ' ').trim())).toEqual(['Start Mine', 'Start Edit me', 'Start Use me']);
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
    const fixture = TestBed.createComponent(WorkflowsPage);
    fixture.detectChanges();
    await settle(fixture);
    const el = fixture.nativeElement as HTMLElement;
    const starts = () => [...el.querySelectorAll<HTMLButtonElement>('[data-testid="wf-row-start"]')];

    starts()[0].click();
    fixture.detectChanges();
    expect(starts().map((b) => b.disabled)).toEqual([true, true]);
    // The busy state is in the accessible name too.
    expect(starts()[0].textContent!.replace(/\s+/g, ' ').trim()).toBe('Opening… Mine');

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
    const el = await render();

    const rows = [...el.querySelectorAll('li')];
    expect(rows.map((li) => li.querySelector('a')!.getAttribute('href'))).toEqual([
      '/workflows/S1/review',
      '/workflows/S2/review',
      '/workflows/S3/review',
      '/workflows/S4/review',
    ]);
    const labels = rows.map((li) => li.querySelector('[data-testid="wf-row-open"]')!.textContent!.trim());
    expect(labels).toEqual(['Open', 'Open', 'View', 'View']);
  });

  it('offers no Start on a workflow whose file can’t be read', async () => {
    list.mockResolvedValue([summary({ title: undefined, stepCount: undefined, version: undefined, problem: 'a step reads itself' })]);
    const el = await render();
    expect(el.querySelector('[data-testid="wf-row-start"]')).toBeNull();
  });

  it('says why a workflow whose file no longer parses can’t be read', async () => {
    list.mockResolvedValue([summary({ title: undefined, stepCount: undefined, version: undefined, problem: 'a step reads itself' })]);
    const el = await render();
    expect(el.textContent).toContain('Can’t be read: a step reads itself');
  });

  it('offers New, from blank or the template; Share lives in the designer', async () => {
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

  it('shows skeleton rows on first load, hidden from screen readers, with a status that says it is loading', async () => {
    list.mockReturnValue(new Promise<WorkflowSummary[]>(() => undefined));
    const fixture = TestBed.createComponent(WorkflowsPage);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;

    expect(el.querySelector('[role="status"]')?.textContent?.trim()).toBe('Loading workflows…');
    const skeleton = el.querySelector('[aria-hidden="true"].animate-pulse');
    expect(skeleton?.querySelectorAll('li').length).toBe(3);
    expect(skeleton?.classList).toContain('motion-reduce:animate-none');
    const titleBar = skeleton?.querySelector('li .h-3\\.5');
    expect(titleBar?.className).toContain('rounded-sm');
    expect(titleBar?.className).toContain('w-2/5');
    expect(el.querySelectorAll('li a').length).toBe(0);
  });
});
