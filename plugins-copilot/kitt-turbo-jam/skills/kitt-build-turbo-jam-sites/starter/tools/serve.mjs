#!/usr/bin/env node
// Local and test server. Zero dependencies.
//
// Serves a directory the way Amplify Hosting serves a multi-page static site,
// so clean URLs and the 404 page behave the same locally as when deployed:
//
//   /            -> index.html
//   /about       -> about.html              (when it exists)
//   /about       -> 301 to /about/          (when about/index.html exists)
//   /about/      -> about/index.html
//   /about.html  -> about.html
//   no match     -> 404.html with status 404
//
// On Amplify the last line needs the custom 404 rule; see the hosting reference.
//
// Usage:
//   node tools/serve.mjs                    serve the repo root on port 8080
//   node tools/serve.mjs --root dist        serve the built site (CMS sites)
//   node tools/serve.mjs --port 4173        the port the Playwright config uses

import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const SITE = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

function option(name, fallback) {
  const at = process.argv.indexOf(`--${name}`);
  return at > -1 && process.argv[at + 1] ? process.argv[at + 1] : fallback;
}

const ROOT = path.resolve(SITE, option('root', '.'));
const PORT = Number(option('port', process.env.PORT || 8080));

const TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.yml': 'text/yaml; charset=utf-8',
  '.yaml': 'text/yaml; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
  '.xml': 'application/xml; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.webp': 'image/webp',
  '.avif': 'image/avif',
  '.ico': 'image/x-icon',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.pdf': 'application/pdf',
  '.webmanifest': 'application/manifest+json',
};

async function isFile(file) {
  try {
    return (await stat(file)).isFile();
  } catch {
    return false;
  }
}

// Map a URL path to { file } or { redirect }, or null when nothing matches.
async function resolve(urlPath) {
  let decoded;
  try {
    decoded = decodeURIComponent(urlPath);
  } catch {
    return null;
  }
  // Never serve dotfiles, dependencies, or anything outside the root.
  const parts = decoded.split('/').filter(Boolean);
  if (parts.some((part) => part.startsWith('.') || part === 'node_modules')) return null;
  const target = path.join(ROOT, ...parts);
  if (target !== ROOT && !target.startsWith(ROOT + path.sep)) return null;

  if (decoded.endsWith('/')) {
    const index = path.join(target, 'index.html');
    return (await isFile(index)) ? { file: index } : null;
  }
  if (await isFile(target)) return { file: target };
  if (await isFile(`${target}.html`)) return { file: `${target}.html` };
  if (await isFile(path.join(target, 'index.html'))) return { redirect: `${urlPath}/` };
  return null;
}

const server = createServer(async (request, response) => {
  const url = new URL(request.url, 'http://localhost');
  const send = async (status, file) => {
    const body = await readFile(file);
    response.writeHead(status, {
      'Content-Type': TYPES[path.extname(file).toLowerCase()] || 'application/octet-stream',
      'Content-Length': body.length,
      // Development server: never let the browser cache, so edits show on reload.
      'Cache-Control': 'no-store',
    });
    response.end(request.method === 'HEAD' ? undefined : body);
  };

  try {
    if (request.method !== 'GET' && request.method !== 'HEAD') {
      response.writeHead(405, { Allow: 'GET, HEAD' });
      response.end();
      return;
    }
    const match = await resolve(url.pathname);
    if (match?.redirect) {
      response.writeHead(301, { Location: match.redirect + url.search });
      response.end();
    } else if (match) {
      await send(200, match.file);
    } else if (await isFile(path.join(ROOT, '404.html'))) {
      await send(404, path.join(ROOT, '404.html'));
    } else {
      response.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      response.end('Not found');
    }
  } catch (error) {
    response.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
    response.end(String(error));
  }
});

server.on('error', (error) => {
  console.error(error.code === 'EADDRINUSE' ? `Port ${PORT} is already in use.` : String(error));
  process.exit(1);
});

server.listen(PORT, () => {
  console.log(`Serving ${path.relative(process.cwd(), ROOT) || '.'} at http://localhost:${PORT}`);
});
