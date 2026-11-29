import { describe, it, expect, beforeEach, vi } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { Dialog } from '@angular/cdk/dialog';
import { of } from 'rxjs';
import { InstructionSuggestionService } from './instruction-suggestion.service';
import { ScheduleService } from './schedule.service';
import { NotificationsService } from '../../services/notifications/notifications.service';
import { ToastService } from '../../services/toast/toast.service';
import { InstructionSuggestionDialogComponent } from '../components/instruction-suggestion-dialog/instruction-suggestion-dialog.component';
import { ScheduledPrompt } from '../models/schedule.model';

/** What happens after the suggestion review dialog closes (proactive-trust §3.3). */
describe('InstructionSuggestionService', () => {
  let closed: unknown;
  const dialog = { open: vi.fn(() => ({ closed: of(closed) })) };
  const schedules = { applyServerCopy: vi.fn() };
  const notifications = { refresh: vi.fn().mockResolvedValue(undefined) };
  const toast = { success: vi.fn(), info: vi.fn() };

  beforeEach(() => {
    vi.clearAllMocks();
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [
        { provide: Dialog, useValue: dialog },
        { provide: ScheduleService, useValue: schedules },
        { provide: NotificationsService, useValue: notifications },
        { provide: ToastService, useValue: toast },
      ],
    });
  });

  const service = () => TestBed.inject(InstructionSuggestionService);

  it('opens the dialog with what it was given', async () => {
    closed = undefined;
    await service().review({ scheduleId: 'sched-1', suggestionId: 'sug-1' });
    expect(dialog.open).toHaveBeenCalledWith(InstructionSuggestionDialogComponent, {
      data: { scheduleId: 'sched-1', suggestionId: 'sug-1' },
    });
  });

  it('does nothing more when cancelled', async () => {
    closed = undefined;
    await service().review({ scheduleId: 'sched-1' });
    expect(notifications.refresh).not.toHaveBeenCalled();
    expect(service().answeredCount()).toBe(0);
  });

  it('takes the accepted schedule into the list, says so, and re-reads the bell', async () => {
    const schedule = { scheduleId: 'sched-1', standingInstructions: 'new' } as ScheduledPrompt;
    closed = { kind: 'accepted', schedule };
    await service().review({ scheduleId: 'sched-1' });
    expect(schedules.applyServerCopy).toHaveBeenCalledWith(schedule);
    expect(toast.success).toHaveBeenCalledWith('Instructions updated', expect.any(String));
    expect(notifications.refresh).toHaveBeenCalled();
    expect(service().answeredCount()).toBe(1);
  });

  it('says a dismissal left the instructions alone', async () => {
    closed = { kind: 'dismissed' };
    await service().review({ scheduleId: 'sched-1' });
    expect(toast.info).toHaveBeenCalledWith('Suggestion dismissed', expect.any(String));
    expect(schedules.applyServerCopy).not.toHaveBeenCalled();
    expect(notifications.refresh).toHaveBeenCalled();
  });
});
