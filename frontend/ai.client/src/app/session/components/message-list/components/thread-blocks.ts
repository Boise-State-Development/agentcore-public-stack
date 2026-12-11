/**
 * The blocks a standing thread's turn puts into the user's message (`ThreadTurn.prepend` in
 * `apis/shared/threads/turn.py`, chief-of-staff-thread.md §4.4, §6.2): `<thread_context>` on the
 * day's first message, carrying the notes and yesterday's end, and `<check_ins>`, the posts the
 * user hadn't answered yet. The model reads them; the bubble shows only what the user typed, and
 * each post is shown once, from its own row, never again from the message text.
 *
 * Other notes (an interruption, a project member) may sit above them, so they are removed
 * wherever they are. Their contents never hold a `<` (the backend escapes it), so each block
 * ends at its own closing tag.
 */
const THREAD_BLOCK = /<(thread_context|check_ins)>[\s\S]*?<\/\1>\s*/g;

/** `text` without its thread blocks, or `null` when it has none. */
export function withoutThreadBlocks(text: string): string | null {
  const stripped = text.replace(THREAD_BLOCK, '');
  return stripped === text ? null : stripped.trim();
}
