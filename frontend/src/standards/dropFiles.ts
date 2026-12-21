import { useState } from 'react';
import type { DragEvent } from 'react';
import { UPLOAD_PATTERN } from './formats';

export type Dropped = {file: File; dir: string};

const ACCEPT = UPLOAD_PATTERN;
const skipped = (name: string) => name.startsWith('.') || name.startsWith('~$');

export const SOURCE_DRAG = 'application/x-standards-source';
export const FOLDER_DRAG = 'application/x-standards-folder';
export type FolderRef = {domain: string; path: string};
export const hasFiles = (transfer: DataTransfer) => Array.from(transfer.types).includes('Files');
const holds = (transfer: DataTransfer, type: string) => Array.from(transfer.types).includes(type);
const parsed = (transfer: DataTransfer, type: string): unknown => {
  try {return holds(transfer, type) ? JSON.parse(transfer.getData(type)) : null;} catch {return null;}
};
export const draggedSources = (transfer: DataTransfer): number[] => {
  const ids = parsed(transfer, SOURCE_DRAG);
  return Array.isArray(ids) ? ids.filter((id): id is number => Number.isInteger(id) && id > 0) : [];
};
export function draggedFolders(transfer: DataTransfer): FolderRef[] {
  const value = parsed(transfer, FOLDER_DRAG);
  return (Array.isArray(value) ? value : [value]).filter((item): item is FolderRef =>
    !!item && typeof item.domain === 'string' && !!item.domain && typeof item.path === 'string');
}
export const fullPath = ({domain,path}: FolderRef) => [domain,path].filter(Boolean).join('/');
export function folderAt(route: string): FolderRef {
  const [domain,...parts] = route.split('/').map(p => p.trim()).filter(Boolean);
  return {domain:domain ?? '',path:parts.join('/')};
}
export function destination(parent: FolderRef, dir: string) {
  const route = [fullPath(parent), dir].filter(Boolean).join('/');
  return folderAt(route || '일반');
}
export function inside(place: FolderRef, parent: FolderRef) {
  return place.domain === parent.domain && (!parent.path || place.path === parent.path || place.path.startsWith(parent.path + '/'));
}
const start = (type: string, value: unknown) => ({
  draggable: true,
  onDragStart(event: DragEvent) {
    event.stopPropagation();
    event.dataTransfer.setData(type, JSON.stringify(value));
    event.dataTransfer.effectAllowed = 'move';
  },
});
export const dragSources = (ids: number[]) => start(SOURCE_DRAG, ids);
export const dragFolders = (folders: FolderRef[]) => start(FOLDER_DRAG, folders);
const accepts = (transfer: DataTransfer) => hasFiles(transfer) || holds(transfer, SOURCE_DRAG) || holds(transfer, FOLDER_DRAG);

function readFile(entry: FileSystemFileEntry) {
  return new Promise<File>((resolve, reject) => entry.file(resolve, reject));
}

async function readAll(entry: FileSystemDirectoryEntry) {
  const reader = entry.createReader();
  const found: FileSystemEntry[] = [];
  for (;;) {
    const batch = await new Promise<FileSystemEntry[]>((resolve, reject) => reader.readEntries(resolve, reject));
    if (!batch.length) return found;
    found.push(...batch);
  }
}

export type Collected = {files: Dropped[]; folders: string[]; skipped: string[]; errors: string[]};

export function fromFiles(files: File[]): Collected {
  const out: Collected = {files: [], folders: [], skipped: [], errors: []};
  for (const file of files) {
    const paths = file.webkitRelativePath?.split('/').slice(0,-1) ?? [];
    if (skipped(file.name) || paths.some(skipped)) continue;
    if (ACCEPT.test(file.name)) out.files.push({file,dir:paths.join('/')});
    else out.skipped.push(file.name);
  }
  return out;
}

async function walk(entry: FileSystemEntry, dir: string, out: Collected) {
  if (skipped(entry.name)) return;
  const path = [dir,entry.name].filter(Boolean).join('/');
  try {
    if (entry.isFile) {
      if (ACCEPT.test(entry.name)) out.files.push({file: await readFile(entry as FileSystemFileEntry), dir});
      else out.skipped.push(entry.name);
    } else {
      const children = await readAll(entry as FileSystemDirectoryEntry);
      out.folders.push(path);
      for (const child of children) await walk(child, path, out);
    }
  } catch {
    out.errors.push(path + ' · 읽지 못했습니다.');
  }
}

export async function collect(transfer: DataTransfer): Promise<Collected> {
  // 브라우저는 drop 이벤트가 끝나면 항목의 파일 접근을 막는다.
  const files = Array.from(transfer.files ?? []);
  const items = Array.from(transfer.items ?? []).filter(item => item.kind === 'file');
  if (!items.length) return fromFiles(files);
  const entries = items.map((item,i) => {
    try {return item.webkitGetAsEntry?.() ?? item.getAsFile?.() ?? files[i];}
    catch {return files[i];}
  });
  const out = fromFiles([]);
  for (const entry of entries) {
    if (!entry) out.errors.push('읽지 못한 항목이 있습니다. 폴더 선택을 이용해 주세요.');
    else if ('isFile' in entry) await walk(entry, '', out);
    else {
      const single = fromFiles([entry]);
      out.files.push(...single.files);
      out.skipped.push(...single.skipped);
    }
  }
  return out;
}

/** 제외한 파일을 확장자별 개수로 줄여 적는다. */
export function skippedText(names: string[]) {
  const counts = new Map<string, number>();
  for (const name of names) {
    const extension = /\.([^./\\]+)$/.exec(name)?.[1]?.toLowerCase() ?? '확장자 없음';
    counts.set(extension, (counts.get(extension) ?? 0) + 1);
  }
  return [...counts].map(([extension, count]) => extension + ' ' + count).join(', ');
}

/** 폴더마다 끌어다 놓을 자리를 표시하고 받는다. 탐색기의 파일은 올리고, 목록의 자료와 폴더는 옮긴다. */
export function useDropZone<T>(onDrop: (target: T, transfer: DataTransfer) => void) {
  const [over, setOver] = useState<string>();
  const bind = (key: string, target: T) => ({
    onDragOver(event: DragEvent) {
      if (!accepts(event.dataTransfer)) return;
      event.preventDefault(); event.stopPropagation();
      event.dataTransfer.dropEffect = hasFiles(event.dataTransfer) ? 'copy' : 'move';
      setOver(key);
    },
    onDragLeave(event: DragEvent) {
      if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOver(now => now === key ? undefined : now);
    },
    onDrop(event: DragEvent) {
      if (!accepts(event.dataTransfer)) return;
      event.preventDefault(); event.stopPropagation();
      setOver(undefined);
      onDrop(target, event.dataTransfer);
    },
  });
  return {over, bind};
}
