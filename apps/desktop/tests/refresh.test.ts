import assert from "node:assert/strict";
import { RefreshScheduler } from "../src/refresh-core.ts";

class Clock {
  time = 0;
  alarm: { at: number; run: () => void } | undefined;

  readonly scheduler = new RefreshScheduler({
    now: () => this.time,
    set: (delay, run) => {
      assert.equal(this.alarm, undefined, "only one alarm can be active");
      this.alarm = { at: this.time + delay, run };
      return () => { this.alarm = undefined; };
    },
  });

  async advance(to: number) {
    while (this.alarm && this.alarm.at <= to) {
      const { at, run } = this.alarm;
      this.alarm = undefined;
      this.time = at;
      run();
      await Promise.resolve();
    }
    this.time = to;
    await Promise.resolve();
  }
}

let n = 0;
const ok = async (name: string, f: () => Promise<void>) => { await f(); n++; console.log("ok -", name); };

await ok("visible jobs share an alarm and keep their own intervals", async () => {
  const c = new Clock(), ticks: string[] = [];
  c.scheduler.add(10, () => { ticks.push(`a${c.time}`); }, () => true);
  c.scheduler.add(15, () => { ticks.push(`b${c.time}`); }, () => true);
  await c.advance(30);
  assert.deepEqual(ticks, ["a10", "b15", "a20", "a30", "b30"]);
});

await ok("a hidden job catches up once on reveal and leaves visible jobs alone", async () => {
  const c = new Clock(), ticks: number[] = [];
  let visible = true, other = 0;
  c.scheduler.add(10, () => { ticks.push(c.time); }, () => visible);
  c.scheduler.add(15, () => { other++; }, () => true);
  await c.advance(12);
  visible = false;
  c.scheduler.wake();
  await c.advance(65);
  assert.deepEqual([ticks, other], [[10], 4]);
  visible = true;
  c.scheduler.wake();
  await c.advance(74);
  assert.deepEqual(ticks, [10, 65]);
  await c.advance(75);
  assert.deepEqual(ticks, [10, 65, 75]);
});

await ok("hiding and showing a job before it is due leaves its deadline intact", async () => {
  const c = new Clock(), ticks: number[] = [];
  let visible = false;
  c.scheduler.add(10, () => { ticks.push(c.time); }, () => visible);
  assert.equal(c.alarm, undefined);
  await c.advance(6);
  visible = true;
  c.scheduler.wake();
  await c.advance(9);
  assert.deepEqual(ticks, []);
  await c.advance(10);
  assert.deepEqual(ticks, [10]);
});

await ok("an immediate first run still waits for visibility", async () => {
  const c = new Clock(), ticks: number[] = [];
  let visible = false;
  c.scheduler.add(10, () => { ticks.push(c.time); }, () => visible, { immediate: true });
  await c.advance(20);
  assert.deepEqual(ticks, []);
  visible = true;
  c.scheduler.wake();
  await c.advance(30);
  assert.deepEqual(ticks, [20, 30]);
});

await ok("the alarm rechecks visibility before calling the job", async () => {
  const c = new Clock(), ticks: number[] = [];
  let visible = true;
  c.scheduler.add(10, () => { ticks.push(c.time); }, () => visible);
  visible = false;
  await c.advance(12);
  assert.deepEqual(ticks, []);
  assert.equal(c.alarm, undefined);
  visible = true;
  c.scheduler.wake();
  await c.advance(12);
  assert.deepEqual(ticks, [12]);
});

await ok("the caller can skip a due tick while editing", async () => {
  const c = new Clock(), ticks: number[] = [];
  let editing = true;
  c.scheduler.add(10, () => { ticks.push(c.time); }, () => true, { when: () => !editing });
  await c.advance(15);
  editing = false;
  await c.advance(19);
  assert.deepEqual(ticks, []);
  await c.advance(20);
  assert.deepEqual(ticks, [20]);
});

await ok("slow ticks do not overlap and missed periods coalesce", async () => {
  const c = new Clock(), ticks: number[] = [];
  let visible = true, finish!: () => void;
  const pending = new Promise<void>((resolve) => { finish = resolve; });
  const job = c.scheduler.add(10, () => { ticks.push(c.time); return pending; }, () => visible);
  await c.advance(10);
  visible = false;
  c.scheduler.wake();
  await c.advance(31);
  visible = true;
  c.scheduler.wake();
  job.request();
  await c.advance(32);
  assert.deepEqual(ticks, [10]);
  finish();
  await Promise.resolve();
  await c.advance(32);
  assert.deepEqual(ticks, [10, 32]);
});

await ok("adaptive intervals start counting when the request finishes", async () => {
  const c = new Clock(), ticks: number[] = [];
  let finish!: () => void, delay = 5;
  const pending = new Promise<void>((resolve) => { finish = resolve; });
  c.scheduler.add(() => delay, () => { ticks.push(c.time); return pending; }, () => true);
  await c.advance(20);
  delay = 12;
  finish();
  await Promise.resolve();
  await c.advance(31);
  assert.deepEqual(ticks, [5]);
  await c.advance(32);
  assert.deepEqual(ticks, [5, 32]);
});

await ok("a slow visible tick resumes on the next regular deadline", async () => {
  const c = new Clock(), ticks: number[] = [];
  let finish!: () => void;
  const pending = new Promise<void>((resolve) => { finish = resolve; });
  c.scheduler.add(10, () => { ticks.push(c.time); return pending; }, () => true);
  await c.advance(31);
  finish();
  await Promise.resolve();
  await c.advance(39);
  assert.deepEqual(ticks, [10]);
  await c.advance(40);
  assert.deepEqual(ticks, [10, 40]);
});

await ok("stopping a hidden or in-flight job releases the alarm and prevents future ticks", async () => {
  const c = new Clock();
  let count = 0, finish!: () => void;
  const pending = new Promise<void>((resolve) => { finish = resolve; });
  const hidden = c.scheduler.add(10, () => { count++; }, () => false);
  const busy = c.scheduler.add(10, () => { count++; return pending; }, () => true);
  hidden.stop();
  await c.advance(10);
  busy.stop();
  busy.stop();
  busy.request();
  finish();
  await c.advance(100);
  assert.equal(count, 1);
  assert.equal(c.alarm, undefined);
});

await ok("consecutive failures back off up to the configured limit and a success resets it", async () => {
  const c = new Clock(), ticks: number[] = [];
  c.scheduler.add(10, () => {
    ticks.push(c.time);
    if (ticks.length <= 3 || ticks.length === 5) throw new Error("unavailable");
  }, () => true, { maxBackoffMs: 25 });
  await c.advance(85);
  assert.deepEqual(ticks, [10, 20, 40, 65, 75, 85]);
});

await ok("an external request coalesces with a due tick and preserves a future fixed deadline", async () => {
  const c = new Clock(), ticks: number[] = [];
  const job = c.scheduler.add(10, () => { ticks.push(c.time); }, () => true);
  await c.advance(4);
  job.request();
  job.request();
  await c.advance(10);
  c.time = 20;
  job.request();
  await c.advance(20);
  assert.deepEqual(ticks, [4, 10, 20]);
});

console.log(`refresh: ${n} ok`);
