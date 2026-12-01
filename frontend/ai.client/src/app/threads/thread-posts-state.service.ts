import { Injectable, signal } from '@angular/core';
import { ThreadPost, normalizeThreadPosts } from './thread.models';

const NONE: readonly ThreadPost[] = [];

/**
 * A thread session's posts, from `threadPosts` on `GET /sessions/{id}/messages` (§4.5).
 *
 * Keyed by session, like the other replays MessageMapService hydrates, because the posts never
 * stream: a reload is how a new one shows.
 */
@Injectable({ providedIn: 'root' })
export class ThreadPostsStateService {
  private readonly bySession = signal<ReadonlyMap<string, readonly ThreadPost[]>>(new Map());

  hydrate(sessionId: string, raw: unknown): void {
    const posts = normalizeThreadPosts(raw);
    this.bySession.update(map => {
      if (!posts.length && !map.has(sessionId)) return map;
      const next = new Map(map);
      next.set(sessionId, posts);
      return next;
    });
  }

  /** The session's posts, oldest first. Reactive: read inside a `computed()`. */
  postsFor(sessionId: string | null): readonly ThreadPost[] {
    return sessionId ? (this.bySession().get(sessionId) ?? NONE) : NONE;
  }
}
