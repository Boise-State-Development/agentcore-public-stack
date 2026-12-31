import { Dialog } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { expectNamedDialog } from '../../../../testing/cdk-dialog';
import { SUPPRESS_ERROR_TOAST } from '../../../auth/error.interceptor';
import { ConfigService } from '../../../services/config.service';
import { ChatStateService } from '../../services/chat/chat-state.service';
import { ModelService } from '../../services/model/model.service';
import { SessionLongContext, SessionMetadata } from '../../services/models/session-metadata.model';
import { SessionService } from '../../services/session/session.service';
import { LongContextControlComponent } from './long-context-control.component';
import { longContextPrice } from './long-context-price';

const URL = 'http://api/sessions/s1/long-context';
const HAIKU = 'us.anthropic.claude-haiku-5-5';

const offer = (overrides: Partial<SessionLongContext> = {}): SessionLongContext => ({
  modelIds: [],
  modelId: HAIKU,
  offered: true,
  thresholdTokens: 100_000,
  inputMultiplier: 5,
  outputMultiplier: 5,
  ...overrides,
});

describe('longContextPrice', () => {
  it('gives one number when input and output cost the same', () => {
    expect(longContextPrice(offer())).toBe(
      'messages cost 5 times as much while this conversation is over 100k tokens',
    );
  });

  it('gives both when they differ', () => {
    const price = longContextPrice(offer({ thresholdTokens: 272_000, inputMultiplier: 2, outputMultiplier: 1.5 }));
    expect(price).toContain('2 times as much to read');
    expect(price).toContain('replies cost 1.5 times as much');
    expect(price).toContain('over 272k tokens');
  });

  it('is null when the model row has no price to show', () => {
    expect(longContextPrice(offer({ outputMultiplier: undefined }))).toBeNull();
  });
});

