import { useEffect, useRef, useState } from 'react';
import { ChevronRight, CircleAlert, FolderInput, Paperclip } from 'lucide-react';
import { getContained } from './api/live';
import type { Contained, ContainedFile, LiveDoc, LiveStatus } from './api/live';
import { QcStateBadge } from './compare/QcGate';
import { WorkspaceLink } from './WorkspaceLink';
import { displaySize } from './documentMetrics';
import type { WorkspaceRoute } from './navigation';
import './containedFiles.css';

const CHECK_MS = 2000;
const statusText: Record<LiveStatus, string> = { uploaded: '실행 전', processing: '파싱 중 / 대기', completed: '읽음', failed: '실패', unsupported: '지원 안 됨' };
const working = (file: ContainedFile) => file.document?.status === 'processing';

/** 메일의 첨부·ZIP 속 파일과, 이 문서가 든 메일·ZIP. 안에 든 파일의 처리가 끝날 때까지 다시 묻는다.
 * onSettled: 안에 든 파일의 상태가 바뀌어 이 문서의 판정이 달라졌을 수 있을 때. */
export function useContained(doc: LiveDoc, onSettled: () => void) {
  const [found, setFound] = useState<{ id: string; data: Contained }>();
  const unread = useRef<number>(undefined);
  const settled = useRef(onSettled);
  settled.current = onSettled;
  useEffect(() => { unread.current = undefined; }, [doc.id, doc.updated_at]);
  useEffect(() => {
    const controller = new AbortController();
    let timer = 0, delay = CHECK_MS;
    async function check() {
      try {
        const data = await getContained(doc.id, controller.signal);
        if (controller.signal.aborted) return;
        setFound({ id: doc.id, data });
        if (unread.current !== undefined && unread.current !== data.unread) settled.current();
        unread.current = data.unread;
        delay = CHECK_MS;
        if (data.working) timer = window.setTimeout(check, delay);
      } catch {
        if (controller.signal.aborted) return;
        timer = window.setTimeout(check, delay);
        delay = Math.min(delay * 2, 30000);
      }
    }
    void check();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [doc.id, doc.updated_at]);
  return found?.id === doc.id ? found.data : undefined;
}

export function InsideOf({ data, onNavigate }: { data?: Contained; onNavigate?: (route: WorkspaceRoute) => void }) {
  if (!data?.inside.length || !onNavigate) return null;
  const [first, ...others] = data.inside;
  return <p className="cf-inside"><FolderInput size={15} aria-hidden="true"/>
    <span>{first.format === 'ZIP' ? 'ZIP에서 꺼낸 파일' : '메일에 붙은 첨부'} ·{' '}
      <WorkspaceLink to={{ page: 'live', doc: first.id }} onNavigate={onNavigate}>D{first.seq} {first.name}</WorkspaceLink>
      {others.length > 0 && <details><summary>같은 파일이 든 문서 {others.length}개 더</summary><ul>{others.map(parent => <li key={parent.id}>
        <WorkspaceLink to={{ page: 'live', doc: parent.id }} onNavigate={onNavigate}>D{parent.seq} {parent.name}</WorkspaceLink></li>)}</ul></details>}
    </span></p>;
}

function State({ file }: { file: ContainedFile }) {
  if (file.unread) return <span className={`ui-pill ${working(file) ? '' : 'is-warn'}`}>{working(file) ? statusText.processing : '읽지 않음'}</span>;
  if (!file.document) return <span className="ui-pill">읽을 것 없음</span>;
  if (file.unread_inside) return <span className="ui-pill is-warn">안쪽 {file.unread_inside}개 읽지 않음</span>;
  const qc = file.document.qc;
  return qc?.state ? <QcStateBadge state={qc.state} unresolved={qc.unresolved} label={qc.label} previous={qc.previous} wrong={qc.wrong}/>
    : <span className="ui-pill is-ok">{file.document.status === 'failed' ? '글자 없음' : statusText[file.document.status]}</span>;
}

export function ContainedFiles({ doc, data, onNavigate }: { doc: LiveDoc; data?: Contained; onNavigate?: (route: WorkspaceRoute) => void }) {
  if (!data?.files.length) return null;
  const zip = doc.format.toUpperCase() === 'ZIP';
  return <section className="cf-root" aria-label={zip ? 'ZIP 속 파일' : '메일 첨부'}>
    <header><Paperclip size={16} aria-hidden="true"/><h2>{zip ? 'ZIP 속 파일' : '메일 첨부'} {data.files.length.toLocaleString('ko-KR')}개</h2>
      <small>파일마다 별도 문서로 읽습니다</small></header>
    {data.unread > 0 && <p className="cf-unread" role="status"><CircleAlert size={15} aria-hidden="true"/>{data.working === data.unread ? `안에 든 파일 ${data.working.toLocaleString('ko-KR')}개를 파싱하고 있습니다.` : `읽지 않은 파일이 ${data.unread.toLocaleString('ko-KR')}개 있어`}{data.working === data.unread ? ' 파싱이 끝나면 판정합니다.' : ' 이 문서를 ‘의심점 없음’으로 두지 않습니다.'}</p>}
    <ul>{data.files.map((file, index) => {
      const body = <><span className="cf-name"><strong>{file.document?.seq ? <span className="lw-seq">D{file.document.seq}</span> : null} {file.name}</strong>
        <small>{[file.reason, file.size_bytes ? displaySize(file.size_bytes) : '', file.address && file.address !== file.name ? file.address : ''].filter(Boolean).join(' · ')}</small></span><State file={file}/></>;
      return <li key={index}>{file.document && onNavigate
        ? <WorkspaceLink className="cf-row" to={{ page: 'live', doc: file.document.id }} onNavigate={onNavigate}>{body}<ChevronRight size={16} aria-hidden="true"/></WorkspaceLink>
        : <div className="cf-row">{body}</div>}</li>;
    })}</ul>
  </section>;
}
