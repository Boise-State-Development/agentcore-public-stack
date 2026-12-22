import { TestBed } from '@angular/core/testing';
import { CodingToolsSetupComponent } from './coding-tools-setup.component';
import { KEY_FILE } from './coding-tool-snippets';

describe('CodingToolsSetupComponent', () => {
  function build() {
    TestBed.resetTestingModule();
    const fixture = TestBed.createComponent(CodingToolsSetupComponent);
    fixture.componentRef.setInput('baseUrl', 'https://ai.example.edu/api');
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const select = (id: string) => {
      el.querySelector<HTMLButtonElement>(`#coding-tool-tab-${id}`)!.click();
      fixture.detectChanges();
    };
    const panel = () => el.querySelector('#coding-tool-panel')!;
    return { fixture, el, select, panel };
  }

  afterEach(() => TestBed.resetTestingModule());

  it('shows the key-file step, the routes table and the /v1/models command', () => {
    const { el } = build();
    expect(el.querySelector('#coding-tools-step-key')!.textContent).toContain('Save your key in one file');
    expect(el.textContent).toContain(KEY_FILE);
    const rows = el.querySelectorAll('[data-testid="gateway-routes"] tbody tr');
    expect(rows.length).toBe(3);
    expect(rows[2].textContent).toContain('/v1/responses');
    expect(rows[2].textContent).toContain('Codex');
    const snippets = Array.from(el.querySelectorAll('[data-testid="coding-tool-snippet"]')).map(
      (c) => c.textContent!,
    );
    expect(snippets.some((s) => s.includes('curl -s https://ai.example.edu/api/v1/models'))).toBe(
      true,
    );
  });

  it('carries the key, expiry, quota and Haiku notes', () => {
    const { el } = build();
    expect(el.textContent).toContain('Use the same key in every tool.');
    expect(el.textContent).toContain('Keys expire after 90 days.');
    expect(el.textContent).toContain('Coding tools use quota fast.');
    expect(el.textContent).toContain('Haiku 5.5');
  });

  it('opens on Claude Code with its settings file, check steps, snags and docs', () => {
    const { panel } = build();
    const p = panel();
    expect(p.textContent).toContain('~/.claude/settings.json');
    expect(p.querySelector('[data-testid="coding-tool-snippet"]')!.textContent).toContain(
      '"ANTHROPIC_BASE_URL": "https://ai.example.edu/api"',
    );
    expect(p.querySelector('[data-testid="coding-tool-tested"]')).not.toBeNull();
    expect(p.querySelector('[data-testid="coding-tool-check"]')!.textContent).toContain('/status');
    expect(p.querySelector('[data-testid="coding-tool-snags"]')!.textContent).toContain(
      'hasCompletedOnboarding',
    );
    // Backticked text renders as <code>.
    const codes = Array.from(p.querySelectorAll('[data-testid="coding-tool-intro"] code')).map(
      (c) => c.textContent,
    );
    expect(codes).toContain('~/.claude/settings.json');
  });

  it('opens every doc link in a new tab, safely, with a screen-reader hint', () => {
    const { panel } = build();
    const links = panel().querySelectorAll<HTMLAnchorElement>('[data-testid="coding-tool-docs"] a');
    expect(links.length).toBeGreaterThan(0);
    for (const a of Array.from(links)) {
      expect(a.getAttribute('href')).toMatch(/^https:\/\//);
      expect(a.getAttribute('target')).toBe('_blank');
      expect(a.getAttribute('rel')).toBe('noopener noreferrer');
      expect(a.textContent).toContain('(opens in a new tab)');
    }
  });

  it('shows two files for Codex, the profile and the shell line', () => {
    const { select, panel } = build();
    select('codex');
    const blocks = panel().querySelectorAll('[data-testid="coding-tool-snippet"]');
    expect(blocks.length).toBe(2);
    expect(blocks[0].textContent).toContain('wire_api = "responses"');
    expect(blocks[1].textContent).toContain('export GATEWAY_API_KEY=');
    expect(panel().textContent).toContain('~/.codex/gateway.config.toml');
  });

  it('marks Cursor as untested and warns about its servers', () => {
    const { select, panel } = build();
    select('cursor');
    expect(panel().querySelector('[data-testid="coding-tool-untested"]')).not.toBeNull();
    expect(panel().querySelector('[data-testid="coding-tool-tested"]')).toBeNull();
    expect(panel().textContent).toContain('through its own servers');
  });

  it('moves between tool tabs with the arrow keys', () => {
    const { fixture, el } = build();
    const list = el.querySelector<HTMLElement>('[role="tablist"]')!;
    list.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    fixture.detectChanges();
    expect(el.querySelector('#coding-tool-tab-opencode')!.getAttribute('aria-selected')).toBe(
      'true',
    );
    list.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    list.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    fixture.detectChanges();
    expect(el.querySelector('#coding-tool-tab-openai-python')!.getAttribute('aria-selected')).toBe(
      'true',
    );
  });

  it('copies a code block and announces it', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    const { fixture, el } = build();
    el.querySelector<HTMLButtonElement>('[aria-label="Copy ~/.claude/settings.json"]')!.click();
    await Promise.resolve();
    fixture.detectChanges();
    expect(writeText.mock.calls[0][0]).toContain('"apiKeyHelper"');
    expect(el.querySelector('[data-testid="copy-status"]')!.textContent!.trim()).toBe('Copied');
  });
});
