import { Component, input } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ContextMeterComponent, formatTokens } from './context-meter.component';
import { ChatStateService } from '../../services/chat/chat-state.service';
import { QuotaStatusService } from '../../../services/quota/quota-status.service';
import type { QuotaStatus } from '../../../services/quota/quota-status.model';
import { environment } from '../../../../environments/environment';
import { FEATURES } from '../../../services/features';
import { LongContextControlComponent } from './long-context-control.component';
import type { ContextBreakdown } from '../../services/models/content-types';

@Component({ selector: 'app-long-context-control', template: '<button type="button">Keep more</button>' })
class LongContextControlStub {
  readonly sessionId = input.required<string>();
  readonly hasLimit = input(true);
}

function quota(overrides: Partial<QuotaStatus> = {}): QuotaStatus {
  return {
    configured: true,
    unlimited: false,
    tierName: 'Standard',
    matchedBy: 'jwt_role:Faculty',
    monthlyLimit: 10,
    currentUsage: 2.5,
    remaining: 7.5,
    usagePercentage: 25,
    periodType: 'monthly',
    resetInfo: 'Quota resets in 12 day(s)',
    hasActiveOverride: false,
    ...overrides,
  };
}

interface Harness {
  segments: () => { key: string; label: string; tokens: number; pct: number; children: { label: string }[] }[];
  quotaInfo: () => { pctLabel: string; usageLabel: string; limitLabel: string; remainingLabel: string; periodLabel: string } | null;
  quotaUnlimited: () => boolean;
  quotaPctClass: () => string;
  triggerAriaLabel: () => string;
  ringEmpty: () => boolean;
  ringStrokeClass: () => string;
  open: () => boolean;
  toggle: () => void;
  close: () => void;
}

