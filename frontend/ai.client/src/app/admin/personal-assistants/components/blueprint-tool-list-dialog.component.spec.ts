import { describe, it, expect } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { firstValueFrom } from 'rxjs';
import { expectNamedDialog, openInCdkDialog } from '../../../../testing/cdk-dialog';
import {
  BlueprintToolListDialogComponent,
  BlueprintToolListDialogData,
  BlueprintToolListDialogResult,
} from './blueprint-tool-list-dialog.component';

function data(overrides: Partial<BlueprintToolListDialogData> = {}): BlueprintToolListDialogData {
  return {
    listLabel: 'Forbidden',
    items: [
      { id: 'calendar', name: 'Calendar', description: '' },
      { id: 'calculator', name: 'Calculator', description: '', addBlocked: true, note: 'In Required' },
    ],
    selected: [],
    resolve: (_current, next) => [...next],
    ...overrides,
  };
}

async function open(d: BlueprintToolListDialogData) {
  TestBed.configureTestingModule({});
  const opened = await openInCdkDialog<BlueprintToolListDialogComponent, BlueprintToolListDialogData, BlueprintToolListDialogResult>(
    BlueprintToolListDialogComponent,
    { data: d },
  );
  const result = firstValueFrom(opened.ref.closed);
  const row = (name: string) =>
    [...opened.container.querySelectorAll('app-tool-selector li')].find(
      (li) => li.querySelector('[id$="-name"]')?.textContent?.trim() === name,
    )!;
  const button = (text: string) =>
    [...opened.container.querySelectorAll('button')].find((b) => b.textContent!.trim() === text) as HTMLButtonElement;
  const tick = (name: string) => {
    (row(name).querySelector('input') as HTMLInputElement).click();
    opened.ref.componentRef!.changeDetectorRef.detectChanges();
  };
  return { ...opened, result, row, button, tick };
}

describe('BlueprintToolListDialogComponent', () => {
  it('is named for its list and shows what the other lists hold', async () => {
    const { container, row, button } = await open(data());
    expectNamedDialog(container, { name: 'Choose forbidden tools' });
    expect(row('Calculator').textContent).toContain('In Required');
    button('Cancel').click();
  });

  it('returns the resolved refs on Done', async () => {
    const seen: string[][] = [];
    const { tick, button, result } = await open(
      data({
        selected: ['fetch_url_content'],
        resolve: (current, next) => {
          seen.push([...current]);
          return [...current, ...[...next].filter((r) => !current.includes(r))];
        },
      }),
    );
    tick('Calendar');
    button('Done').click();
    expect(await result).toEqual(['fetch_url_content', 'calendar']);
    // `resolve` is given the dialog's own current refs, not the stored list.
    expect(seen).toEqual([['fetch_url_content']]);
  });

  it('returns undefined on Cancel, whatever was ticked', async () => {
    const { tick, button, result } = await open(data());
    tick('Calendar');
    button('Cancel').click();
    expect(await result).toBeUndefined();
  });
});
