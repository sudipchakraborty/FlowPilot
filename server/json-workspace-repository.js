import { randomUUID } from 'node:crypto';
import { mkdir, open, readFile, rename, unlink } from 'node:fs/promises';
import { dirname, resolve } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { WorkspaceError } from './errors.js';
import { assertWorkspaceSnapshot } from './workspace.js';

const windowsSharingRetryDelays = [15, 35, 75, 150, 300];

async function replaceSnapshot(temporaryFile, file) {
  for (let attempt = 0; ; attempt++) {
    try {
      await rename(temporaryFile, file);
      return;
    } catch (error) {
      const retryDelay = windowsSharingRetryDelays[attempt];
      if (process.platform !== 'win32' || error.code !== 'EPERM' || retryDelay === undefined) throw error;
      // Windows rejects replacement while another handle excludes delete sharing.
      await delay(retryDelay);
    }
  }
}

async function writeAtomically(file, snapshot) {
  await mkdir(dirname(file), { recursive: true });
  const temporaryFile = `${file}.${randomUUID()}.tmp`;
  try {
    const handle = await open(temporaryFile, 'wx');
    try {
      await handle.writeFile(`${JSON.stringify(snapshot, null, 2)}\n`, 'utf8');
      await handle.sync();
    } finally {
      await handle.close();
    }
    await replaceSnapshot(temporaryFile, file);
  } catch (error) {
    await unlink(temporaryFile).catch(() => {});
    throw error;
  }
}

async function readSnapshot(file) {
  const raw = await readFile(file, 'utf8');
  try {
    const snapshot = JSON.parse(raw.replace(/^\uFEFF/, ''));
    assertWorkspaceSnapshot(snapshot);
    return snapshot;
  } catch (error) {
    throw new Error(`Invalid workspace JSON in ${file}`, { cause: error });
  }
}

/**
 * Provide revision-checked access to a JSON file owned by a single server process.
 * @param {object} paths Paths for the saved workspace and the initialization snapshot.
 * @param {string} paths.dataFile Mutable workspace JSON path.
 * @param {string} paths.seedFile Read-only fallback used when the mutable file is absent.
 * @returns {{read: Function, transact: Function}} Async persistence interface.
 */
export function createJsonWorkspaceRepository({ dataFile, seedFile }) {
  const workspacePath = resolve(dataFile);
  const seedPath = resolve(seedFile);
  let pending = Promise.resolve();

  async function load() {
    try {
      return await readSnapshot(workspacePath);
    } catch (error) {
      if (error.code !== 'ENOENT') throw error;
      const seed = await readSnapshot(seedPath);
      await writeAtomically(workspacePath, seed);
      return seed;
    }
  }

  function enqueue(operation) {
    const result = pending.then(operation);
    pending = result.then(() => {}, () => {});
    return result;
  }

  return {
    /** Return the latest committed workspace, initializing it on first use. */
    read() {
      return enqueue(load);
    },

    /** Compare revisions and commit a transformation as a single serialized write. */
    transact(expectedRevision, transform) {
      return enqueue(async () => {
        const current = await load();
        if (current.revision !== expectedRevision) {
          throw new WorkspaceError(409, 'revision_conflict', 'The workspace changed. Refresh it and try again.');
        }
        const next = { ...await transform(current), revision: current.revision + 1 };
        assertWorkspaceSnapshot(next);
        await writeAtomically(workspacePath, next);
        return next;
      });
    },
  };
}
