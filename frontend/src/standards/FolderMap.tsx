import { useState } from 'react';
import { FileSpreadsheet, FileText, Folder, FolderPlus, Trash2 } from 'lucide-react';
import { Modal } from '../ui';
import { removeFolder, saveFolder } from './governance';
import type { FolderNote, Source } from './governance';

export type MapRow = {path: string; name: string; depth: number; note: string; count: number};

function byPath(a: string, b: string) {
  const x = a ? a.split('/') : [], y = b ? b.split('/') : [];
  for (let i = 0; i < Math.min(x.length, y.length); i++) {
    const order = x[i].localeCompare(y[i], 'ko');
    if (order) return order;
  }
  return x.length - y.length;
}

export function mapRows(domain: string, sources: Source[], folders: FolderNote[]): MapRow[] {
  const rows = new Map<string, MapRow>();
  function ensure(path: string) {
    const parts = path ? path.split('/') : [];
    for (let i = 0; i <= parts.length; i++) {
      const key = parts.slice(0, i).join('/');
      if (!rows.has(key)) rows.set(key, {path:key, name:i ? parts[i-1] : domain, depth:i, note:'', count:0});
    }
    return rows.get(path)!;
  }
  ensure('');
  for (const f of folders) if (f.domain === domain) ensure(f.path).note = f.note;
  for (const s of sources) if (s.domain === domain) {
    ensure(s.folder);
    const parts = s.folder ? s.folder.split('/') : [];
    for (let i = 0; i <= parts.length; i++) rows.get(parts.slice(0, i).join('/'))!.count++;
  }
  return [...rows.values()].sort((a, b) => byPath(a.path, b.path));
}

const EXAMPLE_DOMAIN = '설비관리';
const EXAMPLE: {path: string; note: string; hint: string; sheet?: boolean}[] = [
  {path:'설계/원천', note:'원천 테이블·컬럼 목록과 표본 값. 컬럼명이 처음 나오는 곳', hint:'4_원천컬럼.xlsx', sheet:true},
  {path:'정의서', note:'확정된 업무 정의서·규정. 가장 믿을 만한 설명', hint:'PDF · 추출한 TXT'},
  {path:'인터뷰', note:'담당자 구두 설명. 확정 전이라 정의서와 다르면 확인', hint:'5_업무메모.txt · 직접 적은 메모'},
  {path:'코드', note:'코드값의 뜻(A=사용, I=미사용 같은 표)', hint:'Excel · CSV', sheet:true},
];
const EXAMPLE_NOTES: [string, string][] = [['', '생산 설비의 자산 등록과 정비 작업'], ['설계', '시스템 설계 산출물'], ...EXAMPLE.map(e => [e.path, e.note] as [string, string])];

