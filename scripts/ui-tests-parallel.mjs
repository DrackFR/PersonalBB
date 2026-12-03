// Runs the UI unit tests (apps/desktop `npm test` script) in parallel: the "test" script in apps/desktop/package.json
// stays the single list (sessions keep appending `&& node ... tests/x.test.ts` there); this splits it on `&&` and runs
// the commands N at a time instead of one after another. Output of each command is printed whole, in list order.
// Usage (from apps/desktop): node ../../scripts/ui-tests-parallel.mjs [--jobs N]
import { spawn } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { availableParallelism } from 'node:os';

const argv = process.argv.slice(2);
const ji = argv.indexOf('--jobs');
const jobs = Math.max(1, ji >= 0 ? Number(argv[ji + 1]) : Math.min(8, availableParallelism()));
const script = JSON.parse(readFileSync('package.json', 'utf8')).scripts?.test;
if (!script) { console.error('ui-tests-parallel: package.json has no "test" script'); process.exit(2); }
const cmds = script.split('&&').map((c) => c.trim()).filter(Boolean);
if (cmds.some((c) => /[|;<>]|\|\|/.test(c))) {
  // Anything but a plain && chain: run it as written rather than guess.
  console.log('ui-tests-parallel: "test" is not a plain && chain; running it serially');
  const p = spawn(script, { shell: true, stdio: 'inherit' });
  p.on('exit', (code) => process.exit(code ?? 1));
} else {
  const results = new Array(cmds.length);
  let next = 0;
  const t0 = Date.now();
  const runOne = () => new Promise((resolve) => {
    const i = next++;
    if (i >= cmds.length) return resolve(false);
    const p = spawn(cmds[i], { shell: true, env: process.env });
    let out = '';
    p.stdout.on('data', (d) => { out += d; });
    p.stderr.on('data', (d) => { out += d; });
    p.on('exit', (code) => { results[i] = { cmd: cmds[i], code: code ?? 1, out }; resolve(true); });
  });
  const worker = async () => { while (await runOne()); };
  await Promise.all(Array.from({ length: Math.min(jobs, cmds.length) }, worker));
  let failed = 0;
  for (const r of results) {
    if (r.out.trim()) process.stdout.write(r.out.endsWith('\n') ? r.out : r.out + '\n');
    if (r.code) { failed++; console.error(`ui-tests-parallel: FAILED (exit ${r.code}): ${r.cmd}`); }
  }
  console.log(`ui-tests-parallel: ${cmds.length - failed}/${cmds.length} test files passed in ${((Date.now() - t0) / 1000).toFixed(1)} s (${jobs} at a time)`);
  process.exit(failed ? 1 : 0);
}
