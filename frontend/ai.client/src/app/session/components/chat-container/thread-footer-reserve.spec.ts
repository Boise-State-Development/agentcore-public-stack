import { describe, expect, it } from 'vitest';

import { DEFAULT_THREAD_RESERVE_PX, measureThreadReserve, threadReservePx } from './thread-footer-reserve';

function box(top: number, bottom: number): DOMRect {
  return { top, bottom, left: 0, right: 0, width: 0, height: bottom - top, x: 0, y: top, toJSON: () => ({}) };
}

function footer(html: string, rects: Record<string, DOMRect>, own: DOMRect): HTMLElement {
  const el = document.createElement('div');
  el.innerHTML = html;
  el.getBoundingClientRect = () => own;
  for (const [selector, rect] of Object.entries(rects)) {
    (el.querySelector(selector) as HTMLElement).getBoundingClientRect = () => rect;
  }
  return el;
}

describe('the room the thread leaves for its footer', () => {
  it('leaves the CSS default alone while a composer by itself fits in it', () => {
    expect(threadReservePx(900, 900 - 90)).toBeNull();
    // A plain composer and its padding are 98 px: exactly the default, so nothing is set.
    expect(threadReservePx(900, 900 - 98)).toBeNull();
    expect(98 + 22).toBe(DEFAULT_THREAD_RESERVE_PX);
  });

  it('grows to the footer’s height plus a gap once cards make it taller', () => {
    expect(threadReservePx(900, 620)).toBe(302);
    expect(threadReservePx(900, 619.4)).toBe(303);
  });

  it('measures from the top of the result cards when there are any', () => {
    const el = footer(
      '<app-workflow-run-sheet><div></div></app-workflow-run-sheet><app-delivery-cards><section></section></app-delivery-cards><app-chat-input></app-chat-input>',
      { 'app-delivery-cards > section': box(600, 780), 'app-chat-input': box(790, 890) },
      box(100, 900),
    );
    // The open sheet above the cards (100 to 600) is not reserved for.
    expect(measureThreadReserve(el)).toBe(322);
  });

  it('measures from the composer when nothing waits above it, so a tall draft is cleared too', () => {
    const tall = footer('<app-delivery-cards></app-delivery-cards><app-chat-input></app-chat-input>', { 'app-chat-input': box(640, 890) }, box(640, 900));
    expect(measureThreadReserve(tall)).toBe(282);
    const short = footer('<app-chat-input></app-chat-input>', { 'app-chat-input': box(802, 890) }, box(802, 900));
    expect(measureThreadReserve(short)).toBeNull();
  });

  it('reserves nothing extra for a footer with no composer (an archived conversation)', () => {
    expect(measureThreadReserve(footer('<app-expired-session-notice></app-expired-session-notice>', {}, box(800, 900)))).toBeNull();
  });
});
