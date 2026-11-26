// One news story handed to the STORY screen (functions/story.ts): the ticker ribbon's headline and a breaking-news card open
// that story in the reader instead of the whole NEWS feed. The story travels through sessionStorage (this window only).
const KEY = "pbb.story.pending";

/** Keep `story` (an /api/news group: key, title, publisher…) for the next STORY screen. False when it cannot be kept. */
export function handStory(story: { key: string; title: string }): boolean {
  if (!story?.key || !story.title) return false;
  try {
    sessionStorage.setItem(KEY, JSON.stringify({ story, at: Date.now() }));
    return true;
  } catch {
    return false;
  }
}

/** The story handed over (it stays, so a refresh of the panel shows it again); null when none. */
export function pendingStory<T = Record<string, unknown>>(): T | null {
  try {
    const x = JSON.parse(sessionStorage.getItem(KEY) ?? "null") as { story?: T } | null;
    return x?.story ?? null;
  } catch {
    return null;
  }
}
