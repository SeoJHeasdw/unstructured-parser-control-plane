import { expect, it } from 'vitest';

const styles = import.meta.glob<string>(['../ui/ui.css','../chunkWorkspace.css'], { query: '?raw', import: 'default', eager: true });

it('청크 작업의 본문, 조작, 메타데이터, 제목에는 공통 글자 크기를 쓴다',()=>{
  const css = styles['../chunkWorkspace.css'];
  const tokens = styles['../ui/ui.css'];
  expect(css).not.toMatch(/font-size\s*:\s*[\d.]+px/);
  for (const [role,size] of Object.entries({meta:'xs',control:'sm',body:'md',section:'lg',title:'xl'})) {
    expect(tokens).toContain(`--type-${role}: var(--fs-${size})`);
    if (role!=='title') expect(css).toContain(`var(--type-${role})`);
  }
});
