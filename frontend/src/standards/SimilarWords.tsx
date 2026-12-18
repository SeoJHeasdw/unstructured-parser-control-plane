import { useRef, useState } from 'react';
import { Modal } from '../ui';
import { json, rememberedName, rememberName, RequestError, send } from './api';
import type { Entry } from './api';
import { similarWords } from './ai';
import type { SimilarPair } from './ai';
import type { Receipt } from './governance';
import { Transfer } from './Transfer';

const BATCH = 5;

/** 유의어 후보를 다섯 단어씩 모델에 묻고, 사람이 고른 쌍을 양쪽 단어의 유의어로 더하는 수정 신청을 만든다. */
export default function SimilarWords({ words, base, close, done }: { words: Entry[]; base: string; close: () => void; done: (receipt: Receipt) => void }) {
  const [pairs, setPairs] = useState<SimilarPair[]>();
  const [skipped, setSkipped] = useState<string[]>([]);
  const [picked, setPicked] = useState<number[]>([]);
  const [progress, setProgress] = useState<{ done: number; total: number }>();
  const [stopping, setStopping] = useState(false);
  const [by, setBy] = useState(rememberedName), [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const stop = useRef(false);
  const targets = words.filter(word => word.deleted !== 'Y');
  async function run() {
    stop.current = false; setStopping(false); setError(''); setPairs([]); setPicked([]); setSkipped([]);
    const chunks = Array.from({ length: Math.ceil(targets.length / BATCH) }, (_, i) => targets.slice(i * BATCH, i * BATCH + BATCH));
    let done = 0;
    setProgress({ done, total: chunks.length });
    for (const chunk of chunks) {
      if (stop.current) break;
      try {
        const result = await similarWords(chunk.map(word => word.line));
        if (result.fingerprint !== base) { setError('단어 사전이 바뀌었습니다. 닫고 다시 여세요.'); break; }
        setPairs(prev => [...prev ?? [], ...result.pairs]);
        setSkipped(prev => [...prev, ...result.skipped]);
      } catch (e) {
        setError((e as Error).message);
        if (!(e instanceof RequestError) || e.status !== 422) break;
      }
      setProgress({ done: ++done, total: chunks.length });
    }
    setProgress(undefined);
  }
  async function submit() {
    if (!pairs) return;
    const lists = new Map<number, Set<string>>();
    const add = (line: number, current: string[], value: string) => {
      if (!lists.has(line)) lists.set(line, new Set(current));
      lists.get(line)!.add(value);
    };
    picked.forEach(index => {
      const pair = pairs[index];
      add(pair.line, pair.similar, pair.other);
      add(pair.other_line, pair.other_similar, pair.word);
    });
    setBusy(true); setError('');
    try {
      const receipt = await send<Receipt>('/api/standards/dictionary/words/proposals', json('POST', {
        mode: 'cells', base, saved_by: by.trim(), label: reason.trim() || 'AI 유의어 후보 확정',
        edits: [...lists].map(([line, values]) => ({ line, values: { similar: [...values].join(', ') } })),
      }));
      rememberName(by); done(receipt);
    } catch (e) { setError((e as Error).message); setBusy(false); }
  }
  return <Modal open size="lg" title="AI 유의어 후보" onClose={() => { if (!busy && !progress) close(); }}
    subtitle="뜻이 가까운 다른 표준 단어(예: 접수-등록, 상차-적재)를 모델이 고릅니다. 확정한 쌍만 양쪽 단어의 유의어로 더해 수정 신청합니다."
    footer={<div className="std-dialog-foot">{error && <p className="std-error" role="alert">{error}</p>}<span className="std-spacer"/>
      <button className="button-quiet" disabled={busy} onClick={close}>닫기</button>
      {pairs === undefined ? <button className="button-primary" disabled={!targets.length} onClick={run}>단어 {targets.length.toLocaleString()}개 후보 찾기</button> :
        <button className="button-primary" disabled={busy || !picked.length || !by.trim()} onClick={submit}>선택 {picked.length}쌍 유의어 수정 신청</button>}</div>}>
    <div className="gov-form">
      <p className="wide std-note">지금 목록에 보이는 단어 {targets.length.toLocaleString()}개를 {BATCH}개씩 묻습니다. 단어마다 이름·정의가 겹치는 단어 20개로 후보를 좁힌 뒤 모델이 고르므로, 정의가 빈 단어는 후보가 적습니다. 원문 인용이 없는 AI 추정이니 하나씩 확인하세요.</p>
      {pairs && (pairs.length ? <div className="wide std-table-wrap"><table className="std-table">
        <thead><tr><th>확정</th><th>단어</th><th>유의어 후보</th><th>모델이 든 이유</th></tr></thead>
        <tbody>{pairs.map((pair, index) => <tr key={pair.line + '-' + pair.other_line}>
          <td><input type="checkbox" aria-label={pair.word + '와 ' + pair.other + ' 유의어로 확정'} checked={picked.includes(index)}
            onChange={e => setPicked(prev => e.target.checked ? [...prev, index] : prev.filter(i => i !== index))}/></td>
          <td><b>{pair.word}</b></td><td><b>{pair.other}</b></td><td>{pair.reason || <span className="std-blank">—</span>}</td>
        </tr>)}</tbody></table></div> : !progress && <p className="wide std-blank">모델이 고른 유의어 후보가 없습니다.</p>)}
      {!!skipped.length && <p className="wide std-blank">정의·이름이 겹치는 단어가 없어 묻지 않은 단어 {skipped.length}개: {skipped.slice(0, 10).join(', ')}{skipped.length > 10 && ' 외'}</p>}
      {pairs && !!pairs.length && <>
        <label>요청자<input maxLength={40} value={by} onChange={e => setBy(e.target.value)}/></label>
        <label>신청 사유<input maxLength={120} value={reason} placeholder="AI 유의어 후보 확정" onChange={e => setReason(e.target.value)}/></label></>}
    </div>
    <Transfer title="유의어 후보 찾는 중" value={progress && { stage: progress.done + ' / ' + progress.total + '묶음', percent: Math.floor(progress.done * 100 / progress.total) }}
      onStop={() => { stop.current = true; setStopping(true); }} stopping={stopping}/>
  </Modal>;
}
