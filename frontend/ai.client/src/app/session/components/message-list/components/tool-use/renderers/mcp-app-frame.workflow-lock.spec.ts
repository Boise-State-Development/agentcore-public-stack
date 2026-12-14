import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { McpAppFrameComponent } from './mcp-app-frame.component';
import { McpAppStateService } from '../../../../../services/mcp-apps/mcp-app-state.service';
import { McpAppCardStateService } from '../../../../../services/mcp-apps/mcp-app-card-state.service';
import { McpAppProxyService } from '../../../../../services/mcp-apps/mcp-app-proxy.service';
import { McpAppMessageService } from '../../../../../services/mcp-apps/mcp-app-message.service';
import { McpAppConsentService } from '../../../../../services/mcp-apps/mcp-app-consent.service';
import { McpAppTeardownService } from '../../../../../services/mcp-apps/mcp-app-teardown.service';
import { ChatRequestService } from '../../../../../services/chat/chat-request.service';
import { ChatStateService } from '../../../../../services/chat/chat-state.service';
import { SessionService } from '../../../../../services/session/session.service';
import { StreamParserService } from '../../../../../services/chat/stream-parser.service';
import { WorkflowRunStateService } from '../../../../../services/handoff/workflow-run-state.service';
import { RunReview } from '../../../../../services/handoff/workflow-run.models';
import { ThemeService } from '../../../../../../components/topnav/components/theme-toggle/theme.service';
import { ToastService } from '../../../../../../services/toast/toast.service';

/** A stand-in whose every member not given is a no-op returning `undefined`. */
function stub<T extends object>(members: Partial<Record<string, unknown>> = {}): T {
  return new Proxy(members, {
    get: (target, prop: string) => (prop in target ? target[prop] : () => undefined),
  }) as T;
}

const LOCKED_SHEET = {
  draft: { agents: [], request: '' },
  phase: 'ready',
  request: 'Review it',
  steps: [],
  card: '',
  cardRemoved: false,
  fileIds: [],
  workflow: { ref: { skillId: 'SKL-1', name: 'nsf' }, document: { workflow: { requestLocked: true, request: 'Review it' } } },
} as unknown as RunReview;

/** #2863: an MCP App's `ui/message` is a turn in the conversation, so a locked workflow's sheet holds it too. */
describe('McpAppFrameComponent — a locked workflow’s sheet holds the App’s message (#2863)', () => {
  let frame: McpAppFrameComponent;
  let submit: ReturnType<typeof vi.fn>;
  let toast: { info: ReturnType<typeof vi.fn> };

  beforeEach(async () => {
    submit = vi.fn(async () => undefined);
    toast = { info: vi.fn() };
    TestBed.resetTestingModule();
    await TestBed.configureTestingModule({
      imports: [McpAppFrameComponent],
      providers: [
        { provide: McpAppStateService, useValue: stub() },
        { provide: McpAppCardStateService, useValue: new McpAppCardStateService() },
        { provide: McpAppProxyService, useValue: stub() },
        { provide: McpAppMessageService, useValue: stub() },
        { provide: McpAppConsentService, useValue: stub() },
        { provide: McpAppTeardownService, useValue: stub() },
        { provide: ChatRequestService, useValue: stub({ submitChatRequest: submit }) },
        { provide: ChatStateService, useValue: stub() },
        { provide: SessionService, useValue: stub({ currentSession: () => ({ sessionId: 'src' }) }) },
        { provide: StreamParserService, useValue: stub() },
        { provide: ThemeService, useValue: stub() },
        { provide: ToastService, useValue: toast },
      ],
    })
      // The real template needs a deployed sandbox origin and mounts an iframe; only the send is under test.
      .overrideComponent(McpAppFrameComponent, { set: { styles: [], template: '' } })
      .compileComponents();
    frame = TestBed.createComponent(McpAppFrameComponent).componentInstance;
  });

  const send = (text: string): Promise<void> =>
    (frame as unknown as { sendAppMessage(text: string): Promise<void> }).sendAppMessage(text);

  it('is refused with the reason while the sheet is open, and sent once it is cleared', async () => {
    const runState = TestBed.inject(WorkflowRunStateService);
    runState.setReview('src', LOCKED_SHEET);

    await expect(send('Pick the second option')).rejects.toThrow('Start the workflow to chat.');
    expect(submit).not.toHaveBeenCalled();
    expect(toast.info).toHaveBeenCalledWith('Workflow not started', 'Start the workflow to chat.');

    runState.clearReview('src');
    await send('Pick the second option');
    expect(submit).toHaveBeenCalledWith('Pick the second option', 'src');
  });

  it('another conversation’s locked sheet changes nothing', async () => {
    TestBed.inject(WorkflowRunStateService).setReview('other', LOCKED_SHEET);
    await send('hello');
    expect(submit).toHaveBeenCalledWith('hello', 'src');
  });
});
