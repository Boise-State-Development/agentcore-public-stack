import { NO_ERRORS_SCHEMA, computed, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AgentMentionService, MentionableAgent } from '../../../agents/services/agent-mention.service';
import { SkillCommand, SkillCommandService } from '../../../services/skill/skill-command.service';
import { FileUploadService } from '../../../services/file-upload';
import { SystemPromptsService } from '../../../services/system-prompts/system-prompts.service';
import { ToastService } from '../../../services/toast/toast.service';
import { ToolService } from '../../../services/tool/tool.service';
import { ModelService } from '../../services/model/model.service';
import { VoiceChatService } from '../../services/voice';
import { DictationService, type DictationStatus } from '../../services/dictation';
import { SteeringService } from '../../services/chat/steering.service';
import { ShortcutTargetsService } from '../../../components/shortcuts/shortcut-targets.service';
import { WORKFLOW_CHAT_LOCKED, WorkflowRunStateService } from '../../services/handoff/workflow-run-state.service';
import { RunReview } from '../../services/handoff/workflow-run.models';
import { ChatInputComponent } from './chat-input.component';

/**
 * #2863: while a saved workflow that locks the start has its run sheet open on this conversation,
 * nothing goes into the conversation from the chat box. Services are DI stand-ins, per the house rule.
 */

class SteeringServiceStub {
  readonly applied = signal<string[]>([]);
  readonly held = signal(false);
  canSteer(): boolean { return false; }
  markToolUsed(): void {}
  startTurn(): void {}
  async arm(): Promise<boolean> { return false; }
  async withdraw(): Promise<void> {}
  shouldHoldQueue(): boolean { return this.held(); }
  publishQueue(): void {}
  carriedFor(): { id: string; text: string }[] { return []; }
  recordApplied(): void {}
  consumeApplied(): void {}
  reset(): void {}
}
class SkillCommandServiceStub {
  readonly commands = signal<SkillCommand[]>([]);
  readonly loading = signal(false);
  readonly agentLocked = signal(false);
  async load(): Promise<void> {}
  search(): SkillCommand[] { return []; }
  bySlugOrUndefined(): SkillCommand | undefined { return undefined; }
}
class ModelServiceStub {
  readonly selectedModel = signal({ modelId: 'm', inputModalities: ['TEXT'] });
}
class MentionServiceStub {
  readonly mentionable = signal<MentionableAgent[]>([]);
  readonly loading = signal(false);
  async load(): Promise<void> {}
  search(): MentionableAgent[] { return []; }
}
class DictationServiceStub {
  readonly status = signal<DictationStatus>('idle');
  readonly levels = signal<number[]>([]);
  readonly unavailable = signal(false);
  readonly isSupported = signal(true);
  readonly transcript = signal('');
  readonly isActive = computed(() => this.status() !== 'idle');
  readonly start = vi.fn(async () => this.status.set('listening'));
  readonly finish = vi.fn();
  readonly cancel = vi.fn(() => this.status.set('idle'));
}

/** A saved workflow's sheet, as `WorkflowRunService.open` sets it the moment it opens. */
function sheet(workflow: { requestLocked?: boolean; request?: string }): RunReview {
  return {
    draft: { agents: [], request: '' },
    phase: 'ready',
    request: workflow.request ?? '',
    steps: [],
    card: '',
    cardRemoved: false,
    fileIds: [],
    workflow: {
      ref: { skillId: 'SKL-1', name: 'nsf-review' },
      document: { workflow: { title: 'NSF review', ...workflow } },
    },
  } as unknown as RunReview;
}

const LOCKED = { requestLocked: true, request: 'Review this proposal against the solicitation.' };

