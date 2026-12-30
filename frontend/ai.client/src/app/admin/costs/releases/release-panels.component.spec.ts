import { afterEach, describe, expect, it } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { Type } from '@angular/core';
import { provideRouter } from '@angular/router';
import { ReleaseKpiCardsComponent } from './release-kpi-cards.component';
import { ReleaseCompareHeaderComponent } from './release-compare-header.component';
import { ReleaseQualityPanelComponent } from './release-quality-panel.component';
import { ReleaseToolsTableComponent } from './release-tools-table.component';
import { ReleaseCallKindsTableComponent } from './release-call-kinds-table.component';
import { ReleaseGroupsTableComponent } from './release-groups-table.component';
import { ReleaseVersionStripComponent } from './release-version-strip.component';
import { ReadoutGroup, ReadoutKpi } from '../models';
import { unitChips } from './release-ledger.util';
import { readoutFixture, versionsFixture } from '../../../../testing/release-ledger.fixtures';

function render<T>(component: Type<T>, inputs: Record<string, unknown>) {
  TestBed.resetTestingModule();
  TestBed.configureTestingModule({ providers: [provideRouter([])] });
  const fixture = TestBed.createComponent(component);
  for (const [name, value] of Object.entries(inputs)) fixture.componentRef.setInput(name, value);
  fixture.detectChanges();
  return fixture;
}

const text = (el: Element | null): string => (el?.textContent ?? '').replace(/\s+/g, ' ').trim();

afterEach(() => TestBed.resetTestingModule());

describe('ReleaseKpiCardsComponent', () => {
  it('puts cost per turn first as baseline → candidate (Δ), broken out per model', () => {
    const fixture = render(ReleaseKpiCardsComponent, { readout: readoutFixture() });
    const el: HTMLElement = fixture.nativeElement;
    const headline = text(el.querySelector('section > div'));
    expect(headline).toContain('Cost per turn');
    expect(headline).toContain('$0.00865 → to $0.0123');
    expect(headline).toContain('+41.7%');
    expect(headline).toContain('n 956 / 117 turns');
    expect(text(el.querySelector('table'))).toContain('us.anthropic.claude-haiku-5-5');
  });

  it('renders a delta under its floor as "—" with its n, never as a number', () => {
    const fixture = render(ReleaseKpiCardsComponent, { readout: readoutFixture() });
    const card = fixture.nativeElement.querySelector('[data-kpi="emptyAnswerShare"]');
    expect(text(card.querySelector('[data-testid="kpi-delta"]'))).toBe('Δ —, not comparable');
    expect(text(card.querySelector('[data-testid="kpi-n"]'))).toBe('n 900 / 14 turns with an outcome, under floor');
    expect(text(card)).toContain('0.40% → to —');
  });

  it('writes the direction out, so colour is never the only signal', () => {
    const fixture = render(ReleaseKpiCardsComponent, { readout: readoutFixture() });
    const card = fixture.nativeElement.querySelector('[data-kpi="cacheEfficiency"]');
    expect(text(card.querySelector('[data-testid="kpi-delta"]'))).toBe('Δ −3.3%, worse');
  });

  it('shows first-token percentiles from the readout’s latency block', () => {
    const fixture = render(ReleaseKpiCardsComponent, { readout: readoutFixture() });
    expect(text(fixture.nativeElement)).toContain('2,030 ms → 2,714 ms');
  });

  it('shows the per-build prelude stages and colours only what the bundle flagged', () => {
    const readout = {
      ...readoutFixture(),
      prelude: {
        available: true,
        scope: 'version' as const,
        stages: {
          preludeTotalMs: { p50: [957, 1042], p90: [1738, 1443], n: [2563, 556], deltaMs: 85, moved: 'worse' as const },
          agentBuildMs: { p50: [317, 314], p90: [600, 590], n: [2563, 556], deltaMs: -3, moved: null },
        },
        moved: [{ stage: 'preludeTotalMs', deltaMs: 85, direction: 'worse' as const }],
        rule: { minMs: 30, minRelative: 0.05, minN: 200 },
        mix: { turns: [2563, 556], assistantShare: [0.2, 0.19], resumeShare: [0.02, 0.01] },
      },
    };
    const fixture = render(ReleaseKpiCardsComponent, { readout });
    const panel = fixture.nativeElement.querySelector('[data-testid="release-prelude"]');
    expect(text(panel)).toContain('by version');
    expect(text(panel)).toContain('more than 30 ms or 5%');
    expect(text(panel)).toContain('Agent turns 20.0% → 19.0%');
    expect(text(panel.querySelector('[data-stage="preludeTotalMs"]'))).toContain('957 ms → 1,042 ms');
    expect(text(panel.querySelector('[data-stage="preludeTotalMs"]'))).toContain('+85 ms, worse');
    expect(text(panel.querySelector('[data-stage="agentBuildMs"]'))).toContain('-3 ms, no direction');
  });

  it('leaves the prelude panel out when the readout has none', () => {
    const fixture = render(ReleaseKpiCardsComponent, { readout: readoutFixture() });
    expect(fixture.nativeElement.querySelector('[data-testid="release-prelude"]')).toBeNull();
  });
});

