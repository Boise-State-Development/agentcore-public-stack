import { Location } from '@angular/common';
import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { environment } from '../../../environments/environment';
import { routes } from '../../app.routes';
import { authGuard } from '../../auth/auth.guard';
import { SessionService } from '../../auth/session.service';
import { FEATURES } from '../features';
import { SystemService } from '../system.service';
import { ToastService } from '../toast/toast.service';
import { WORKFLOW_LINK_DENIED, parseWorkflowLink, workflowLinkFor, workflowLinkGuard } from './workflow-link';
import { WorkflowStartService } from './workflow-start.service';

@Component({ template: 'new conversation' })
class NewConversationStub {}

@Component({ template: 'sign in' })
class LoginStub {}

describe('workflow share links (#2789)', () => {
  it('builds the link the Share dialog shows, and reads it back', () => {
    const link = workflowLinkFor({ skillId: 'nsf_review', name: 'pre-review' }, 'https://ai.example.edu');
    expect(link).toBe('https://ai.example.edu/?workflow=nsf_review/pre-review');
    expect(parseWorkflowLink(new URL(link).searchParams.get('workflow'))).toEqual({ skillId: 'nsf_review', name: 'pre-review' });
  });

  it('encodes each part (no real id needs it; the encoding is belt and braces)', () => {
    expect(workflowLinkFor({ skillId: 'a&b', name: 'c d' }, '')).toBe('/?workflow=a%26b/c%20d');
  });

  it('accepts the longest name the server does, and no longer', () => {
    const longest = 'a'.repeat(100);
    expect(parseWorkflowLink(`nsf_review/${longest}`)).toEqual({ skillId: 'nsf_review', name: longest });
    expect(parseWorkflowLink(`nsf_review/${longest}a`)).toBeNull();
  });

  it('names no workflow for a value that is not a valid <skillId>/<name>, so no request is made', () => {
    const malformed = [
      null,
      '',
      'nsf_review',
      '/pre-review',
      'nsf_review/',
      'a/b/c',
      ' / ',
      // Fails the server's name rule, which would be a 400 ("its file has a problem"), not ask the owner.
      'nsf_review/Pre-Review',
      'nsf_review/pré',
      'nsf_review/pre review',
      'nsf_review/pre--review',
      'nsf_review/-pre',
      // Fails the skill id rule.
      'NSF/x',
      'ab/x',
      '1abc/x',
      'nsf-review/x',
      ' nsf_review/pre-review',
    ];
    for (const value of malformed) {
      expect(parseWorkflowLink(value), String(value)).toBeNull();
    }
  });

  describe('opening one', () => {
    let start: ReturnType<typeof vi.fn>;
    let info: ReturnType<typeof vi.fn>;
    let error: ReturnType<typeof vi.fn>;
    let signedIn: boolean;
    let workflows: boolean;

    beforeEach(() => {
      start = vi.fn().mockResolvedValue('new-conv');
      info = vi.fn();
      error = vi.fn();
      signedIn = true;
      workflows = true;
      harness = undefined;
      TestBed.configureTestingModule({
        providers: [
          provideRouter([{ path: '', component: NewConversationStub, canActivate: [workflowLinkGuard] }]),
          { provide: SessionService, useValue: { isAuthenticated: () => signedIn } },
          { provide: FEATURES, useFactory: () => ({ ...environment.features, workflows }) },
          { provide: WorkflowStartService, useValue: { start } },
          { provide: ToastService, useValue: { info, error } },
        ],
      });
    });

    let harness: RouterTestingHarness | undefined;

    async function follow(url: string): Promise<string> {
      harness ??= await RouterTestingHarness.create();
      await harness.navigateByUrl(url);
      return TestBed.inject(Router).url;
    }

    it('starts the workflow as the Workflows page’s Start does, and drops the param at once', async () => {
      const url = await follow('/?workflow=nsf_review/pre-review');

      expect(url).toBe('/');
      await vi.waitFor(() => expect(start).toHaveBeenCalledTimes(1));
      expect(start).toHaveBeenCalledWith({ skillId: 'nsf_review', name: 'pre-review' }, { fromLink: true });
      expect(info).not.toHaveBeenCalled();
    });

    it('keeps any other param and redirects to a URL without the link', async () => {
      // This in-app navigation defers the URL update, so the link never reaches Location here
      // anyway. The cold open (a pasted link) is what matters for reload and Back: the router's
      // initial navigation is `replaceUrl: true`, and a guard's redirect carries that over (checked
      // in @angular/router 21.2's RedirectRequest branch), so the history entry is replaced.
      const url = await follow('/?workflow=nsf_review/pre-review&utm=mail');

      expect(url).toBe('/?utm=mail');
      const shown = TestBed.inject(Location).path();
      expect(shown).toContain('utm=mail');
      expect(shown).not.toContain('workflow');
      await vi.waitFor(() => expect(start).toHaveBeenCalledTimes(1));
    });

    it('a link that names no workflow gets the same plain notice, and no start', async () => {
      const url = await follow('/?workflow=garbled');

      expect(url).toBe('/');
      expect(info).toHaveBeenCalledWith(WORKFLOW_LINK_DENIED.title, WORKFLOW_LINK_DENIED.message);
      await new Promise((resolve) => setTimeout(resolve));
      expect(start).not.toHaveBeenCalled();
    });

    it('signed out, it leaves the link whole for the sign-in to bring back', async () => {
      signedIn = false;
      const url = await follow('/?workflow=nsf_review/pre-review');

      expect(url).toBe('/?workflow=nsf_review%2Fpre-review');
      await new Promise((resolve) => setTimeout(resolve));
      expect(start).not.toHaveBeenCalled();
    });

    it('with an Agent on the link: starts as that Agent’s composer would, and never shows its page first', async () => {
      const url = await follow('/?workflow=a_b_c/x&assistantId=ast-1&project=p1');

      // Cleared from the redirect, so the Agent's (or project's) new conversation doesn't flash up.
      expect(url).toBe('/');
      await vi.waitFor(() => expect(start).toHaveBeenCalledTimes(1));
      // The workflow's own Agent still wins inside start(); else the conversation is ast-1's.
      expect(start).toHaveBeenCalledWith({ skillId: 'a_b_c', name: 'x' }, { fromLink: true, assistantId: 'ast-1' });
    });

    it('a malformed link with an Agent on it stays an ordinary new conversation with nobody bound', async () => {
      expect(await follow('/?workflow=a_b_c/Bad&assistantId=ast-1')).toBe('/');
      expect(info).toHaveBeenCalledWith(WORKFLOW_LINK_DENIED.title, WORKFLOW_LINK_DENIED.message);
    });

    it('with workflows off, it drops only the link and starts nothing', async () => {
      workflows = false;
      const url = await follow('/?workflow=nsf_review/pre-review&assistantId=ast-1');

      expect(url).toBe('/?assistantId=ast-1');
      await new Promise((resolve) => setTimeout(resolve));
      expect(start).not.toHaveBeenCalled();
      expect(info).not.toHaveBeenCalled();
    });

    it('a plain new conversation is untouched', async () => {
      expect(await follow('/?assistantId=ast-1')).toBe('/?assistantId=ast-1');
      expect(start).not.toHaveBeenCalled();
    });
  });

  describe('signed out, through the real new-conversation route', () => {
    it('authGuard sends the opener to sign in with the whole link as returnUrl, and nothing starts', async () => {
      const root = routes.find((route) => route.path === '')!;
      expect(root.canActivate).toEqual([authGuard, workflowLinkGuard]);

      const start = vi.fn();
      TestBed.configureTestingModule({
        providers: [
          provideRouter([
            { path: '', component: NewConversationStub, canActivate: root.canActivate },
            { path: 'auth/login', component: LoginStub },
          ]),
          { provide: SessionService, useValue: { isAuthenticated: () => false } },
          { provide: SystemService, useValue: { checkStatus: () => Promise.resolve(true) } },
          { provide: FEATURES, useValue: { ...environment.features, workflows: true } },
          { provide: WorkflowStartService, useValue: { start } },
          { provide: ToastService, useValue: { info: vi.fn(), error: vi.fn() } },
        ],
      });
      const harness = await RouterTestingHarness.create();
      await harness.navigateByUrl('/?workflow=nsf_review/pre-review');
      const router = TestBed.inject(Router);

      await vi.waitFor(() => expect(router.url.startsWith('/auth/login')).toBe(true));
      expect(router.parseUrl(router.url).queryParams['returnUrl']).toBe('/?workflow=nsf_review%2Fpre-review');
      await new Promise((resolve) => setTimeout(resolve));
      expect(start).not.toHaveBeenCalled();
    });
  });
});
