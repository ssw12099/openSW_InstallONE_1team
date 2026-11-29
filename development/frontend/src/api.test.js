import assert from 'node:assert/strict';
import test from 'node:test';
import { parseDeviceCsv, parseDeviceFiles } from './api.js';

const device = { seat: 1, host: '192.168.50.18', device_uuid: '12345678-1234-1234-1234-123456789abc',
  user: 'labadmin', host_key: 'preserved', approved_test_vm: true };

test('PC imports accept BOM and files containing one object or an array without dropping fields', () => {
  assert.deepEqual(parseDeviceFiles(['\uFEFF' + JSON.stringify(device), JSON.stringify([device])]), [device, device]);
});
test('PC imports reject malformed preview data before rendering', () => {
  for (const value of [null, [null], 1, 'text', [], [[device]], { ...device, seat: '1' },
    { ...device, seat: 0 }, { ...device, seat: 10001 }, { ...device, host: {} }, { ...device, host: '' }]) {
    assert.throws(() => parseDeviceFiles([JSON.stringify(value)]));
  }
  assert.throws(() => parseDeviceFiles(['{']));
});
test('PC imports enforce the total number of records across files', () => {
  assert.equal(parseDeviceFiles([JSON.stringify(Array(200).fill(device))]).length, 200);
  assert.throws(() => parseDeviceFiles([JSON.stringify(Array(200).fill(device)), JSON.stringify(device)]));
  assert.throws(() => parseDeviceFiles([]));
});
test('CSV retains explicit approval and rejects invalid approval text', () => {
  assert.equal(parseDeviceCsv('1,uuid,192.168.50.18,22,lab,true')[0].approved_test_vm, true);
  assert.equal(parseDeviceCsv('1,uuid,192.168.50.18,22,lab,false')[0].approved_test_vm, false);
  assert.throws(() => parseDeviceCsv('1,uuid,192.168.50.18,22,lab,yes'));
});

test('direct access needs no session storage and keeps the POST token', async () => {
  const originalFetch = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, options) => {
    calls.push([url, options]);
    return { ok: true, json: async () => url.endsWith('/catalog') ? { token: 'csrf-fixture' } : {} };
  };
  try {
    const { api } = await import('./api.js?direct-access-test');
    await api('/catalog');
    await api('/labs', { name: 'test' });
    assert.deepEqual(calls[0][1].headers, {});
    assert.equal(calls[1][1].headers['X-InstallONE-Token'], 'csrf-fixture');
    assert.ok(calls.every(([, options]) => !('X-InstallONE-Access' in options.headers)));
  } finally { globalThis.fetch = originalFetch; }
});