describe('ReleaseCompareHeaderComponent', () => {
  const chips = unitChips(versionsFixture(), 'build');

  it('shows the mix-shift warning and every caveat, and no KPI value', () => {
    const fixture = render(ReleaseCompareHeaderComponent, { readout: readoutFixture(), chips });
    const el: HTMLElement = fixture.nativeElement;
    expect(text(el.querySelector('[data-testid="mix-shift"]'))).toContain('us.anthropic.claude-haiku-5-5: 45.0% → 92.0% of calls');
    const caveats = el.querySelectorAll('[data-testid="caveats"] li');
    expect(caveats.length).toBe(2);
    expect(text(caveats[0])).toContain('no_full_day');
    expect(text(el)).not.toContain('$0.00865');
  });

  it('lists only models at 5% of calls or more, and counts the rest', () => {
    const readout = readoutFixture({
      mixShift: {
        warn: true,
        models: {
          'us.anthropic.claude-haiku-5-5': [0.45, 0.92],
          'us.openai.gpt-5.6-sol': [0, 0.0072],
          'us.moonshotai.kimi-k3': [0.01, 0.0064],
        },
        activeUsers: [4, 3],
      },
    });
    const fixture = render(ReleaseCompareHeaderComponent, { readout, chips });
    const box = text(fixture.nativeElement.querySelector('[data-testid="mix-shift"]'));
    expect(box).toContain('us.anthropic.claude-haiku-5-5');
    expect(box).not.toContain('gpt-5.6-sol');
    expect(box).toContain('2 other models under 5% of calls in both windows.');
  });

  it('omits the warning when the mix held', () => {
    const readout = readoutFixture({ mixShift: { warn: false, models: {}, activeUsers: [4, 4] } });
    const fixture = render(ReleaseCompareHeaderComponent, { readout, chips });
    expect(fixture.nativeElement.querySelector('[data-testid="mix-shift"]')).toBeNull();
  });

  it('offers only units before the candidate as a baseline', () => {
    const fixture = render(ReleaseCompareHeaderComponent, { readout: readoutFixture(), chips });
    const options = [...fixture.nativeElement.querySelectorAll('#release-baseline option')].map(o => (o as HTMLOptionElement).value);
    expect(options).toEqual(['', '1.33.0#f200a6a3514248d3', '1.33.0#git-0123456789ab']);
  });
});

describe('ReleaseQualityPanelComponent', () => {
  it('shows the eval table verbatim and thumbs as counts below the floor', () => {
    const fixture = render(ReleaseQualityPanelComponent, { readout: readoutFixture() });
    const el: HTMLElement = fixture.nativeElement;
    const cells = [...el.querySelectorAll('tbody tr')].map(r => [...r.children].map(c => text(c)));
    expect(cells).toContainEqual(['tool_selection', '9', '9', '9', '0', '0', '1.000', 'pass']);
    expect(text(el)).toContain('No eval run published for this unit.');
    expect(text(el)).toContain('11 pass, 0 fail, 6 skip, 1 observed');
    const thumbs = text(el.querySelector('[data-testid="thumbs"]'));
    expect(thumbs).toContain('Baseline: 3 up, 1 down, below floor (n=4)');
    expect(thumbs).not.toMatch(/down rate/);
  });

  it('links each eval run to the Evaluations page, filtered to its build', () => {
    const fixture = render(ReleaseQualityPanelComponent, { readout: readoutFixture() });
    const link = fixture.nativeElement.querySelector('[data-testid="eval-link"]') as HTMLAnchorElement;
    const url = new URL(link.href);
    expect(url.pathname).toBe('/admin/evaluations');
    const run = readoutFixture().quality.eval.candidate[0];
    expect(url.searchParams.get('build')).toBe(run.build);
    expect(url.searchParams.get('model')).toBe(run.modelId);
    expect(url.searchParams.get('run')).toBe(run.startedAt);
  });

  it('has no overall quality score anywhere (D6)', () => {
    const fixture = render(ReleaseQualityPanelComponent, { readout: readoutFixture() });
    expect(text(fixture.nativeElement).toLowerCase()).not.toMatch(/score/);
  });
});

