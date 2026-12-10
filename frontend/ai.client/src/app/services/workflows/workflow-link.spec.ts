import { Location } from '@angular/common';
import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { environment } from '../../../environments/environment';
import { SessionService } from '../../auth/session.service';
import { FEATURES } from '../features';
import { ToastService } from '../toast/toast.service';
import { WORKFLOW_LINK_DENIED, parseWorkflowLink, workflowLinkFor, workflowLinkGuard } from './workflow-link';
import { WorkflowStartService } from './workflow-start.service';

@Component({ template: 'new conversation' })
class NewConversationStub {}

describe('workflow share links (#2789)', () => {
  it('builds the link the Share dialog shows, and reads it back', () => {
    const link = workflowLinkFor({ skillId: 'nsf_review', name: 'pre-review' }, 'https://ai.example.edu');
    expect(link).toBe('https://ai.example.edu/?workflow=nsf_review/pre-review');
    expect(parseWorkflowLink(new URL(link).searchParams.get('workflow'))).toEqual({ skillId: 'nsf_review', name: 'pre-review' });
  });

  it('encodes each part, so the link survives whatever the ids hold', () => {
    const link = workflowLinkFor({ skillId: 'a&b', name: 'c d' }, '');
    expect(link).toBe('/?workflow=a%26b/c%20d');
    expect(parseWorkflowLink(new URL(link, 'https://x').searchParams.get('workflow'))).toEqual({ skillId: 'a&b', name: 'c d' });
  });

  it('names no workflow for a value that is not <skillId>/<name>', () => {
    for (const value of [null, '', 'nsf_review', '/pre-review', 'nsf_review/', 'a/b/c', ' / ']) {
      expect(parseWorkflowLink(value)).toBeNull();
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

    it('keeps any other param, and the address bar never holds the link, so a reload starts nothing', async () => {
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

    it('with workflows off, it drops the param and starts nothing', async () => {
      workflows = false;
      const url = await follow('/?workflow=nsf_review/pre-review');

      expect(url).toBe('/');
      await new Promise((resolve) => setTimeout(resolve));
      expect(start).not.toHaveBeenCalled();
      expect(info).not.toHaveBeenCalled();
    });

    it('a plain new conversation is untouched', async () => {
      expect(await follow('/?assistantId=ast-1')).toBe('/?assistantId=ast-1');
      expect(start).not.toHaveBeenCalled();
    });
  });
});