describe('ContextMeterComponent', () => {
  let quotaValue: QuotaStatus | undefined;
  let breakdown: ContextBreakdown | null;
  let contextTokens: number;
  let contextWindow: number;
  let longContextThreshold: number;
  let compactionSettings: boolean;

  function build(pinnedTo: string | null = null): { c: Harness; el: HTMLElement; detect: () => void } {
    const chatStub = {
      costDollars: () => 0.4175,
      costDollarsFor: () => 0.4175,
      contextTokens: () => contextTokens,
      contextTokensFor: () => contextTokens,
      contextWindowSize: () => contextWindow,
      contextWindowFor: () => contextWindow,
      contextPct: () => (contextTokens / contextWindow) * 100,
      contextPctFor: () => (contextTokens / contextWindow) * 100,
      contextBreakdown: () => breakdown,
      contextBreakdownFor: () => breakdown,
      longContextThreshold: () => longContextThreshold,
      longContextThresholdFor: () => longContextThreshold,
      viewedSessionId: () => 's1',
    };
    const quotaStub = { status: { value: () => quotaValue } };
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [
        { provide: ChatStateService, useValue: chatStub },
        { provide: QuotaStatusService, useValue: quotaStub },
        { provide: FEATURES, useValue: { ...environment.features, compactionSettings } },
      ],
    });
    TestBed.overrideComponent(ContextMeterComponent, {
      remove: { imports: [LongContextControlComponent] },
      add: { imports: [LongContextControlStub] },
    });
    const fixture = TestBed.createComponent(ContextMeterComponent);
    fixture.componentRef.setInput('sessionId', pinnedTo);
    fixture.detectChanges();
    return {
      c: fixture.componentInstance as unknown as Harness,
      el: fixture.nativeElement as HTMLElement,
      detect: () => fixture.detectChanges(),
    };
  }

  beforeEach(() => {
    quotaValue = quota();
    breakdown = null;
    contextTokens = 20_000;
    contextWindow = 200_000;
    longContextThreshold = 0;
    compactionSettings = false;
  });

  afterEach(() => TestBed.resetTestingModule());

  describe('keeping more of a conversation', () => {
    const control = (pinnedTo: string | null = null) => {
      const built = build(pinnedTo);
      built.c.toggle();
      built.detect();
      return { ...built, control: built.el.querySelector('app-long-context-control') };
    };

    it('is offered on a model with a long-context price, only while the feature is on', () => {
      longContextThreshold = 100_000;
      expect(control().control).toBeNull();
      compactionSettings = true;
      expect(control().control).not.toBeNull();
      longContextThreshold = 0;
      expect(control().control).toBeNull();
    });

    it('is never offered on a pinned preview session', () => {
      longContextThreshold = 100_000;
      compactionSettings = true;
      expect(control('preview-1').control).toBeNull();
    });

    it('stays open for a click in the dialog it opened, and closes for one elsewhere', () => {
      longContextThreshold = 100_000;
      compactionSettings = true;
      const { c } = control();
      const overlay = document.createElement('div');
      overlay.className = 'cdk-overlay-container';
      const confirm = overlay.appendChild(document.createElement('button'));
      document.body.append(overlay);
      // The dialog is gone from the page by the time the meter hears about the click.
      confirm.addEventListener('click', () => confirm.remove());
      confirm.click();
      expect(c.open()).toBe(true);
      overlay.remove();
      document.body.click();
      expect(c.open()).toBe(false);
    });
  });

  describe('formatTokens', () => {
    it('abbreviates thousands and millions', () => {
      expect(formatTokens(950)).toBe('950');
      expect(formatTokens(12_516)).toBe('12.5k');
      expect(formatTokens(200_000)).toBe('200k');
      expect(formatTokens(1_000_000)).toBe('1M');
      expect(formatTokens(-5)).toBe('0');
    });
  });

  describe('breakdown', () => {
    it('is empty without a breakdown, so the bar shows usage alone', () => {
      expect(build().c.segments()).toEqual([]);
    });

    it('takes Messages as the residual against the billed total', () => {
      breakdown = {
        total: 19_500,
        partitions: [
          { key: 'system', label: 'System instructions', tokens: 3_000 },
          { key: 'tools', label: 'Tools', tokens: 12_000 },
          { key: 'messages', label: 'Messages', tokens: 4_500 },
        ],
      };
      const segs = build().c.segments();
      expect(segs.map((s) => [s.key, s.tokens])).toEqual([
        ['system', 3_000],
        ['tools', 12_000],
        ['messages', 5_000],
      ]);
      expect(segs.reduce((sum, s) => sum + s.tokens, 0)).toBe(contextTokens);
      expect(segs[1].pct).toBeCloseTo(6);
    });

    it('shows the breakdown as measured when the fixed partitions exceed the billed total', () => {
      contextTokens = 10_000;
      breakdown = {
        total: 19_500,
        partitions: [
          { key: 'system', label: 'System instructions', tokens: 3_000 },
          { key: 'tools', label: 'Tools', tokens: 12_000 },
          { key: 'messages', label: 'Messages', tokens: 4_500 },
        ],
      };
      expect(build().c.segments().find((s) => s.key === 'messages')?.tokens).toBe(4_500);
    });

    it('drops empty partitions and sorts children largest first', () => {
      breakdown = {
        total: 20_000,
        partitions: [
          { key: 'system', label: 'System instructions', tokens: 3_000 },
          { key: 'skills', label: 'Skills', tokens: 0 },
          {
            key: 'tools',
            label: 'Tools',
            tokens: 12_000,
            children: [
              { key: 'builtin', label: 'Built-in', tokens: 2_000 },
              { key: 'mcp:canvas', label: 'Canvas', tokens: 10_000 },
            ],
          },
          { key: 'messages', label: 'Messages', tokens: 5_000 },
        ],
      };
      const segs = build().c.segments();
      expect(segs.map((s) => s.key)).toEqual(['system', 'tools', 'messages']);
      expect(segs[1].children.map((c) => c.label)).toEqual(['Canvas', 'Built-in']);
    });

    it('renders an unknown partition key rather than dropping it', () => {
      breakdown = {
        total: 20_000,
        partitions: [
          { key: 'future', label: 'Something new', tokens: 1_000 },
          { key: 'messages', label: 'Messages', tokens: 19_000 },
        ],
      };
      expect(build().c.segments()[0].label).toBe('Something new');
    });
  });

  describe('ring', () => {
    it('signals urgency by colour alone, never a percentage on the line', () => {
      const calm = build();
      expect(calm.c.ringStrokeClass()).toContain('success');
      const calmText = calm.el.querySelector('button')?.textContent?.trim();

      contextTokens = 150_000; // 75%
      const filling = build();
      expect(filling.c.ringStrokeClass()).toContain('warning');
      expect(filling.el.querySelector('button')?.textContent?.trim()).toBe(calmText);
      expect(filling.el.querySelector('button')?.textContent?.trim()).toBe('');

      contextTokens = 190_000; // 95%
      expect(build().c.ringStrokeClass()).toContain('danger');
    });

    it('summarizes context and cost for assistive tech', () => {
      expect(build().c.triggerAriaLabel()).toBe(
        'Context window 10% full (20k of 200k tokens), conversation cost $0.4175. Show details',
      );
    });
  });

  describe('long-context pricing', () => {
    // Claude Haiku 5.5: a 100K pricing line, which is also its compaction window.
    beforeEach(() => {
      contextWindow = 100_000;
      longContextThreshold = 100_000;
    });

    function panelText(): string {
      const { c, el, detect } = build();
      c.toggle();
      detect();
      return el.querySelector('#context-meter-panel')?.textContent ?? '';
    }

    it('names the pricing line instead of reading past 100% full', () => {
      contextTokens = 119_700;
      const text = panelText();
      expect(text).toContain('(long-context pricing)');
      expect(text).not.toContain('120%');
      expect(text).toContain("This turn's prompt was over 100k tokens");
    });

    it('says the same to assistive tech', () => {
      contextTokens = 119_700;
      expect(build().c.triggerAriaLabel()).toBe(
        'Context over long-context pricing (119.7k of 100k tokens), conversation cost $0.4175. Show details',
      );
    });

    it('keeps the percentage under the line and says where the line is', () => {
      contextTokens = 60_000;
      const text = panelText();
      expect(text).toContain('(60%)');
      expect(text).toContain('Prompts over 100k tokens are billed at');
      expect(text).not.toContain("This turn's prompt was over");
    });

    it('is still standard exactly at the line', () => {
      contextTokens = 100_000;
      expect(panelText()).not.toContain('(long-context pricing)');
    });

    it('says nothing about pricing on a model with one rate card', () => {
      longContextThreshold = 0;
      contextTokens = 119_700;
      const text = panelText();
      expect(text).not.toContain('long-context');
      expect(text).toContain('(120%)');
    });
  });

  describe('before anything is measured', () => {
    beforeEach(() => {
      contextTokens = 0;
      contextWindow = 0;
    });

    it('still renders the trigger, so it never shifts the model picker in later', () => {
      const { c, el } = build();
      expect(el.querySelector('button')).not.toBeNull();
      expect(el.querySelector('svg')).not.toBeNull();
      // No stray round-cap dot on an empty ring.
      expect(c.ringEmpty()).toBe(true);
    });

    it('opens to an empty context section above the cost', () => {
      const { c, el, detect } = build();
      c.toggle();
      detect();
      const text = el.querySelector('#context-meter-panel')?.textContent ?? '';
      expect(text).toContain('Not measured yet');
      expect(text).toContain('This conversation');
      expect(c.triggerAriaLabel()).toContain('not measured yet');
    });
  });

  describe('panel', () => {
    it('opens on press and closes on Escape', () => {
      const { c, el, detect } = build();
      expect(el.querySelector('#context-meter-panel')).toBeNull();

      c.toggle();
      detect();
      expect(c.open()).toBe(true);
      expect(el.querySelector('#context-meter-panel')?.textContent).toContain('This conversation');
      expect(el.querySelector('button')?.getAttribute('aria-expanded')).toBe('true');

      c.close();
      detect();
      expect(el.querySelector('#context-meter-panel')).toBeNull();
    });

    it('lists each partition and the free space', () => {
      breakdown = {
        total: 20_000,
        partitions: [
          { key: 'system', label: 'System instructions', tokens: 3_000 },
          { key: 'messages', label: 'Messages', tokens: 17_000 },
        ],
      };
      const { c, el, detect } = build();
      c.toggle();
      detect();
      const text = el.querySelector('#context-meter-panel')?.textContent ?? '';
      expect(text).toContain('System instructions');
      expect(text).toContain('Free space');
      expect(text).toContain('180k');
      expect(text).toContain('$0.4175');
    });
  });

  describe('quota', () => {
    it('exposes quota labels for a normal tier', () => {
      const q = build().c.quotaInfo()!;
      expect(q.pctLabel).toBe('25%');
      expect(q.usageLabel).toBe('$2.50');
      expect(q.limitLabel).toBe('$10.00');
      expect(q.remainingLabel).toBe('$7.50');
      expect(q.periodLabel).toBe('Monthly');
    });

    it('turns the percentage red at/above 90%', () => {
      quotaValue = quota({ usagePercentage: 95, currentUsage: 9.5, remaining: 0.5 });
      expect(build().c.quotaPctClass()).toContain('danger');
    });

    it('reports unlimited with no figures', () => {
      quotaValue = quota({ unlimited: true, monthlyLimit: null });
      const c = build().c;
      expect(c.quotaInfo()).toBeNull();
      expect(c.quotaUnlimited()).toBe(true);
    });
  });
});
