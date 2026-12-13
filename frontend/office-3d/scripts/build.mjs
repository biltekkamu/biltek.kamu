import { cp, readFile, readdir, rename, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'vite';

const appRoot = fileURLToPath(new URL('..', import.meta.url));
const outputDir = path.join(appRoot, 'dist');

await build({
  root: appRoot,
  configFile: path.join(appRoot, 'vite.config.ts'),
});

await rename(
  path.join(outputDir, 'index.template.html'),
  path.join(outputDir, 'index.html'),
);
const htmlPath = path.join(outputDir, 'index.html');
await writeFile(htmlPath, (await readFile(htmlPath, 'utf8')).replace(/\r\n?/g, '\n'));

// Both FastAPI and python http.server serve this directory directly.
// Copy only dist's entries, retaining older hashed bundles for existing tabs.
for (const name of await readdir(outputDir)) {
  if (name === 'index.html') continue;
  await cp(path.join(outputDir, name), path.join(appRoot, name), {
    recursive: true,
  });
}

// Publish HTML after its referenced assets are available.
await cp(path.join(outputDir, 'index.html'), path.join(appRoot, 'index.html'));
console.log('Updated the static office-3d app and dist/index.html.');
