# Admission, queues and cancellation (C13)

Who may start work in the worker, how much may wait, what is refused, and how work is stopped. Audit finding A07,
plan row C13. Code: `sidecar/src/personalbb_worker/admission.py` (stdlib only; imports nothing from the package),
wired into `app.py` (HTTP server), `net.py` (downloads), `algo.py` (backtest jobs) and `notebook.py`.
Tests: `sidecar/tests/test_admission.py`, `test_admission_http.py`, `test_admission_algo.py`.
Load test: `scripts/loadtest_admission.py`. State at run time: `GET /api/admission`.

## What the audit found (A07)

- HTTP: a fixed pool of 16 threads fed by a `SimpleQueue` with no maximum. Every request was equal: 16 slow
  requests, or 16 ASK answers, and `/api/health` waited behind them with everything else.
- ALGO: two runs at a time, but one thread per request (each waiting on a semaphore), no limit on how many could
  wait, and `MAX_JOBS` only pruned finished jobs.
- Downloads: per-source throttles and circuit breakers, but no cap on how many ran at once.
- One more thing the load test found, not in the audit: with Python's default thread switch interval a single
  computing request made every other request take about a second (see "The interpreter lock").

## Inventory: every place that accepts work

State after C13. "Before" is given where C13 changed it.

| Where | What it accepts | Bound | Queue | When full | Cancellation |
|---|---|---|---|---|---|
| `app.Server` accept loop | TCP connections | kernel backlog 128 (before: 5) | — | the OS refuses | — |
| `admission.Intake` (thread `http-intake`) | connections that have not sent a request yet | 128 at once, no thread held (before: each held a pool thread for up to 60 s) | — | 503 + Retry-After | closed after `Handler.timeout` (60 s) of silence |
| fast lane (`http-fast-N`) | `/api/health`, `/api/admission`, `/api/algo/jobs`, `/api/algo/job/<id>`, `POST /api/algo/cancel`, every `OPTIONS`; PL-3: `/api/push/stream` (only until its socket is handed over), `/api/push/status`, `POST /api/push/subs` | 2 threads | 32 | 503, Retry-After 1 | answered from memory in milliseconds |
| stream lane (`http-stream-N`) | `POST /api/ai/*` that call a model: ask, sear, optimize, doc summary / Q&A, news brief / rank, SQL, workflow render / distill / sync | 6 threads (before: any of the 16) | 6 | 503, Retry-After 5 | client disconnect → `Stream.cancel()` within milliseconds, also while nothing is being written |
| cpu lane (`http-cpu-N`) | simulations, optimisers, model fits: `/api/portopt`, `/api/btst`, `/api/obt/*`, `/api/rbt/*`, `/api/dcfmc/*`, `/api/plan/run`, `/api/garch/*`, `/api/vols/*`, `/api/regm/*`, `/api/rmap`, `/api/fcst`, `/api/reg`, `/api/pair/scan`, `/api/hypo/run`, `/api/tscr`, `/api/fact`, `/api/vtgt` | 1 thread (before: any of the 16) | 12 | 503, Retry-After 5 | request token (downloads stop); the computation itself runs to its end |
| general lane (`http-N`) | everything else | 16 threads (`PERSONALBB_HTTP_THREADS`) | 64 (before: unbounded) | 503, Retry-After 2 | request token: client disconnect stops the next download |
| any lane | a request that waited too long in its queue | 20 s (fast: 5 s) | — | 503 instead of being run | — |
| `net._send` (every download) | HTTP requests to providers | 24 at once, 6 per host (before: only threads x pools bounded it); per-source throttle, retries and breaker unchanged | waits up to 20 s for a slot | `SourceError` marked `saturated` → 503, Retry-After 5 | token checked while waiting for a slot and before every try; a transfer in progress ends by its own timeout |
| `algo.start` (`POST /api/algo/run`) | backtest jobs | 2 child processes (`job-algo-N` runner threads, alive only while there is work; before: one thread per request) | 8 waiting (before: unbounded) | 429, Retry-After 15 | queued: removed, never starts; running: process tree ended at once; time limit: same; no process or thread left |
| per-request `ThreadPoolExecutor` (about 60 handlers: monitor, macro, quotes, risk, gmm, …) | fan-out inside one request | constant `max_workers` each (3–8; the `len(jobs)` ones iterate fixed tuples); the pool ends with the request | — | — | not token-aware unless the handler uses `admission.carry` (see "Not done") |
| `thirteenf.start_build` (`13f-build`) | 13F base build | 1 (non-blocking lock) | none | answers "already running" | none (runs to its end) |
| `mna.kick` (`mna-sec`) | SEC M&A refresh | 1 (lock + alive check) | none | reuses the running one | none |
| `packs.install` (`pack-install-<pack>`) | pack install (pip child process) | 1 job, across windows too (file lock) | none | 400 "another pack job is running" | pip killed after `PIP_TIMEOUT` by a timer; import check has its own timeout |
| `notebook.launch` (`POST /api/nb/open`) | detached notebook servers | 6 alive (`PERSONALBB_NB_MAX_SERVERS`; before: unbounded) | none | 429, Retry-After 30 | `POST /api/nb/stop` ends the process tree |
| `nse.search` (`nse-refresh`) | index refresh in the background | started only when no refresh holds the lock; a simultaneous burst can start a few, which then run one after the other | — | — | none |
| `vault.load` (`vault-refresh`) | key vault refresh | 1 (lock) | — | callers keep their values | — |
| `vessels` (`ais-collector`) | AIS websocket | 1 | — | — | `vessels.stop()` |
| pollers started once in `app._start_pollers` (news, alerts, aircraft, ivhist, debentures, salt, backup, cache-gc, surprise, manifest warm-up, universe warm-up) and `net` side-writes | their own timers | 1 thread each, fixed | — | — | daemon threads; their downloads go through the download cap |
| `manifest` / `research` (`git` child) | one short `git` call | `timeout=10` | — | — | — |
| `pushserver.Broadcaster` (`push-broadcast`, PL-3, docs/push.md) | long-lived push streams, handed over by a fast-lane thread (`admission.detach()`) | 32 connections (`PERSONALBB_PUSH_CONNS`), 512 topics each, 2 MB queued each | — (conflated in the hub) | 503, Retry-After 10, `lane: "push"` | client close → released at once; not reading for 30 s or 2 MB queued → dropped; `server_close` → `bye` and closed |
| `pushproducers.OnDemand` (`push-sys`, `push-quote` + 4 `push-quote_N` pool threads per round) | refresh of followed topics | 1 thread per family, alive only while the family is followed | — | — | ends when the last follower leaves |
| `ai.py` tool batch (`ThreadPoolExecutor(4)`) | tools of one ASK step | 4 per stream, so at most 6 x 4 | — | — | `Stream.cancelled` (owned by ai.py) |

