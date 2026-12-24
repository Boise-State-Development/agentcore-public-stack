import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { ChatRequestService } from './chat-request.service';
import { ChatHttpService, StreamNotStartedError } from './chat-http.service';
import { FailedSendService } from './failed-send.service';
import { ChatStateService } from './chat-state.service';
import { MessageMapService } from '../session/message-map.service';
import { MessageFeedbackService } from '../session/message-feedback.service';
import { SessionService } from '../session/session.service';
import { SessionPrewarmService } from '../session/session-prewarm.service';
import { TurnTimingService } from './turn-timing.service';
import { FEATURES } from '../../../services/features';
import { DeliveryStateService } from '../handoff/delivery-state.service';
import { joinDeliveryBlocks, renderDeliveryBlock } from '../handoff/handoff-prompt';
import { UserService } from '../../../auth/user.service';
import { ModelService } from '../model/model.service';
import { ToolService } from '../../../services/tool/tool.service';
import { SkillService } from '../../../services/skill/skill.service';
import { FileUploadService } from '../../../services/file-upload';
import { OAuthConsentService } from '../../../services/oauth-consent/oauth-consent.service';
import { ToolApprovalService } from '../../../services/tool-approval/tool-approval.service';
import { McpElicitationService } from '../../../services/mcp-elicitation/mcp-elicitation.service';
import { IncognitoChatService } from '../incognito';
import { HandoffRelayService } from '../handoff/handoff-relay.service';
import { TurnSelectionService } from './turn-selection.service';
import { PREPARE_SELECTION_KEYS } from '../session/session-prewarm.service';

