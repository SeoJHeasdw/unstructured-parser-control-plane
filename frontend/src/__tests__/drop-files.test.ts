import { expect, it } from 'vitest';
import { collect, skippedText } from '../standards/dropFiles';

const file = (name: string) => ({name, isFile: true, isDirectory: false, file: (ok: (f: File) => void) => ok(new File(['x'], name))});
const folder = (name: string, ...children: object[]) => {
  let given = false;
  return {name, isFile: false, isDirectory: true, createReader: () => ({readEntries: (ok: (e: object[]) => void) => {ok(given ? [] : children); given = true;}})};
};
const transfer = (...entries: object[]) => ({items: entries.map(entry => ({kind: 'file', webkitGetAsEntry: () => entry})), files: []}) as unknown as DataTransfer;

it('끌어온 폴더는 하위 경로를 유지하고 숨김·임시 파일은 조용히 빼며 지원하지 않는 형식은 따로 센다', async () => {
  const found = await collect(transfer(
    folder('정의서', file('a.pdf'), file('~$a.xlsx'), file('.hidden.txt'), file('b.exe'), folder('부록', file('c.csv')), folder('.git', file('d.txt'))),
    file('루트.md')));
  expect(found.files.map(({file: f, dir}) => dir + '|' + f.name)).toEqual(['정의서|a.pdf', '정의서/부록|c.csv', '|루트.md']);
  expect(found.folders).toEqual(['정의서', '정의서/부록']);
  expect(found.skipped).toEqual(['b.exe']);
});

it('올릴 수 없는 파일만 든 폴더와 빈 하위 폴더도 폴더 구조로는 남고, 사진·Word는 원본 보관용으로 받는다', async () => {
  const found = await collect(transfer(folder('현장', file('1.exe'), file('2.DLL'), file('사진.jpg'), file('공문.docx'), folder('빈폴더'), folder('안쪽', folder('더안쪽', file('3.exe'))))));
  expect(found.files.map(({file: f, dir}) => dir + '|' + f.name)).toEqual(['현장|사진.jpg', '현장|공문.docx']);
  expect(found.folders).toEqual(['현장', '현장/빈폴더', '현장/안쪽', '현장/안쪽/더안쪽']);
  expect(found.skipped).toEqual(['1.exe', '2.DLL', '3.exe']);
  expect(skippedText(found.skipped)).toBe('exe 2, dll 1');
});

it('폴더 항목을 못 읽는 환경에서는 파일 목록만 쓴다', async () => {
  const files = [new File(['x'], '메모.txt'), new File(['x'], '.숨김.txt'), new File(['x'], '설치.exe')];
  const found = await collect({items: [], files} as unknown as DataTransfer);
  expect(found.files.map(i => i.file.name)).toEqual(['메모.txt']);
  expect(found.skipped).toEqual(['설치.exe']);
});
