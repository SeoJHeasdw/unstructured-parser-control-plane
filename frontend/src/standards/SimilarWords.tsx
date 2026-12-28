import { useRef, useState } from 'react';
import { Modal } from '../ui';
import { json, rememberedName, rememberName, RequestError, send } from './api';
import type { Entry } from './api';
import { similarWords } from './ai';
import type { SimilarPair } from './ai';
import type { Receipt } from './governance';
import { Transfer } from './Transfer';

const BATCH = 5;
const LABEL = 'AI 유의어 추천';

/** 찾은 쌍마다 양쪽 단어의 유의어에 서로를 더하는 수정과, 승인자가 볼 사유. */
export function similarEdits(pairs: SimilarPair[]) {
  const lists = new Map<number, {similar: Set<string>; notes: string[]}>();
  const add = (line: number, current: string[], other: string, pair: SimilarPair) => {
    const found = lists.get(line) ?? {similar: new Set(current), notes: []};
    found.similar.add(other);
    found.notes.push([LABEL, pair.word + ' ↔ ' + pair.other, pair.reason].filter(Boolean).join(' · '));
    lists.set(line, found);
  };
  for (const pair of pairs) {
    add(pair.line, pair.similar, pair.other, pair);
    add(pair.other_line, pair.other_similar, pair.word, pair);
  }
  return {
    edits: [...lists].map(([line, {similar}]) => ({line, values: {similar: [...similar].join(', ')}})),
    reasons: Object.fromEntries([...lists].map(([line, {notes}]) => [line, notes.join('\n').slice(0, 1000)])),
  };
}

/** 단어와 정의를 모델에 다섯 개씩 물어 유의어를 찾고, 찾은 관계를 모두 승인 대기로 올린다. 확정은 관리자가 한다. */
export default function SimilarWords({ words, base, close, done }: { words: Entry[]; base: string; close: () => void; done: (receipt: Receipt) => void }) {
  const [pairs, setPairs] = useState<SimilarPair[]>();
  const [skipped, setSkipped] = useState<string[]>([]);
  const [progress, setProgress] = useState<{ done: number; total: number }>();
  const [stopping, setStopping] = useState(false);
  const [by, setBy] = useState(rememberedName);
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const stop = useRef(false);
  const targets = words.filter(word => word.deleted !== 'Y');
  async function run() {
    stop.current = false; setStopping(false); setError(''); setPairs([]); setSkipped([]);
    const chunks = Array.from({ length: Math.ceil(targets.length / BATCH) }, (_, i) => targets.slice(i * BATCH, i * BATCH + BATCH));
    const found: SimilarPair[] = [];
    let done = 0, whole = true;
    setProgress({ done, total: chunks.length });
    for (const chunk of chunks) {
      if (stop.current) { whole = false; break; }
      try {
        const result = await similarWords(chunk.map(word => word.line));
        if (result.fingerprint !== base) { setError('단어 사전이 바뀌었습니다. 닫고 다시 여세요.'); whole = false; break; }
        const known = new Set(found.map(pair => [pair.line, pair.other_line].sort().join()));
        found.push(...result.pairs.filter(pair => !known.has([pair.line, pair.other_line].sort().join())));
        setPairs([...found]);
        setSkipped(prev => [...prev, ...result.skipped]);
      } catch (e) {
        setError((e as Error).message); whole = false;
        if (!(e instanceof RequestError) || e.status !== 422) break;
      }
      setProgress({ done: ++done, total: chunks.length });
    }
    setProgress(undefined);
    if (whole && !stop.current && found.length) await submit(found);
  }
  async function submit(found: SimilarPair[]) {
    setBusy(true); setError('');
    try {
      const receipt = await send<Receipt>('/api/standards/dictionary/words/proposals',
        json('POST', {mode: 'cells', base, saved_by: by.trim(), label: LABEL, ...similarEdits(found)}));
      rememberName(by); done(receipt);
    } catch (e) { setError((e as Error).message); setBusy(false); }
  }
  const idle = !busy && !progress;
  return <Modal open size="lg" title="AI 유의어 추천" onClose={() => { if (idle) close(); }}
    subtitle="뜻이 비슷한 다른 표준 단어(예: 접수-등록, 상차-적재)를 단어와 정의로 찾습니다. 찾은 관계는 유의어 열에 승인 대기로 올리고 관리자가 확정합니다."
    footer={<div className="std-dialog-foot">{error && <p className="std-error" role="alert">{error}</p>}<span className="std-spacer"/>
      <button className="button-quiet" disabled={!idle} onClick={close}>닫기</button>
      {pairs?.length ? <button className="button-primary" disabled={!idle || !by.trim()} onClick={() => submit(pairs)}>{busy ? '승인 요청 중…' : '찾은 ' + pairs.length + '쌍 승인 요청'}</button> :
        <button className="button-primary" disabled={!idle || !targets.length || !by.trim()} onClick={run}>단어 {targets.length.toLocaleString()}개에서 추천받기</button>}</div>}>
    <div className="gov-form">
      <p className="wide std-note">지금 목록에 보이는 단어 {targets.length.toLocaleString()}개를 {BATCH}개씩 묻습니다. 이름·정의가 겹치는 단어 20개 안에서 고르므로 정의가 빈 단어는 추천이 적습니다. 승인 대기 중이거나 반려된 관계는 다시 추천하지 않습니다.</p>
      <label>요청자<input maxLength={40} value={by} disabled={!idle} onChange={e => setBy(e.target.value)}/></label>
      {pairs && (pairs.length ? <div className="wide std-table-wrap"><table className="std-table">
        <thead><tr><th>단어</th><th>추천한 유의어</th><th>모델이 든 이유</th></tr></thead>
        <tbody>{pairs.map(pair => <tr key={pair.line + '-' + pair.other_line}>
          <td><b>{pair.word}</b></td><td><b>{pair.other}</b></td><td>{pair.reason || <span className="std-blank">—</span>}</td>
        </tr>)}</tbody></table></div> : !progress && !error && <p className="wide std-blank">추천할 유의어가 없습니다.</p>)}
      {!!skipped.length && <p className="wide std-blank">정의·이름이 겹치는 단어가 없어 묻지 않은 단어 {skipped.length}개: {skipped.slice(0, 10).join(', ')}{skipped.length > 10 && ' 외'}</p>}
    </div>
    <Transfer title="유의어 찾는 중" value={progress && { stage: progress.done + ' / ' + progress.total + '묶음', percent: Math.floor(progress.done * 100 / progress.total) }}
      onStop={() => { stop.current = true; setStopping(true); }} stopping={stopping}/>
  </Modal>;
}
