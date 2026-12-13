# NI / MCN — thematic news channels

Worker `sidecar/src/personalbb_worker/newsthemes.py`, screen `apps/desktop/src/functions/ni.ts` (+ `ni.css`), tests
`sidecar/tests/test_newsthemes.py`.

## What it is

The terminal's `NI <code>` channels, its `N <code>` filters, `NSE CNS / USS / OPN` and `MCN` (custom channels), built
on the stories the worker **already** collects: `newspages.stories()` = the NEWS Brazil feed (`newsfeed.py`), the
international press (`newspages.WORLD_FEEDS`) and the BI research store (`bi_feed.py`). No feed is added or duplicated;
only headline, lead (≤ 300 characters), link and dates exist, as everywhere else in the news stack. Each story opens in
the shared story reader (`storyreader.ts`).

36 channels in 8 families (economy & markets; rates, credit & derivatives; private markets & deals; energy &
commodities; sectors; regions & exchanges; ESG; analysis). Each lists the Bloomberg codes it answers; `NI <any of
them>` opens it (`NI LEVLOAN` → PRIVCRED, `NI EM` → EMD, `NI BRIEF` → PE…). The table is `newsthemes.CHANNELS`.

`N <code>` is not a function: a function named `N` would be the first token of every command typed with an N (the
parser gives a registered name priority over tickers and over the security-first form, so `PETR4 N` would change
meaning too). The N filters are NI codes instead: `NI BON`, `NI CMD`, `NI ECO`, `NI EM`, `NI FUND`, `NI FX`, `NI LBO`,
`NI MEZZ`, `NI MNA`, `NI NEWPE`, `NI PE`, `NI STK`, `NI VC`. `NSE CNS / USS / OPN` are `NI CNS / USS / OPN` (NSE's own
tails are not changed here).

`NI` collides with the US ticker NiSource (NI): `NI` typed alone or with a channel code is the function; a tail that
is not a channel shows the directory with a hint to type `NI.US DESC`.

## Classification

**Dictionary (always on, free, deterministic).** Seed terms per channel, Portuguese and English, accent-folded and
lower case, matched on word edges, plus a few case-sensitive acronyms (UK, M&A, CLO, EV…).

- score = 3 × distinct terms in the headline + 1 × distinct terms in the lead + 2 when the story has one of the
  channel's newsfeed topics (ECO: pib/inflacao/emprego/juros; FXKEY: cambio; MNA: negocios; CREDIT: credito; ESG: esg);
- in the channel at score ≥ 3 (one headline term, or three lead terms, or the topic and a lead term);
- `need` (CNS, TA): one of those words must also appear (Canada *and* an equity word; "suporte" *and* a price word);
- `exclude` (CMD: "Bola de Ouro", "medalha de ouro");
- `base` (NRGMARKET = OILMARKET ∪ GASMARKET ∪ PWRMARKET ∪ its own renewables terms);
- confidence = min(1, score / 6).

**AI (opt-in, on a click, budgeted).** `POST /api/newsthemes/classify` sends **one batch** of the stories of the last
48 h that **no dictionary channel took** and that were **never sent before**:

- what goes: an id (`i1`…), the headline and the lead, each cut at 300 characters. Never the link, the article body,
  tickers, the user's channels or anything personal;
- model: `ai.cheapest_model()` at effort low, `max_tokens` 8 000; feature `news_themes`;
- answer: closed JSON schema (`additionalProperties: false` everywhere, every property required, channel codes as an
  `enum` of the non-base channels). The worker also drops unknown ids and codes, duplicates and anything past 3 per
  item, and clamps confidence to [0, 1];
- an AI channel counts at confidence ≥ 0.5; stories show `via: "ai"` and ✦ in the list;
- **never twice**: every item of a batch that came back is cached in kv `ai:newsthemes:c:<sha1(story key)>` — with an
  empty list when the model found no channel, or after a refusal / cut / invalid JSON (the answer reports `error`). A
  call that failed before an answer (network, budget) caches nothing;
- **limits**: 40 stories per batch, 400 per day (kv `ai:newsthemes:day:<date>`), one batch at a time (a second click
  while one runs gets `{disabled, busy: true}`); cache kept 60 days, day counters 14;
- **gate**: fixtures mode, no `ANTHROPIC_API_KEY` or no consent → `{disabled: reason}`, and every route still answers
  by dictionary with `ai.available: false` and the reason.

**Cost.** The directory's `ai.next` = `{items, worst_usd, typical_usd}` from `aibudget.quote` for the next batch; the
screen shows it with the batch size before anything is sent ("Enviar N notícias … Custo máximo US$ …"). With the
2026-11-11 price table and Claude Haiku 5.5 a full batch of 40 has a worst case of about US$ 0.005 (≈ 6 k input
tokens, 8 k output cap); the daily ceiling bounds the feature at about 10 batches ≈ US$ 0.05 worst case per day. All
calls go through `ai.call` (reservation, daily ceiling, per-call limit of `docs/ask-cost.md`).

