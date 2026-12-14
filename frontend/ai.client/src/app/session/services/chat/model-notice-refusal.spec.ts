import { describe, it, expect } from 'vitest';
import { modelNoticeFrom } from './model-notice-refusal';

describe('modelNoticeFrom', () => {
  const metadata = {
    error_kind: 'model_notice_required',
    model_id: 'us.anthropic.claude-haiku-5-5',
    model_name: 'Claude Haiku 5.5',
    notice_text: 'Kept for review.',
    notice_digest: 'abc',
  };

  it('reads the notice the server refused the turn for', () => {
    expect(modelNoticeFrom({ code: 'model_notice_required', metadata })).toEqual({
      modelId: 'us.anthropic.claude-haiku-5-5',
      modelName: 'Claude Haiku 5.5',
      noticeText: 'Kept for review.',
      noticeDigest: 'abc',
    });
  });

  it('ignores every other stream error', () => {
    expect(modelNoticeFrom({ code: 'provider_unavailable', metadata: {} })).toBeNull();
  });

  it('needs the model and the text to show a dialog', () => {
    expect(modelNoticeFrom({ code: 'model_notice_required', metadata: { ...metadata, notice_text: '' } })).toBeNull();
    expect(modelNoticeFrom({ code: 'model_notice_required' })).toBeNull();
  });

  it('falls back to the id when the name is missing', () => {
    const { model_name: _, ...rest } = metadata;
    expect(modelNoticeFrom({ code: 'model_notice_required', metadata: rest })?.modelName).toBe(
      'us.anthropic.claude-haiku-5-5',
    );
  });
});
