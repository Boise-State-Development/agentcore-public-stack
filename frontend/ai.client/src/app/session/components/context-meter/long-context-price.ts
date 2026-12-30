import { SessionLongContext } from '../../services/models/session-metadata.model';

/** 100_000 → "100k", 1_000_000 → "1M", as the meter writes them. */
function shortTokens(value: number): string {
  return new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 }).format(value).replace('K', 'k');
}

const times = (value: number): string => `${Number(value.toFixed(2))} times`;

/**
 * What a message costs past the line, from the model's catalog row: "5 times as much", or both
 * numbers when input and output differ. Null when the row doesn't say, so nothing is offered
 * without its price.
 */
export function longContextPrice(state: SessionLongContext): string | null {
  const { thresholdTokens, inputMultiplier, outputMultiplier } = state;
  if (!thresholdTokens || !inputMultiplier || !outputMultiplier) return null;
  const line = `while this conversation is over ${shortTokens(thresholdTokens)} tokens`;
  return inputMultiplier === outputMultiplier
    ? `messages cost ${times(inputMultiplier)} as much ${line}`
    : `the conversation costs ${times(inputMultiplier)} as much to read, and replies cost ` +
        `${times(outputMultiplier)} as much, ${line}`;
}
