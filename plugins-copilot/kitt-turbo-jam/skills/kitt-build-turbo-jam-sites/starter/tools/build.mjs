#!/usr/bin/env node
// Deploy-time render for a site that uses the CMS. Zero dependencies.
//
// What it does:
//   1. Reads every content/*.json file. content/site.json is addressed as "site".
//   2. Copies the published files into dist/.
//   3. Fills the slots in every published .html page with content values.
//   4. Stamps a content hash into the ?v= query of local CSS and JS URLs.
//   5. Fails, listing every problem, when a slot names a key the content does
//      not have or the content has a key that no slot uses.
//
// A site without the CMS does not use this file: it has no build step.
//
// Slot syntax (source pages stay valid HTML and show their defaults unbuilt):
//
//   Text       <h1 data-cms-text="{site.name}">Default name</h1>
//              Replaces the element's text. The element must contain text only.
//
//   Attribute  <a href="tel:+15550100" data-cms-href="tel:{site.phone|tel}">
//              data-cms-<attribute> replaces that attribute's value. The
//              attribute must already be present with a default.
//
//   List       <!--cms-each:site.hours-->
//              <li><span data-cms-text="{days}">Mon-Fri</span></li>
//              <!--/cms-each-->
//              Repeats the enclosed markup once per item. Inside, keys are
//              relative to the item; {.} is the item itself (a list of strings).
//
//   A slot value is literal text with one or more {key} placeholders.
//   Filters: {key|tel} keeps digits and a leading +; {key|urlencode} encodes
//   for use inside a URL. Every value is HTML-escaped. Content keys that start
//   with "_" are ignored by the unused-key check.
//
// Usage: node tools/build.mjs

