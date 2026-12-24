import { Dialog } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { PersonalAssistantService } from '../../personal-assistant/personal-assistant.service';
import { FEATURES } from '../../services/features';
import { ThreadHeaderComponent } from './thread-header.component';
import { ThreadNotesDialogComponent } from './thread-notes-dialog.component';

describe('ThreadHeaderComponent', () => {
  const dialog = { open: vi.fn() };
  const assistant = signal<{ assistantId: string } | null>(null);

  beforeEach(() => {
    TestBed.resetTestingModule();
    vi.clearAllMocks();
    assistant.set(null);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: Dialog, useValue: dialog },
        { provide: FEATURES, useValue: { personalAssistants: true } },
        { provide: PersonalAssistantService, useValue: { assistant } },
      ],
    });
  });

  function openMenu(): HTMLElement[] {
    const fixture = TestBed.createComponent(ThreadHeaderComponent);
    fixture.componentRef.setInput('thread', { scope: 'ast-cos', title: 'Chief of Staff' });
    fixture.detectChanges();
    const buttons: HTMLButtonElement[] = [...fixture.nativeElement.querySelectorAll('button')];
    expect(buttons.map(button => button.getAttribute('aria-label'))).toEqual(['Options for Chief of Staff']);
    buttons[0].click();
    fixture.detectChanges();
    return [...TestBed.inject(OverlayContainer).getContainerElement().querySelectorAll<HTMLElement>('[role="menuitem"]')];
  }

  it('is one button, whose menu has only what belongs to the thread', () => {
    const items = openMenu();
    expect(items.map(item => item.textContent!.trim())).toEqual(['Notes', 'Schedules']);
    expect(items[1].getAttribute('href')).toBe('/schedules');
    items[0].click();
    expect(dialog.open).toHaveBeenCalledWith(ThreadNotesDialogComponent, {
      data: { scope: 'ast-cos', title: 'Chief of Staff' },
      restoreFocus: expect.objectContaining({ tagName: 'BUTTON' }),
    });
  });

  it("links the user's own assistant to its settings", () => {
    assistant.set({ assistantId: 'ast-cos' });
    const items = openMenu();
    expect(items.map(item => item.textContent!.trim())).toEqual(['Notes', 'Settings']);
    expect(items[1].getAttribute('href')).toBe('/assistant');
  });
});
