import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { SettingsNav } from './settings-nav';
import { FEATURES } from '../services/features';
import { environment } from '../../environments/environment';
import { SidenavService } from '../services/sidenav/sidenav.service';

describe('SettingsNav', () => {
  function build(flags: { proactiveRuns: boolean; pushNotifications: boolean }) {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: FEATURES, useValue: { ...environment.features, ...flags } },
        { provide: SidenavService, useValue: { close: vi.fn() } },
      ],
    });
    const fixture = TestBed.createComponent(SettingsNav);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  afterEach(() => TestBed.resetTestingModule());

  const labels = (el: HTMLElement) =>
    Array.from(el.querySelectorAll('nav li a')).map((a) => a.textContent!.trim());

  it('lists every settings page and a way back to chat', () => {
    const el = build({ proactiveRuns: true, pushNotifications: false });
    expect(labels(el)).toEqual(['Profile', 'Appearance', 'Chat', 'Notifications', 'API Keys', 'Usage']);
    expect(el.querySelector('a[href="/"]')!.textContent).toContain('Back to Chat');
    expect(el.querySelector('nav')!.getAttribute('aria-label')).toBe('Settings navigation');
  });

  it('leaves out Notifications while neither the bell nor push is on', () => {
    const el = build({ proactiveRuns: false, pushNotifications: false });
    expect(labels(el)).not.toContain('Notifications');
  });
});
