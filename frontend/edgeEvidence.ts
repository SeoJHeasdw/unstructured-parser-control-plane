import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { Plugin } from 'vite';

const backend = fileURLToPath(new URL('../backend/', import.meta.url));
const moduleId = 'virtual:edge-case-tests';
const sampleFolders = {
  EDGE: 'samples/ocr-edge-cases/inputs/',
  B1: 'samples/qc-gold/B1/inputs/',
  PPTX: 'samples/pptx-review/',
} as const;

export function edgeEvidence(): Plugin {
  return {
    name: 'catalog-test-excerpts',
    resolveId(id) { if (id === moduleId) return '\0' + moduleId; },
    load(id) {
      if (id !== '\0' + moduleId) return;
      const catalog = resolve(backend, 'app/edge_cases.py');
      this.addWatchFile(catalog);
      const files = new Map<string, string[]>();
      const excerpts: Record<string, { line: number; source: string }> = {};
      const source = readFileSync(catalog, 'utf8');
      for (const match of source.matchAll(/"(test_\w+\.py)::(test_\w+)"/g)) {
        const [, file, name] = match;
        if (!files.has(file)) {
          const path = resolve(backend, 'tests', file);
          this.addWatchFile(path);
          files.set(file, readFileSync(path, 'utf8').split(/\r?\n/));
        }
        const lines = files.get(file)!;
        const start = lines.findIndex(line => line.startsWith('def ' + name + '('));
        if (start < 0) this.error(`Missing catalog test: ${file}::${name}`);
        let end = start + 1;
        while (end < lines.length && (!lines[end].trim() || /^\s/.test(lines[end]))) end++;
        excerpts[file + '::' + name] = { line: start + 1, source: lines.slice(start, end).join('\n').trimEnd() };
      }
      const samples = new Set<string>();
      for (const [, folder, file] of source.matchAll(/\b(EDGE|B1|PPTX)\s*\+\s*"([^"\/\\]+)"/g)) {
        samples.add(sampleFolders[folder as keyof typeof sampleFolders] + file);
      }
      const urls = [...samples].map((path, index) => {
        const file = resolve(backend, '..', path);
        this.addWatchFile(file);
        if (path.endsWith('.html')) {
          const data = 'data:application/octet-stream;base64,' + readFileSync(file).toString('base64');
          return 'const sample' + index + ' = ' + JSON.stringify(data);
        }
        return 'import sample' + index + ' from ' + JSON.stringify(file.replaceAll('\\', '/') + '?url&no-inline');
      });
      const entries = [...samples].map((path, i) => JSON.stringify(path) + ':sample' + i);
      return [...urls, 'export const sampleUrls = {' + entries.join(',') + '}', 'export default ' + JSON.stringify(excerpts)].join(';\n');
    },
  };
}
