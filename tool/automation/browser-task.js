'use strict';
// One requested coding task, one browser process tree, no persistent daemon.
const path = require('node:path');
const {checkedPath, checkTree, browserConfiguration, checkBrowserTrees} = require('./browser-bridge');

// Preserve the existing JSON result format and enforce its actual serialized
// payload limit, including the escaping and metadata of a truncated result.
function formatTaskResult(value) {
  const limit = 12000;
  const serialized = JSON.stringify(value ?? {completed: true});
  if (serialized === undefined) throw new Error('Browser task result must be JSON-serializable');
  if (serialized.length <= limit) return serialized;
  const envelope = end => {
    // Never split a surrogate pair when truncating a Unicode string.
    if (end > 0 && end < serialized.length &&
        serialized.charCodeAt(end - 1) >= 0xd800 && serialized.charCodeAt(end - 1) <= 0xdbff &&
        serialized.charCodeAt(end) >= 0xdc00 && serialized.charCodeAt(end) <= 0xdfff) end--;
    return JSON.stringify({truncated: true, text: serialized.slice(0, end)});
  };
  let lo = 0, hi = limit;
  while (lo < hi) {
    const mid = Math.ceil((lo + hi) / 2);
    if (envelope(mid).length <= limit) lo = mid;
    else hi = mid - 1;
  }
  return envelope(lo);
}

// Playwright 1.65.1 defaults to 180s for launch and 30s for its close
// fallback. The enclosing Job Object's task deadline remains authoritative.
// Reserve part of that same budget for failure propagation and cleanup.
function browserLaunchTimeoutMs(totalMs, elapsedMs) {
  if (!Number.isSafeInteger(totalMs) || totalMs < 1000 || totalMs > 1800000 ||
      totalMs % 1000 !== 0 || !Number.isFinite(elapsedMs) || elapsedMs < 0)
    throw new Error('Invalid browser task deadline');
  const remainingMs = totalMs - Math.ceil(elapsedMs);
  if (remainingMs <= 0) throw new Error('Browser task deadline expired before launch');
  const reserveMs = Math.min(30000, Math.floor(totalMs / 4), remainingMs - 1);
  return Math.min(180000, remainingMs - reserveMs);
}

async function main() {
  if (process.argv.length !== 8 || process.argv[5] !== '--task-authorized')
    throw new Error('Explicit browser task selection is required');
  if (!/^[0-9]{4,7}$/.test(process.argv[7])) throw new Error('Invalid browser task deadline');
  const totalTimeoutMs = Number(process.argv[7]);
  browserLaunchTimeoutMs(totalTimeoutMs, 0);
  if (process.platform !== 'win32') throw new Error('The bundled browser task requires Windows x64');
  const root = path.resolve(__dirname, '..', '..');
  checkedPath(root, __filename);
  const workspace = checkedPath(path.join(root, 'work'), process.argv[2], {directory: true});
  if (workspace === path.join(root, 'work')) throw new Error('Select a task subdirectory');
  const executable = checkedPath(root, process.argv[3]);
  const script = checkedPath(workspace, process.argv[6]);
  if (path.extname(script) !== '.cjs') throw new Error('Use an explicit .cjs task module');
  const mode = process.argv[4];
  if (!['headless', 'headed'].includes(mode)) throw new Error('Invalid browser launch mode');
  const browser = browserConfiguration(root, executable, mode === 'headed');
  checkTree(root, path.join(__dirname, 'playwright/node_modules'));
  process.chdir(workspace);
  const task = require(script);
  if (typeof task !== 'function') throw new Error('The task module must export an async function');
  const {chromium} = require('./playwright/node_modules/playwright');
  checkBrowserTrees(root, executable);
  const timeout = browserLaunchTimeoutMs(totalTimeoutMs, process.uptime() * 1000);
  let context;
  try {
    context = await chromium.launchPersistentContext(browser.userDataDir, {
      ...browser.launchOptions, ...browser.contextOptions, timeout,
    });
  } catch (error) {
    // Fixed launch classification, separate from the original user-facing
    // error. Never copy Chromium's logs, paths or protocol payload into it.
    const status = error?.name === 'TimeoutError' ? 'timeout' : 'error';
    process.stderr.write(`BROWSER_TASK_LAUNCH status=${status} timeout_ms=${timeout}\n`);
    throw error;
  }
  const result = await runTaskAndClose(context, task, workspace);
  process.stdout.write(result + '\n');
}

// Serialize while the task context is still available, but do not report
// success until the existing close operation has completed.
async function runTaskAndClose(context, task, workspace) {
  try {
    const page = context.pages()[0] || await context.newPage();
    const value = await task({page, context, workspace});
    return formatTaskResult(value);
  } finally { await context.close(); }
}

module.exports = {formatTaskResult, runTaskAndClose, browserLaunchTimeoutMs};
if (require.main === module) main().catch(error => {
  process.stderr.write(`Portable browser task: ${error.message}\n`);
  process.exitCode = 1;
});