**Channel digest (`news_theme_brief`).** `POST /api/newsthemes/brief {code | custom, hours: 24|48|72, lang}`, only on
the "✦ Resumo do canal" click: the channel's 30 best-ranked stories of the window (id, publisher, time, headline, lead)
to the user's ASK model at the "summary" effort, `max_tokens` 4 000, closed schema `{bullets: [{text, ids}]}`. 3-5
bullets kept, citations limited to ids that were sent. Cached in kv `ai:newsthemes:brief:<code>:<lang>:<hours>:<hash of
the story keys>` (same stories = no new call); without key or consent the last digest of the channel and language is
served from the cache, else `{disabled}`.

## Custom channels (MCN) — personal

Saved in kv `newsthemes:custom:<ID>` (ID: 1-10 letters/digits, from the name by default; at most 50 channels):
`{name, terms[≤30], exclude[≤20], base[≤10 NI codes], tickers[≤30], mode: any|all}`. A story is in the channel when it
matches a term (accents and case ignored, word edges), a base channel (dictionary or AI) or a ticker; `all` needs every
filled group. Excluded terms always win. These definitions are the user's data: the directory lists them only when
the caller may read personal data (`ai_exposure.history_free()` false), and they have their own personal routes.

## Routes

| Route | Class (ai_exposure) | |
|---|---|---|
| `GET /api/newsthemes?hours=` | public | channels, counts (`n`, `n_ai`, `latest`), families, aliases, AI state with the next batch's cost; custom channels only with personal permission |
| `GET /api/newsthemes/<CODE>?hours=&q=&via=dict\|ai` | public | the channel's stories, newest first (≤ 300), with `via`, `confidence`, matched `terms`, `channels` |
| `GET /api/newsthemes/custom` | personal | the custom channels and the NI codes for the editor |
| `GET /api/newsthemes/custom/<ID>?hours=&q=&via=` | personal | one custom channel's stories |
| `POST /api/newsthemes/classify {limit?}` | — | one AI batch |
| `POST /api/newsthemes/brief {code\|custom, hours, lang, refresh?}` | — | channel digest |
| `POST /api/newsthemes/custom {...}` / `POST /api/newsthemes/custom/delete {id}` | — | save / delete a custom channel |

`hours`: 6-168 (default 72). `q`: TOP's search syntax (`;` = and, `|` = or, `-x` = without).

## Fixtures mode

`config.MODE == "fixtures"`: 14 fixed stories (pt + en) stand in for the feed, nothing is polled, and the AI routes
answer `{disabled: "modo fixtures…"}`.

## Limits

- The dictionary sees only headline and lead; a story that names its theme only in the body is missed (the AI layer
  is there for the stories the dictionary left out, not to second-guess its hits).
- Channels are as good as the public feeds behind them: Bloomberg's own desks (First Word FX, chart columns, analyst
  change wires, overnight China/Russia, Canadian exchange wires) have no equivalent source, so those codes are covered
  only by what the press and research feeds publish. Codes whose exact Bloomberg scope is not documented (CARCOL,
  HMOC, FIASST, FIRPT, FISUB, ALTCHARTBK, BRIEF) are mapped to the closest channel.
- Story counts are over the window the feeds keep (NEWS 60 days; stories() at most 60 days).
- The AI never re-reads a story: a better model or a new channel does not reclassify old items (bump the cache key to
  start over).

## Top pages by theme (CTOP, ETOP, TOP ECO / BON / EM)

Screen `topthemes.ts` (opened by `top.ts`). `CTOP`, `ETOP` and `TOP ECO|BON|EM|CM|ENERGY` are one page per theme built
on the same stories and dictionary channels as `NI`: the 10 most covered stories first, then one block per section.

| Theme | Command | Stories it takes (channels) | Sections |
|---|---|---|---|
| `eco` | `TOP ECO` | ECO | Brazil, US and Americas, EMEA, Asia Pacific, World |
| `bon` | `TOP BON` | BON, CREDIT, SWAPSCOL | government bonds, corporate credit, swaps and collateral |
| `em` | `TOP EM` | EMD | economy, rates / credit / FX, equities, commodities, other |
| `cm` | `CTOP`, `TOP CM` | CMD and the energy channels | energy, metals, agriculture, other |
| `nrg` | `ETOP`, `TOP ENERGY` | the energy channels | renewables, oil, gas, power, other |

`GET /api/newsthemes/top/<eco|bon|em|cm|nrg>?hours=&q=` (ai_exposure: public). A story sits in the first section it
matches. The classification limits above apply; ranking is by coverage and recency, not editorial judgement.

