import { useState } from 'react';
import './evidence.css';
import { ChevronRight, Code2, Download, Files } from 'lucide-react';
import excerpts, { sampleUrls } from 'virtual:edge-case-tests';
import type { EdgeCase } from '../api/live';
import { Marked } from './shared';
import gold from '../../../samples/qc-gold/edge-cases.jsonl?raw';
import batch from '../../../samples/qc-gold/B1/facts.jsonl?raw';

type Fact = { file: string; id: string; check: 'cell' | 'has' | 'lacks' | 'row' | 'order' | 'count';
  text?: string; texts?: string[]; n?: number; sheet?: string; page?: number; cell?: string; note?: string; human?: boolean };
const facts = [gold, batch].flatMap(raw => raw.trim().split(/\r?\n/).map(line => JSON.parse(line) as Fact));
const checkLabel = { cell: '셀 값', has: '포함', lacks: '제외', row: '같은 행', order: '순서 유지', count: '횟수' };

function Sample({ path, find }: { path: string; find: RegExp | null }) {
  const list = facts.filter(fact => fact.file === path);
  const url = sampleUrls[path];
  const name = path.split('/').pop();
  return <section className="ex-file">
    <div><Files aria-hidden="true" size={16}/><strong>{name}</strong>{url && <a href={url} download={name} aria-label={name + ' 내려받기'}><Download size={15}/>내려받기</a>}</div>
    <code><Marked text={path} find={find}/></code>
    {list.length > 0 && <details><summary>표본의 판정 기준 {list.length}개 <ChevronRight size={14}/></summary>
      <ul>{list.map(fact => <li key={fact.id}><b>{checkLabel[fact.check]}{fact.check === 'count' && ' ' + fact.n + '회'}</b>
        <span>{fact.text ?? fact.texts?.join(' · ')}<small>{[fact.sheet, fact.cell, fact.page && fact.page + '쪽', fact.human && '사람 확인', fact.note].filter(Boolean).join(' · ')}</small></span></li>)}</ul>
    </details>}
  </section>;
}

export default function Evidence({ item, find }: { item: EdgeCase; find: RegExp | null }) {
  const [opened, setOpened] = useState<string>();
  return <div className="ex-evidence">
    <h3>근거 시험 <small>{item.tests.length}</small></h3>
    {item.tests.map(ref => {
      const [file, name] = ref.split('::');
      const excerpt = excerpts[ref];
      return <div className="ex-test" key={ref}>
        <button type="button" aria-expanded={opened === ref} onClick={() => setOpened(opened === ref ? undefined : ref)}>
          <Code2 size={17}/><span><small>tests/<Marked text={file} find={find}/>{excerpt && ' · L' + excerpt.line}</small>
            <code><Marked text={name} find={find}/></code></span><ChevronRight size={16}/></button>
        {opened === ref && (excerpt ? <pre tabIndex={0} aria-label={name + ' 시험 코드'}><code>{excerpt.source}</code></pre>
          : <p>이 빌드에서 시험 본문을 찾을 수 없습니다.</p>)}
      </div>;
    })}
    {item.samples.length > 0 && <><h3>합성 표본 <small>{item.samples.length}</small></h3>
      {item.samples.map(path => <Sample key={path} path={path} find={find}/>)}</>}
  </div>;
}