describe('ReleaseToolsTableComponent', () => {
  it('sorts by estimated dollars, prints pairs, and flags rows whose payload was not measured', () => {
    const fixture = render(ReleaseToolsTableComponent, { tools: readoutFixture().tools, notMeasured: ['awaitingUser'] });
    const rows = fixture.nativeElement.querySelectorAll('tbody tr');
    expect(text(rows[0])).toContain('browse_web');
    expect(text(rows[0])).toContain('4.0% → 9.0%');
    expect(text(rows[1])).toContain('fetch_url_content (payload not measured)');
    // A window from before the census weighed results reads "—", never "0 chars" or "$0.00".
    expect(text(rows[1])).toContain('— → 6,100 chars');
    expect(text(rows[1])).toContain('— → $0.0500');
    expect(text(rows[1])).toContain('310');
    expect(text(fixture.nativeElement)).toContain('Not recorded by the tool census yet: awaiting-user share.');
  });
});

describe('ReleaseCallKindsTableComponent', () => {
  it('lists chat as the turn KPIs and the other kinds as calls, with "—" before the split', () => {
    const fixture = render(ReleaseCallKindsTableComponent, { kinds: readoutFixture().callKinds });
    const chat = fixture.nativeElement.querySelector('[data-kind="chat"]');
    const prompt = fixture.nativeElement.querySelector('[data-kind="workflow_prompt"]');
    expect(text(chat)).toContain('Chat (turn KPIs)');
    expect(text(prompt)).toContain('Workflow prompt step');
    expect(text(prompt)).toContain('0 → 45');
    // A baseline whose rows predate the split reads "—", never "$0.00".
    expect(text(prompt)).toContain('— → $0.760');
    expect(text(prompt)).toContain('— → 12,000 ms');
  });
});

describe('ReleaseKpiCardsComponent hints', () => {
  it('says the turn KPIs read chat calls only', () => {
    const fixture = render(ReleaseKpiCardsComponent, { readout: readoutFixture() });
    const card = fixture.nativeElement.querySelector('[data-kpi="meanFirstTokenMs"]');
    expect(text(card)).toContain('Chat calls only');
    expect(text(card)).toContain('chat calls');
  });
});

describe('ReleaseVersionStripComponent', () => {
  it('marks the candidate as pressed and labels the baseline', () => {
    const fixture = render(ReleaseVersionStripComponent, {
      chips: unitChips(versionsFixture(), 'build'),
      unit: 'build',
      candidateKey: '1.33.0#d5ead33e05f3e229',
      baselineKey: '1.33.0#f200a6a3514248d3',
    });
    const buttons = [...fixture.nativeElement.querySelectorAll('button')] as HTMLButtonElement[];
    const pressed = buttons.filter(b => b.getAttribute('aria-pressed') === 'true');
    expect(pressed.length).toBe(1);
    expect(pressed[0].getAttribute('aria-label')).toContain('1.33.0#d5ead33e05f3e229, candidate');
    expect(text(buttons[1])).toContain('Baseline');
    expect(buttons[0].getAttribute('aria-label')).toContain('attributed by the deploy-time map');
  });

  it('emits the chosen chip as the candidate', () => {
    const fixture = render(ReleaseVersionStripComponent, { chips: unitChips(versionsFixture(), 'build'), unit: 'build' });
    const emitted: string[] = [];
    fixture.componentInstance.candidateChange.subscribe(k => emitted.push(k));
    (fixture.nativeElement.querySelector('button') as HTMLButtonElement).click();
    expect(emitted).toEqual(['1.33.0#git-0123456789ab']);
  });
});

describe('ReleaseGroupsTableComponent', () => {
  it('shows what a compaction level costs per turn on each model', () => {
    const kpi = (baseline: number, candidate: number, delta: number): ReadoutKpi =>
      ({ baseline, candidate, delta, n: [400, 380] }) as ReadoutKpi;
    const groups: ReadoutGroup[] = [
      {
        id: 'sooner/us.anthropic.claude-haiku-5-5',
        calls: [900, 850],
        turns: [400, 380],
        cost: [4, 3.8],
        costPerTurn: kpi(0.01, 0.01, 0),
        wastePerTurn: kpi(0, 0, 0),
        toolErrorRate: [null, null],
      },
    ];
    const fixture = render(ReleaseGroupsTableComponent, { heading: 'Compaction levels', idLabel: 'Level / model', groups });
    const el: HTMLElement = fixture.nativeElement;
    expect(text(el.querySelector('h3'))).toBe('Compaction levels');
    expect(text(el.querySelector('thead th'))).toBe('Level / model');
    expect(text(el.querySelector('tbody th'))).toBe('sooner/us.anthropic.claude-haiku-5-5');
    expect(text(el.querySelector('tbody'))).toContain('400 → 380');
  });
});