describe('ChatRequestService', () => {
  let service: ChatRequestService;
  let mockChatHttpService: any;
  let mockRelay: { beginResume: ReturnType<typeof vi.fn>; endResume: ReturnType<typeof vi.fn> };
  let mockRouter: any;
  let mockModelService: any;
  let mockToolService: any;
  let mockSkillService: any;
  // Captured from the constructor's setResumeHandler(...) calls so the tests
  // can drive the (private) resume paths the way the consent/approval UIs do.
  let oauthResumeHandler: ((interruptIds: string[], context?: { sessionId?: string }) => Promise<void>) | null;
  let approvalResumeHandler: ((interruptId: string, decision: any, context?: { sessionId?: string }) => Promise<void>) | null;
  let elicitationResumeHandler: ((interruptId: string, response: any, context?: { sessionId?: string }) => Promise<void>) | null;

  beforeEach(() => {
    TestBed.resetTestingModule();
    mockRelay = { beginResume: vi.fn().mockReturnValue(null), endResume: vi.fn() };

    mockChatHttpService = {
      sendChatRequest: vi.fn().mockResolvedValue(undefined),
    };

    mockRouter = {
      navigate: vi.fn(),
    };

    mockModelService = {
      getSelectedModel: vi.fn().mockReturnValue({ modelId: 'test-model', provider: 'test' }),
      selectedEffort: vi.fn().mockReturnValue(null),
      isUsingDefaultModel: vi.fn().mockReturnValue(false),
      getInferenceParamOverrides: vi.fn().mockReturnValue({}),
    };

    mockToolService = {
      getEnabledToolIds: vi.fn().mockReturnValue(['tool1', 'tool2']),
      // Already loaded, which is the steady state from turn 2 onwards.
      ensureLoaded: vi.fn().mockResolvedValue(undefined),
    };

    // Default: nothing selected in the skills picker (D6 opt-in), which is the
    // state for a user who never opens it.
    mockSkillService = {
      getEnabledSkillIds: vi.fn().mockReturnValue([]),
      ensureLoaded: vi.fn().mockResolvedValue(undefined),
    };

    TestBed.configureTestingModule({
      providers: [
        ChatRequestService,
        { provide: ChatHttpService, useValue: mockChatHttpService },
        { provide: Router, useValue: mockRouter },
        { provide: ChatStateService, useValue: { setChatLoading: vi.fn(), setLastTurnContinuable: vi.fn(), setLastTurnInterrupted: vi.fn(), setLastTurnProviderOutage: vi.fn(), setLastTurnModelNotice: vi.fn(), setViewedSession: vi.fn(), isSessionLoading: vi.fn().mockReturnValue(false), lastTurnEndedAt: vi.fn().mockReturnValue(null), takeResumeRefusal: vi.fn().mockReturnValue(null) } },
        { provide: HandoffRelayService, useValue: mockRelay },
        { provide: MessageMapService, useValue: { addUserMessage: vi.fn(), startStreaming: vi.fn(), beginContinuationStreaming: vi.fn(), endStreaming: vi.fn(), reloadMessagesForSession: vi.fn().mockResolvedValue(undefined), markSendFailed: vi.fn(), removeTrailingMessage: vi.fn().mockReturnValue(true) } },
        { provide: SessionService, useValue: { addSessionToCache: vi.fn() } },
        // Turn timing and prewarm off: the tests that need them turn them on.
        { provide: FEATURES, useValue: { clientTurnTiming: false, sessionPrewarm: false } },
        { provide: MessageFeedbackService, useValue: { consumePendingRetry: vi.fn() } },
        { provide: UserService, useValue: { getUser: vi.fn().mockReturnValue({ user_id: 'user1' }) } },
        { provide: ModelService, useValue: mockModelService },
        { provide: ToolService, useValue: mockToolService },
        { provide: SkillService, useValue: mockSkillService },
        { provide: FileUploadService, useValue: { getReadyFileById: vi.fn() } },
        {
          provide: OAuthConsentService,
          useValue: {
            setResumeHandler: vi.fn((handler: any) => {
              oauthResumeHandler = handler;
            }),
          },
        },
        {
          provide: ToolApprovalService,
          useValue: {
            setResumeHandler: vi.fn((handler: any) => {
              approvalResumeHandler = handler;
            }),
          },
        },
        {
          provide: McpElicitationService,
          useValue: {
            setResumeHandler: vi.fn((handler: any) => {
              elicitationResumeHandler = handler;
            }),
          },
        },
      ],
    });
    service = TestBed.inject(ChatRequestService);
  });

  afterEach(() => {
    TestBed.resetTestingModule();
  });

  it('should submit chat request with existing session', async () => {
    await service.submitChatRequest('Hello', 'session1');

    expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith(
      expect.objectContaining({
        message: 'Hello',
        session_id: 'session1',
        model_id: 'test-model',
        provider: 'test',
        // Always forward the tool selection; skills-mode plumbing is removed.
        enabled_tools: ['tool1', 'tool2'],
      })
    );
  });

  it('should submit chat request with new session', async () => {
    await service.submitChatRequest('Hello', null);

    expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith(
      expect.objectContaining({
        message: 'Hello',
        model_id: 'test-model',
        provider: 'test',
        enabled_tools: ['tool1', 'tool2'],
      })
    );
  });

  it('starts the new conversation incognito when the toggle is on (#1738)', async () => {
    const incognito = TestBed.inject(IncognitoChatService);
    vi.spyOn(incognito, 'available').mockReturnValue(true);
    incognito.toggle();

    await service.submitChatRequest('Hello', null);

    expect(mockChatHttpService.sendChatRequest.mock.calls[0][0]).toMatchObject({ incognito: true });
    // The toggle is spent: the next new chat starts as not incognito.
    expect(incognito.pending()).toBe(false);
  });

  describe('delivery cards (handoffs spec §4.8)', () => {
    const card = (id: string, minute: number) => ({
      deliveryId: id,
      fromSessionId: 'tgt',
      fromTitle: 'Rubric for BIO 101',
      origin: 'user' as const,
      text: `Result ${id}.`,
      artifacts: [],
      createdAt: `2026-11-12T00:0${minute}:00Z`,
    });

    beforeEach(() => {
      Object.assign(TestBed.inject(FEATURES), { handoffs: true });
    });

    it('a send carries the waiting cards, and the bubble holds the text the server will store', async () => {
      const deliveries = TestBed.inject(DeliveryStateService);
      deliveries.hydrate('session1', [card('b', 2), card('a', 1)]);
      deliveries.edit('session1', 'b', 'Edited b.');
      const messageMap = TestBed.inject(MessageMapService) as any;

      await service.submitChatRequest('Reply with OK.', 'session1');

      expect(mockChatHttpService.sendChatRequest.mock.calls[0][0].deliveries).toEqual([
        { deliveryId: 'a' },
        { deliveryId: 'b', text: 'Edited b.' },
      ]);
      const [, typed, , , modelText] = messageMap.addUserMessage.mock.calls[0];
      expect(typed).toBe('Reply with OK.');
      expect(modelText).toBe(
        joinDeliveryBlocks(
          [renderDeliveryBlock('Result a.', 'Rubric for BIO 101'), renderDeliveryBlock('Edited b.', 'Rubric for BIO 101')],
          'Reply with OK.',
        ),
      );
      expect(deliveries.cardsFor('session1')).toEqual([]);
    });

    it('a send the server refused before starting puts the cards back for the retry', async () => {
      const deliveries = TestBed.inject(DeliveryStateService);
      deliveries.hydrate('session1', [card('a', 1)]);
      (TestBed.inject(MessageMapService) as any).addUserMessage.mockReturnValue({ id: 'msg-session1-4' });
      mockChatHttpService.sendChatRequest.mockRejectedValueOnce(new StreamNotStartedError('busy'));

      await expect(service.submitChatRequest('Hi', 'session1')).rejects.toBeInstanceOf(StreamNotStartedError);

      expect(deliveries.cardsFor('session1').map((c) => c.deliveryId)).toEqual(['a']);
    });

    it('a send without cards carries no field and leaves the bubble as typed', async () => {
      const messageMap = TestBed.inject(MessageMapService) as any;
      await service.submitChatRequest('Hi', 'session1');

      expect(mockChatHttpService.sendChatRequest.mock.calls[0][0]).not.toHaveProperty('deliveries');
      expect(messageMap.addUserMessage.mock.calls[0]).toHaveLength(4);
    });
  });

  describe('folder attachments', () => {
    const folder = {
      folderAttachId: 'fa-1',
      name: 'Course',
      source: 'Google Drive',
      status: 'ready',
      fileCount: 2,
      files: ['a.pdf', 'b.pdf'],
      moreCount: 0,
    };

    it('sends the folder ids and gives the bubble its chip', async () => {
      const messageMap = TestBed.inject(MessageMapService) as any;
      await service.submitChatRequest('Hello', 'session1', undefined, undefined, undefined, undefined, [folder]);

      expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith(
        expect.objectContaining({ folder_attachment_ids: ['fa-1'] }),
      );
      expect(messageMap.addUserMessage).toHaveBeenCalledWith('session1', 'Hello', undefined, [folder]);
    });

    it('omits the field on a turn without folders', async () => {
      await service.submitChatRequest('Hello', 'session1');
      expect(mockChatHttpService.sendChatRequest.mock.calls[0][0]).not.toHaveProperty('folder_attachment_ids');
    });
  });

  describe('pasted characters (a count for the cost row, never the text)', () => {
    it('sends the count when some of the message was pasted', async () => {
      await service.submitChatRequest('Hello', 'session1', undefined, undefined, undefined, undefined, undefined, 5);
      expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith(expect.objectContaining({ pasted_chars: 5 }));
    });

    it('omits the field on a typed turn, so its payload is unchanged', async () => {
      await service.submitChatRequest('Hello', 'session1');
      expect(mockChatHttpService.sendChatRequest.mock.calls[0][0]).not.toHaveProperty('pasted_chars');
    });
  });

  describe('the request body and the shared selection', () => {
    it('posts its keys in the order it always has', async () => {
      mockSkillService.getEnabledSkillIds.mockReturnValue(['skill-a']);
      mockModelService.getInferenceParamOverrides.mockReturnValue({ effort: 'high' });

      await service.submitChatRequest(
        'Hello',
        'session1',
        ['file-1'],
        'agent-1',
        undefined,
        ['skill-a'],
        [{ folderAttachId: 'fa-1' } as never],
      );

      const sent = mockChatHttpService.sendChatRequest.mock.calls.at(-1)?.[0];
      expect(Object.keys(sent)).toEqual([
        'message',
        'session_id',
        'model_id',
        'enabled_tools',
        'provider',
        'enabled_skills',
        'invoked_skills',
        'inference_params',
        'file_upload_ids',
        'folder_attachment_ids',
        'rag_assistant_id',
      ]);
      expect(sent).toEqual({
        message: 'Hello',
        session_id: 'session1',
        model_id: 'test-model',
        enabled_tools: ['tool1', 'tool2'],
        provider: 'test',
        enabled_skills: ['skill-a'],
        invoked_skills: ['skill-a'],
        inference_params: { effort: 'high' },
        file_upload_ids: ['file-1'],
        folder_attachment_ids: ['fa-1'],
        rag_assistant_id: 'agent-1',
      });
    });

    it('agrees with the prepare on every selection key, built by the same function', async () => {
      mockSkillService.getEnabledSkillIds.mockReturnValue(['skill-a']);
      mockModelService.getInferenceParamOverrides.mockReturnValue({ effort: 'high' });
      const selection = TestBed.inject(TurnSelectionService);
      const build = vi.spyOn(selection, 'build');

      await service.submitChatRequest('Hello', 'session1', undefined, 'agent-1');

      expect(build).toHaveBeenCalledTimes(1);
      const sent = mockChatHttpService.sendChatRequest.mock.calls.at(-1)?.[0];
      const prepared = selection.build('session1', { assistantId: 'agent-1' });
      for (const key of PREPARE_SELECTION_KEYS) {
        expect(key in sent).toBe(key in prepared);
        expect(sent[key]).toEqual(prepared[key]);
      }
    });

    it('sends the active mode, not an Agent, when nothing is bound', async () => {
      await service.submitChatRequest('Hello', 'session1');
      const sent = mockChatHttpService.sendChatRequest.mock.calls.at(-1)?.[0];
      expect(sent).not.toHaveProperty('rag_assistant_id');
    });
  });

  describe('session prewarm', () => {
    it('a new conversation starts on the id the page warmed, registered like any new one', async () => {
      const prewarm = TestBed.inject(SessionPrewarmService);
      vi.spyOn(prewarm, 'claimNewConversationId').mockReturnValue('warmed-id');
      const sessions = TestBed.inject(SessionService) as unknown as { addSessionToCache: ReturnType<typeof vi.fn> };

      await service.submitChatRequest('Hello', null);

      expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith(
        expect.objectContaining({ session_id: 'warmed-id' }),
      );
      // Still treated as new: registered in the sidebar cache before navigating.
      expect(sessions.addSessionToCache).toHaveBeenCalledWith('warmed-id', 'user1');
    });

    it('mints its own id when nothing was warmed (the flag is off)', async () => {
      const prewarm = TestBed.inject(SessionPrewarmService);
      vi.spyOn(prewarm, 'claimNewConversationId').mockReturnValue(null);

      await service.submitChatRequest('Hello', null);

      const sent = mockChatHttpService.sendChatRequest.mock.calls.at(-1)?.[0];
      expect(sent.session_id).toMatch(/^[0-9a-f-]{36}$/);
    });

    it('records every turn as a warm, so typing a follow-up sends nothing', async () => {
      const prewarm = TestBed.inject(SessionPrewarmService);
      const noted = vi.spyOn(prewarm, 'noteTurn');

      await service.submitChatRequest('Hello', 'session1');

      expect(noted).toHaveBeenCalledWith('session1');
    });

    it('starts the first-token clock on a send and describes the turn', async () => {
      const timing = TestBed.inject(TurnTimingService);
      vi.spyOn(timing, 'enabled', 'get').mockReturnValue(true);
      const start = vi.spyOn(timing, 'start').mockImplementation(() => undefined);
      const describeTurn = vi.spyOn(timing, 'describe').mockImplementation(() => undefined);
      const messages = TestBed.inject(MessageMapService) as unknown as Record<string, unknown>;
      messages['getMessagesForSession'] = vi.fn().mockReturnValue(() => []);
      const prewarm = TestBed.inject(SessionPrewarmService);
      vi.spyOn(prewarm, 'claimNewConversationId').mockReturnValue('warmed-id');
      vi.spyOn(prewarm, 'warmAgeMs').mockReturnValue(5200);

      await service.submitChatRequest('Hello', null, ['upload-1'], 'assistant1');

      expect(start).toHaveBeenCalledWith('warmed-id', { turnKind: 'first', warmAgeMs: 5200 });
      expect(describeTurn).toHaveBeenCalledWith('warmed-id', { modelId: 'test-model', hasAgent: true, hasFiles: true });
    });

    it('a send into a conversation with messages is a follow-up', async () => {
      const timing = TestBed.inject(TurnTimingService);
      vi.spyOn(timing, 'enabled', 'get').mockReturnValue(true);
      const start = vi.spyOn(timing, 'start').mockImplementation(() => undefined);
      const messages = TestBed.inject(MessageMapService) as unknown as Record<string, unknown>;
      messages['getMessagesForSession'] = vi.fn().mockReturnValue(() => [{ id: 'm1' }]);
      const sessions = TestBed.inject(SessionService) as unknown as Record<string, unknown>;
      sessions['isNewSession'] = vi.fn().mockReturnValue(false);

      await service.submitChatRequest('Hello', 'session1');

      expect(start).toHaveBeenCalledWith('session1', expect.objectContaining({ turnKind: 'followup' }));
    });

    it('an existing conversation never claims the warmed id', async () => {
      const prewarm = TestBed.inject(SessionPrewarmService);
      const claim = vi.spyOn(prewarm, 'claimNewConversationId');

      await service.submitChatRequest('Hello', 'session1');

      expect(claim).not.toHaveBeenCalled();
    });
  });

  it('never sends agent_type (skills mode removed)', async () => {
    await service.submitChatRequest('Hello', 'session1');

    const sent = mockChatHttpService.sendChatRequest.mock.calls[0][0];
    expect('agent_type' in sent).toBe(false);
  });

  it('omits enabled_skills entirely when nothing is selected (D6 opt-in)', async () => {
    await service.submitChatRequest('Hello', 'session1');

    // Omission, not `[]`: the backend already reads absent as "no skills", so a
    // turn from a user who never touched the picker is byte-identical to a
    // pre-skills turn.
    const sent = mockChatHttpService.sendChatRequest.mock.calls[0][0];
    expect('enabled_skills' in sent).toBe(false);
  });

  it('sends the picker selection as enabled_skills', async () => {
    mockSkillService.getEnabledSkillIds.mockReturnValue(['web_research']);

    await service.submitChatRequest('Hello', 'session1');

    const sent = mockChatHttpService.sendChatRequest.mock.calls[0][0];
    expect(sent['enabled_skills']).toEqual(['web_research']);
    // Skills ride a plain chat turn — there is no separate skills mode.
    expect('agent_type' in sent).toBe(false);
  });

  it('assistant turns carry the skill selection too', async () => {
    mockSkillService.getEnabledSkillIds.mockReturnValue(['web_research']);

    await service.submitChatRequest('Hello', 'session1', undefined, 'assistant1');

    const sent = mockChatHttpService.sendChatRequest.mock.calls[0][0];
    expect('agent_type' in sent).toBe(false);
    expect(sent['enabled_skills']).toEqual(['web_research']);
    // Assistants forward the user's tool selection, so it rides along.
    expect(sent['enabled_tools']).toEqual(['tool1', 'tool2']);
  });

  // ── The first-turn race (#1160) ────────────────────────────────────────────────
  //
  // A message sent seconds after page load used to be assembled from tool and
  // skill lists that had not arrived yet: turn 1 disclosed no skills and no
  // tools, turn 2 disclosed the real ones, and the whole cacheable prefix
  // (system prompt + toolConfig) was re-written on turn 2 at the cache-write
  // premium. The send now waits for both lists to settle.
  describe('selection sources not yet loaded', () => {
    /** A load that only completes when the test says so. */
    function deferred() {
      let release!: () => void;
      const promise = new Promise<void>(resolve => {
        release = resolve;
      });
      return { promise, release };
    }

    it('a message submitted before the skills load completes still carries the skills', async () => {
      const load = deferred();
      // Until the load lands the picker answers "nothing enabled", which is
      // indistinguishable from a user who turned everything off.
      mockSkillService.getEnabledSkillIds.mockReturnValue([]);
      mockSkillService.ensureLoaded.mockReturnValue(
        load.promise.then(() => {
          mockSkillService.getEnabledSkillIds.mockReturnValue([
            'pdf_workflows',
            'web_research',
          ]);
        }),
      );

      const submitted = service.submitChatRequest('Hello', null);

      // The request must not have gone out on the empty list.
      await Promise.resolve();
      expect(mockChatHttpService.sendChatRequest).not.toHaveBeenCalled();

      load.release();
      await submitted;

      const sent = mockChatHttpService.sendChatRequest.mock.calls[0][0];
      expect(sent['enabled_skills']).toEqual(['pdf_workflows', 'web_research']);
    });

    it('a message submitted before the tools load completes still carries the tools', async () => {
      const load = deferred();
      mockToolService.getEnabledToolIds.mockReturnValue([]);
      mockToolService.ensureLoaded.mockReturnValue(
        load.promise.then(() => {
          mockToolService.getEnabledToolIds.mockReturnValue(['tool1', 'tool2']);
        }),
      );

      const submitted = service.submitChatRequest('Hello', null);
      await Promise.resolve();
      expect(mockChatHttpService.sendChatRequest).not.toHaveBeenCalled();

      load.release();
      await submitted;

      const sent = mockChatHttpService.sendChatRequest.mock.calls[0][0];
      expect(sent['enabled_tools']).toEqual(['tool1', 'tool2']);
    });

    it('shows the user message immediately — the wait is behind the optimistic UI', async () => {
      const load = deferred();
      mockSkillService.ensureLoaded.mockReturnValue(load.promise);

      const submitted = service.submitChatRequest('Hello', null);
      await Promise.resolve();

      const messageMap = TestBed.inject(MessageMapService) as any;
      expect(messageMap.addUserMessage).toHaveBeenCalled();
      expect(messageMap.startStreaming).toHaveBeenCalled();

      load.release();
      await submitted;
    });

    it('sends anyway when a load never returns, rather than swallowing the message', async () => {
      vi.useFakeTimers();
      try {
        // Never resolves: a hung /skills/ request must not hold the turn.
        mockSkillService.ensureLoaded.mockReturnValue(new Promise<void>(() => undefined));

        const submitted = service.submitChatRequest('Hello', null);
        await vi.advanceTimersByTimeAsync(5000);
        await submitted;

        expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledTimes(1);
      } finally {
        vi.useRealTimers();
      }
    });

    it('waits for the selections on a Continue too, so it rebuilds the same shape', async () => {
      const load = deferred();
      mockSkillService.getEnabledSkillIds.mockReturnValue([]);
      mockSkillService.ensureLoaded.mockReturnValue(
        load.promise.then(() => {
          mockSkillService.getEnabledSkillIds.mockReturnValue(['pdf_workflows']);
        }),
      );

      const submitted = service.continueTruncatedTurn('session1');
      await Promise.resolve();
      expect(mockChatHttpService.sendChatRequest).not.toHaveBeenCalled();

      load.release();
      await submitted;

      const sent = mockChatHttpService.sendChatRequest.mock.calls[0][0];
      expect(sent['continue_truncated']).toBe(true);
      expect(sent['enabled_skills']).toEqual(['pdf_workflows']);
    });
  });

  it('should include assistant ID in request', async () => {
    await service.submitChatRequest('Hello', 'session1', undefined, 'assistant1');

    expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith(
      expect.objectContaining({
        rag_assistant_id: 'assistant1',
      })
    );
  });

  it('forwards the user tool selection when an assistant ID is set (assistants can use tools)', async () => {
    await service.submitChatRequest('Hello', 'session1', undefined, 'assistant1');

    expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith(
      expect.objectContaining({
        rag_assistant_id: 'assistant1',
        enabled_tools: ['tool1', 'tool2'],
      })
    );
  });

  // ── `@`-mention: one turn, not a binding (Marketplace D11) ──────────────────────
  describe('agent mention', () => {
    it('sends the mentioned agent with the flag that stops it binding the session', async () => {
      await service.submitChatRequest('@Policy Lookup hi', 'session1', undefined, undefined, 'agent-9');

      expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith(
        expect.objectContaining({
          rag_assistant_id: 'agent-9',
          agent_mention: true,
        }),
      );
    });

    it('a mention beats the conversation-bound assistant for that turn', async () => {
      // The user just named who they want, in the composer, for this message.
      await service.submitChatRequest('@Grader hi', 'session1', undefined, 'assistant1', 'agent-9');

      const sent = mockChatHttpService.sendChatRequest.mock.calls[0][0];
      expect(sent['rag_assistant_id']).toBe('agent-9');
      expect(sent['agent_mention']).toBe(true);
    });

    it('leaves the URL bound to the conversation assistant, not the mention', async () => {
      // Otherwise one `@` would convert the whole thread — the SPA reads this param as
      // the session's assistant on every subsequent load.
      await service.submitChatRequest('@Grader hi', null, undefined, 'assistant1', 'agent-9');

      const navigation = mockRouter.navigate.mock.calls[0];
      expect(navigation[1].queryParams).toEqual({ project: null, assistantId: 'assistant1' });
    });

    it('an unmentioned turn carries no flag at all', async () => {
      await service.submitChatRequest('Hello', 'session1', undefined, 'assistant1');

      const sent = mockChatHttpService.sendChatRequest.mock.calls[0][0];
      expect('agent_mention' in sent).toBe(false);
    });
  });

  it('keys loading and viewed-session state to the submitted session', async () => {
    const chatState = TestBed.inject(ChatStateService) as any;

    await service.submitChatRequest('Hello', 'session1');

    expect(chatState.setViewedSession).toHaveBeenCalledWith('session1');
    expect(chatState.setChatLoading).toHaveBeenCalledWith('session1', true);
    expect(chatState.setLastTurnContinuable).toHaveBeenCalledWith('session1', false);
  });

  it('should throw error when no model selected', async () => {
    mockModelService.getSelectedModel.mockReturnValue(null);

    await expect(service.submitChatRequest('Hello', 'session1')).rejects.toThrow(
      'No model selected. Please select a model before sending a message.'
    );
  });

  describe('a send refused before anything streamed', () => {
    // Dev, 2026-10-09: a queued follow-up flushed into a Runtime 403 left a
    // bubble that looked delivered, with no reply and no way to resend it.

    beforeEach(() => {
      const messageMap = TestBed.inject(MessageMapService) as any;
      messageMap.addUserMessage.mockReturnValue({ id: 'msg-session1-6', role: 'user', content: [] });
    });

    it('marks the message not sent, with the reason, and still rejects', async () => {
      mockChatHttpService.sendChatRequest.mockRejectedValueOnce(
        new StreamNotStartedError('Your sign-in was being renewed when this was sent.', 403),
      );

      await expect(service.submitChatRequest('Hello', 'session1')).rejects.toBeInstanceOf(
        StreamNotStartedError,
      );

      const messageMap = TestBed.inject(MessageMapService) as any;
      expect(messageMap.markSendFailed).toHaveBeenCalledWith(
        'session1',
        'msg-session1-6',
        'Your sign-in was being renewed when this was sent.',
      );
      expect(TestBed.inject(FailedSendService).canRetry('msg-session1-6')).toBe(true);
    });

    it('a retry drops the failed bubble and resends the same message', async () => {
      mockChatHttpService.sendChatRequest.mockRejectedValueOnce(
        new StreamNotStartedError('A response was still finishing for this conversation.', 409),
      );
      await service
        .submitChatRequest('Hello', 'session1', undefined, 'ast-1', undefined, ['skill-a'])
        .catch(() => undefined);

      TestBed.inject(FailedSendService).retry('msg-session1-6');
      await vi.waitFor(() => expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledTimes(2));

      const messageMap = TestBed.inject(MessageMapService) as any;
      expect(messageMap.removeTrailingMessage).toHaveBeenCalledWith('session1', 'msg-session1-6');
      expect(mockChatHttpService.sendChatRequest.mock.calls[1][0]).toMatchObject({
        message: 'Hello',
        session_id: 'session1',
        rag_assistant_id: 'ast-1',
        invoked_skills: ['skill-a'],
      });
      // One retry per failure: the handle is spent.
      expect(TestBed.inject(FailedSendService).canRetry('msg-session1-6')).toBe(false);
    });

    it('a retry resends the folders too, and the bubble keeps its chip', async () => {
      // Dev, 2026-10-14: a send refused with a 409 was retried without its
      // folder, so the model answered that it had no access to the folder.
      const folder = { folderAttachId: 'fa-1', name: 'Course', source: 'Drive', status: 'ready', fileCount: 2, files: ['a.pdf', 'b.pdf'], moreCount: 0 };
      mockChatHttpService.sendChatRequest.mockRejectedValueOnce(
        new StreamNotStartedError('A response was still finishing for this conversation.', 409),
      );
      await service
        .submitChatRequest('Hello', 'session1', ['up-1'], undefined, undefined, undefined, [folder], 4)
        .catch(() => undefined);

      TestBed.inject(FailedSendService).retry('msg-session1-6');
      await vi.waitFor(() => expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledTimes(2));

      expect(mockChatHttpService.sendChatRequest.mock.calls[1][0]).toMatchObject({
        file_upload_ids: ['up-1'],
        folder_attachment_ids: ['fa-1'],
        pasted_chars: 4,
      });
      const messageMap = TestBed.inject(MessageMapService) as any;
      expect(messageMap.addUserMessage).toHaveBeenLastCalledWith('session1', 'Hello', undefined, [folder]);
    });

    it('a failure after the stream opened is not marked — the agent saw the message', async () => {
      mockChatHttpService.sendChatRequest.mockRejectedValueOnce(new Error('network dropped'));

      await expect(service.submitChatRequest('Hello', 'session1')).rejects.toThrow('network dropped');

      const messageMap = TestBed.inject(MessageMapService) as any;
      expect(messageMap.markSendFailed).not.toHaveBeenCalled();
    });
  });

  describe('continueTruncatedTurn', () => {
    it('sends continue_truncated with an empty message', async () => {
      await service.continueTruncatedTurn('session1', 'assistant1');

      expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith(
        expect.objectContaining({
          message: '',
          session_id: 'session1',
          continue_truncated: true,
          rag_assistant_id: 'assistant1',
        }),
      );
    });

    it('does NOT add a user message (no visible bubble); uses continuation streaming', async () => {
      const messageMap = TestBed.inject(MessageMapService) as any;
      await service.continueTruncatedTurn('session1');

      expect(messageMap.addUserMessage).not.toHaveBeenCalled();
      expect(messageMap.startStreaming).not.toHaveBeenCalled();
      expect(messageMap.beginContinuationStreaming).toHaveBeenCalledWith('session1');
    });

    it('is a no-op without a session id', async () => {
      await service.continueTruncatedTurn(null);
      expect(mockChatHttpService.sendChatRequest).not.toHaveBeenCalled();
    });

    it('re-reads the conversation after the continuation streams, so ids match the server', async () => {
      // On a prefill-refusing model the backend stored a continue prompt this
      // tab never saw; ids are positional, so only a re-read realigns them.
      const messageMap = TestBed.inject(MessageMapService) as any;
      const order: string[] = [];
      mockChatHttpService.sendChatRequest.mockImplementationOnce(async () => {
        order.push('send');
      });
      messageMap.reloadMessagesForSession.mockImplementationOnce(async () => {
        order.push('reload');
      });

      await service.continueTruncatedTurn('session1');

      expect(messageMap.reloadMessagesForSession).toHaveBeenCalledWith('session1');
      expect(order).toEqual(['send', 'reload']);
    });

    it('does not re-read a preview session, which is never persisted', async () => {
      const messageMap = TestBed.inject(MessageMapService) as any;
      await service.continueTruncatedTurn('preview-abc');
      expect(mockChatHttpService.sendChatRequest).toHaveBeenCalled();
      expect(messageMap.reloadMessagesForSession).not.toHaveBeenCalled();
    });

    it('does not re-read when the request fails, and clears loading', async () => {
      const messageMap = TestBed.inject(MessageMapService) as any;
      mockChatHttpService.sendChatRequest.mockRejectedValueOnce(new Error('boom'));

      await expect(service.continueTruncatedTurn('session1')).rejects.toThrow('boom');

      expect(messageMap.reloadMessagesForSession).not.toHaveBeenCalled();
      expect(messageMap.endStreaming).toHaveBeenCalledWith('session1');
    });
  });

  describe('resumeFromOAuthConsent', () => {
    it('pins existing messages (continuation streaming) and reconciles from server', async () => {
      const messageMap = TestBed.inject(MessageMapService) as any;

      await oauthResumeHandler!(['int-1'], { sessionId: 'session1' });

      // The paused tool card must NOT be truncated away: continuation
      // streaming pins it as a prefix instead of the normal truncate-to-user sync.
      expect(messageMap.beginContinuationStreaming).toHaveBeenCalledWith('session1');
      expect(messageMap.startStreaming).not.toHaveBeenCalled();
      // No new user bubble on a resume turn.
      expect(messageMap.addUserMessage).not.toHaveBeenCalled();

      expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith(
        expect.objectContaining({
          session_id: 'session1',
          message: '',
          interrupt_responses: [{ interruptId: 'int-1', response: 'consented' }],
        }),
      );

      // The resumed stream can't attach the tool_result live, so we
      // reconcile from persisted memory to flip the card to its result.
      expect(messageMap.reloadMessagesForSession).toHaveBeenCalledWith('session1');
    });

    it('keeps a refused resume\'s streamed explanation instead of reloading over it', async () => {
      const messageMap = TestBed.inject(MessageMapService) as any;
      const chatState = TestBed.inject(ChatStateService) as any;
      chatState.takeResumeRefusal.mockReturnValue('expired');

      await oauthResumeHandler!(['int-1'], { sessionId: 'session1' });

      // The refusal is streamed but never persisted, so a reload would
      // replace it with history that has no explanation at all.
      expect(chatState.takeResumeRefusal).toHaveBeenCalledWith('session1');
      expect(messageMap.reloadMessagesForSession).not.toHaveBeenCalled();
    });

    it('is a no-op without interrupt ids', async () => {
      await oauthResumeHandler!([], { sessionId: 'session1' });
      expect(mockChatHttpService.sendChatRequest).not.toHaveBeenCalled();
    });

    it('is a no-op without a session id', async () => {
      await oauthResumeHandler!(['int-1'], {});
      expect(mockChatHttpService.sendChatRequest).not.toHaveBeenCalled();
    });
  });

  /**
   * Relayed prompts (handoffs spec §4.3, PR-0.3c): a handoff target's resume is
   * reported to HandoffRelayService, which turns a lost first-answer race into
   * "Already answered". These pin what it is told, driven by the resume
   * guard's own refusal (the streamed `resume_unavailable` reason) and the 409
   * a turn the other surface already resumed answers with.
   */
  describe('resuming a handoff target', () => {
    const handle = { targetSessionId: 'tgt', kind: 'tool_approval', surface: 'source', sourceSessionId: 'src', handoffId: 'h1', agentName: 'Rubric Builder' };

    beforeEach(() => mockRelay.beginResume.mockReturnValue(handle));

    it('reports a resumed turn, and the answer goes only to the target', async () => {
      await approvalResumeHandler!('int-9', 'approved', { sessionId: 'tgt' });

      expect(mockRelay.beginResume).toHaveBeenCalledWith('tgt', 'tool_approval');
      expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith(
        expect.objectContaining({ session_id: 'tgt', interrupt_responses: [{ interruptId: 'int-9', response: 'approved' }] }),
        { quietConflict: true },
      );
      expect(mockRelay.endResume).toHaveBeenCalledWith(handle, 'resumed');
    });

    it.each([
      ['missing', 'conflict'],
      ['unknown_interrupt', 'conflict'],
      ['expired', 'expired'],
    ])('reads the resume guard refusal %s as %s', async (reason, outcome) => {
      const chatState = TestBed.inject(ChatStateService) as any;
      chatState.takeResumeRefusal.mockReturnValue(reason);

      await approvalResumeHandler!('int-9', 'approved', { sessionId: 'tgt' });

      expect(mockRelay.endResume).toHaveBeenCalledWith(handle, outcome);
    });

    it('reads a 409 (the other surface already resumed it) as a conflict, not an error', async () => {
      mockChatHttpService.sendChatRequest.mockRejectedValueOnce(new StreamNotStartedError('busy', 409));

      await expect(approvalResumeHandler!('int-9', 'approved', { sessionId: 'tgt' })).resolves.toBeUndefined();

      expect(mockRelay.endResume).toHaveBeenCalledWith(handle, 'conflict');
    });

    it('leaves an ordinary resume exactly as it was', async () => {
      mockRelay.beginResume.mockReturnValue(null);
      mockChatHttpService.sendChatRequest.mockRejectedValueOnce(new StreamNotStartedError('busy', 409));

      await approvalResumeHandler!('int-9', 'approved', { sessionId: 'session1' }).catch(() => undefined);

      expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith(expect.objectContaining({ session_id: 'session1' }));
      expect(mockRelay.endResume).not.toHaveBeenCalled();
    });
  });

  describe('resumeFromToolApproval', () => {
    it('pins existing messages and reconciles from server after a decision', async () => {
      const messageMap = TestBed.inject(MessageMapService) as any;

      await approvalResumeHandler!('int-9', 'approved', { sessionId: 'session1' });

      expect(messageMap.beginContinuationStreaming).toHaveBeenCalledWith('session1');
      expect(messageMap.startStreaming).not.toHaveBeenCalled();
      expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith(
        expect.objectContaining({
          session_id: 'session1',
          message: '',
          interrupt_responses: [{ interruptId: 'int-9', response: 'approved' }],
        }),
      );
      expect(messageMap.reloadMessagesForSession).toHaveBeenCalledWith('session1');
    });
  });

  describe('resumeFromMcpElicitation', () => {
    it('posts the form answer as the interrupt response, never null', async () => {
      const messageMap = TestBed.inject(MessageMapService) as any;
      const response = { action: 'accept', content: { repository_name: 'acme/scratch' } };

      await elicitationResumeHandler!('v1:middleware_execute_tool:tu-1:x', response, { sessionId: 'session1' });

      expect(messageMap.beginContinuationStreaming).toHaveBeenCalledWith('session1');
      expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith(
        expect.objectContaining({
          session_id: 'session1',
          message: '',
          interrupt_responses: [{ interruptId: 'v1:middleware_execute_tool:tu-1:x', response }],
        }),
      );
      expect(messageMap.reloadMessagesForSession).toHaveBeenCalledWith('session1');
    });

    it('posts decline as an object', async () => {
      await elicitationResumeHandler!('int-e', { action: 'decline' }, { sessionId: 'session1' });

      expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith(
        expect.objectContaining({
          interrupt_responses: [{ interruptId: 'int-e', response: { action: 'decline' } }],
        }),
      );
    });

    it('sends nothing without a session', async () => {
      await elicitationResumeHandler!('int-e', { action: 'decline' }, {});
      expect(mockChatHttpService.sendChatRequest).not.toHaveBeenCalled();
    });
  });

  /**
   * Preview turns (agent designer, marketplace review test drive) run on this
   * service rather than on a parallel implementation. The fork they replaced
   * handled 9 of the ~27 SSE events the shared parser dispatches, and because
   * every parser callback is optional, the ones it skipped — including
   * `tool_approval_required` and `oauth_required` — were dropped in silence. A
   * tool call that paused for approval was therefore never surfaced, never
   * answered, and never dispatched. These tests pin the shape that keeps the
   * preview on the one code path everyone else exercises.
   */
  describe('submitTaskRequest', () => {
    const reply = { sessionId: 'side-1', agentId: 'ast-001', message: 'Only the leads' };

    it("sends the body the task's first turn had, so its model and cached prefix hold", async () => {
      await service.submitTaskRequest(reply);
      expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith({
        message: 'Only the leads',
        session_id: 'side-1',
        rag_assistant_id: 'ast-001',
        model_id: null,
      });
    });

    it('sends the files uploaded to the task, with or without words', async () => {
      await service.submitTaskRequest({ ...reply, message: '', fileUploadIds: ['up-1'] });
      expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith(
        expect.objectContaining({ session_id: 'side-1', file_upload_ids: ['up-1'] }),
      );
    });

    it('leaves the page on the thread it was sent beside', async () => {
      const chatState = TestBed.inject(ChatStateService) as any;
      await service.submitTaskRequest(reply);
      expect(mockRouter.navigate).not.toHaveBeenCalled();
      expect(chatState.setViewedSession).not.toHaveBeenCalled();
      expect(chatState.setChatLoading).toHaveBeenCalledWith('side-1', true);
    });

    it('stops loading and rejects when the send fails', async () => {
      const chatState = TestBed.inject(ChatStateService) as any;
      mockChatHttpService.sendChatRequest.mockRejectedValueOnce(new Error('down'));
      await expect(service.submitTaskRequest(reply)).rejects.toThrow('down');
      expect(chatState.setChatLoading).toHaveBeenLastCalledWith('side-1', false);
    });
  });

  describe('submitPreviewRequest', () => {
    const preview = {
      sessionId: 'preview-abc',
      agentId: 'ast-001',
      message: 'hello',
    };

    it('routes through the same transport as a real chat turn', async () => {
      await service.submitPreviewRequest(preview);

      expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith(
        expect.objectContaining({
          message: 'hello',
          session_id: 'preview-abc',
          rag_assistant_id: 'ast-001',
          model_id: null,
        }),
      );
    });

    /**
     * An Agent resolves instructions, model, tools, skills and memory server-side
     * from its own record. Sending the viewer's selections would fight the
     * bindings and test a shape nobody will ever run — and a long persona sent as
     * `system_prompt` exceeds the length cap outright (422).
     */
    it('sends no prompt, model, tool or skill selection of its own', async () => {
      await service.submitPreviewRequest(preview);

      const body = mockChatHttpService.sendChatRequest.mock.calls[0][0];
      expect(body).not.toHaveProperty('system_prompt');
      expect(body).not.toHaveProperty('enabled_tools');
      expect(body).not.toHaveProperty('enabled_skills');
      expect(body).not.toHaveProperty('provider');
      expect(body).not.toHaveProperty('selected_prompt_id');
      expect(mockToolService.getEnabledToolIds).not.toHaveBeenCalled();
    });

    /** The preview is embedded in the editor; routing away would eject the user. */
    it('does not navigate or register the session in the sidenav', async () => {
      const sessionService = TestBed.inject(SessionService) as any;

      await service.submitPreviewRequest(preview);

      expect(mockRouter.navigate).not.toHaveBeenCalled();
      expect(sessionService.addSessionToCache).not.toHaveBeenCalled();
    });

    /**
     * The viewed-session facades drive the MAIN composer's spinner and cost badge.
     * A preview claiming them would freeze the real chat's input behind a stream
     * happening in a side panel.
     */
    it('keys loading to the preview session without claiming the viewed session', async () => {
      const chatState = TestBed.inject(ChatStateService) as any;

      await service.submitPreviewRequest(preview);

      expect(chatState.setChatLoading).toHaveBeenCalledWith('preview-abc', true);
      expect(chatState.setViewedSession).not.toHaveBeenCalled();
    });

    it('adds the user message and starts streaming on the preview session', async () => {
      const messageMap = TestBed.inject(MessageMapService) as any;

      await service.submitPreviewRequest(preview);

      expect(messageMap.addUserMessage).toHaveBeenCalledWith('preview-abc', 'hello', undefined);
      expect(messageMap.startStreaming).toHaveBeenCalledWith('preview-abc');
    });

    it('offers the added user message to the feedback service as a possible retry', async () => {
      const messageMap = TestBed.inject(MessageMapService) as any;
      const feedback = TestBed.inject(MessageFeedbackService) as any;
      const added = { id: 'msg-preview-abc-2', role: 'user', content: [] };
      messageMap.addUserMessage.mockReturnValue(added);

      await service.submitPreviewRequest(preview);

      expect(feedback.consumePendingRetry).toHaveBeenCalledWith('preview-abc', added);
    });

    it('forwards file uploads', async () => {
      await service.submitPreviewRequest({ ...preview, fileUploadIds: ['up-1'] });

      expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith(
        expect.objectContaining({ file_upload_ids: ['up-1'] }),
      );
    });

    /**
     * Omitted rather than sent as `false`: the invocation path refuses a caller
     * without `admin.marketplace` outright rather than downgrading them, so an
     * ordinary author's request must carry no claim about the scope at all.
     */
    it('omits review_preview entirely unless the caller is a reviewer', async () => {
      await service.submitPreviewRequest(preview);
      expect(mockChatHttpService.sendChatRequest.mock.calls[0][0]).not.toHaveProperty(
        'review_preview',
      );

      mockChatHttpService.sendChatRequest.mockClear();
      await service.submitPreviewRequest({ ...preview, reviewPreview: true });
      expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith(
        expect.objectContaining({ review_preview: true }),
      );
    });

    it('is a no-op for empty content or a draft agent with no id', async () => {
      await service.submitPreviewRequest({ ...preview, message: '   ' });
      await service.submitPreviewRequest({ ...preview, agentId: '' });

      expect(mockChatHttpService.sendChatRequest).not.toHaveBeenCalled();
    });
  });

  /**
   * In-memory resume for preview sessions.
   *
   * The backend skips its metadata writes for `preview-` ids — no
   * `PendingInterrupt`, no `PausedTurnSnapshot` — so the live parser's state is
   * the only record of the turn. Reloading from the server here would fetch a
   * session that was never written and replace a correct transcript with an
   * empty one.
   */
  describe('resume on a preview session', () => {
    it('resumes an approval without reloading from a session that was never persisted', async () => {
      const messageMap = TestBed.inject(MessageMapService) as any;

      await approvalResumeHandler!('int-1', 'approved', { sessionId: 'preview-abc' });

      expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith(
        expect.objectContaining({
          session_id: 'preview-abc',
          interrupt_responses: [{ interruptId: 'int-1', response: 'approved' }],
        }),
      );
      expect(messageMap.reloadMessagesForSession).not.toHaveBeenCalled();
    });

    it('resumes an OAuth consent the same way', async () => {
      const messageMap = TestBed.inject(MessageMapService) as any;

      await oauthResumeHandler!(['int-2'], { sessionId: 'preview-abc' });

      expect(mockChatHttpService.sendChatRequest).toHaveBeenCalledWith(
        expect.objectContaining({ session_id: 'preview-abc' }),
      );
      expect(messageMap.reloadMessagesForSession).not.toHaveBeenCalled();
    });
  });
});