Thread ceiling of the HTTP side: 1 intake + 2 + 6 + 1 + 16 = 26 lane threads, fixed from start to stop (measured:
28 threads in the test worker's process at rest, under every load of the test, and afterwards). PL-3 adds one thread,
`push-broadcast`, from the first push connection on, whatever the number of push connections (measured: 29 with 0
to 30 connections, plus one `push-<family>` thread per followed producer family).

## Design

### Lanes

One selector thread (`http-intake`) looks at the first bytes of each accepted connection with `MSG_PEEK` (nothing is
consumed), reads the method and path, and hands the connection to a lane. No worker thread ever waits for a client
that has not sent its request.

| Lane | Threads | Queue | Retry-After | Why this size |
|---|---|---|---|---|
| fast | 2 | 32 | 1 s | Millisecond answers; two threads serve hundreds per second. Keeps the shell's 3-second health probe, job polling and cancel alive whatever the rest does. |
| stream | 6 | 6 | 5 s | An answer holds its thread for minutes. Six covers several ASK panels plus a routine; each can fan out 4 tool threads. |
| cpu | 1 | 12 | 5 s | Python threads share one interpreter lock: two computations at once do not finish sooner, and with the short switch interval they finish much later (below). One after the other is the fastest order. |
| general | 16 | 64 | 2 s | Unchanged thread count. 64 waiting is more than one window can produce (a browser opens 6 connections per host), and leaves room for Excel recalculations and notebooks. |

A lane holds at most threads + queue connections; the next one is refused at once. Environment (read when the server
starts): `PERSONALBB_HTTP_THREADS`, `PERSONALBB_HTTP_QUEUE`, `PERSONALBB_FAST_THREADS`, `PERSONALBB_FAST_QUEUE`,
`PERSONALBB_STREAM_THREADS`, `PERSONALBB_STREAM_QUEUE`, `PERSONALBB_CPU_THREADS`, `PERSONALBB_CPU_QUEUE`,
`PERSONALBB_HTTP_MAX_WAIT` (seconds in a queue, default 20), `PERSONALBB_HTTP_PENDING` (silent connections, 128).

The lane lists (`FAST_PATHS`, `STREAM_EXEMPT`, `CPU_PATHS`, … in `admission.py`) are by path. The cpu list is a
judgement: routes that simulate, optimise or fit. A route that computes for seconds and is not on it still works, in
the general lane, but competes with the cpu lane's thread.

### What is refused, and how

| Status | Meaning | Body | Sent by |
|---|---|---|---|
| 503 | this worker is saturated: a lane is full, the request waited too long in its queue, too many silent connections, or the download cap stayed full for 20 s | `{"error": "servidor ocupado — … / server busy — …", "busy": true, "lane": …, "retry_after": N}` (download cap: `source` instead of `lane`) | the intake thread or a lane thread, straight onto the socket; `app.Handler` for the download cap |
| 429 | a quota of one kind of work: 8 backtests already waiting, 6 notebook servers running | `{"error": …, "busy": true, "kind": "algo", "queued": 8, "limit": 8, "retry_after": 15}` | `admission.Busy` raised by the handler |

Both carry a `Retry-After` header (whole seconds) and the same number in the body, because a cross-origin page (the
Tauri window) cannot read that header. A refusal written by the intake echoes `Access-Control-Allow-Origin` for the
app's origins, so the UI sees a 503 with a message and not a network error. A provider failure stays a 502 without
the header.

### Cancellation

- **Before start.** A queued backtest that is cancelled leaves the queue and never runs
  (`JobQueue.cancel` → `"queued"`); its status is terminal at once. An HTTP request has no such step: one whose
  client left while it waited in a lane queue is still handed to a thread (the worker cannot see a hang-up behind
  unread request bytes), and its token is cancelled the moment the handler asks for it. A request that waited
  longer than the lane's limit is not run at all.
- **During.** Every request and every job has a `CancelToken`; `admission.current_token()` returns it in the
  serving thread. Code that loops calls `token.check()` (raises `admission.Cancelled`) or reads `token.cancelled`;
  `net._send` checks it while waiting for a download slot and before every try.
- **Client disconnect.** Once a request's body was read, the intake thread watches a duplicate of its socket; when
  the client closes, the token is cancelled with the reason `client disconnected`. The watch starts the first time
  the token is asked for, so requests that never ask cost nothing. `app.Handler._send_stream` registers
  `Stream.cancel` on it: an ASK answer whose client left stops within milliseconds even while the model is silent.
  A client that half-closes its side and still waits for the answer is treated as gone (no browser, Excel or
  `urllib` client does that).
- **Child processes.** `admission.ChildWatch(proc, token, over_limit)`: cancelled or over its limit, the process
  tree is ended (`taskkill /T /F` on Windows, where a windowless process has no polite signal; SIGTERM, 3 s, SIGKILL
  elsewhere — there only the child itself is signalled). Leaving the `with` block joins the watcher thread and ends
  a child that is still alive.
- **Timeout.** `JobQueue.submit(fn, timeout=…)` cancels the token with the reason `timeout`. A thread cannot be
  killed: a function that never checks its token keeps its runner until it returns, and the queue does not start a
  replacement, so the thread count stays bounded. Work that must be killable runs in a child process — ALGO does.
  ALGO's limit is unchanged (300 s of computing plus the time spent downloading data, then 30 s of margin).

### The interpreter lock

Found by the load test. Python threads share one lock; a thread that did I/O must get it back from whichever thread
is computing. With the default switch interval (5 ms) that takes long on Windows, and one request needs the lock
dozens of times. Scenario B below with different settings (8-second runs; the rows above one second rest on one to four probes,
and "computing done" varies by about 20% between runs):

| Switch interval | cpu lane threads | `/api/health` p95 | Computing done (relative) |
|---|---|---|---|
| 5 ms (Python default) | 3 | 2291 ms | 1.00 |
| 5 ms | 1 | 1033 ms | 1.09 |
| 2 ms | 1 | 892 ms | 1.23 |
| 1 ms | 1 | 831 ms | 1.10 |
| 0.5 ms | 3 | 16 ms | 0.11 |
| 0.5 ms | 2 | 11 ms | 0.31 |
| **0.5 ms** | **1** | **6 ms** | **1.01** |

Below 1 ms the lock is handed over at once; from 1 ms up every hand-over waits. Raising the Windows timer
resolution to 1 ms did not change the 1–5 ms rows. So `app.main()` calls `admission.tune_interpreter()` (0.5 ms;
`PERSONALBB_SWITCH_INTERVAL_MS=5` restores Python's default) and the cpu lane has one thread.

The cost, stated plainly: with 0.5 ms, two threads that compute at the same moment trade the lock constantly and
get about a third of the work done, three about a tenth. The cpu lane avoids that for the routes on its list. It can
still happen when a listed route overlaps with computing that is not in the lane: a COTAHIST import, the 13F build,
an unlisted heavy route. Those overlaps were the cases where, before, every request took one to three seconds.

## Measurements

Machine: AMD Ryzen 7 7800X3D (8 cores, 16 threads), 31 GB, Windows 11 (10.0.26200), Python 3.12.10.
Date: 2026-11-10. Worker: fixtures mode, profile `test`, port 18150, default limits, state under
`%LOCALAPPDATA%\PersonalBB-Dev\state\test-k3-queues` (deleted afterwards).

```
python scripts/loadtest_admission.py --seconds 12
```

Load routes exist only in that test worker: a sleep (slow provider, general lane), a pure-Python spin (simulation,
cpu lane), an NDJSON stream that stays open (ASK, stream lane). Clients that are refused wait and try again, so the
lanes stay full. Probes run in their own process, one new connection per request, 10 ms apart, 12 s per scenario.
`/api/status` and `/api/search?q=PETR` are the cached GETs (sqlite and memory, general lane).

| Scenario | Lanes during the probe (busy/threads, queued/limit) | `/api/health` p50 / p95 / max | `/api/status` p50 / p95 | `/api/search` p50 / p95 | `/api/algo/jobs` p95 | Threads |
|---|---|---|---|---|---|---|
| A. idle | — | 3.6 / 4.3 / 8.3 ms | 2.2 / 3.0 ms | 2.0 / 2.8 ms | 2.4 ms | 28 |
| B. stream and cpu lanes full and refusing (16 stream clients, 20 cpu clients), half of the general lane busy | stream 6/6 + 6/6, cpu 1/1 + 12/12, general 8/16 | 5.4 / 6.1 / 26.8 ms | 3.2 / 3.6 ms | 2.9 / 3.2 ms | 3.0 ms | 28 |
| C. every lane full and refusing (general: 120 clients for 16 threads + 64 places) | all full | 4.9 / 5.9 / 9.9 ms | 34 of 35 refused with 503 at once; 1 served after 8.0 s | same | 2.9 ms | 28 |

Job cancellation with every lane full (a backtest whose strategy never returns, in its child process):
`POST /api/algo/cancel` answered in 3.1 ms; the job's status was `error / cancelado / cancelled` 198 ms after the
cancel was sent; afterwards the ALGO queue showed 0 running, 0 queued, 0 threads.

Against the targets:

| Target | Result |
|---|---|
| `/api/health` p95 < 250 ms under controlled load | **Met**: 6.1 ms (B), 5.9 ms (C). |
| Cached API p95 < 500 ms | **Met while streams and simulations fill their lanes** (B): 3.6 ms. **Not met when the general lane itself is full** (C): a cached GET shares that lane with the slow requests, so it is refused with 503 + Retry-After 2 within milliseconds, or served after the queue (8 s here). It does not hang. |
| Job cancellation confirmed within 2 s | **Met**: 0.2 s under full load; the unit tests assert < 2 s for a queued job, an in-process run and a real child process. |
| No unbounded thread per request | **Met**: 28 threads before, during and after; the unit test sends 80 concurrent requests and asserts that not one thread is created. |
| A timeout leaves no child alive | **Met** for ALGO (unit test: the process has exited, no `child-watch-*` or `job-algo-*` thread remains). |

What the numbers do not cover: live mode (pollers running, real downloads), ASK with a real model, and the
installed app's Python 3.13. The limits of scenario C are a design limit, not a tuning problem: telling a cached GET
from a slow one before running it needs per-route knowledge the worker does not have.

## What clients see

- **UI** (`apps/desktop/src/api.ts`): a 503 with `busy: true` and `retry_after` ≤ 5 s is retried once, for plain
  GETs only, after that wait; the request's own deadline and abort signal still apply. Anything else shows the
  worker's message ("servidor ocupado — tente de novo em 2 s / server busy — try again in 2 s") as an HTTP error,
  not as "worker offline". A 429 is never retried: the queue will not drain in seconds.
- **Excel** (`excel/PersonalBB.bas`): the cell shows `#N/A PersonalBB HTTP 503: servidor ocupado …`; recalculate.
  A workbook that recalculates hundreds of cells at once is the realistic way to fill the general lane.
- **Notebooks** (`notebooks/pbb.py`): `PBBError` with `status` 503 or 429 and the message; `payload["retry_after"]`
  has the wait.
- **MCP bridge** (`mcp_server.py`): the tool call fails with the worker's message and status.
- None of them needs a change to keep working; none retries by itself except the UI.

## For other modules

- A new kind of background job: `QUEUE = admission.JobQueue("kind", parallel, max_queued)`, then
  `QUEUE.submit(fn, key=…, timeout=…)` where `fn(handle)` checks `handle.token`. Do not start a thread per request.
- A child process: wrap the part that reads it in `with admission.ChildWatch(proc, token, over_limit):`.
- A handler that loops for long: `token = admission.current_token()` and `token.check()` in the loop.
- A handler that fans out to a pool: `pool.submit(admission.carry(fn), …)` so the pool threads' downloads see the
  request's token.
- **ASK** (`ai.py`, not edited by C13): inside `ask()` or its event generator, `admission.current_token()` is the
  request's token. `.cancelled` turns true when the client disconnects, `.on_cancel(fn)` runs `fn` once at that
  moment — a cost reservation can be released there. `Stream.cancel()` is already registered by the HTTP layer.
  The stream lane (6 answers at once, 6 waiting, then 503) is the admission limit for answers; `ai.py` needs no
  slot of its own.
- A new route that computes for seconds: add its path to `admission.CPU_PATHS` / `CPU_PREFIXES`.

## Push streams (PL-3)

A push stream (`GET /api/push/stream`, docs/push.md) would hold a lane thread for its whole life if it were served
like an ASK stream; a Launchpad of ten windows would exhaust the stream lane. Instead it is classified to the fast
lane, and its handler reserves a place under the push connection cap, writes the response headers, calls
`admission.detach()` and gives the socket to the server's `pushserver.Broadcaster`. `detach()` sets
`_Request.detached`; `Intake._work` then frees the lane thread without discarding (closing) the socket — the only
change to the lane machinery. The broadcaster's one thread owns every push socket (non-blocking writes, one
selector). `test_push_http` asserts that 50 open push connections create no thread but `push-broadcast`, leave
every lane idle, and that `/api/health` still answers at once; `Server.server_close` closes the broadcaster too.

## Not done

- The ~60 per-request thread pools do not pass the request's token to their threads (`admission.carry` exists; no
  handler was changed). A request whose client left still finishes the downloads its pool already started.
- The general lane does not tell a cached GET from a slow one (scenario C).
- `nse.search` can start more than one refresh thread in a simultaneous burst (they run one after the other).
  `nse.py` had another session's uncommitted work; it was left alone.
- 13F build, M&A scan and pack install have no cancel. Each is a single job by construction.
- A computation in the cpu lane is not interrupted when its client leaves; only its downloads are.
- `open_stream` (the model's streaming response) holds its download slot until the response headers arrive, not
  while the stream is read; the stream lane bounds those.

## Follow-ups after the first round (2026-11-11)

- `admission.answered()`: the HTTP layer calls it right before writing a complete answer and when a stream ends, so a
  client that hangs up immediately after the last byte is not counted as a disconnect (its token is not cancelled).
- A refused connection (503 written by the intake) is half-closed and really closed `LINGER_S` = 0.5 s later, at most
  `LINGER_MAX` = 256 at a time: closing at once while the request body was still arriving could reset the connection
  and lose the 503 on Windows (seen once as an intermittent test error under full-suite load).