describe('ChatInputComponent — a locked workflow’s sheet holds the chat box (#2863)', () => {
  let fixture: ComponentFixture<ChatInputComponent>;
  let component: ChatInputComponent;
  let runState: WorkflowRunStateService;
  let dictation: DictationServiceStub;
  let voice: { status: ReturnType<typeof signal<string>>; isVoiceActive: ReturnType<typeof signal<boolean>>; agentTranscript: ReturnType<typeof signal<string>>; connect: ReturnType<typeof vi.fn>; disconnect: ReturnType<typeof vi.fn> };
  let submitted: { content: string }[];
  let attached: File[];

  function configure(): Promise<void> {
    return TestBed.configureTestingModule({
      imports: [ChatInputComponent],
      providers: [
        { provide: AgentMentionService, useClass: MentionServiceStub },
        { provide: SkillCommandService, useClass: SkillCommandServiceStub },
        {
          provide: FileUploadService,
          useValue: {
            pendingUploadsList: signal([]),
            hasActivePendingUploads: signal(false),
            presigningCount: signal(0), presigningFor: () => 0,
            readyUploadIds: signal([]),
            readyUploads: computed(() => []),
            clearReadyUploads: () => undefined,
            clearPendingUpload: () => undefined,
            listSessionFiles: async () => [],
            registerKnownFile: () => undefined,
          },
        },
        { provide: ToastService, useValue: { error: vi.fn(), warning: vi.fn(), info: vi.fn() } },
        { provide: ToolService, useValue: {} },
        { provide: ModelService, useClass: ModelServiceStub },
        { provide: VoiceChatService, useValue: voice },
        { provide: DictationService, useValue: dictation },
        { provide: SystemPromptsService, useValue: { activePrompt: signal(null) } },
        { provide: Router, useValue: { navigate: () => Promise.resolve(true) } },
        { provide: SteeringService, useClass: SteeringServiceStub },
      ],
    })
      .overrideComponent(ChatInputComponent, { set: { imports: [], schemas: [NO_ERRORS_SCHEMA] } })
      .compileComponents();
  }

  beforeEach(async () => {
    dictation = new DictationServiceStub();
    voice = {
      status: signal('idle'),
      isVoiceActive: signal(false),
      agentTranscript: signal(''),
      connect: vi.fn(async () => undefined),
      disconnect: vi.fn(async () => undefined),
    };
    await configure();

    runState = TestBed.inject(WorkflowRunStateService);
    fixture = TestBed.createComponent(ChatInputComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('showFileControls', true);
    fixture.componentRef.setInput('showVoiceControl', true);
    fixture.componentRef.setInput('showScopePicker', true);
    fixture.componentRef.setInput('autoFocus', false);
    fixture.componentRef.setInput('sessionId', 'sess-1');
    submitted = [];
    attached = [];
    component.messageSubmitted.subscribe((m) => submitted.push(m));
    component.fileAttached.subscribe((f) => attached.push(f));
    fixture.detectChanges();
  });

  afterEach(() => {
    TestBed.resetTestingModule();
    localStorage.clear();
  });

  const el = (): HTMLElement => fixture.nativeElement as HTMLElement;
  const textarea = (): HTMLTextAreaElement => el().querySelector('textarea')!;
  const dictate = (): HTMLButtonElement => el().querySelector('button[aria-label="Dictate"]')!;
  const voiceButton = (): HTMLButtonElement => el().querySelector('.voice-control button')!;
  const voiceOptions = (): HTMLButtonElement => el().querySelector('button[aria-label="Voice mode options"]')!;
  const prop = (selector: string): boolean => (el().querySelector(selector) as unknown as { disabled: boolean }).disabled;

  function open(review: RunReview, sessionId = 'sess-1'): void {
    runState.setReview(sessionId, review);
    fixture.detectChanges();
  }

  function type(value: string): void {
    textarea().value = value;
    textarea().dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  function enter(): void {
    textarea().dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
    fixture.detectChanges();
  }

  function expectOpen(): void {
    expect(component.lockedReason()).toBeNull();
    expect(textarea().disabled).toBe(false);
    expect(textarea().hasAttribute('aria-describedby')).toBe(false);
    expect(el().querySelector('[data-testid="composer-locked-reason"]')).toBeNull();
    expect(el().querySelector('[data-testid="composer-locked-status"]')!.textContent!.trim()).toBe('');
    expect(prop('app-composer-add-menu')).toBe(false);
    expect(prop('app-model-dropdown')).toBe(false);
    expect(dictate().disabled).toBe(false);
    expect(voiceButton().disabled).toBe(false);
    type('hello');
    enter();
    expect(submitted.map((m) => m.content)).toEqual(['hello']);
  }

  it('1. turns every way in off while the sheet is open, and says why in words', () => {
    type('draft I wrote before');
    open(sheet(LOCKED));

    expect(component.lockedReason()).toBe(WORKFLOW_CHAT_LOCKED);
    expect(textarea().disabled).toBe(true);
    expect(textarea().getAttribute('placeholder')).toBe('Start the workflow to chat.');
    const visible = el().querySelector('[data-testid="composer-locked-reason"]')!;
    expect(visible.textContent!.trim()).toBe('Start the workflow to chat.');
    // Not colour alone: a lock icon and the words, beside a faded box.
    expect(visible.querySelector('ng-icon[name="heroLockClosed"]')).not.toBeNull();
    expect(el().querySelector('[data-locked="true"]')).not.toBeNull();

    expect(prop('app-composer-add-menu')).toBe(true);
    expect(prop('app-model-dropdown')).toBe(true);
    expect(prop('app-composer-scope-picker')).toBe(true);
    expect(dictate().disabled).toBe(true);
    expect(voiceButton().disabled).toBe(true);
    expect(voiceOptions().disabled).toBe(true);

    // The draft survives, but no path sends it.
    expect(textarea().value).toBe('draft I wrote before');
    enter();
    component.onSubmit();
    component.submitText('A starter prompt');
    expect(submitted).toEqual([]);
  });

  it('1. keyboard shortcuts, paste, drop and the + paths can’t get round it', async () => {
    open(sheet(LOCKED));

    const paste = new Event('paste', { cancelable: true }) as ClipboardEvent;
    Object.defineProperty(paste, 'clipboardData', { value: { getData: () => 'pasted text' } });
    textarea().dispatchEvent(paste);
    expect(paste.defaultPrevented).toBe(true);

    const file = new File(['x'], 'proposal.pdf', { type: 'application/pdf' });
    const shell = el().querySelector<HTMLElement>('[data-locked="true"]')!;
    const dragEnter = new Event('dragenter', { cancelable: true }) as DragEvent;
    Object.defineProperty(dragEnter, 'dataTransfer', { value: { types: ['Files'], files: [file] } });
    shell.dispatchEvent(dragEnter);
    fixture.detectChanges();
    expect(el().textContent).not.toContain('Drop files here');
    const drop = new Event('drop', { cancelable: true }) as DragEvent;
    Object.defineProperty(drop, 'dataTransfer', { value: { types: ['Files'], files: [file] } });
    shell.dispatchEvent(drop);
    // The browser must not open the file in the tab either.
    expect(drop.defaultPrevented).toBe(true);
    await fixture.whenStable();
    expect(attached).toEqual([]);

    const picker = el().querySelector<HTMLInputElement>('#chat-input-file-upload')!;
    const click = vi.spyOn(picker, 'click');
    component.openFilePicker();
    expect(click).not.toHaveBeenCalled();
    component.onSourceFilesPicked({ connector: {}, files: [{}] } as never);
    component.onSourceFolderPicked({ connector: {}, folder: {} } as never);
    component.insertSkillCommand({ skillId: 's1', slug: 'brand-deck', name: 'Brand Deck', description: '' });
    expect(component.userInput()).toBe('');

    await component.startDictation();
    expect(dictation.start).not.toHaveBeenCalled();
    await component.toggleVoice();
    expect(voice.connect).not.toHaveBeenCalled();

    // Shift+Esc finds no composer to focus rather than a dead field.
    expect(TestBed.inject(ShortcutTargetsService).focusComposer()).toBe(false);
  });

  it('1. is announced to screen readers, and the field is described by the reason', () => {
    const status = el().querySelector('[data-testid="composer-locked-status"]')!;
    // The live region is there before the sheet opens, so filling it is heard.
    expect(status.getAttribute('role')).toBe('status');
    open(sheet(LOCKED));
    expect(status.textContent!.trim()).toBe('Start the workflow to chat.');
    expect(textarea().getAttribute('aria-describedby')).toBe(status.id);
  });

  it('6. the composer never puts focus in the dead field', () => {
    fixture.componentRef.setInput('autoFocus', true);
    // Control: moving to a conversation is when the composer focuses itself.
    fixture.componentRef.setInput('sessionId', 'sess-2');
    fixture.detectChanges();
    expect(document.activeElement).toBe(textarea());
    textarea().blur();

    // A locked one it leaves alone; the run sheet takes focus when it opens.
    runState.setReview('sess-3', sheet(LOCKED));
    fixture.componentRef.setInput('sessionId', 'sess-3');
    fixture.detectChanges();
    expect(textarea().disabled).toBe(true);
    expect(document.activeElement).not.toBe(textarea());
  });

  it('1. a follow-up queued before the sheet opened waits for Start', () => {
    fixture.componentRef.setInput('isChatLoading', true);
    fixture.detectChanges();
    type('and also this');
    enter();
    expect(component.queuedMessages().length).toBe(1);

    open(sheet(LOCKED));
    fixture.componentRef.setInput('isChatLoading', false);
    fixture.detectChanges();
    expect(submitted).toEqual([]);

    runState.clearReview('sess-1');
    fixture.detectChanges();
    expect(submitted.map((m) => m.content)).toEqual(['and also this']);
  });

  it('1. a voice conversation running when the sheet opens is ended', () => {
    voice.isVoiceActive.set(true);
    fixture.detectChanges();
    open(sheet(LOCKED));
    expect(voice.disconnect).toHaveBeenCalled();
    // And the voice button still ends one rather than being stuck on.
    expect(voiceButton().disabled).toBe(false);
  });

  it('1. a dictation running when the sheet opens is ended', async () => {
    await component.startDictation();
    fixture.detectChanges();
    expect(dictation.isActive()).toBe(true);
    open(sheet(LOCKED));
    expect(dictation.cancel).toHaveBeenCalled();
  });

  it('2. a cleared sheet gives the chat box back, every control working as normal', () => {
    open(sheet(LOCKED));
    // Start and Cancel both end by clearing the review; that Start does so only once approve
    // answers is pinned in workflow-run.saved.spec.ts.
    runState.clearReview('sess-1');
    fixture.detectChanges();
    expectOpen();
  });

  it('3. Cancel gives the chat box back, and a reopened sheet locks it again', () => {
    open(sheet(LOCKED));
    runState.clearReview('sess-1');
    fixture.detectChanges();
    expect(textarea().disabled).toBe(false);
    open(sheet(LOCKED));
    expect(textarea().disabled).toBe(true);
  });

  it('3. after a reload the sheet is gone, so the same conversation’s chat box is available, as after Cancel', async () => {
    // The sheet lives only in this tab's run state; a reload starts with none, whatever the server's
    // open WFRUN# row says. On purpose: there is no sheet to press Start on.
    open(sheet(LOCKED));
    expect(textarea().disabled).toBe(true);
    // A reload: the app's root services and the composer are built again, and nothing reopens the sheet.
    fixture.destroy();
    TestBed.resetTestingModule();
    await configure();
    fixture = TestBed.createComponent(ChatInputComponent);
    fixture.componentRef.setInput('autoFocus', false);
    fixture.componentRef.setInput('sessionId', 'sess-1');
    fixture.detectChanges();
    expect(TestBed.inject(WorkflowRunStateService).reviewFor('sess-1')).toBeUndefined();
    expect(textarea().disabled).toBe(false);
    expect(el().querySelector('[data-testid="composer-locked-reason"]')).toBeNull();
  });

  it('1. holds every phase of the sheet, not only ready', () => {
    for (const phase of ['loading', 'blocked', 'starting', 'error'] as const) {
      open({ ...sheet(LOCKED), phase });
      expect(textarea().disabled).toBe(true);
    }
  });

  it('4. an unlocked workflow, a lock with no request, and another conversation’s sheet change nothing', () => {
    open(sheet({ request: 'Review it' }));
    expect(textarea().disabled).toBe(false);
    open(sheet({ requestLocked: true, request: '  ' }));
    expect(textarea().disabled).toBe(false);
    open(sheet({ requestLocked: true }));
    expect(textarea().disabled).toBe(false);
    runState.clearReview('sess-1');
    open(sheet(LOCKED), 'sess-other');
    expectOpen();
  });

  it('4. a run of @-mentions has no workflow, so it never locks', () => {
    const mentions = { ...sheet(LOCKED) };
    delete mentions.workflow;
    open(mentions);
    expect(textarea().disabled).toBe(false);
  });
});