import { cp, mkdir, readFile, readdir, rm, stat, writeFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const SITE = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const OUT = path.join(SITE, 'dist');
const CONTENT = path.join(SITE, 'content');

// What gets published. Root-level *.html pages are always included. Anything
// not listed here (tests, tools, content, specs, package.json) stays out of dist/.
const PUBLISH_DIRS = ['css', 'js', 'img', 'vendor', 'kit', 'admin'];
const PUBLISH_FILES = ['robots.txt', 'sitemap.xml', 'favicon.ico', 'site.webmanifest'];
// Copied as-is, never rendered: the CMS admin page and third-party code.
const NO_RENDER_DIRS = ['admin', 'vendor'];

const FILTERS = {
  tel: (value) => value.replace(/(?!^\+)[^0-9]/g, ''),
  urlencode: (value) => encodeURIComponent(value),
};

const errors = [];
const used = new Set();
let slotCount = 0;

const exists = (file) => stat(file).then(() => true, () => false);
const escapeText = (value) =>
  value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
const escapeAttribute = (value) =>
  escapeText(value).replace(/"/g, '&quot;').replace(/'/g, '&#39;');
const lineOf = (source, index) => source.slice(0, index).split('\n').length;

// ---------------------------------------------------------------- content ---

async function loadContent() {
  const content = {};
  if (!(await exists(CONTENT))) return content;
  for (const name of (await readdir(CONTENT)).sort()) {
    if (!name.endsWith('.json')) continue;
    const file = path.join(CONTENT, name);
    try {
      content[path.basename(name, '.json')] = JSON.parse(await readFile(file, 'utf8'));
    } catch (error) {
      errors.push(`content/${name}: not valid JSON (${error.message})`);
    }
  }
  return content;
}

// Every leaf key in the content, lists written as "site.hours[].days".
function leafKeys(value, prefix, out = []) {
  if (Array.isArray(value)) {
    if (value.length === 0) out.push(`${prefix}[]`);
    for (const item of value) leafKeys(item, `${prefix}[]`, out);
  } else if (value !== null && typeof value === 'object') {
    for (const [key, child] of Object.entries(value)) {
      if (key.startsWith('_')) continue;
      leafKeys(child, prefix ? `${prefix}.${key}` : key, out);
    }
  } else {
    out.push(prefix);
  }
  return out;
}

// Look a key up in the current scope. Returns { value, keyPath } or null.
function lookup(scope, key) {
  if (key === '.') return { value: scope.value, keyPath: scope.keyPath };
  let value = scope.value;
  let keyPath = scope.keyPath;
  for (const part of key.split('.')) {
    if (value === null || typeof value !== 'object' || Array.isArray(value)) return null;
    if (!Object.hasOwn(value, part)) return null;
    value = value[part];
    keyPath = keyPath ? `${keyPath}.${part}` : part;
  }
  return { value, keyPath };
}

// Fill the {key} placeholders of one slot value. Returns null after reporting.
function fill(pattern, scope, where) {
  const placeholder = /\{([^{}|]+)(?:\|([^{}]+))?\}/g;
  if (!placeholder.test(pattern)) {
    errors.push(`${where}: slot "${pattern}" has no {key} placeholder`);
    return null;
  }
  let ok = true;
  const result = pattern.replace(placeholder, (whole, rawKey, rawFilter) => {
    const key = rawKey.trim();
    const found = lookup(scope, key);
    if (!found) {
      errors.push(`${where}: slot {${key}} has no content key`);
      ok = false;
      return '';
    }
    used.add(found.keyPath);
    let value = found.value;
    if (value === null) value = ''; // the CMS saves null for some empty optional fields
    if (typeof value === 'number') value = String(value);
    if (typeof value !== 'string') {
      errors.push(`${where}: slot {${key}} needs text or a number, found ${Array.isArray(found.value) ? 'a list' : typeof found.value}`);
      ok = false;
      return '';
    }
    if (rawFilter !== undefined) {
      const filter = FILTERS[rawFilter.trim()];
      if (!filter) {
        errors.push(`${where}: unknown filter "${rawFilter.trim()}" in {${key}|${rawFilter}}`);
        ok = false;
        return '';
      }
      value = filter(value);
    }
    return value;
  });
  return ok ? result : null;
}

// ------------------------------------------------------------------- html ---

// Parse the start tag that begins at html[start]. Quoted attribute values may
// contain ">" so the tag end is found by walking attributes, not by searching.
function parseTag(html, start) {
  const name = /^<([a-zA-Z][a-zA-Z0-9-]*)/.exec(html.slice(start, start + 64));
  if (!name) return null;
  const attributes = [];
  let at = start + name[0].length;
  for (;;) {
    while (/\s/.test(html[at] ?? '')) at += 1;
    if (at >= html.length) return null;
    if (html[at] === '>') return { name: name[1].toLowerCase(), attributes, selfClosing: false, end: at + 1 };
    if (html[at] === '/') {
      if (html[at + 1] === '>') return { name: name[1].toLowerCase(), attributes, selfClosing: true, end: at + 2 };
      at += 1;
      continue;
    }
    const from = at;
    while (at < html.length && !/[\s=>/]/.test(html[at])) at += 1;
    if (at === from) return null;
    const attribute = { name: html.slice(from, at).toLowerCase(), value: null };
    let ahead = at;
    while (/\s/.test(html[ahead] ?? '')) ahead += 1;
    if (html[ahead] === '=') {
      ahead += 1;
      while (/\s/.test(html[ahead] ?? '')) ahead += 1;
      const quote = html[ahead];
      if (quote === '"' || quote === "'") {
        const close = html.indexOf(quote, ahead + 1);
        if (close === -1) return null;
        attribute.value = html.slice(ahead + 1, close);
        at = close + 1;
      } else {
        const valueFrom = ahead;
        while (ahead < html.length && !/[\s>]/.test(html[ahead])) ahead += 1;
        attribute.value = html.slice(valueFrom, ahead);
        at = ahead;
      }
    }
    attribute.raw = html.slice(from, at);
    attributes.push(attribute);
  }
}

// A list marker that sits alone on its line is removed together with the line,
// so the built page has no blank lines where the markers were. Both helpers
// return -1 when the marker shares its line with other markup.
function lineStart(html, index) {
  const from = html.lastIndexOf('\n', index - 1) + 1;
  return /^[ \t]*$/.test(html.slice(from, index)) ? from : -1;
}
function lineEnd(html, index) {
  const newline = html.indexOf('\n', index);
  return newline !== -1 && /^[ \t\r]*$/.test(html.slice(index, newline)) ? newline + 1 : -1;
}

const EACH_OPEN = /^<!--\s*cms-each:([^\s>]+)\s*-->/;
const EACH_CLOSE = /^<!--\s*\/cms-each\s*-->/;

// Index of the <!--/cms-each--> that closes the list opened just before `from`.
function findEachClose(html, from) {
  let depth = 1;
  let at = from;
  for (;;) {
    at = html.indexOf('<!--', at);
    if (at === -1) return -1;
    const rest = html.slice(at, at + 200);
    if (EACH_OPEN.test(rest)) depth += 1;
    else if (EACH_CLOSE.test(rest) && (depth -= 1) === 0) return at;
    at += 4;
  }
}

async function assetVersion(urlPath, where) {
  const file = path.join(SITE, ...urlPath.split('/').filter(Boolean));
  if (!(await exists(file))) {
    errors.push(`${where}: ${urlPath} does not exist`);
    return null;
  }
  return createHash('sha256').update(await readFile(file)).digest('hex').slice(0, 8);
}

// Render one page, or one list item's markup, against a content scope.
async function render(html, scope, page) {
  let out = '';
  let at = 0;
  const where = (index) => `${page.name}:${lineOf(page.source, page.offset + index)}`;

  while (at < html.length) {
    const open = html.indexOf('<', at);
    if (open === -1) break;
    out += html.slice(at, open);
    at = open;

    // Comments: list markers are handled, every other comment is copied.
    if (html.startsWith('<!--', at)) {
      const close = html.indexOf('-->', at + 4);
      const end = close === -1 ? html.length : close + 3;
      const comment = html.slice(at, end);
      const each = EACH_OPEN.exec(comment);
      if (each) {
        const stop = findEachClose(html, end);
        if (stop === -1) {
          errors.push(`${where(at)}: <!--cms-each:${each[1]}--> is never closed`);
          return out + html.slice(at);
        }
        const stopEnd = stop + EACH_CLOSE.exec(html.slice(stop, stop + 200))[0].length;
        const alone = lineStart(html, at) !== -1 && lineEnd(html, end) !== -1
          && lineStart(html, stop) !== -1;
        const itemFrom = alone ? lineEnd(html, end) : end;
        const itemTo = alone ? lineStart(html, stop) : stop;
        if (alone) out = out.slice(0, out.length - (at - lineStart(html, at)));
        const item = html.slice(itemFrom, itemTo);
        const list = lookup(scope, each[1]);
        slotCount += 1;
        if (!list) {
          errors.push(`${where(at)}: list {${each[1]}} has no content key`);
        } else if (!Array.isArray(list.value)) {
          errors.push(`${where(at)}: list {${each[1]}} is not a list in the content`);
        } else {
          if (list.value.length === 0) used.add(`${list.keyPath}[]`);
          for (const value of list.value) {
            const itemScope = { value, keyPath: `${list.keyPath}[]` };
            out += await render(item, itemScope, { ...page, offset: page.offset + itemFrom });
          }
        }
        at = alone && lineEnd(html, stopEnd) !== -1 ? lineEnd(html, stopEnd) : stopEnd;
        continue;
      }
      if (EACH_CLOSE.test(comment)) {
        errors.push(`${where(at)}: <!--/cms-each--> without an opening marker`);
      } else if (/^<!--\s*\/?cms-/.test(comment)) {
        errors.push(`${where(at)}: unknown CMS marker ${comment}`);
      }
      out += comment;
      at = end;
      continue;
    }

    const tag = parseTag(html, at);
    if (!tag) {
      out += '<';
      at += 1;
      continue;
    }

    let changed = false;
    let text = null;
    const kept = [];
    for (const attribute of tag.attributes) {
      if (!attribute.name.startsWith('data-cms-')) {
        kept.push(attribute);
        continue;
      }
      changed = true;
      slotCount += 1;
      const target = attribute.name.slice('data-cms-'.length);
      const value = fill(attribute.value ?? '', scope, where(at));
      if (value === null) continue;
      if (target === 'text') {
        text = value;
        continue;
      }
      const existing = tag.attributes.find((other) => other.name === target);
      if (!existing) {
        errors.push(`${where(at)}: <${tag.name} data-cms-${target}> has no ${target} attribute to fill; give it a default`);
        continue;
      }
      existing.raw = `${target}="${escapeAttribute(value)}"`;
    }

    // Cache-busting: /css/site.css?v=1 becomes /css/site.css?v=<content hash>.
    const urlAttribute =
      tag.name === 'link' ? 'href' : tag.name === 'script' ? 'src' : null;
    const asset = kept.find((attribute) => attribute.name === urlAttribute);
    const versioned = asset && /^(\/[^?#]+\.(?:css|js))\?v=[^&#]*$/.exec(asset.value ?? '');
    if (versioned) {
      const version = await assetVersion(versioned[1], where(at));
      if (version) {
        asset.raw = `${urlAttribute}="${versioned[1]}?v=${version}"`;
        changed = true;
      }
    }

    out += changed
      ? `<${[tag.name, ...kept.map((attribute) => attribute.raw)].join(' ')}${tag.selfClosing ? ' /' : ''}>`
      : html.slice(at, tag.end);
    at = tag.end;

    // Script and style bodies are raw text: copy them without looking inside.
    if ((tag.name === 'script' || tag.name === 'style') && !tag.selfClosing) {
      const close = html.toLowerCase().indexOf(`</${tag.name}`, at);
      const end = close === -1 ? html.length : close;
      out += html.slice(at, end);
      at = end;
      continue;
    }

    if (text !== null) {
      const next = html.indexOf('<', at);
      const closes = next !== -1 && html.slice(next, next + tag.name.length + 2).toLowerCase() === `</${tag.name}`;
      if (!closes) {
        errors.push(`${where(at)}: <${tag.name} data-cms-text> must contain text only, with no child elements`);
        continue;
      }
      out += escapeText(text);
      at = next;
    }
  }
  return out + html.slice(at);
}

// ------------------------------------------------------------------ build ---

async function htmlFiles(directory, relative = '') {
  const found = [];
  for (const entry of await readdir(path.join(directory, relative), { withFileTypes: true })) {
    const name = path.join(relative, entry.name);
    if (entry.isDirectory()) {
      if (!relative && NO_RENDER_DIRS.includes(entry.name)) continue;
      found.push(...(await htmlFiles(directory, name)));
    } else if (entry.name.endsWith('.html')) {
      found.push(name);
    }
  }
  return found.sort();
}

async function main() {
  const content = await loadContent();

  await rm(OUT, { recursive: true, force: true });
  await mkdir(OUT, { recursive: true });
  for (const name of await readdir(SITE)) {
    const isPage = name.endsWith('.html');
    if (!isPage && !PUBLISH_DIRS.includes(name) && !PUBLISH_FILES.includes(name)) continue;
    await cp(path.join(SITE, name), path.join(OUT, name), { recursive: true });
  }

  const pages = await htmlFiles(OUT);
  for (const name of pages) {
    const file = path.join(OUT, name);
    const source = await readFile(file, 'utf8');
    const html = await render(source, { value: content, keyPath: '' }, { name, source, offset: 0 });
    if (/\sdata-cms-[a-z-]+\s*=/.test(html)) {
      errors.push(`${name}: a data-cms- attribute survived the build; check for a slot inside a <script>, a <style>, or malformed markup`);
    }
    await writeFile(file, html);
  }

  for (const key of new Set(leafKeys(content, ''))) {
    if (!used.has(key)) errors.push(`content key ${key} is not used by any slot`);
  }

  // A problem inside a list is found once per item; report it once.
  const problems = [...new Set(errors)];
  if (problems.length) {
    console.error(`build failed: ${problems.length} problem${problems.length === 1 ? '' : 's'}`);
    for (const problem of problems) console.error(`  ${problem}`);
    await rm(OUT, { recursive: true, force: true });
    process.exit(1);
  }
  console.log(`build: ${pages.length} pages, ${slotCount} slots, wrote dist/`);
}

await main();
