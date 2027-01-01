import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { signal } from '@angular/core';
import { SessionService } from '../../session/services/session/session.service';
import { ChatStateService } from '../../session/services/chat/chat-state.service';
import { SidenavService } from '../../services/sidenav/sidenav.service';

describe('Topnav', () => {
  let mockRouter: any;
  let mockSessionService: any;
  let mockSidenavService: any;
  let mockChatStateService: any;
  let metadataLoading: ReturnType<typeof signal<boolean>>;
  let loadingSessionIds: Set<string>;

  beforeEach(() => {
    TestBed.resetTestingModule();
    mockRouter = { navigate: vi.fn() };
    metadataLoading = signal(false);
    mockSessionService = {
      currentSession: signal({ sessionId: 'test-session', title: 'Test Session' }),
      sessionMetadataResource: { isLoading: metadataLoading },
      markSessionRead: vi.fn(),
      markSessionUnread: vi.fn(),
      refreshSessions: vi.fn(),
      pinnedSessionIds: signal(new Set<string>()),
      setSessionPinned: vi.fn().mockResolvedValue(undefined),
      mergedSessionsResource: signal({ sessions: [] as any[] }),
    };
    loadingSessionIds = new Set<string>();
    mockChatStateService = {
      isSessionLoading: (id: string) => loadingSessionIds.has(id),
      markSessionUnread: vi.fn(),
      clearSessionUnread: vi.fn(),
    };
    mockSidenavService = { open: vi.fn() };

    TestBed.configureTestingModule({
      providers: [
        { provide: Router, useValue: mockRouter },
        { provide: SessionService, useValue: mockSessionService },
        { provide: ChatStateService, useValue: mockChatStateService },
        { provide: SidenavService, useValue: mockSidenavService },
      ],
    });
  });

  afterEach(() => {
    TestBed.resetTestingModule();
  });

  async function createComponent() {
    const { Topnav } = await import('./topnav');
    return TestBed.runInInjectionContext(() => new Topnav());
  }

  it('should expose currentSession from SessionService', async () => {
    const component = await createComponent();
    expect(component.currentSession()).toEqual({ sessionId: 'test-session', title: 'Test Session' });
  });

  describe('title pending / fallback', () => {
    it('is not pending when the session already has a title', async () => {
      const component = await createComponent();
      expect((component as any).titlePending()).toBe(false);
      expect((component as any).displayTitle()).toBe('Test Session');
    });

    it('is pending while metadata is still loading (hard refresh)', async () => {
      mockSessionService.currentSession.set({ sessionId: 'sess-1', title: '' });
      metadataLoading.set(true);
      const component = await createComponent();
      expect((component as any).titlePending()).toBe(true);
    });

    it('is pending while a brand-new session is streaming its first response', async () => {
      mockSessionService.currentSession.set({ sessionId: 'sess-1', title: '' });
      loadingSessionIds.add('sess-1');
      const component = await createComponent();
      expect((component as any).titlePending()).toBe(true);
    });

    it('falls back to "Untitled Session" once resolved with no title', async () => {
      // Not loading, not streaming, empty title → the skeleton must clear.
      mockSessionService.currentSession.set({ sessionId: 'sess-1', title: '' });
      const component = await createComponent();
      expect((component as any).titlePending()).toBe(false);
      expect((component as any).displayTitle()).toBe('Untitled Session');
    });
  });

  describe('title beside the Agent chip', () => {
    it('shows the full title when no chip is beside it', async () => {
      mockSessionService.currentSession.set({ sessionId: 'sess-1', title: 'Timeline checker · Proposal review' });
      const component = await createComponent();
      expect((component as any).visibleTitle()).toBe('Timeline checker · Proposal review');
    });

    it('drops the leading Agent name the chip already shows (a workflow run step)', async () => {
      const { titleBesideCrumb } = await import('./topnav');
      expect(titleBesideCrumb('Timeline checker · Proposal review', 'Timeline checker')).toBe('Proposal review');
    });

    it('leaves any other title whole', async () => {
      const { titleBesideCrumb } = await import('./topnav');
      expect(titleBesideCrumb('Proposal review', 'Timeline checker')).toBe('Proposal review');
      expect(titleBesideCrumb('Timeline checkers · x', 'Timeline checker')).toBe('Timeline checkers · x');
      expect(titleBesideCrumb('Timeline checker', 'Timeline checker')).toBe('Timeline checker');
      expect(titleBesideCrumb('Timeline checker · Proposal review', null)).toBe('Timeline checker · Proposal review');
    });
  });

  it('shows no title or title menu where the crumb names the conversation (a standing thread)', async () => {
    const { Topnav } = await import('./topnav');
    mockSidenavService.isCollapsed = signal(false);
    const fixture = TestBed.createComponent(Topnav);
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('[aria-haspopup="menu"]')).not.toBeNull();
    fixture.componentRef.setInput('showTitle', false);
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('button, input, [role="status"]')).toBeNull();
  });

  describe('mark as read/unread toggle', () => {
    it('marks a read session unread and surfaces the sidebar dot optimistically', async () => {
      mockSessionService.currentSession.set({ sessionId: 'sess-1', title: 'T', unread: false });
      const component = await createComponent();

      expect((component as any).isCurrentUnread()).toBe(false);
      (component as any).onToggleReadClick(new Event('click'));

      expect(mockSessionService.markSessionUnread).toHaveBeenCalled();
      expect(mockChatStateService.markSessionUnread).toHaveBeenCalledWith('sess-1');
      expect(mockSessionService.markSessionRead).not.toHaveBeenCalled();
    });

    it('marks an unread session read, clears the client dot, and refreshes the sidebar', async () => {
      mockSessionService.currentSession.set({ sessionId: 'sess-1', title: 'T', unread: true });
      const component = await createComponent();

      expect((component as any).isCurrentUnread()).toBe(true);
      (component as any).onToggleReadClick(new Event('click'));

      expect(mockSessionService.markSessionRead).toHaveBeenCalled();
      expect(mockChatStateService.clearSessionUnread).toHaveBeenCalledWith('sess-1');
      expect(mockSessionService.refreshSessions).toHaveBeenCalled();
      expect(mockSessionService.markSessionUnread).not.toHaveBeenCalled();
    });
  });
});

