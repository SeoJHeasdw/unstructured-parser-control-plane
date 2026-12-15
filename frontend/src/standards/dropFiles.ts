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
export const draggedFolder = (transfer: DataTransfer): FolderRef | null => {
  const folder = parsed(transfer, FOLDER_DRAG) as Partial<FolderRef> | null;
  return folder && typeof folder.domain === 'string' && typeof folder.path === 'string' ? {domain: folder.domain, path: folder.path} : null;
};
const start = (type: string, value: unknown) => ({
  draggable: true,
  onDragStart(event: DragEvent) {
    event.stopPropagation();
    event.dataTransfer.setData(type, JSON.stringify(value));
    event.dataTransfer.effectAllowed = 'move';
  },
});
export const dragSources = (ids: number[]) => start(SOURCE_DRAG, ids);
export const dragFolder = (folder: FolderRef) => start(FOLDER_DRAG, folder);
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

export type Collected = {files: Dropped[]; folders: string[]; skipped: string[]};

async function walk(entry: FileSystemEntry, dir: string, out: Collected) {
  if (skipped(entry.name)) return;
  if (entry.isFile) {
    if (ACCEPT.test(entry.name)) out.files.push({file: await readFile(entry as FileSystemFileEntry), dir});
    else out.skipped.push(entry.name);
    return;
  }
  const inside = [dir, entry.name].filter(Boolean).join('/');
  out.folders.push(inside);
  for (const child of await readAll(entry as FileSystemDirectoryEntry)) await walk(child, inside, out);
}

/** 끌어다 놓은 파일·폴더에서 등록할 파일, 만들 폴더(빈 폴더 포함), 형식이 맞지 않아 뺀 파일 이름을 모은다. 드롭 이벤트 안에서 바로 불러야 한다. */
export async function collect(transfer: DataTransfer): Promise<Collected> {
  const entries = Array.from(transfer.items ?? []).flatMap(item => item.kind === 'file' ? item.webkitGetAsEntry?.() ?? [] : []);
  const out: Collected = {files: [], folders: [], skipped: []};
  if (!entries.length) {
    for (const file of Array.from(transfer.files)) {
      if (skipped(file.name)) continue;
      if (ACCEPT.test(file.name)) out.files.push({file, dir: ''});
      else out.skipped.push(file.name);
    }
    return out;
  }
  for (const entry of entries) await walk(entry, '', out);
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
