import { mkdir, writeFile } from 'node:fs/promises';

const defaultApiOrigin = 'https://penny-firestore-api.onrender.com';
const apiOrigin = (process.env.PENNY_API_ORIGIN || defaultApiOrigin).trim().replace(/\/$/, '');
if (!/^https:\/\//i.test(apiOrigin)) {
  throw new Error('PENNY_API_ORIGIN must be an HTTPS URL.');
}

const publicDir = new URL('../public/', import.meta.url);
await mkdir(publicDir, { recursive: true });
await writeFile(
  new URL('_redirects', publicDir),
  `/api/* ${apiOrigin}/api/:splat 200!\n/* /index.html 200\n`,
  'utf8',
);
