import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdir, mkdtemp, readFile, rmdir, unlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { inspect } from 'node:util';

const createdAt = '2026-12-02T08:00:00.000Z';

function item(id, key, title, kind, parentId = null) {
  return {
    id, key, title, kind, parentId, description: '', statusId: 'ready',
    priority: 'medium', assigneeId: 'owner', startDate: '2026-12-02', dueDate: '2026-12-04',
    createdAt, updatedAt: createdAt, comments: [],
  };
}

const seed = {
  version: 1,
  revision: 0,
  workspace: { name: 'Test workspace' },
  statuses: [{ id: 'ready', name: 'Ready', color: '#555555' }],
  members: [{ id: 'owner', name: 'Owner', initials: 'OW', color: '#333333' }],
  items: [
    item('a', 'FP-1', 'First project', 'project'),
    item('b', 'FP-2', 'Second project', 'project'),
    item('epic', 'FP-3', 'Existing epic', 'epic', 'a'),
    item('task', 'FP-4', 'Nested task', 'task', 'epic'),
    item('peer', 'FP-5', 'Peer task', 'task', 'b'),
  ],
  activity: [],
};

async function useApi(t, { initializeData, withFrontend = false, seedSnapshot = seed } = {}) {
  const { createWorkspaceServer, createJsonWorkspaceRepository } = await import('../server/index.js');
  const directory = await mkdtemp(join(tmpdir(), 'flowpilot-test-'));
  const seedFile = join(directory, 'seed.json');
  const dataFile = join(directory, 'workspace.json');
  const distDirectory = withFrontend ? join(directory, 'dist') : undefined;
  t.after(async () => {
    for (const path of [seedFile, dataFile]) {
      await unlink(path).catch((error) => {
        if (error.code !== 'ENOENT') throw error;
      });
    }
    if (distDirectory) {
      await unlink(join(distDirectory, 'index.html'));
      await unlink(join(distDirectory, 'workspace.css'));
      await rmdir(distDirectory);
    }
    await rmdir(directory);
  });
  await writeFile(seedFile, JSON.stringify(seedSnapshot));
  if (initializeData !== undefined) await writeFile(dataFile, initializeData);
  if (distDirectory) {
    await mkdir(distDirectory);
    await writeFile(join(distDirectory, 'index.html'), '<title>FlowPilot</title>');
    await writeFile(join(distDirectory, 'workspace.css'), ':root { color-scheme: light; }');
  }

  async function start() {
    const repository = createJsonWorkspaceRepository({ seedFile, dataFile });
    const server = createWorkspaceServer({
      repository,
      distDirectory,
      onError(error) {
        if (initializeData === undefined) t.diagnostic(inspect(error, { depth: 5 }));
      },
    });
    server.listen(0, '127.0.0.1');
    await once(server, 'listening');
    const base = `http://127.0.0.1:${server.address().port}`;
    const url = `${base}/api/workspace`;
    const close = () => new Promise((resolve, reject) => {
      server.close((error) => (error ? reject(error) : resolve()));
    });
    t.after(async () => { if (server.listening) await close(); });
    return {
      close,
      get: (path, options) => fetch(`${base}${path}`, options),
      read: () => fetch(url),
      mutate: (expectedRevision, action) => fetch(`${url}/actions`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ expectedRevision, action }),
      }),
    };
  }

  return { api: await start(), start, dataFile };
}

async function apply(api, expectedRevision, action) {
  const response = await api.mutate(expectedRevision, action);
  const data = await response.json();
  assert.equal(response.status, 200, JSON.stringify(data));
  return data;
}

test('starts a new workspace empty and assigns FP-1 to its first project', async (t) => {
  const seedSnapshot = JSON.parse(await readFile(new URL('../data/seed.json', import.meta.url), 'utf8'));
  const { api } = await useApi(t, { seedSnapshot });
  const response = await api.read();
  assert.equal(response.status, 200);
  const initial = await response.json();
  assert.deepEqual(initial.items, []);
  assert.deepEqual(initial.members, []);
  assert.deepEqual(initial.activity, []);
  assert.deepEqual(initial.statuses.map(({ id }) => id), ['backlog', 'in-progress', 'in-review', 'done']);

  const workspace = await apply(api, initial.revision, { type: 'createItem', item: { title: 'My first project', kind: 'project', parentId: null } });
  assert.equal(workspace.items.length, 1);
  assert.equal(workspace.items[0].key, 'FP-1');
  assert.equal(workspace.items[0].statusId, 'backlog');
});

test('moves a project beneath another project and preserves the complete subtree across restart', async (t) => {
  const { api, start } = await useApi(t);
  await apply(api, 0, { type: 'addComment', id: 'epic', body: 'Carry this note.' });
  const workspace = await apply(api, 1, { type: 'moveItem', id: 'a', parentId: 'b', beforeId: 'peer' });

  assert.deepEqual(workspace.items.filter(({ parentId }) => parentId === 'b').map(({ id }) => id), ['a', 'peer']);
  assert.equal(workspace.items.find(({ id }) => id === 'epic').parentId, 'a');
  assert.equal(workspace.items.find(({ id }) => id === 'epic').comments[0].body, 'Carry this note.');
  assert.deepEqual(workspace.items.find(({ id }) => id === 'task'), seed.items[3]);
  assert.equal(workspace.activity[0].action, 'moved');
  assert.equal(workspace.activity[0].itemId, 'a');

  await api.close();
  const restarted = await start();
  assert.deepEqual(await (await restarted.read()).json(), workspace);
});

