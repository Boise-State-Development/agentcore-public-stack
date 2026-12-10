import { Injector, inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';

import { SessionService } from '../../auth/session.service';
import { FEATURES } from '../features';
import { ToastService } from '../toast/toast.service';
import { WorkflowRef } from './workflow.models';

/** The query param a workflow's share link carries: `?workflow=<skillId>/<name>` (#2789). */
export const WORKFLOW_LINK_PARAM = 'workflow';

/**
 * What a share link's opener reads when the workflow isn't theirs to use, or is gone (#2789). The
 * server can't tell them apart for a non-member (both 404), and the opener does the same about either.
 */
export const WORKFLOW_LINK_DENIED = {
  title: 'You can’t open this workflow',
  message: 'Ask the owner to share this workflow with you.',
} as const;

/**
 * The link to a workflow, like an Agent's `?assistantId=` link: it opens a new conversation with the
 * workflow's run sheet up. Neither a skill id nor a workflow name can hold a `/`, so the one
 * separator is unambiguous; each part is encoded anyway.
 */
export function workflowLinkFor(ref: WorkflowRef, origin: string): string {
  return `${origin}/?${WORKFLOW_LINK_PARAM}=${encodeURIComponent(ref.skillId)}/${encodeURIComponent(ref.name)}`;
}

/** The server's skill id rule (`SKILL_ID_PATTERN`, apis/shared/skills/models.py). */
const SKILL_ID_PATTERN = /^[a-z][a-z0-9_]{2,49}$/;
/** The server's workflow name rule (`require_workflow_name`, apis/shared/workflows/format.py). */
const WORKFLOW_NAME_PATTERN = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const WORKFLOW_NAME_MAX = 100;

/**
 * The workflow a link's (already decoded) `?workflow=` value names, or null when it names none.
 * Both parts must pass the server's own rules: a name that fails is a 400 from the read, which the
 * start service would word as a broken file, not as a link to ask the owner about.
 */
export function parseWorkflowLink(value: string | null): WorkflowRef | null {
  if (!value) return null;
  const parts = value.split('/');
  if (parts.length !== 2) return null;
  const [skillId, name] = parts;
  if (!SKILL_ID_PATTERN.test(skillId)) return null;
  if (name.length > WORKFLOW_NAME_MAX || !WORKFLOW_NAME_PATTERN.test(name)) return null;
  return { skillId, name };
}

/**
 * Handles `/?workflow=<skillId>/<name>` on the new-conversation route (#2789, workflow-designer.md
 * §8.3). It starts the workflow through `WorkflowStartService`, the Workflows page's Start, so a
 * Can-use opener lands on the run sheet in a new conversation and never on the designer. The param
 * is dropped at once, so a reload or Back does not start a second sheet.
 *
 * Signed out, it lets the link through untouched: `authGuard`, which runs beside it, sends the
 * opener to sign in with the whole URL as `returnUrl`, and the link is handled when they come back.
 *
 * A link that also carries `?assistantId=` starts the workflow as that Agent's composer would: the
 * workflow's own Agent still wins, else the conversation is that Agent's. `?project=` is dropped,
 * because workflows don't run inside a Shared Project (#2791). Both are cleared from the redirect, so
 * the page never shows that Agent's or project's new conversation before the start navigates.
 *
 * The start service is imported lazily, so the conversation code it pulls in stays out of the
 * initial bundle every route pays for.
 *
 * Guards rerun only when route params change (`runGuardsAndResolvers: 'paramsChange'`), not query
 * params, so an in-app navigation from `/` to `/?workflow=…` would skip this. Every link today is a
 * full page load; route an in-app one through `WorkflowStartService` instead.
 */
export const workflowLinkGuard: CanActivateFn = (route) => {
  if (!route.queryParamMap.has(WORKFLOW_LINK_PARAM)) return true;
  if (!inject(SessionService).isAuthenticated()) return true;

  const router = inject(Router);
  if (!inject(FEATURES).workflows) {
    // Nothing to start: drop the link and leave any binding as an ordinary new conversation's.
    return router.createUrlTree(['/'], { queryParams: { ...route.queryParams, [WORKFLOW_LINK_PARAM]: null } });
  }
  const toast = inject(ToastService);
  const ref = parseWorkflowLink(route.queryParamMap.get(WORKFLOW_LINK_PARAM));
  if (ref) {
    const injector = inject(Injector);
    const assistantId = route.queryParamMap.get('assistantId') || undefined;
    import('./workflow-start.service')
      .then(({ WorkflowStartService }) =>
        injector.get(WorkflowStartService).start(ref, { fromLink: true, assistantId }),
      )
      .catch(() => toast.error('This workflow couldn’t be opened', 'Try again.'));
  } else {
    toast.info(WORKFLOW_LINK_DENIED.title, WORKFLOW_LINK_DENIED.message);
  }
  return router.createUrlTree(['/'], {
    queryParams: { ...route.queryParams, [WORKFLOW_LINK_PARAM]: null, assistantId: null, project: null },
  });
};