describe('LongContextControlComponent', () => {
  let fixture: ComponentFixture<LongContextControlComponent>;
  let el: HTMLElement;
  let http: HttpTestingController;
  const streaming = signal(false);
  const currentSession = signal({ sessionId: 's1' } as SessionMetadata);
  let reads: { answer: (state?: SessionLongContext) => void; fail: () => void }[];

  const settle = async () => {
    await new Promise((resolve) => setTimeout(resolve));
    fixture.detectChanges();
    await new Promise((resolve) => setTimeout(resolve));
    fixture.detectChanges();
  };
  const button = () => el.querySelector('button');
  const dialogButton = (label: string) =>
    [...document.querySelectorAll<HTMLButtonElement>('.cdk-dialog-container button')].find(
      (b) => b.textContent?.trim() === label,
    )!;
  const open = async (state?: SessionLongContext) => {
    fixture.detectChanges();
    reads[0].answer(state);
    await settle();
  };

  beforeEach(() => {
    streaming.set(false);
    currentSession.set({ sessionId: 's1' } as SessionMetadata);
    reads = [];
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: ConfigService, useValue: { appApiUrl: signal('http://api') } },
        { provide: ChatStateService, useValue: { isSessionLoading: () => streaming() } },
        { provide: ModelService, useValue: { availableModels: signal([{ modelId: HAIKU, modelName: 'Claude Haiku 5.5' }]) } },
        {
          provide: SessionService,
          useValue: {
            currentSession,
            getSessionMetadata: () =>
              new Promise((resolve, reject) =>
                reads.push({ answer: (longContext) => resolve({ sessionId: 's1', longContext }), fail: () => reject(new Error()) }),
              ),
          },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(LongContextControlComponent);
    fixture.componentRef.setInput('sessionId', 's1');
    el = fixture.nativeElement;
    document.body.append(el);
  });

  afterEach(() => {
    TestBed.inject(Dialog).closeAll();
    http.verify();
    el.remove();
  });

  it.each([
    ['the feature is off', undefined],
    ['the admin does not allow it', offer({ offered: false })],
    ['the choice is stored but no longer allowed', offer({ offered: false, modelIds: [HAIKU] })],
    ['the price is unknown', offer({ inputMultiplier: null })],
  ])('shows nothing when %s', async (_, state) => {
    await open(state);
    expect(button()).toBeNull();
  });

  it('turns on only after the price is accepted', async () => {
    await open(offer());
    button()!.click();
    await settle();
    const container = document.querySelector<HTMLElement>('.cdk-dialog-container')!;
    expectNamedDialog(container, {
      role: 'alertdialog',
      name: 'Keep more of this conversation?',
      description:
        /^On Claude Haiku 5\.5, messages cost 5 times as much while this conversation is over 100k tokens\. This counts toward your monthly limit\. It applies only to this conversation and this model\.$/,
    });
    dialogButton('Cancel').click();
    await settle();
    http.expectNone(URL);

    button()!.click();
    await settle();
    dialogButton('Keep more').click();
    await settle();
    expect(button()!.disabled).toBe(true);
    const req = http.expectOne({ url: URL, method: 'PUT' });
    expect(req.request.body).toEqual({ modelId: HAIKU });
    expect(req.request.context.get(SUPPRESS_ERROR_TOAST)).toBe(true);
    req.flush(offer({ modelIds: [HAIKU] }));
    await settle();
    expect(button()!.textContent).toContain('Turn off');
    expect(el.textContent).toContain('On Claude Haiku 5.5, messages cost 5 times as much');
    expect(document.activeElement).toBe(button());
    // The next open starts from this, not from what the page loaded with.
    expect(currentSession().longContext?.modelIds).toEqual([HAIKU]);
  });

  it('does not mention a limit to someone without one', async () => {
    fixture.componentRef.setInput('hasLimit', false);
    await open(offer());
    button()!.click();
    await settle();
    expect(document.querySelector('.cdk-dialog-container')!.textContent).not.toContain('monthly limit');
  });

  it('turns off without asking and says when that takes effect', async () => {
    await open(offer({ modelIds: [HAIKU] }));
    button()!.click();
    await settle();
    const req = http.expectOne({ url: URL, method: 'DELETE' });
    expect(req.request.body).toEqual({ modelId: HAIKU });
    req.flush(offer());
    await settle();
    expect(button()!.textContent).toContain('Keep more');
    expect(el.textContent).toContain('Your next message still includes the whole conversation');
  });

  it('shows why a change was refused and keeps the old state', async () => {
    await open(offer({ modelIds: [HAIKU] }));
    button()!.click();
    await settle();
    http
      .expectOne(URL)
      .flush({ detail: 'Wait for the response to finish before changing this' }, { status: 409, statusText: 'Conflict' });
    await settle();
    expect(el.querySelector('[role=alert]')!.textContent).toContain('Wait for the response to finish');
    expect(button()!.textContent).toContain('Turn off');
    expect(button()!.disabled).toBe(false);
  });

  it('waits while a response streams, then reads the session again', async () => {
    await open(offer());
    streaming.set(true);
    await settle();
    expect(button()!.disabled).toBe(true);
    expect(el.textContent).toContain('when the response finishes');
    streaming.set(false);
    await settle();
    expect(reads.length).toBe(2);
    // The turn ran on a model that doesn't offer it.
    reads[1].answer(offer({ offered: false, modelId: 'other' }));
    await settle();
    expect(button()).toBeNull();
  });

  it('starts from what the page already loaded, and hides when it cannot be read', async () => {
    currentSession.set({ sessionId: 's1', longContext: offer({ modelIds: [HAIKU] }) } as SessionMetadata);
    await settle();
    expect(button()!.textContent).toContain('Turn off');
    reads[0].fail();
    await settle();
    expect(button()).toBeNull();
  });

  it('ignores a slow answer for the conversation the user left', async () => {
    fixture.detectChanges();
    fixture.componentRef.setInput('sessionId', 's2');
    await settle();
    reads[1].answer(undefined);
    await settle();
    reads[0].answer(offer({ modelIds: [HAIKU] }));
    await settle();
    expect(button()).toBeNull();
  });
});