// Pin/Unpin in the header menu mirrors the sidebar row menu's item.
describe('Topnav pin toggle', () => {
  const flush = () => new Promise<void>(resolve => queueMicrotask(resolve));
  let sessionService: any;

  beforeEach(() => {
    TestBed.resetTestingModule();
    sessionService = {
      currentSession: signal<any>({ sessionId: 'sess-1', title: 'T' }),
      sessionMetadataResource: { isLoading: signal(false) },
      pinnedSessionIds: signal(new Set<string>()),
      setSessionPinned: vi.fn().mockResolvedValue(undefined),
      mergedSessionsResource: signal({ sessions: [] as any[] }),
    };
    TestBed.configureTestingModule({
      providers: [
        { provide: Router, useValue: { navigate: vi.fn() } },
        { provide: SessionService, useValue: sessionService },
        { provide: ChatStateService, useValue: { isSessionLoading: () => false } },
        { provide: SidenavService, useValue: { open: vi.fn() } },
      ],
    });
  });

  afterEach(() => TestBed.resetTestingModule());

  async function create() {
    const { Topnav } = await import('./topnav');
    return TestBed.runInInjectionContext(() => new Topnav()) as any;
  }

  it('pins an unpinned conversation and unpins a pinned one', async () => {
    const component = await create();
    component.onTogglePinClick(new Event('click'));
    await flush();
    expect(sessionService.setSessionPinned).toHaveBeenLastCalledWith('sess-1', true);

    sessionService.pinnedSessionIds.set(new Set(['sess-1']));
    expect(component.isCurrentPinned()).toBe(true);
    component.onTogglePinClick(new Event('click'));
    await flush();
    expect(sessionService.setSessionPinned).toHaveBeenLastCalledWith('sess-1', false);
  });

  it('hides Pin for a project task, as the sidebar does', async () => {
    const component = await create();
    expect(component.canPinCurrent()).toBe(true);

    sessionService.currentSession.set({ sessionId: 'sess-1', title: 'T', preferences: { projectId: 'p1' } });
    expect(component.canPinCurrent()).toBe(false);

    // A new task whose preferences have only reached the list row so far.
    sessionService.currentSession.set({ sessionId: 'sess-1', title: 'T' });
    sessionService.mergedSessionsResource.set({ sessions: [{ sessionId: 'sess-1', preferences: { projectId: 'p1' } }] });
    expect(component.canPinCurrent()).toBe(false);
  });
});
