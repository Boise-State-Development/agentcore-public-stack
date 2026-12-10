import { HttpErrorResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Router } from '@angular/router';
import { v4 as uuidv4 } from 'uuid';

import { UserService } from '../../auth/user.service';
import { WorkflowRunService } from '../../session/services/handoff/workflow-run.service';
import { ConversationBindingService } from '../../session/services/session/conversation-binding.service';
import { MessageMapService } from '../../session/services/session/message-map.service';
import { SessionPrewarmService } from '../../session/services/session/session-prewarm.service';
import { SessionService } from '../../session/services/session/session.service';
import { ToastService } from '../toast/toast.service';
import { WORKFLOW_LINK_DENIED } from './workflow-link';
import { WorkflowsApiService } from './workflows-api.service';
import { WorkflowDocument, WorkflowRef } from './workflow.models';

/** Where a saved workflow's sheet opens. */
export interface WorkflowStartOptions {
  /** Open the sheet in this conversation. Absent: a new conversation titled with the workflow's title. */
  sessionId?: string;
  /**
   * Navigate to the new conversation (default true). The designer's test run passes false: the
   * sheet opens in its own panel and the tab stays on the designer (PR-D.4). Ignored with
   * `sessionId`.
   */
  navigate?: boolean;
  /** Put in front of the workflow's title for a new conversation, e.g. `Test: ` (§6.3). */
  titlePrefix?: string;
  /**
   * The Agent the composer that started this is bound to. A conversation this start creates, or
   * gives its row, is bound to it too: on its URL and on its row. Absent: an unbound conversation.
   */
  assistantId?: string;
  /**
   * Started from a workflow's share link (#2789). A workflow the opener can't read (403 or 404, which
   * is also a deleted one) then says to ask its owner, as a notice rather than an error: following a
   * link to something not shared with you yet is not a failure.
   */
  fromLink?: boolean;
}

/**
 * Starting a saved workflow (docs/specs/workflow-designer.md §8.3, PR-D.2): the one way in for the
 * composer's `+` menu, and for the Workflows page's Start and Try in a chat (D.3).
 *
 * It reads the workflow as the caller (`GET /workflows/{skillId}/{name}`), then opens the run sheet
 * through `WorkflowRunService.open`, pre-filled with the workflow, so there is no second sheet. It
 * shows again on every start. Nothing runs until the user presses Start on it.
 *
 * With a `sessionId` the sheet opens there; a conversation this tab started that has no turns yet
 * gets its row first, titled with the workflow. Without one it starts a new conversation: `PUT /sessions/{id}/metadata` creates the
 * row with the workflow's title (run create needs only that row, not turns), the sidebar gets the
 * row, and the tab navigates there before the sheet opens. The first turn keeps the title, because
 * the Runtime names a conversation only when its row is new.
 *
 * A start from an Agent's composer passes `assistantId`, and the conversation keeps that Agent.
 * The run's result is merged by a turn in this conversation, so without it a workflow picked on an
 * Agent's page before any message was sent had its result merged by the default agent instead.
 *
 * **A workflow that names its own Agent runs in that Agent's conversation** (§11.2), wherever it is
 * started: the Workflows page's Start, Try in a chat, or the `+` menu in any conversation. A new
 * conversation is that Agent's; a staged one with no turns is given to it (its row, then its URL);
 * one with turns that belongs to another Agent, or to none, is left alone and a new conversation in
 * the workflow's Agent opens instead, with a toast saying why. A starter who can't use that Agent
 * gets no binding at all: the sheet's `workflow_agent_unavailable` blocker says what to do.
 *
 * The signature is stable: D.3 calls `start(ref)` for Start and `start(ref)` for Try in a chat, and
 * `start(ref, { sessionId })` from inside a conversation. The designer's test run (PR-D.4) calls
 * `start(ref, { navigate: false, titlePrefix: 'Test: ' })`.
 */
@Injectable({ providedIn: 'root' })
export class WorkflowStartService {
  private readonly api = inject(WorkflowsApiService);
  private readonly runs = inject(WorkflowRunService);
  private readonly sessions = inject(SessionService);
  private readonly messages = inject(MessageMapService);
  private readonly prewarm = inject(SessionPrewarmService);
  private readonly users = inject(UserService);
  private readonly router = inject(Router);
  private readonly toast = inject(ToastService);
  private readonly binding = inject(ConversationBindingService);

