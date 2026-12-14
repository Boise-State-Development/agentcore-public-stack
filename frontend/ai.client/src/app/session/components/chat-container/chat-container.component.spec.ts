import { afterEach, describe, it, expect, vi } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';

import { ChatContainerComponent } from './chat-container.component';
import { Agent } from '../../../agents/models/agent.model';
import { ListingState } from '../../../agents/models/store.model';
import { MessageMapService } from '../../services/session/message-map.service';
import { WorkflowRunStateService } from '../../services/handoff/workflow-run-state.service';
import type { WorkflowRunView } from '../../services/handoff/workflow-run.models';
import type { Assistant } from '../../../assistants/models/assistant.model';
import { provideMarkdown } from 'ngx-markdown';

/**
 * The foot-of-conversation feedback link is offered for **published** marketplace agents
 * and nothing else (D15.3 — you may report what the store offered you). The backend gate
 * is the real one; this keeps us from rendering a link whose only outcome is a 400.
 *
 * The other half is what it reads *from*. It deliberately does not use the launch card's
 * `listed` flag, which falls back to the Assistant shape with `listed: false` — an
 * affordance that silently vanished whenever the `/agents` load lost a race would be hard
 * to notice and harder to explain.
 */
describe('ChatContainerComponent — the feedback link gate', () => {
  function agent(listingState: ListingState | null): Agent {
    return {
      agentId: 'ast-001',
      ownerName: 'Ada Author',
      name: 'Policy Lookup',
      description: 'Find and cite university policy',
      bindings: [],
      visibility: 'PUBLIC',
      tags: [],
      starters: [],
      usageCount: 0,
      status: 'COMPLETE',
      createdAt: '2026-07-01T00:00:00Z',
      updatedAt: '2026-07-01T00:00:00Z',
      ...(listingState
        ? { listing: { state: listingState, category: 'Administration' } }
        : {}),
    } as Agent;
  }

  function feedbackAgentFor(value: Agent | null): { id: string; name: string } | null {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideHttpClient(),
        provideHttpClientTesting(),
      ],
    });

    const fixture = TestBed.createComponent(ChatContainerComponent);
    fixture.componentRef.setInput('messages', []);
    fixture.componentRef.setInput('agent', value);
    return fixture.componentInstance['feedbackAgent']();
  }

  it('offers feedback on a published agent', () => {
    expect(feedbackAgentFor(agent('published'))).toEqual({ id: 'ast-001', name: 'Policy Lookup' });
  });

  it.each<ListingState>(['private', 'in_review', 'changes_requested', 'taken_down'])(
    'offers nothing for a %s listing',
    (state) => {
      expect(feedbackAgentFor(agent(state))).toBeNull();
    },
  );

  it('offers nothing for an agent that was never listed', () => {
    expect(feedbackAgentFor(agent(null))).toBeNull();
  });

  it('offers nothing for plain chat', () => {
    // No Agent means we do not *know* this is a store agent — the only honest reason to
    // withhold the link.
    expect(feedbackAgentFor(null)).toBeNull();
  });
});

/**
 * Step 4 of `docs/specs/customize-surface.md`: with the composer's settings
 * drawer gone, the assistant indicator becomes the only place a user can learn
 * that this conversation's model, tools and skills are fixed by the Agent — and
 * therefore why the preferences they set in Customize are being ignored here.
 *
 * Derived from the Agent record rather than from `ToolService.agentLocked()` &
 * friends, which live on root singletons and outlive the view that set them.
 */
