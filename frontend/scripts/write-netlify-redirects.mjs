import { mkdir, writeFile } from 'node:fs/promises';

const apiOrigin = process.env.PENNY_API_ORIGIN?.trim().replace(/\/$/, '');
if (!apiOrigin || !/^https:\/\//i.test(apiOrigin)) {
  throw new Error('Set PENNY_API_ORIGIN to the HTTPS URL of the Penny API service.');
}

const publicDir = new URL('../public/', import.meta.url);
await mkdir(publicDir, { recursive: true });
await writeFile(
  new URL('_redirects', publicDir),
  `/api/* ${apiOrigin}/api/:splat 200!\n/* /index.html 200\n`,
  'utf8',
);
