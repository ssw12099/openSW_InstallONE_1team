import assert from 'node:assert/strict';
import { test } from 'node:test';
import fs from 'node:fs/promises';
import { withPage } from './ui-lifecycle.mjs';

// The baseline adapter executes the old script's actual allocation/send/finally blocks.
let exercise = withPage;
if (process.env.INSTALLONE_BASELINE_UI) {
  const source = await fs.readFile(process.env.INSTALLONE_BASELINE_UI, 'utf8');
  const setup = source.slice(source.indexOf('const target ='), source.indexOf('const evaluate='));
  const cleanup = source.slice(source.lastIndexOf('} finally {') + 2);
  const legacy = new (Object.getPrototypeOf(async function () {}).constructor)('endpoint', 'accessUrl', 'run', 'fetch', 'WebSocket',
    setup + '\ntry { return await run({send, errors}); } ' + cleanup);
  exercise = (endpoint, url, run, options) => legacy(endpoint, url, run, options.fetchImpl, options.WebSocketImpl);
}

function browser(options = {}) {
  let sequence = 0;
  const targets = new Map([['personal', { id: 'personal', url: 'https://example.invalid/personal' }]]);
  const sockets = [], commands = [];
  const reply = (value, status = 200) => ({ ok: status === 200, status, json: async () => value, text: async () => String(value) });
  const fetchImpl = async url => {
    const parsed = new URL(url);
    if (parsed.pathname === '/json/new') {
      const id = String(++sequence), target = { id, url: decodeURIComponent(parsed.search.slice(1)), webSocketDebuggerUrl: 'ws://127.0.0.1:9223/' + id };
      targets.set(id, target);
      if (options.creationResponseLost) throw new Error('creation response lost');
      return reply(target);
    }
    if (parsed.pathname === '/json/list') return reply([...targets.values()]);
    if (parsed.pathname.startsWith('/json/close/')) {
      if (options.httpCloseFails) return reply('failed', 500);
      const id = parsed.pathname.split('/').at(-1);
      assert.notEqual(id, 'personal');
      targets.delete(id);
      for (const socket of sockets.filter(s => s.id === id)) socket.finish();
      return reply('closed');
    }
    throw new Error('Unexpected URL ' + url);
  };
  class Socket extends EventTarget {
    constructor(url) {
      super(); this.id = new URL(url).pathname.slice(1); this.readyState = 0; this.listeners = new Map(); sockets.push(this);
      queueMicrotask(() => {
        if (options.connectTimeout) return;
        if (options.connectFailure) { this.emit('error'); this.finish(); return; }
        this.readyState = 1; this.emit('open');
      });
    }
    addEventListener(type, fn) { super.addEventListener(type, fn); this.listeners.set(type + ':' + String(fn), fn); }
    removeEventListener(type, fn) { super.removeEventListener(type, fn); this.listeners.delete(type + ':' + String(fn)); }
    emit(type, data) {
      const event = data ? new MessageEvent(type, { data: JSON.stringify(data) }) : new Event(type);
      this.dispatchEvent(event); this['on' + type]?.(event);
    }
    finish() { if (this.readyState !== 3) { this.readyState = 3; this.emit('close'); } }
    close() { if (options.socketCloseThrows) throw new Error('socket close failed'); this.finish(); }
    send(raw) {
      const { id, method } = JSON.parse(raw); commands.push(method);
      queueMicrotask(() => {
        if (method === 'Runtime.enable' && options.noResponse) return;
        if (method === 'Runtime.enable' && options.disconnect) { this.finish(); return; }
        if (method === 'Page.close' && options.pageCloseTimeout) return;
        if (method === 'Page.close' && options.pageCloseFails) { this.emit('message', { id, error: { message: 'close failed' } }); return; }
        if (method === 'Page.close') targets.delete(this.id);
        this.emit('message', { id, result: {} });
      });
    }
  }
  async function run(callback = async ({ send }) => { await send('Runtime.enable'); return 'done'; }) {
    let watchdog;
    try {
      return await Promise.race([exercise('http://127.0.0.1:9223', 'http://127.0.0.1:8765', callback,
        { fetchImpl, WebSocketImpl: Socket, timeoutMs: 15 }),
      new Promise((_, reject) => { watchdog = setTimeout(() => reject(new Error('Harness watchdog: lifecycle did not settle')), 300); })]);
    } finally { clearTimeout(watchdog); }
  }
  function clean() {
    assert.deepEqual([...targets.keys()], ['personal']);
    for (const socket of sockets) { assert.equal(socket.readyState, 3); assert.equal(socket.listeners.size, 0); }
  }
  return { run, clean, targets, sockets, commands };
}

for (const [name, options, failure] of [
  ['normal execution', {}, false],
  ['connection failure after creation', { connectFailure: true }, true],
  ['connection timeout', { connectTimeout: true }, true],
  ['missing CDP response', { noResponse: true }, true],
  ['CDP disconnect', { disconnect: true }, true],
  ['Page.close failure uses HTTP fallback', { pageCloseFails: true }, false],
  ['Page.close timeout uses HTTP fallback', { pageCloseTimeout: true }, false],
  ['lost creation response recovers only owned target', { creationResponseLost: true }, true],
]) {
  test(name, async () => {
    const before = process.getActiveResourcesInfo().filter(x => x === 'Timeout').length;
    const fixture = browser(options);
    if (failure) await assert.rejects(fixture.run());
    else assert.equal(await fixture.run(), 'done');
    fixture.clean();
    assert.equal(process.getActiveResourcesInfo().filter(x => x === 'Timeout').length, before);
  });
}
test('callback exception still closes owned resources', async () => {
  const fixture = browser();
  await assert.rejects(fixture.run(async () => { throw new Error('assertion failed'); }), /assertion failed/);
  fixture.clean();
});
test('repeated and concurrent executions keep personal tab', async () => {
  const fixture = browser();
  for (let i = 0; i < 3; i++) await fixture.run();
  await Promise.all(Array.from({ length: 4 }, () => fixture.run()));
  assert.equal(fixture.sockets.length, 7);
  fixture.clean();
});
test('disconnect rejects all pending commands', async () => {
  const fixture = browser({ disconnect: true });
  await assert.rejects(fixture.run(async ({ send }) => {
    const results = await Promise.allSettled([send('Runtime.enable'), send('Runtime.enable')]);
    assert.ok(results.every(r => r.status === 'rejected'));
    throw results[0].reason;
  }));
  fixture.clean();
});
test('cleanup failure is reported and socket is still disposed', async () => {
  const fixture = browser({ pageCloseFails: true, httpCloseFails: true });
  await assert.rejects(fixture.run(), error => error instanceof AggregateError && /cleanup failed/.test(error.message));
  assert.equal(fixture.targets.size, 2); // Unreachable targets require the owning browser runner to stop its process.
  assert.ok(fixture.targets.has('personal'));
  assert.equal(fixture.sockets[0].readyState, 3);
  assert.equal(fixture.sockets[0].listeners.size, 0);
});