describe('ChatContainerComponent — agent governance for the indicator', () => {
  function agentWith(overrides: Partial<Agent>): Agent {
    return {
      agentId: 'ast-001',
      ownerName: 'Ada Author',
      name: 'Rubric Builder',
      description: 'Build a rubric',
      bindings: [],
      visibility: 'PRIVATE',
      tags: [],
      starters: [],
      usageCount: 0,
      status: 'COMPLETE',
      createdAt: '2026-07-01T00:00:00Z',
      updatedAt: '2026-07-01T00:00:00Z',
      ...overrides,
    } as Agent;
  }

  function governanceFor(value: Agent | null) {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [provideRouter([]), provideHttpClient(), provideHttpClientTesting()],
    });
    const fixture = TestBed.createComponent(ChatContainerComponent);
    fixture.componentRef.setInput('messages', []);
    fixture.componentRef.setInput('agent', value);
    return fixture.componentInstance['agentGovernance']();
  }

  it('claims nothing without an agent — which is what the previews get', () => {
    // The Designer preview and the marketplace test-drive render this component
    // without passing `[agent]`, and neither applies the picker locks. Silence
    // is the correct answer there, and it falls out of the derivation for free.
    expect(governanceFor(null)).toBeNull();
  });

  it('claims nothing for an agent that binds nothing', () => {
    expect(governanceFor(agentWith({ bindings: [] }))).toBeNull();
  });

  it('counts tool and skill bindings separately', () => {
    const value = governanceFor(
      agentWith({
        bindings: [
          { kind: 'tool', ref: 'web_search' },
          { kind: 'tool', ref: 'calculator' },
          { kind: 'skill', ref: 'sk_apa' },
        ],
      } as Partial<Agent>),
    );
    expect(value).toEqual({ modelName: null, toolCount: 2, skillCount: 1 });
  });

  it('falls back to the raw model id when the catalog has not loaded', () => {
    // Naming the model badly beats dropping the row that says one is pinned.
    const value = governanceFor(
      agentWith({ modelConfig: { modelId: 'us.anthropic.claude-sonnet-5' } } as Partial<Agent>),
    );
    expect(value?.modelName).toBe('us.anthropic.claude-sonnet-5');
  });

  it('reports a pinned model even when no tools or skills are bound', () => {
    const value = governanceFor(
      agentWith({ modelConfig: { modelId: 'm-1' }, bindings: [] } as Partial<Agent>),
    );
    expect(value).toEqual({ modelName: 'm-1', toolCount: null, skillCount: null });
  });
});

/**
 * `docs/specs/conversation-search.md` §10 q4: a conversation the messages route
 * served from the archive gives up its composer. The agent would restore from
 * an empty Memory, and the new turn's archive write would replace the archived
 * first turn, so the container shows a read-only notice instead.
 */
describe('ChatContainerComponent — archive-served conversations', () => {
  function archivedFor(sessionId: string | null, archived: ReadonlySet<string>): boolean {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideHttpClient(),
        provideHttpClientTesting(),
        {
          provide: MessageMapService,
          useValue: { isArchiveServed: (id: string | null) => !!id && archived.has(id) },
        },
      ],
    });

    const fixture = TestBed.createComponent(ChatContainerComponent);
    fixture.componentRef.setInput('messages', []);
    fixture.componentRef.setInput('sessionId', sessionId);
    return fixture.componentInstance['isArchiveServed']();
  }

  it('swaps the composer out for the viewed archived session', () => {
    expect(archivedFor('old', new Set(['old']))).toBe(true);
  });

  it('keeps the composer for any other session, and for a new chat', () => {
    expect(archivedFor('live', new Set(['old']))).toBe(false);
    expect(archivedFor(null, new Set(['old']))).toBe(false);
  });
});

/**
 * A saved workflow started from a new conversation (workflow-designer spec §20.3, PR-D.2) is
 * approved before the conversation has a turn. Its row, with Bring back results, Stop run and
 * Save as workflow, and the result card it makes, are drawn only in the thread, so a conversation
 * with a run to show draws the thread even with no messages.
 */
describe('ChatContainerComponent — a run in a conversation with no turns', () => {
  function run(status: WorkflowRunView['status']): WorkflowRunView {
    return {
      runId: 'run1',
      sessionId: 'src',
      status,
      request: 'r',
      steps: [],
      fileIds: [],
      limits: { maxSteps: 8, concurrency: 4 },
      sourceMessageIndex: -1,
      createdAt: '',
      updatedAt: '',
    };
  }

  function render(sessionId: string, runs: WorkflowRunView[]) {
    TestBed.resetTestingModule();
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe() {}
        disconnect() {}
      },
    );
    TestBed.configureTestingModule({
      providers: [provideRouter([]), provideHttpClient(), provideHttpClientTesting(), provideMarkdown()],
    });
    TestBed.inject(WorkflowRunStateService).hydrate('src', runs);
    const fixture = TestBed.createComponent(ChatContainerComponent);
    fixture.componentRef.setInput('messages', []);
    fixture.componentRef.setInput('sessionId', sessionId);
    fixture.detectChanges();
    return fixture;
  }

  afterEach(() => vi.unstubAllGlobals());

  it('draws the thread, with the run row in it, once the run is approved', () => {
    const fixture = render('src', [run('approved')]);
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('app-message-list')).not.toBeNull();
    expect(el.querySelectorAll('app-workflow-run-row')).toHaveLength(1);
    expect(el.querySelector('[data-testid="greeting-message"]')).toBeNull();
    fixture.destroy();
  });

  it('draws the thread for a stopped run too', () => {
    const fixture = render('src', [run('stopped')]);
    expect(fixture.nativeElement.querySelectorAll('app-workflow-run-row')).toHaveLength(1);
    fixture.destroy();
  });

  it('keeps the empty state while the run is still at its sheet', () => {
    const fixture = render('src', [run('open')]);
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('app-message-list')).toBeNull();
    expect(el.querySelector('[data-testid="greeting-message"]')).not.toBeNull();
    fixture.destroy();
  });

  it("never draws another conversation's run", () => {
    const fixture = render('other', [run('approved')]);
    expect(fixture.nativeElement.querySelector('app-message-list')).toBeNull();
    fixture.destroy();
  });
});

