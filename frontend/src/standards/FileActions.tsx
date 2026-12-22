import { useState } from 'react';
import { Trash2 } from 'lucide-react';
import { Modal } from '../ui';
import type { Source } from './governance';
import type { FolderRef } from './dropFiles';

export const placeText = (place: FolderRef) => [place.domain, place.path].filter(Boolean).join(' / ');
const key = (place: FolderRef) => place.domain + '\n' + place.path;

export function PlaceDialog({title, subtitle, places, here, action, pick, close}: {
  title: string; subtitle: string; places: FolderRef[]; here?: FolderRef; action: string;
  pick: (place: FolderRef) => Promise<void>; close: () => void;
}) {
  const open = places.filter(place => !here || key(place) !== key(here));
  const [target, setTarget] = useState(open[0] ? key(open[0]) : '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function run() {
    const [domain, path] = target.split('\n');
    setBusy(true); setError('');
    try {await pick({domain, path});} catch (e) {setError((e as Error).message); setBusy(false);}
  }
  return <Modal open size="sm" submitOnEnter title={title} subtitle={subtitle} onClose={() => !busy && close()}
    footer={<div className="std-dialog-foot"><span className="std-spacer"/>
      <button className="button-quiet" disabled={busy} onClick={close}>취소</button>
      <button className="button-primary" disabled={busy || !target} onClick={run}>{action}</button></div>}>
    <fieldset className="gov-form" disabled={busy}>
      <label className="wide"><span>대상 폴더</span>
        <select className="ui-select" value={target} onChange={event => setTarget(event.target.value)}>
          {open.map(place => <option key={key(place)} value={key(place)}>{placeText(place) || '업무자료 (최상위)'}</option>)}
        </select></label>
      <p className="wide">문서 연결과 고정한 근거는 옮겨도 그대로입니다. 끌어다 놓거나 잘라내기·붙여넣기(Ctrl+X, Ctrl+V)로도 옮길 수 있습니다.</p>
      {error && <p className="std-error wide" role="alert">{error}</p>}
    </fieldset>
  </Modal>;
}

export function RenameDialog({title, subtitle, initial, save, close}: {
  title: string; subtitle: string; initial: string; save: (name: string) => Promise<void>; close: () => void;
}) {
  const [name, setName] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const clean = name.trim();
  const bad = /[\\/]/.test(clean);
  async function run() {
    setBusy(true); setError('');
    try {await save(clean);} catch (e) {setError((e as Error).message); setBusy(false);}
  }
  return <Modal open size="sm" submitOnEnter title={title} subtitle={subtitle} onClose={() => !busy && close()}
    footer={<div className="std-dialog-foot"><span className="std-spacer"/>
      <button className="button-quiet" disabled={busy} onClick={close}>취소</button>
      <button className="button-primary" disabled={busy || !clean || bad || clean === initial} onClick={run}>이름 바꾸기</button></div>}>
    <fieldset className="gov-form" disabled={busy}>
      <label className="wide"><span>새 이름</span><input autoFocus value={name} maxLength={100} onChange={event => setName(event.target.value)}/></label>
      {bad && <p className="wide std-error" role="alert">이름에는 / 와 \ 를 쓸 수 없습니다. 다른 폴더로 옮기려면 ‘다른 폴더로 옮기기’를 쓰세요.</p>}
      {error && <p className="std-error wide" role="alert">{error}</p>}
    </fieldset>
  </Modal>;
}

export function DeleteDialog({files, confirm, close}: {files: Source[]; confirm: () => Promise<void>; close: () => void}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const links = files.reduce((sum, file) => sum + file.links, 0);
  async function run() {
    setBusy(true); setError('');
    try {await confirm();} catch (e) {setError((e as Error).message); setBusy(false);}
  }
  return <Modal open size="sm" title={files.length > 1 ? '파일 ' + files.length + '개 지우기' : '파일 지우기'}
    subtitle={files.length > 1 ? files.slice(0, 3).map(file => file.title).join(', ') + (files.length > 3 ? ' 외 ' + (files.length - 3) + '개' : '')
      : [files[0].domain, files[0].folder, files[0].title].filter(Boolean).join(' / ')} onClose={() => !busy && close()}
    footer={<div className="std-dialog-foot"><span className="std-spacer"/>
      <button className="button-quiet" disabled={busy} onClick={close}>취소</button>
      <button className="button-primary gov-danger" disabled={busy} onClick={run}><Trash2 size={15}/>{busy ? '지우는 중…' : '지우기'}</button></div>}>
    <div className="gov-form">
      <p className="wide std-note is-warn" role="alert">기준 폴더의 원본 파일과 검색 색인이 지워지고 되돌릴 수 없습니다.
        {!!links && ' 맺어 둔 문서 연결 ' + links + '건도 함께 지워집니다.'} 이 파일을 근거로 고정한 용어 표시도 사라집니다.</p>
      {error && <p className="std-error wide" role="alert">{error}</p>}
    </div>
  </Modal>;
}

export function FolderTrashDialog({folder,count,confirm,close}: {
  folder:FolderRef; count:number; confirm:()=>Promise<void>; close:()=>void;
}) {
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  async function run() {
    setBusy(true);
    try {await confirm();} catch (e) {setError((e as Error).message);setBusy(false);}
  }
  return <Modal open size="sm" title="폴더 삭제" subtitle={placeText(folder)} onClose={() => !busy && close()}
    footer={<div className="std-dialog-foot"><span className="std-spacer"/>
      <button className="button-quiet" disabled={busy} onClick={close}>취소</button>
      <button className="button-primary gov-danger" disabled={busy} onClick={run}><Trash2 size={15}/>휴지통으로 이동</button></div>}>
    <div className="gov-form">
      <p className="wide">하위 폴더와 파일 {count}개, 설명을 서버의 업무자료/.휴지통으로 옮깁니다. 모든 팀원의 목록에서 사라집니다.</p>
      {!!count && <p className="wide std-note is-warn">문서 연결과 고정한 근거는 삭제됩니다. 원본을 다시 가져와도 연결은 복원되지 않습니다.</p>}
      {error && <p className="std-error wide" role="alert">{error}</p>}
    </div>
  </Modal>;
}