export function FolderGuide({initial, create, done}: {initial: string; create: () => void; done: (domain: string, message: string) => void}) {
  const [domain, setDomain] = useState(initial || EXAMPLE_DOMAIN);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function build() {
    setBusy(true); setError('');
    try {
      for (const [path, note] of EXAMPLE_NOTES) await saveFolder(domain.trim(), path, note);
      done(domain.trim(), domain.trim() + '에 예시 구성의 폴더 ' + (EXAMPLE_NOTES.length - 1) + '개를 만들었습니다.');
    } catch (e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  return <section className="lib-guide" aria-label="폴더 구성 예시">
    <div className="lib-guide-head"><strong>폴더 구성 예시</strong><span>자료의 성격별로 폴더를 나누고 설명을 한 줄 적어 두세요. AI가 근거를 읽을 때 그 설명을 함께 봅니다.</span></div>
    <div className="fi-list">
      <div className="fi-head fi-grid"><span>폴더</span><span>넣을 자료</span><span>설명</span></div>
      {EXAMPLE.map(item => <div key={item.path} className="fi-folder fi-grid is-example">
        <span className="fi-name"><Folder size={16} aria-hidden="true"/><b>{EXAMPLE_DOMAIN} / {item.path.split('/').join(' / ')}</b></span>
        <span className="fi-size lib-hint">{item.sheet ? <FileSpreadsheet size={13} aria-hidden="true"/> : <FileText size={13} aria-hidden="true"/>}{item.hint}</span>
        <span className="lib-desc">{item.note}</span>
      </div>)}
    </div>
    <div className="lib-guide-foot">
      <label className="fi-search lib-area"><span>업무 영역</span><input aria-label="업무 영역" value={domain} maxLength={80} disabled={busy} onChange={e => setDomain(e.target.value)}/></label>
      <button type="button" className="fi-primary" disabled={busy || !domain.trim()} onClick={build}><FolderPlus size={15} aria-hidden="true"/>{busy ? '만드는 중…' : '이 구성으로 폴더 만들기'}</button>
      <button type="button" className="button-secondary lib-btn" disabled={busy} onClick={create}>직접 만들기</button>
    </div>
    {error && <p className="std-error" role="alert">{error}</p>}
  </section>;
}

export type FolderEdit = {domain: string; path: string; note: string; count: number; create?: boolean};

export function FolderEditor({edit, close, done}: {edit: FolderEdit; close: () => void; done: (domain: string, path: string, message: string, removed?: boolean) => void}) {
  const area = !edit.domain;
  const [confirm,setConfirm] = useState(false);
  const [name, setName] = useState('');
  const [note, setNote] = useState(edit.create ? '' : edit.note);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const domain = area ? name.trim() : edit.domain;
  const target = edit.create && !area ? [edit.path, name.trim()].filter(Boolean).join('/') : edit.path;
  const where = [edit.domain, edit.path].filter(Boolean).join(' / ');
  async function run(action: 'save' | 'remove') {
    setBusy(true); setError('');
    try {
      if (action === 'save') {
        const saved = await saveFolder(domain, target, note);
        done(saved.domain, saved.path, (saved.path || saved.domain) + (edit.create ? ' 폴더를 만들었습니다.' : ' 설명을 저장했습니다.'));
      } else {
        await removeFolder(edit.domain, edit.path);
        done(edit.domain, edit.path, (edit.path || edit.domain) + ' 폴더를 지웠습니다.', true);
      }
    } catch (e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  const title = edit.create ? (area ? '새 업무 영역' : '새 폴더') : edit.path ? '폴더 설명' : '업무 영역 설명';
  return <Modal open size="sm" submitOnEnter title={title} subtitle={edit.create ? (area ? '기준 폴더의 업무자료 아래에 만듭니다.' : '위치: ' + where) : where}
    onClose={() => !busy && close()}
    footer={<div className="std-dialog-foot">
      {!edit.create && !edit.count && <button className="button-quiet" disabled={busy} onClick={() => confirm ? run('remove') : setConfirm(true)}><Trash2 size={15}/>{confirm ? '삭제 확인' : '빈 폴더 지우기'}</button>}
      <span className="std-spacer"/>
      <button className="button-quiet" disabled={busy} onClick={close}>닫기</button>
      <button className="button-primary" disabled={busy || !domain || (edit.create && !name.trim())} onClick={() => run('save')}>{edit.create ? '만들기' : '저장'}</button></div>}>
    <fieldset className="gov-form" disabled={busy}>
      {confirm && <p className="wide std-note is-warn" role="alert">‘{where}’ 폴더와 설명이 지워집니다. 유지하려면 닫기를 누르세요.</p>}
      {edit.create && <label className="wide"><span>{area ? '업무 영역 이름' : '폴더 이름'}</span><input required value={name} maxLength={area ? 80 : 100}
        placeholder={area ? '예: 설비관리' : '예: 정의서'} onChange={e => setName(e.target.value)}/></label>}
      <label className="wide">설명 · 이 폴더에 넣을 자료와 그 성격<textarea rows={3} value={note} maxLength={300}
        placeholder="예: 담당자 구두 설명. 확정 전이라 정의서와 다르면 확인" onChange={e => setNote(e.target.value)}/></label>
      <p className="wide">폴더 안의 .설명.txt에 저장합니다. AI가 이 폴더의 글을 근거로 받을 때 경로와 이 설명을 함께 받습니다.{!edit.create && !!edit.count && ' 파일이 든 폴더는 지울 수 없습니다.'}</p>
      {error && <p className="std-error wide" role="alert">{error}</p>}
    </fieldset>
  </Modal>;
}
