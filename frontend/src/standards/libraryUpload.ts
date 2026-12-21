import type { Progress } from './api';
import { destination, fullPath, skippedText } from './dropFiles';
import type { Collected, FolderRef } from './dropFiles';
import { saveFolder, upload } from './governance';

export async function uploadCollection(batch: Collected, parent: FolderRef, known: FolderRef[],
  progress: (value: Progress) => void) {
  const existing = new Set(known.map(fullPath));
  const errors = [...batch.errors];
  let created = 0, saved = 0, duplicates = 0, empty = 0;
  for (const [index,dir] of batch.folders.entries()) {
    const spot = destination(parent,dir);
    if (existing.has(fullPath(spot))) continue;
    progress({stage:'폴더 만들기 ' + (index + 1) + ' / ' + batch.folders.length});
    try {
      await saveFolder(spot.domain,spot.path,null);
      existing.add(fullPath(spot));
      created++;
    } catch (e) {errors.push(dir + ' · ' + (e as Error).message);}
  }
  for (const [index,{file,dir}] of batch.files.entries()) {
    const spot = destination(parent,dir);
    const name = [dir,file.name].filter(Boolean).join('/');
    const report = (p: Progress) => progress({...p,stage:(index+1) + ' / ' + batch.files.length + ' · ' + name + ' · ' + p.stage});
    try {
      const result = await upload(spot.domain,file,spot.path,report);
      if (result.duplicate) duplicates++; else saved++;
      empty += result.empty;
      if (result.error) errors.push(name + ' · 원본 저장 완료 · 검색·AI 미반영 · ' + result.error);
    } catch (e) {errors.push(name + ' · ' + (e as Error).message);}
  }
  const detail = (created ? ' · 폴더 ' + created + '개 만듦' : '')
    + (duplicates ? ' · 같은 파일 ' + duplicates + '건 건너뜀' : '')
    + (empty ? ' · 글자가 없는 쪽 또는 구간 ' + empty + '곳은 원본만 보관' : '')
    + (batch.skipped.length ? ' · 올릴 수 없는 형식 ' + batch.skipped.length + '개 제외(' + skippedText(batch.skipped) + ')' : '');
  return {saved,detail,errors};
}