/**
 * A saved workflow can be started from an Agent's conversation before its first turn (a file is
 * attached, then + → Workflows). That layout drew no run sheet, so the run was created and the
 * user saw nothing until they sent a message.
 */
describe('ChatContainerComponent — a run sheet in an Agent’s conversation with no turns', () => {
  /** `storedAgentBinding`: the stored row names the Agent, as a workflow-started one does. */
  function render(assistant: Assistant | null, sheetOpen = true, storedAgentBinding = false) {
    TestBed.resetTestingModule();
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe() {}
        disconnect() {}
      },
    );
    TestBed.configureTestingModule({
      providers: [provideRouter([]), provideHttpClient(), provideHttpClientTesting(), provideMarkdown()],
    });
    if (sheetOpen) {
      TestBed.inject(WorkflowRunStateService).setReview('src', {
        draft: { agents: [], request: 'Review the attached draft.' },
        phase: 'error',
        error: 'This workflow can’t start here.',
        request: 'Review the attached draft.',
        steps: [],
        card: '',
        cardRemoved: false,
        fileIds: [],
      });
    }
    const fixture = TestBed.createComponent(ChatContainerComponent);
    fixture.componentRef.setInput('messages', []);
    fixture.componentRef.setInput('sessionId', 'src');
    fixture.componentRef.setInput('assistant', assistant);
    fixture.componentRef.setInput('hasUrlBinding', !!assistant);
    fixture.componentRef.setInput('storedAgentBinding', storedAgentBinding);
    fixture.detectChanges();
    return fixture;
  }

  afterEach(() => vi.unstubAllGlobals());

  it('draws the open sheet above the composer, beside the Agent’s card', () => {
    const fixture = render({ assistantId: 'ast-1', name: 'Quick Review' } as Assistant);
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('app-agent-launch-card')).not.toBeNull();
    const sheet = el.querySelector('.chat-input-footer app-workflow-run-sheet');
    expect(sheet).not.toBeNull();
    expect(sheet?.textContent).toContain('This workflow can’t start here.');
    expect(sheet?.nextElementSibling?.tagName).toBe('APP-CHAT-INPUT');
    fixture.destroy();
  });

  // #2824: the Runs-in Agent is part of the workflow, and the page's self-heal puts a dismissed
  // Agent straight back, so a workflow-started conversation offers no X on the card.
  it('offers no close on the Runs-in Agent’s card while the sheet is open', () => {
    const fixture = render({ assistantId: 'ast-1', name: 'Quick Review' } as Assistant);
    const card: HTMLElement | null = fixture.nativeElement.querySelector('app-agent-launch-card');
    expect(card).not.toBeNull();
    expect(card?.querySelector('button[aria-label="Leave Quick Review"]')).toBeNull();
    fixture.destroy();
  });

  // After Cancel (or a run that ends without a turn) the sheet is gone but the row the start wrote
  // still names the Agent, so the self-heal would still put a dismissed Agent back.
  it('still offers no close once the sheet is cancelled, while the row names the Agent', () => {
    const fixture = render({ assistantId: 'ast-1', name: 'Quick Review' } as Assistant, true, true);
    TestBed.inject(WorkflowRunStateService).clearReview('src');
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('app-workflow-run-sheet')?.textContent ?? '').not.toContain('This workflow can’t start here.');
    const card: HTMLElement | null = el.querySelector('app-agent-launch-card');
    expect(card).not.toBeNull();
    expect(card?.querySelector('button[aria-label="Leave Quick Review"]')).toBeNull();
    fixture.destroy();
  });

  it('still offers close on a plain new Agent conversation with no sheet', () => {
    const fixture = render({ assistantId: 'ast-1', name: 'Quick Review' } as Assistant, false);
    const card: HTMLElement | null = fixture.nativeElement.querySelector('app-agent-launch-card');
    expect(card?.querySelector('button[aria-label="Leave Quick Review"]')).not.toBeNull();
    fixture.destroy();
  });

  it('still draws it with no Agent, in the greeting’s column', () => {
    const fixture = render(null);
    expect(fixture.nativeElement.querySelector('app-workflow-run-sheet')?.textContent).toContain('This workflow can’t start here.');
    fixture.destroy();
  });
});

