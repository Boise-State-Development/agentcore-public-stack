import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { TasksService } from '../tasks.service';
import { TasksButtonComponent } from './tasks-button.component';

describe('TasksButtonComponent', () => {
  const tasks = { isAvailable: true, isOpen: signal(false), open: vi.fn() };

  beforeEach(() => {
    TestBed.resetTestingModule();
    tasks.isAvailable = true;
    tasks.isOpen.set(false);
    TestBed.configureTestingModule({ providers: [{ provide: TasksService, useValue: tasks }] });
  });

  function render() {
    const fixture = TestBed.createComponent(TasksButtonComponent);
    fixture.detectChanges();
    return fixture;
  }

  it('opens the panel, and is there only while the panel is closed', () => {
    const fixture = render();
    fixture.nativeElement.querySelector('button').click();
    expect(tasks.open).toHaveBeenCalled();
    tasks.isOpen.set(true);
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('button')).toBeNull();
  });

  it('is not offered where tasks are off', () => {
    tasks.isAvailable = false;
    expect(render().nativeElement.querySelector('button')).toBeNull();
  });
});
