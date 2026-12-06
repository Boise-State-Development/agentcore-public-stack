/**
 * The blocks a quiet-watcher run puts at the head of its user message
 * (`build_watch_prompt` in `apis/shared/scheduled_prompts/watch_run.py`): the
 * watcher's cursors, what it has already reported, and the run's instructions in
 * `<watch_state>`, then the schedule's `<standing_instructions>` and a morning
 * brief's `<held_items>` and a standing thread's `<thread>` (chief-of-staff-thread.md
 * §8.1) when it has them, in that order. A brief shown open loops also ends the
 * message with a `<loop_check>` block after the prompt (§8.4). The model reads them; a
 * person opening the run's conversation from the bell should see only the
 * schedule's own prompt. Their contents never hold a `<` (the backend escapes it),
 * so each block ends at its own closing tag.
 */
const WATCH_STATE_BLOCK =
  /^\s*<watch_state>[\s\S]*?<\/watch_state>\s*(?:<standing_instructions>[\s\S]*?<\/standing_instructions>\s*)?(?:<held_items>[\s\S]*?<\/held_items>\s*)?(?:<thread>[\s\S]*?<\/thread>\s*)?/;
const LOOP_CHECK_BLOCK = /\s*<loop_check>\n[^<]*\n<\/loop_check>\s*$/;

/** `text` without its watcher blocks, or `null` when it has no `<watch_state>` block. */
export function withoutWatchState(text: string): string | null {
  return WATCH_STATE_BLOCK.test(text)
    ? text.replace(WATCH_STATE_BLOCK, '').replace(LOOP_CHECK_BLOCK, '')
    : null;
}
