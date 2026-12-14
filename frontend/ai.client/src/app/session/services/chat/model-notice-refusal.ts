/**
 * A turn the server refused because its model keeps conversations for
 * provider review and the user has not confirmed the model's current notice
 * (`apis/shared/model_notices/gate.py`). The picker asks before a user chooses
 * such a model; this is the path for every turn that reaches one without the
 * picker: an Agent or project bound to it, a saved default whose notice was
 * reworded, an `@`-mention. Nothing reached the model.
 */
export interface RequiredModelNotice {
  modelId: string;
  modelName: string;
  noticeText: string;
  noticeDigest: string | null;
}

interface StreamErrorLike {
  code: string;
  metadata?: Record<string, unknown>;
}

function asText(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value : null;
}

/** The notice a `stream_error` asks the user to confirm, or null. */
export function modelNoticeFrom(event: StreamErrorLike): RequiredModelNotice | null {
  const metadata = event.metadata ?? {};
  if (event.code !== 'model_notice_required' && metadata['error_kind'] !== 'model_notice_required') {
    return null;
  }
  const modelId = asText(metadata['model_id']);
  const noticeText = asText(metadata['notice_text']);
  if (!modelId || !noticeText) return null;
  return {
    modelId,
    modelName: asText(metadata['model_name']) ?? modelId,
    noticeText,
    noticeDigest: asText(metadata['notice_digest']),
  };
}