test('reorders siblings, then promotes a nested work item to the workspace root', async (t) => {
  const { api } = await useApi(t);
  let workspace = await apply(api, 0, { type: 'moveItem', id: 'b', parentId: null, beforeId: 'a' });
  assert.deepEqual(workspace.items.filter(({ parentId }) => parentId === null).map(({ id }) => id), ['b', 'a']);
  workspace = await apply(api, 1, { type: 'moveItem', id: 'task', parentId: null });
  assert.deepEqual(workspace.items.filter(({ parentId }) => parentId === null).map(({ id }) => id), ['b', 'a', 'task']);
  assert.equal(workspace.items.find(({ id }) => id === 'task').key, 'FP-4');
});

test('retains each activity entry’s project scope through moves and deletions', async (t) => {
  const legacyEntry = { id: 'history', itemId: 'task', itemTitle: 'Nested task', action: 'created', detail: 'Added a task.', createdAt };
  const { api } = await useApi(t, { initializeData: JSON.stringify({ ...seed, activity: [legacyEntry] }) });
  assert.deepEqual((await (await api.read()).json()).activity, [legacyEntry]);

  let workspace = await apply(api, 0, { type: 'addComment', id: 'task', body: 'In the original project.' });
  assert.deepEqual(workspace.activity[0].projectIds, ['a']);
  workspace = await apply(api, 1, { type: 'moveItem', id: 'epic', parentId: 'b' });
  assert.deepEqual(workspace.activity[0].projectIds, ['a', 'b']);
  workspace = await apply(api, 2, { type: 'deleteItem', id: 'epic' });
  assert.deepEqual(workspace.activity.slice(0, 3).map(({ projectIds }) => projectIds), [['b'], ['a', 'b'], ['a']]);
  assert.deepEqual(workspace.activity.at(-1), legacyEntry);
});

test('rejects cycles and out-of-group insertion targets without changing the revision', async (t) => {
  const { api } = await useApi(t);
  for (const action of [
    { type: 'moveItem', id: 'a', parentId: 'task' },
    { type: 'moveItem', id: 'a', parentId: 'a' },
    { type: 'moveItem', id: 'task', parentId: 'a', beforeId: 'peer' },
  ]) {
    const response = await api.mutate(0, action);
    assert.equal(response.status, 400);
    assert.equal(typeof (await response.json()).error, 'string');
  }
  assert.deepEqual(await (await api.read()).json(), seed);
});

test('accepts one simultaneous writer per revision and allows the rejected caller to retry', async (t) => {
  const { api } = await useApi(t);
  const responses = await Promise.all([
    api.mutate(0, { type: 'updateWorkspace', name: 'First write' }),
    api.mutate(0, { type: 'updateWorkspace', name: 'Second write' }),
  ]);
  assert.deepEqual(responses.map(({ status }) => status).sort(), [200, 409]);
  assert.equal((await responses.find(({ status }) => status === 409).json()).code, 'revision_conflict');

  const workspace = await apply(api, 1, { type: 'updateWorkspace', name: 'After refresh' });
  assert.equal(workspace.revision, 2);
  assert.equal(workspace.workspace.name, 'After refresh');
});

test('commits a snapshot after a transient Windows sharing lock is released', { skip: process.platform !== 'win32' }, async (t) => {
  const { api, dataFile } = await useApi(t);
  assert.equal((await api.read()).status, 200);
  const lock = spawn('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', `
    $file = $env:FLOWPILOT_TEST_LOCK_FILE
    $directory = [IO.Path]::GetDirectoryName($file)
    $filePattern = [IO.Path]::GetFileName($file) + '.*.tmp'
    $stream = [IO.File]::Open($file, 'Open', 'Read', 'ReadWrite')
    try {
      [Console]::WriteLine('locked')
      $deadline = [DateTime]::UtcNow.AddSeconds(3)
      while ([IO.Directory]::GetFiles($directory, $filePattern).Length -eq 0 -and [DateTime]::UtcNow -lt $deadline) {
        Start-Sleep -Milliseconds 10
      }
      Start-Sleep -Milliseconds 300
    } finally {
      $stream.Dispose()
    }
  `], { env: { ...process.env, FLOWPILOT_TEST_LOCK_FILE: dataFile }, windowsHide: true });
  const lockClosed = once(lock, 'close');
  const locked = Promise.race([
    once(lock.stdout, 'data').then(([message]) => String(message).trim()),
    lockClosed.then(([code]) => `lock process exited ${code}`),
  ]);
  lock.stderr.on('data', (chunk) => t.diagnostic(String(chunk)));
  try {
    assert.equal(await locked, 'locked');
    const snapshot = await apply(api, 0, { type: 'updateWorkspace', name: 'Saved after unlock' });
    assert.equal(snapshot.revision, 1);
    assert.equal(JSON.parse(await readFile(dataFile, 'utf8')).workspace.name, 'Saved after unlock');
  } finally {
    await lockClosed;
  }
});

