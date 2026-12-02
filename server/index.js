import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { extname, isAbsolute, relative, resolve, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { invalid, missing, WorkspaceError } from './errors.js';
import { createJsonWorkspaceRepository } from './json-workspace-repository.js';
import { applyWorkspaceAction } from './workspace.js';

export { createJsonWorkspaceRepository };

const maxBodyBytes = 96 * 1024;
const localHosts = new Set(['127.0.0.1', 'localhost', '[::1]']);
const contentTypes = new Map(Object.entries({
  '.css': 'text/css; charset=utf-8',
  '.html': 'text/html; charset=utf-8',
  '.ico': 'image/x-icon',
  '.jpeg': 'image/jpeg',
  '.jpg': 'image/jpeg',
  '.js': 'application/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.png': 'image/png',
  '.svg': 'image/svg+xml',
  '.webp': 'image/webp',
  '.woff2': 'font/woff2',
}));

function localUrl(value) {
  try {
    const url = new URL(value);
    return url.protocol === 'http:' && localHosts.has(url.hostname);
  } catch {
    return false;
  }
}

function sendJson(request, response, status, data) {
  const body = JSON.stringify(data);
  response.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Content-Length': Buffer.byteLength(body),
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
  });
  response.end(request.method === 'HEAD' ? undefined : body);
}

async function readJson(request) {
  if (request.headers['content-type']?.split(';')[0].trim().toLowerCase() !== 'application/json') {
    throw new WorkspaceError(415, 'unsupported_media_type', 'Send workspace actions as JSON.');
  }
  const chunks = [];
  let size = 0;
  for await (const chunk of request.iterator({ destroyOnReturn: false })) {
    size += chunk.length;
    if (size > maxBodyBytes) {
      throw new WorkspaceError(413, 'payload_too_large', 'The workspace action is too large.');
    }
    chunks.push(chunk);
  }
  try {
    return JSON.parse(Buffer.concat(chunks).toString('utf8'));
  } catch {
    throw invalid('Send a valid JSON action.');
  }
}

async function readAsset(file) {
  try {
    return await readFile(file);
  } catch (error) {
    if (['ENOENT', 'EISDIR', 'ENOTDIR'].includes(error.code)) return null;
    throw error;
  }
}

async function serveFrontend(request, response, pathname, distDirectory) {
  if (!['GET', 'HEAD'].includes(request.method) || !distDirectory) throw missing('Page not found.');
  let decoded;
  try {
    decoded = decodeURIComponent(pathname);
  } catch {
    throw invalid('The URL path is invalid.');
  }
  if (decoded.includes('\\') || decoded.includes('\0')) throw missing('Page not found.');
  let file = resolve(distDirectory, `.${decoded}`);
  const path = relative(distDirectory, file);
  if (path === '..' || path.startsWith(`..${sep}`) || isAbsolute(path)) throw missing('Page not found.');

  let body = await readAsset(file);
  if (body === null && !extname(decoded) && !decoded.startsWith('/assets/')) {
    file = resolve(distDirectory, 'index.html');
    body = await readAsset(file);
  }
  if (body === null) throw missing('Page not found. Run the frontend build to use the production server.');
  response.writeHead(200, {
    'Content-Type': contentTypes.get(extname(file)) ?? 'application/octet-stream',
    'Content-Length': body.length,
    'Cache-Control': extname(file) === '.html' ? 'no-cache' : 'public, max-age=3600',
    'X-Content-Type-Options': 'nosniff',
  });
  response.end(request.method === 'HEAD' ? undefined : body);
}

/**
 * Create the local workspace API and optional built React app server.
 * @param {object} options Injected services and static files directory.
 * @param {object} options.repository Persistence providing read() and transact(revision, transform).
 * @param {string} [options.distDirectory] Built frontend directory.
 * @param {Function} [options.onError] Handler for server-side errors.
 * @returns {import('node:http').Server} Unbound HTTP server.
 */
export function createWorkspaceServer({ repository, distDirectory, onError = console.error }) {
  return createServer(async (request, response) => {
    try {
      if (!localUrl(`http://${request.headers.host ?? ''}`)) {
        throw new WorkspaceError(403, 'forbidden', 'FlowPilot is available on this computer only.');
      }

      const { pathname } = new URL(request.url, 'http://127.0.0.1');
      if (pathname === '/api/workspace' && ['GET', 'HEAD'].includes(request.method)) {
        sendJson(request, response, 200, await repository.read());
      } else if (pathname === '/api/workspace/actions' && request.method === 'POST') {
        if (request.headers.origin && !localUrl(request.headers.origin)) {
          throw new WorkspaceError(403, 'forbidden', 'Workspace changes require a local FlowPilot page.');
        }
        const payload = await readJson(request);
        if (!Number.isSafeInteger(payload?.expectedRevision) || payload.expectedRevision < 0) {
          throw invalid('Include the workspace revision you are editing.');
        }
        const next = await repository.transact(payload.expectedRevision, (current) => applyWorkspaceAction(current, payload.action));
        sendJson(request, response, 200, next);
      } else if (pathname === '/api' || pathname.startsWith('/api/')) {
        throw missing('API route not found.');
      } else {
        await serveFrontend(request, response, pathname, distDirectory);
      }
    } catch (error) {
      request.resume();
      if (error instanceof WorkspaceError) {
        sendJson(request, response, error.status, { error: error.message, code: error.code });
      } else {
        onError(error);
        sendJson(request, response, 500, { error: 'The workspace could not be read or saved. Check the server log.', code: 'server_error' });
      }
    }
  });
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  const dataFile = process.env.FLOWPILOT_DATA_FILE || fileURLToPath(new URL('../data/workspace.json', import.meta.url));
  const seedFile = fileURLToPath(new URL('../data/seed.json', import.meta.url));
  const distDirectory = fileURLToPath(new URL('../dist/', import.meta.url));
  const port = Number(process.env.FLOWPILOT_PORT ?? 4318);
  if (!Number.isInteger(port) || port < 0 || port > 65535) throw new Error('FLOWPILOT_PORT must be an integer between 0 and 65535.');
  const server = createWorkspaceServer({ repository: createJsonWorkspaceRepository({ dataFile, seedFile }), distDirectory });
  server.listen(port, '127.0.0.1', () => {
    console.log(`FlowPilot API listening at http://127.0.0.1:${server.address().port}`);
  });
}
