import { useEffect, useState } from 'react';
import JSZip from 'jszip';
import { FileText } from 'lucide-react';
import docUrl from '../../../samples/ocr-edge-cases/inputs/11_교정절차_변경추적과중첩표.docx?url';

type Revision = { type: 'ins' | 'del' | 'plain'; text: string };
async function changes(signal: AbortSignal): Promise<Revision[]> {
  const response = await fetch(docUrl, {signal});
  if (!response.ok) throw new Error();
  const zip = await JSZip.loadAsync(await response.arrayBuffer());
  const part = await zip.file('word/document.xml')?.async('string');
  if (!part) throw new Error();
  const doc = new DOMParser().parseFromString(part, 'application/xml');
  const ns = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main';
  const para = [...doc.getElementsByTagNameNS(ns, 'p')].find(p => p.getElementsByTagNameNS(ns, 'ins').length && p.getElementsByTagNameNS(ns, 'del').length);
  if (!para) throw new Error();
  return [...para.getElementsByTagNameNS(ns, '*')].filter(e => ['t', 'delText'].includes(e.localName)).map(e => {
    let parent = e.parentElement;
    while (parent && parent !== para && parent.localName !== 'ins' && parent.localName !== 'del') parent = parent.parentElement;
    return { type: parent?.localName === 'ins' ? 'ins' : parent?.localName === 'del' ? 'del' : 'plain', text: e.textContent ?? '' };
  });
}

export function WordChanges() {
  const [mode, setMode] = useState('changes');
  const [runs, setRuns] = useState<Revision[]>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    changes(controller.signal).then(data => { if (!controller.signal.aborted) setRuns(data); }).catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, []);
  return <section className="ec-lab ex-word" aria-label="교정 절차 변경 추적"><header><span><FileText size={15}/>교정 절차 <small>합성 표본 · 문단 발췌</small></span></header>
    <div className="ex-revision">{runs ? runs.map((run, index) => {
      if ((run.type === 'ins' && mode === 'old') || (run.type === 'del' && mode === 'new')) return null;
      if (mode === 'changes' && run.type === 'ins') return <ins key={index}>{run.text}</ins>;
      if (mode === 'changes' && run.type === 'del') return <del key={index}>{run.text}</del>;
      return <span key={index}>{run.text}</span>;
    }) : failed ? '표본을 불러올 수 없습니다.' : '표본을 읽는 중입니다.'}</div>
    <div className="ex-cell-picks" role="group" aria-label="변경 이력 표시">
      {[['old','변경 전'],['changes','변경 표시'],['new','최종본']].map(([id,label]) => <button type="button" key={id} aria-pressed={mode === id} onClick={() => setMode(id)}>{label}</button>)}
    </div>
  </section>;
}