/**
 * #2863: a saved workflow that locks the start holds the chat box while its sheet is open, in
 * every layout that draws a sheet, and nowhere else. The composer reads the lock for itself, so
 * this renders the real one in each layout rather than checking an input.
 */
describe('ChatContainerComponent — a locked workflow’s sheet holds the chat box (#2863)', () => {
  const MESSAGE = { id: 'm1', role: 'user', content: [{ type: 'text', text: 'hi' }] };

  function render(options: { locked: boolean | null; assistant?: Assistant | null; messages?: unknown[]; embedded?: boolean }) {
    TestBed.resetTestingModule();
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe() {}
        disconnect() {}
      },
    );
    TestBed.configureTestingModule({
      providers: [provideRouter([]), provideHttpClient(), provideHttpClientTesting(), provideMarkdown()],
    });
    if (options.locked !== null) {
      TestBed.inject(WorkflowRunStateService).setReview('src', {
        draft: { agents: [], request: '' },
        phase: 'error',
        error: 'This workflow can’t start here.',
        request: 'Review the proposal.',
        steps: [],
        card: '',
        cardRemoved: false,
        fileIds: [],
        workflow: {
          ref: { skillId: 'SKL-1', name: 'nsf-review' },
          document: {
            workflow: { title: 'NSF review', files: 'none', steps: [], request: 'Review the proposal.', requestLocked: options.locked, isOwned: true },
            sheet: { blockers: [] },
          },
        },
      } as never);
    }
    const fixture = TestBed.createComponent(ChatContainerComponent);
    fixture.componentRef.setInput('messages', options.messages ?? []);
    fixture.componentRef.setInput('sessionId', 'src');
    fixture.componentRef.setInput('assistant', options.assistant ?? null);
    fixture.componentRef.setInput('hasUrlBinding', !!options.assistant);
    fixture.componentRef.setInput('config', options.embedded ? { embeddedMode: true } : { fullPageMode: true, showTopnav: true });
    fixture.detectChanges();
    return fixture;
  }

  const textarea = (fixture: { nativeElement: HTMLElement }): HTMLTextAreaElement =>
    fixture.nativeElement.querySelector('app-chat-input textarea')!;
  const AGENT = { assistantId: 'ast-1', name: 'Quick Review', starters: ['Summarize the proposal'] } as Assistant;

  afterEach(() => vi.unstubAllGlobals());

  it('in a new plain conversation, the greeting’s column', () => {
    const fixture = render({ locked: true });
    expect(textarea(fixture).disabled).toBe(true);
    expect(fixture.nativeElement.textContent).toContain('Start the workflow to chat.');
    fixture.destroy();
  });

  it('in an Agent’s new conversation, where its starter prompts go too', () => {
    const fixture = render({ locked: true, assistant: AGENT });
    const el: HTMLElement = fixture.nativeElement;
    expect(textarea(fixture).disabled).toBe(true);
    expect(el.querySelector('app-agent-launch-card')).not.toBeNull();
    expect(el.textContent).not.toContain('Summarize the proposal');
    fixture.destroy();
  });

  it('in a thread with turns (a workflow started from + mid-conversation)', () => {
    const fixture = render({ locked: true, messages: [MESSAGE] });
    expect(fixture.nativeElement.querySelector('app-message-list')).not.toBeNull();
    expect(textarea(fixture).disabled).toBe(true);
    fixture.destroy();
  });

  it('an unlocked workflow’s sheet leaves the chat box and the starters as they were', () => {
    for (const messages of [[], [MESSAGE]]) {
      const fixture = render({ locked: false, messages });
      expect(textarea(fixture).disabled).toBe(false);
      expect(fixture.nativeElement.textContent).not.toContain('Start the workflow to chat.');
      fixture.destroy();
    }
    const fixture = render({ locked: false, assistant: AGENT });
    expect(textarea(fixture).disabled).toBe(false);
    expect(fixture.nativeElement.textContent).toContain('Summarize the proposal');
    fixture.destroy();
  });

  it('a plain conversation, a plain Agent conversation and the embedded previews have no lock', () => {
    for (const options of [{}, { assistant: AGENT }, { messages: [MESSAGE] }, { embedded: true }, { embedded: true, messages: [MESSAGE] }]) {
      const fixture = render({ locked: null, ...options });
      expect(textarea(fixture).disabled).toBe(false);
      fixture.destroy();
    }
  });

  it('Cancel gives the chat box and the starters back', () => {
    const fixture = render({ locked: true, assistant: AGENT });
    TestBed.inject(WorkflowRunStateService).clearReview('src');
    fixture.detectChanges();
    expect(textarea(fixture).disabled).toBe(false);
    expect(fixture.nativeElement.textContent).toContain('Summarize the proposal');
    fixture.destroy();
  });
});