test('clears optional item fields and retains identity when changing the type', async (t) => {
  const { api } = await useApi(t);
  const invalid = await api.mutate(0, { type: 'updateItem', id: 'task', patch: { dueDate: '2026-02-30' } });
  assert.equal(invalid.status, 400);

  const workspace = await apply(api, 0, {
    type: 'updateItem', id: 'task', patch: { kind: 'epic', dueDate: null, startDate: null, assigneeId: null },
  });
  const updated = workspace.items.find(({ id }) => id === 'task');
  assert.equal(updated.kind, 'epic');
  assert.equal(updated.dueDate, null);
  assert.equal(updated.startDate, null);
  assert.equal(updated.assigneeId, null);
  assert.equal(updated.parentId, 'epic');
  assert.equal(updated.key, 'FP-4');
});

test('keeps issue keys unique even after deleting the newest item and its descendants', async (t) => {
  const { api } = await useApi(t);
  let workspace = await apply(api, 0, { type: 'createItem', item: { title: 'Flexible parent', kind: 'task' } });
  const { id } = workspace.items.find(({ key }) => key === 'FP-6');
  workspace = await apply(api, 1, { type: 'createItem', item: { title: 'Nested project', kind: 'project', parentId: id } });
  assert.equal(workspace.items.find(({ key }) => key === 'FP-7').parentId, id);
  workspace = await apply(api, 2, { type: 'deleteItem', id });
  assert.equal(workspace.items.length, 5);
  workspace = await apply(api, 3, { type: 'createItem', item: { title: 'Replacement', kind: 'subtask' } });
  assert.equal(workspace.items.find(({ title }) => title === 'Replacement').key, 'FP-8');
});

test('updates status settings without changing IDs assigned to existing items', async (t) => {
  const { api } = await useApi(t);
  let workspace = await apply(api, 0, { type: 'saveStatus', id: 'ready', name: 'Queued', color: '#eeeeee' });
  assert.deepEqual(workspace.statuses[0], { id: 'ready', name: 'Queued', color: '#eeeeee' });
  assert.equal(workspace.items[0].statusId, 'ready');
  workspace = await apply(api, 1, { type: 'saveStatus', name: 'In review', color: '#121212' });
  assert.equal(workspace.statuses.length, 2);
  assert.notEqual(workspace.statuses[1].id, 'ready');
});

test('derives member initials and preserves existing assignments when renaming a member', async (t) => {
  const { api } = await useApi(t);
  let workspace = await apply(api, 0, { type: 'saveMember', id: 'owner', name: 'Avery Lee Smith', color: '#808080' });
  assert.equal(workspace.members[0].initials, 'AS');
  assert.equal(workspace.items[0].assigneeId, 'owner');
  workspace = await apply(api, 1, { type: 'saveMember', name: 'Morgan', color: '#305090' });
  assert.equal(workspace.members[1].initials, 'MO');
  assert.notEqual(workspace.members[1].id, 'owner');
});

test('does not overwrite an unreadable workspace file with demo data', async (t) => {
  const broken = '{invalid json';
  const { api, dataFile } = await useApi(t, { initializeData: broken });
  const response = await api.read();
  assert.equal(response.status, 500);
  assert.equal(await readFile(dataFile, 'utf8'), broken);
});

test('rejects malformed persisted records without overwriting valid JSON', async (t) => {
  const cases = {
    'invalid due date': (snapshot) => { snapshot.items[0].dueDate = '2026-02-31'; },
    'null comment': (snapshot) => { snapshot.items[0].comments.push(null); },
    'null activity record': (snapshot) => { snapshot.activity.unshift(null); },
  };
  for (const [name, damage] of Object.entries(cases)) {
    await t.test(name, async (subtest) => {
      const invalidData = structuredClone(seed);
      damage(invalidData);
      const raw = JSON.stringify(invalidData);
      const { api, dataFile } = await useApi(subtest, { initializeData: raw });
      assert.equal((await api.read()).status, 500);
      assert.equal(await readFile(dataFile, 'utf8'), raw);
    });
  }
});

test('serves built frontend assets and SPA routes while giving missing assets a 404', async (t) => {
  const { api } = await useApi(t, { withFrontend: true });
  for (const path of ['/', '/settings']) {
    const response = await api.get(path);
    assert.equal(response.status, 200);
    assert.match(response.headers.get('Content-Type'), /^text\/html/);
    assert.equal(await response.text(), '<title>FlowPilot</title>');
  }
  const head = await api.get('/workspace.css', { method: 'HEAD' });
  assert.equal(head.status, 200);
  assert.match(head.headers.get('Content-Type'), /^text\/css/);
  assert.equal(await head.text(), '');
  assert.equal((await api.get('/assets/missing.css')).status, 404);
  assert.equal((await api.get('/seed.json')).status, 404);
});