  /**
   * Open the sheet for `ref`, in `options.sessionId` or a new conversation. Resolves with the
   * conversation it opened in, or `null` when the workflow couldn't be read (a toast says why) or
   * the new conversation couldn't be created. Never throws.
   */
  async start(ref: WorkflowRef, options: WorkflowStartOptions = {}): Promise<string | null> {
    let document: WorkflowDocument;
    try {
      // Read first, so a workflow that is gone never leaves an empty conversation behind.
      document = await this.api.get(ref);
    } catch (error) {
      if (options.fromLink && isDenied(error)) {
        this.toast.info(WORKFLOW_LINK_DENIED.title, WORKFLOW_LINK_DENIED.message);
      } else {
        this.toast.error('This workflow couldn’t be opened', describeReadError(error, options.fromLink));
      }
      return null;
    }

    const title = document.workflow.title;
    const navigate = options.navigate ?? true;
    const own = document.workflow.agent?.canRun ? document.workflow.agentId : undefined;
    let sessionId: string | null;
    if (!options.sessionId) {
      sessionId = await this.newConversation(`${options.titlePrefix ?? ''}${title}`, navigate, own ?? options.assistantId);
    } else if (!own || own === options.assistantId) {
      sessionId = await this.ensureRow(options.sessionId, title, options.assistantId);
    } else if (this.isStaged(options.sessionId)) {
      // Nothing has been said here yet: it becomes the workflow's Agent's conversation, files and all.
      sessionId = await this.ensureRow(options.sessionId, title, own);
      if (sessionId && navigate) {
        await this.router.navigate(['s', sessionId], { queryParams: this.binding.queryParamsFor(own) });
      }
    } else {
      // Another Agent's conversation, with turns: the run's result would be that Agent's turn.
      sessionId = await this.newConversation(title, navigate, own);
      if (sessionId) {
        this.toast.info(
          `Opened in ${document.workflow.agent?.name || 'its Agent'}`,
          'This workflow runs in its own Agent, so it starts in a new conversation with it.',
        );
      }
    }
    if (!sessionId) return null;
    void this.runs.open(sessionId, {
      agents: document.workflow.steps.map((step) => ({
        agentId: step.agentId,
        agentName: step.agent.name ?? '',
        emoji: step.agent.emoji,
        iconUrl: step.agent.imageUrl,
      })),
      request: document.workflow.request ?? '',
      workflow: { ref: { skillId: ref.skillId, name: ref.name }, document },
    });
    return sessionId;
  }

  /**
   * A conversation this tab started that has no turns yet (one staged by an attachment, or one
   * this service made) has no row for run create to read: give it one, titled with the workflow
   * and naming its Agent, so opening it from the sidebar before its first turn finds the Agent.
   * Any other conversation is used as it is, title and all.
   */
  private async ensureRow(sessionId: string, title: string, assistantId?: string): Promise<string | null> {
    if (!this.isStaged(sessionId)) return sessionId;
    try {
      await this.sessions.updateSessionMetadata(sessionId, rowFor(title, assistantId));
    } catch {
      this.toast.error('The conversation couldn’t be started', 'Try again.');
      return null;
    }
    this.sessions.applyServerTitle(sessionId, title);
    return sessionId;
  }

  /** A conversation this tab started that has no turns yet. */
  private isStaged(sessionId: string): boolean {
    return this.sessions.isNewSession(sessionId) && this.messages.getMessagesForSession(sessionId)().length === 0;
  }

  /**
   * A conversation with no turns, titled `title`, shown in the sidebar and (unless `navigate` is
   * false) navigated to. A prewarmed id belongs to the new-conversation page, so only a start
   * that goes there claims it. With `assistantId` it is that Agent's conversation: the row and
   * the sidebar's copy name it, and the URL it navigates to binds it.
   */
  private async newConversation(title: string, navigate: boolean, assistantId?: string): Promise<string | null> {
    const sessionId = (navigate ? this.prewarm.claimNewConversationId() : null) ?? uuidv4();
    try {
      await this.sessions.updateSessionMetadata(sessionId, rowFor(title, assistantId));
    } catch {
      this.toast.error('The conversation couldn’t be started', 'Try again.');
      return null;
    }
    const user = this.users.currentUser();
    this.sessions.addSessionToCache(
      sessionId,
      user?.user_id || 'anonymous',
      title,
      assistantId ? { assistantId } : undefined,
    );
    if (navigate) {
      await this.router.navigate(['s', sessionId], { queryParams: this.binding.queryParamsFor(assistantId) });
    }
    return sessionId;
  }
}

/** The row a start writes: its title, and its Agent when the composer had one. */
function rowFor(title: string, assistantId?: string): { title: string; assistantId?: string } {
  return assistantId ? { title, assistantId } : { title };
}

/** Not the caller's to read: not shared with them, or gone. */
function isDenied(error: unknown): boolean {
  return error instanceof HttpErrorResponse && (error.status === 403 || error.status === 404);
}

function describeReadError(error: unknown, fromLink = false): string {
  if (error instanceof HttpErrorResponse && error.status === 404) {
    return 'It may have been deleted, or it isn’t shared with you any more.';
  }
  if (error instanceof HttpErrorResponse && error.status === 400) {
    // A link's opener may only be able to use it (Can use has no designer): the owner fixes it.
    return fromLink
      ? 'Its file has a problem. Ask the owner to fix it.'
      : 'Its file has a problem. Open it in the designer to fix it.';
  }
  return 'Try again.';
}
