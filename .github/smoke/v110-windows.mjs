import assert from 'node:assert/strict';
import { spawn, execFileSync } from 'node:child_process';
import { readdirSync, readFileSync, writeFileSync, existsSync, mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { createHash } from 'node:crypto';
import { setTimeout as wait } from 'node:timers/promises';
import { chromium } from 'playwright-core';

const fixture = join(process.env.RUNNER_TEMP, 'YDL 安装与压制测试');
const appDir = join(process.env.RUNNER_TEMP, 'v110-NSIS');
const port = 9281;
const endpoint = 'http://127.0.0.1:' + port;
const check = (cmd, args, opts = {}) => execFileSync(cmd, args, { encoding: 'utf8', timeout: 120_000, windowsHide: true, ...opts });
const checksum = p => createHash('sha256').update(readFileSync(p)).digest('hex');
const exe = () => join(appDir, readdirSync(appDir).find(n => /\.exe$/i.test(n) && !/^uninstall/i.test(n)));
const until = async (fn, what, ms = 30_000) => {
  const end = Date.now() + ms;
  let last;
  do {
    try { const val = await fn(); if (val) return val; } catch (err) { last = err; }
    await wait(150);
  } while (Date.now() < end);
  throw new Error('Timed out: ' + what, { cause: last });
};
let app;
let page;
async function launch(expectedVersion) {
  const application = exe();
  console.log('Launching', application, 'expect version', expectedVersion);
  const setWebViewFlags = "HKCU\\Software\\Policies\\Microsoft\\Edge\\WebView2\\AdditionalBrowserArguments";
  check('reg.exe', ['add', setWebViewFlags, '/v', application.split('\\').at(-1), '/d', '--remote-debugging-port=' + port, '/f']);
  app = spawn(application, [], { cwd: appDir, stdio: ['ignore','pipe','pipe'], env: {
    ...process.env,
    WEBVIEW2_USER_DATA_FOLDER: join(process.env.RUNNER_TEMP, 'v110-test-WebView'),
    WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: '--remote-debugging-port=' + port,
  } });
  app.stdout.on('data', data => console.log('app stdout', data.toString().slice(0, 1200)));
  app.stderr.on('data', data => console.error('app stderr', data.toString().slice(0, 1200)));
  app.on('error', err => console.error('app spawn error', err.message));
  app.on('exit', (code, signal) => console.log('app exited', code, signal));
  try {
    await until(async () => (await fetch(endpoint + '/json/version')).ok, 'WebView2 debugging endpoint', 50_000);
  } catch (err) {
    const script = "$n='" + application.split('\\').at(-1) + "'; " +
      "Get-CimInstance Win32_Process | Where-Object {$_.Name -eq $n -or $_.Name -eq 'msedgewebview2.exe'} | Select-Object ProcessId,ParentProcessId,SessionId,Name,CommandLine | ConvertTo-Json -Compress; " +
      "Get-NetTCPConnection -State Listen -LocalPort 9281 -ErrorAction SilentlyContinue | Select-Object LocalAddress,LocalPort,OwningProcess | Format-Table -HideTableHeaders; " +
      "Get-WinEvent -FilterHashtable @{LogName='Application'; StartTime=(Get-Date).AddMinutes(-4); Id=1000,1001} -ErrorAction SilentlyContinue | Where-Object {$_.Message -match 'yt-dlp-gui|msedgewebview2|WebView2Loader'} | Select-Object -First 4 -ExpandProperty Message";
    try { console.error('launch diagnostics', check('pwsh.exe', ['-NoProfile','-Command',script]).slice(-7000)); } catch (diagnosticError) { console.error(diagnosticError.message); }
    throw err;
  }
  const browser = await chromium.connectOverCDP(endpoint, { timeout: 20_000 });
  page = await until(() => browser.contexts().flatMap(c => c.pages()).find(p => /tauri\.localhost/.test(p.url())), 'Tauri main window', 30_000);
  page.setDefaultTimeout(18_000);
  assert.equal(await page.locator('.logo-version').textContent(), 'v' + expectedVersion);
}
async function stop() {
  if (app?.pid && app.exitCode === null) {
    try { check('taskkill.exe', ['/PID', String(app.pid), '/T', '/F']); } catch (e) { if (app.exitCode === null) throw e; }
    await until(() => app.exitCode !== null || app.signalCode !== null, 'app exit');
  }
  await until(async () => {
    try { await fetch(endpoint + '/json/version'); return false; } catch { return true; }
  }, 'WebView2 exit');
}
const invoke = (command, args = {}) => page.evaluate(([c, a]) => window.__TAURI_INTERNALS__.invoke(c, a), [command, args]);
const go = path => page.goto(new URL(path, page.url()).href);
const cancelModals = async () => {
  for (let i = 0; i < 3; i++) {
    const button = page.getByRole('button', { name: /^(Cancel|Later)$/ }).filter({ visible: true }).first();
    if (!await button.count()) break;
    await button.click();
  }
};
const state = () => invoke('tool_get_task_state', { toolId: 'compress' });
const tmpCount = () => readdirSync(fixture).filter(n => n.startsWith('.yt-dlp-compress-')).length;
const seed = String.raw`import sqlite3,sys,time
p,mode,source,existing=sys.argv[1:]
with sqlite3.connect(p) as db:
 assert db.execute('pragma integrity_check').fetchone()[0]=='ok'
 if mode=='seed':
  now=int(time.time()*1000)
  for id,status in [('smoke-completed','completed'),('smoke-failed','error')]:
   db.execute('insert into tasks(id,url,title,status,output_file,created_at,params_json,logs) values(?,?,?,?,?,?,?,?)',(id,'https://example.invalid/video',id,status,existing,now,'{}','[]'))
  db.execute('insert into parse_history(url,title,accessed_at) values(?,?,?)',('https://example.invalid/smoke','smoke-history',now))
  db.execute('insert into tool_task_states(tool_id,run_id,status,url,started_at,updated_at) values(?,?,?,?,?,?)',('compress','fixture','completed',source,now,now))
 else:
  rows=dict(db.execute("select id,status from tasks where id like 'smoke-%'"))
  assert rows==({'smoke-completed':'completed','smoke-failed':'error'} if mode=='both' else {'smoke-completed':'completed'}),rows
  assert db.execute("select title from parse_history where url='https://example.invalid/smoke'").fetchone()==('smoke-history',)
`;
const source = join(fixture, '源视频.mp4');
const existing = join(fixture, '已存在.mp4');
const result = join(fixture, '新导出.mp4');
const cancelled = join(fixture, '已取消.mp4');
const late = join(fixture, '中途占用.mp4');
const sql = (db, mode) => check('python', ['-c', seed, db, mode, source, existing]);
const runTask = async (output, expected) => {
  const prior = (await state())?.runId;
  await page.getByPlaceholder('Select or enter output file path...').fill(output);
  await page.getByRole('button', { name: 'Start Compression', exact: true }).click();
  return until(async () => {
    const s = await state();
    return s?.runId !== prior && s?.status === expected && s;
  }, 'new compression state ' + expected);
};
try {
  mkdirSync(fixture, { recursive: true });
  check('ffmpeg.exe', ['-v','error','-y','-f','lavfi','-i','testsrc2=size=640x360:rate=30','-f','lavfi','-i','sine=frequency=1000:sample_rate=48000','-t','12','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac',source]);
  writeFileSync(existing, 'must survive both compression and clearing an unrelated failed download');
  const srcHash = checksum(source);
  const oldHash = checksum(existing);
  const oldInstaller = process.env.YDL_OLD_INSTALLER;
  assert.equal(checksum(oldInstaller), 'becd862a016874eed91a323604baef7a27affce504822e715c04b8d7f7580b36');
  check(oldInstaller, ['/S','/D=' + appDir], { windowsVerbatimArguments: true });
  await launch('1.0.1');
  const health = await invoke('db_health_check');
  assert(health.healthy && existsSync(health.db_path), JSON.stringify(health));
  await page.evaluate(() => localStorage.setItem('setting', JSON.stringify({ ...JSON.parse(localStorage.getItem('setting') ?? '{}'), locale: 'en-US', themeMode: 'dark', ffmpegSource: 'system', autoCheckUpdate: false, filenameSuffix: '-upgrade-smoke' })));
  await wait(1300); // WebView2 commits the localStorage write in the background.
  await stop();
  sql(health.db_path, 'seed');
  check(process.env.YDL_CANDIDATE_INSTALLER, ['/S','/D=' + appDir], { windowsVerbatimArguments: true });
  await launch('1.1.0');
  assert.equal((await invoke('db_health_check')).db_path, health.db_path);
  assert.equal(await page.evaluate(() => JSON.parse(localStorage.getItem('setting')).filenameSuffix), '-upgrade-smoke');
  assert.equal(await page.evaluate(() => JSON.parse(localStorage.getItem('setting')).themeMode), 'dark');
  sql(health.db_path, 'both');
  assert.equal(checksum(existing), oldHash);
  console.log('NSIS in-place upgrade preserved profile, records and file');
  await go('/downloads');
  await cancelModals();
  await page.getByRole('button', { name: 'Clear Failed', exact: true }).filter({visible:true}).first().click();
  await page.getByRole('button', { name: 'Clear', exact: true }).filter({visible:true}).last().click();
  await until(() => { sql(health.db_path, 'after-clear'); return true; }, 'Clear Failed persistence');
  assert.equal(checksum(existing), oldHash);
  console.log('Clear Failed retained the completed download');
  await go('/toolbox/compress');
  await cancelModals();
  const input = page.getByPlaceholder('Select a video file to compress...');
  await input.waitFor();
  await until(async () => await input.inputValue() === source, 'resume fixture input');
  assert((await invoke('tool_probe_media', { path: source })).hasAudio);
  const busy = await runTask(existing, 'failed');
  assert.match(busy.error, /err_compress_output_exists/);
  assert.equal(checksum(existing), oldHash);
  assert.equal(tmpCount(), 0);
  console.log('Existing destination protected');
  await page.getByText('Advanced Settings', {exact:true}).click();
  const args = page.getByPlaceholder('e.g. -g 250 -bf 2');
  await args.fill('-vf realtime');
  await runTask(late, 'running');
  await until(() => tmpCount() === 1, 'late collision staging file');
  writeFileSync(late, 'concurrent writer', {flag:'wx'});
  const lateHash = checksum(late);
  const conflict = await until(async () => { const s=await state(); return s.status==='failed' && s; }, 'late collision rejection');
  assert.match(conflict.error, /err_compress_output_exists/);
  assert.equal(checksum(late), lateHash);
  await until(() => tmpCount() === 0, 'late collision cleanup');
  console.log('Concurrent destination protected');
  await runTask(cancelled, 'running');
  await until(() => tmpCount() === 1, 'cancel staging file');
  await page.getByRole('button', {name:'Stop task', exact:true}).click();
  await until(async () => (await state()).status === 'cancelled' && tmpCount() === 0, 'cancel and cleanup');
  assert(!existsSync(cancelled));
  console.log('Cancellation did not publish an output');
  await args.fill('');
  await runTask(result, 'completed');
  await page.getByText('Compression Complete', {exact:true}).waitFor();
  const media = JSON.parse(check('ffprobe.exe', ['-v','error','-show_entries','stream=codec_type','-of','json',result]));
  assert.deepEqual(media.streams.map(s => s.codec_type).sort(), ['audio','video']);
  check('ffmpeg.exe', ['-v','error','-xerror','-i',result,'-f','null','NUL']);
  assert.equal(checksum(source), srcHash);
  assert.equal(checksum(existing), oldHash);
  assert.equal(tmpCount(), 0);
  console.log('Successfully exported and decoded new audio/video; original files unchanged');
} catch (e) {
  if (page && !page.isClosed()) console.error('UI context:', (await page.locator('body').innerText().catch(() => '')).slice(0, 1300));
  throw e;
} finally {
  if (app) await stop();
}
process.exit(0);
