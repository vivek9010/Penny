import { mkdir, writeFile } from 'node:fs/promises';

const publicDir = new URL('../public/', import.meta.url);
await mkdir(publicDir, { recursive: true });
await writeFile(
  new URL('_redirects', publicDir),
  `/api/* /.netlify/functions/api/api/:splat 200!\n/* /index.html 200\n`,
  'utf8',
);
