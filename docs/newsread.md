# News reading functions: TNI, STNI, MNI, READ, NRR, NZPD, NSEH, TTS, GPMR

Worker: `sidecar/src/personalbb_worker/newsread.py` (stdlib). Screens:
`apps/desktop/src/functions/newsread.ts` (+ `newsread.css`, `newsread-log.ts`, `narrate.ts`).
Tests: `sidecar/tests/test_newsread.py`.

## What each one does

| Code | Here | Bloomberg's, per the UWO library guide |
|---|---|---|
| TNI | ranked top stories; advanced search by terms, securities, topic, outlet, period | "Advanced Search" (keywords, topics, companies, ticker lists, people, GICS) |
| STNI | suggested searches (Key Themes) and top stories grouped by security with the day's move | suggested searches on topics in the news |
| MNI | most attention on a topic | most read stories on a topic |
| READ | 15 most-covered stories of a period; your own reads; read later | 15 most read stories over 1 hour to 1 year |
| NRR | 10 companies or topics with most coverage, and largest increase, each with its main story | 10 with highest readership and largest increase |
| NZPD | default period, language, outlets listed, reading record, narration speed, erase histories | menu of news preferences (language, date, sources) |
| NSEH | your search history (re-run on click) and the search operators | help page for news functionality |
| TTS | narration of the top stories | (Gödel: narration of news) |
| GPMR | price chart of the security most in the news, with news counts by day | chart related to the most-read news (Yale guide) |

Guide: <https://guides.lib.uwo.ca/ld.php?content_id=36064361>.

## The measures, and what they are not

Bloomberg ranks by its users' readership. **PersonalBB has no readership data and none is estimated.**

- **Attention** is how much the collected press writes about a story:
  `size = outlets + 0.5 · (items − outlets)`, `attention = size · 0.5^(age_h / half_life)`,
  `half_life = max(8 h, window / 4)`.
- **TNI "top"** adds editorial weight: `attention · source weight` (press 1, official and data 0.9, wire 0.6, policy 0.4,
  trade and research 0.3; `newspages.GROUP_WEIGHT`), ×1.5 for a regulator alert, ×0.5 with no market topic, ticker or
  alert. Sports and press releases are left out.
- **NRR** compares the undecayed `size` in the window with the window before it.
- **Your reads** count what you opened on this computer. Opening the same story again within 10 minutes is one read.

Limits:

- Coverage is not interest: a release every outlet copies scores high; an exclusive one scores low.
- Only the collected feeds count (the Brazil feed, international and trade press, regulators). Feeds turned off or not
  yet polled are missing.
- Clustering is by shared headline words (no AI): one event can appear twice, or two can merge. International stories
  have no per-outlet item count beyond their cluster's outlets.
- Securities are tagged by a dictionary; a story that names a company another way has none. PETR3 and PETR4 count as
  one company (the PN class is quoted first).
- The archive keeps about 60 days. NRR says when it does not yet cover the earlier window; GPMR has no markers before.
- Hiding an outlet (NZPD) hides the stories it leads; where it only follows, the story stays.
- GPMR's days are Brasília days; a weekend's stories sit on the next session.

## Personal data

Reading history (`kv newsread:reads`, at most 500), read later (`newsread:later`, 200) and searches
(`newsread:searches`, 100) are kept in the local database, classified personal for ASK, never sent anywhere, and can be
erased in NZPD, READ and NSEH. Recording reads can be turned off in NZPD. A story is recorded when it is opened from
these screens (and from other news screens once `noteRead` is wired into the story reader).

## Narration

`speechSynthesis`, only with voices that run on this computer (`localService`): a browser's online voices would send
headlines to their vendor, so they are never used. Without a local voice for the story's language the player says so
(Windows: Settings → Time & language → Speech). One player speaks at a time.

## Routes

`GET /api/newsread/top|stocks|rank|gpmr` (public feeds), `GET /api/newsread/reads|searches` (personal);
`POST /api/newsread/reads[/delete|/clear]`, `later[/clear]`, `searches[/delete|/clear]`.
With `PERSONALBB_MODE=fixtures` the public routes answer with built-in sample stories: no network.
