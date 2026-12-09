import { mkdir, writeFile } from 'node:fs/promises';

const configuredOrigin = process.env.PENNY_API_ORIGIN?.trim();
let redirects;

if (configuredOrigin) {
  const apiUrl = URL.parse(configuredOrigin);
  if (!/^https:\/\/[^\s/@?#\\]+\/?$/i.test(configuredOrigin) || apiUrl?.protocol !== 'https:') {
    throw new Error('Set PENNY_API_ORIGIN to the HTTPS origin of the Penny API service, without a path or credentials.');
  }
  redirects = [`/api/* ${apiUrl.origin}/api/:splat 200!`, '/* /index.html 200'];
} else {
  const placeholder = '/penny-api-unconfigured.html';
  console.warn('PENNY_API_ORIGIN is not set. Deploying the Penny placeholder without API access.');
  redirects = [
    `/api ${placeholder} 404`,
    `/api/* ${placeholder} 404`,
    `/ ${placeholder} 200!`,
    `/index.html ${placeholder} 200!`,
    `/* ${placeholder} 200`,
  ];
}

const publicDir = new URL('../public/', import.meta.url);
await mkdir(publicDir, { recursive: true });
await writeFile(
  new URL('_redirects', publicDir),
  `${redirects.join('\n')}\n`,
  'utf8',
);
