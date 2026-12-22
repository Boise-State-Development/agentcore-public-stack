/** `.chat-messages-container.full-page`'s own `padding-bottom` (7.5rem), which fits a composer alone. */
export const DEFAULT_THREAD_RESERVE_PX = 120;

/**
 * Clear air between the thread's last row and the footer: what the default leaves over a composer
 * with nothing above it (98 px with its bottom padding), so a plain thread is laid out as before.
 */
const RESERVE_GAP_PX = 22;

/**
 * How much room the thread must leave under its last row so the fixed footer covers none of it,
 * or `null` while the CSS default is enough.
 *
 * The footer holds more than the composer: the result cards waiting on the next message sit above
 * it, and a card with several parts is taller than the default reserve. The thread's last row is
 * then the run's own row, whose Merge now is the one way to send those cards, so it has to be
 * reachable by scrolling.
 *
 * `staysTop` is the top of what stays above the thread between sends (the cards, or the composer
 * when there are none), never a review sheet: a sheet is a step the user finishes or cancels, and
 * reserving its height would open a screen of blank scroll each time one opens.
 */
export function threadReservePx(footerBottom: number, staysTop: number): number | null {
  const needed = Math.ceil(footerBottom - staysTop) + RESERVE_GAP_PX;
  return needed > DEFAULT_THREAD_RESERVE_PX ? needed : null;
}

/** `threadReservePx` for the footer as it is drawn now. */
export function measureThreadReserve(footer: HTMLElement): number | null {
  const stays = footer.querySelector('app-delivery-cards > section') ?? footer.querySelector('app-chat-input');
  if (!stays) return null;
  return threadReservePx(footer.getBoundingClientRect().bottom, stays.getBoundingClientRect().top);
}
