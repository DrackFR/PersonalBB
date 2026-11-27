/** A numeric interval runs on a fixed cadence. A function sets the delay after each run. */
export type RefreshInterval = number | (() => number);
export type RefreshCallback = () => void | Promise<void>;

export interface RefreshOptions {
  /** Skip this tick when the caller's condition is false. */
  when?: () => boolean;
  /** Make the first run due now, subject to visibility and the caller's condition. */
  immediate?: boolean;
  /** Opt in to doubling the delay from the second consecutive error, up to this limit. */
  maxBackoffMs?: number;
}

interface RefreshClock {
  now(): number;
  set(delay: number, run: () => void): () => void;
}

interface Job {
  interval: RefreshInterval;
  run: RefreshCallback;
  visible: () => boolean;
  opts: RefreshOptions;
  due: number;
  failures: number;
  running: boolean;
  missedWhileHidden: boolean;
  requested: boolean;
}

/** One alarm for the nearest visible job. Hidden jobs retain their deadline so a missed tick is due on reveal. */
export class RefreshScheduler {
  private readonly jobs = new Set<Job>();
  private cancelAlarm: (() => void) | undefined;
  private alarmAt = Infinity;
  private readonly clock: RefreshClock;

  constructor(clock: RefreshClock) {
    this.clock = clock;
  }

  add(interval: RefreshInterval, run: RefreshCallback, visible: () => boolean, opts: RefreshOptions = {}) {
    const first = typeof interval === "number" ? interval : interval();
    const job: Job = {
      interval, run, visible, opts, due: this.clock.now() + (opts.immediate ? 0 : first),
      failures: 0, running: false, missedWhileHidden: false, requested: false,
    };
    this.jobs.add(job);
    this.wake();
    return {
      stop: () => { if (this.jobs.delete(job)) this.wake(); },
      // An external trigger can refresh early. Fixed cadence jobs still keep their regular deadline.
      request: () => {
        if (!this.jobs.has(job) || job.running || !visible()) return;
        job.requested = true;
        this.wake();
      },
    };
  }

  /** Call when visibility may have changed. The clock callback rechecks visibility before running. */
  wake(): void {
    const now = this.clock.now();
    let at = Infinity;
    for (const job of this.jobs) {
      const visible = job.visible();
      if (job.running) {
        // Showing the job before its deadline clears the miss. A later reveal keeps it due after the run.
        if (!visible || now < job.due) job.missedWhileHidden = !visible;
      } else if (visible) at = Math.min(at, job.requested ? now : job.due);
    }
    at = Math.max(now, at);
    if (at === this.alarmAt) return;
    this.cancelAlarm?.();
    this.alarmAt = at;
    this.cancelAlarm = at === Infinity ? undefined : this.clock.set(at - now, () => {
      this.alarmAt = Infinity;
      this.cancelAlarm = undefined;
      this.tick();
    });
  }

  private tick(): void {
    const now = this.clock.now();
    for (const job of this.jobs) {
      if (job.running || !job.visible()) continue;
      const due = job.due <= now;
      if (!due && !job.requested) continue;
      job.requested = false;
      if (due && typeof job.interval === "number") job.due = now + job.interval;
      job.running = true;
      job.missedWhileHidden = false;
      void this.run(job, due);
    }
    this.wake();
  }

  private async run(job: Job, due: boolean): Promise<void> {
    try {
      if (!job.opts.when || job.opts.when()) {
        await job.run();
        job.failures = 0;
      }
    } catch {
      job.failures++;
    }
    job.running = false;
    if (!this.jobs.has(job)) return;
    const now = this.clock.now();
    const delay = typeof job.interval === "number" ? job.interval : job.interval();
    if (due && job.opts.maxBackoffMs !== undefined && job.failures >= 2) {
      job.due = now + Math.max(delay, Math.min(job.opts.maxBackoffMs, delay * 2 ** (job.failures - 1)));
    } else if (typeof job.interval === "function") {
      job.due = now + delay;
    } else if (job.due <= now && !job.missedWhileHidden && job.visible()) {
      // A slow tick skips elapsed periods while visible and resumes at the next regular deadline.
      job.due += (Math.floor((now - job.due) / delay) + 1) * delay;
    }
    this.wake();
  }
}
