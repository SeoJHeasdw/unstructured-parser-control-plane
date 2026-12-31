import { useEffect, useState } from 'react';
import { ArrowUpRight, Database, PlugZap, RefreshCw, Save } from 'lucide-react';
import { getMilvusSettings, probeMilvus, saveMilvusSettings, type MilvusSettings, type MilvusDraft } from './api/vectordb';
import { WorkspaceLink } from './WorkspaceLink';
import type { WorkspaceRoute } from './navigation';
import { errorText } from './retrieval/shared';
import './vectorTools.css';

type Props = {onNavigate: (route: WorkspaceRoute) => void; doc?: string};

export default function MilvusConnection({onNavigate, doc}: Props) {
  const [saved, setSaved] = useState<MilvusSettings>();
  const [draft, setDraft] = useState<MilvusDraft>();
  const [reload, setReload] = useState(0);
  const [busy, setBusy] = useState('');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  function fill(value: MilvusSettings) {
    const {uri, db, timeout, revision} = value;
    setSaved(value);
    setDraft({uri, db, timeout, revision, clear_token:false});
  }
  useEffect(() => {
    const ctl = new AbortController();
    setError(''); setMessage(''); setBusy('load');
    getMilvusSettings(ctl.signal).then(value => { if (!ctl.signal.aborted) fill(value); })
      .catch(e => { if (!ctl.signal.aborted) setError(errorText(e)); })
      .finally(() => { if (!ctl.signal.aborted) setBusy(''); });
    return () => ctl.abort();
  }, [reload]);
  function change(patch: Partial<MilvusDraft>) {
    setDraft({...draft!, ...patch}); setMessage(''); setError('');
  }
  async function send(action:'save'|'probe'|'env') {
    if (!draft || busy) return;
    setMessage(''); setError(''); setBusy(action);
    try {
      if (action === 'probe') {
        const check = await probeMilvus(draft);
        if (!check.ok) setError(check.error || '연결을 확인하지 못했습니다.');
        else if (!check.db_found) setError('서버에 연결했지만 지정한 데이터베이스가 목록에 없습니다.');
        else setMessage(`조회 성공 · ${check.db} · ${check.latency_ms} ms. ${check.note || '적재 권한은 따로 확인하세요.'}`);
      } else {
        fill(await saveMilvusSettings(action === 'env' ? {revision:draft.revision, use_env:true} : draft));
        setMessage(action === 'env' ? '서버 환경 설정을 적용했습니다.' : '저장했습니다. 다음 요청부터 이 연결을 사용합니다.');
      }
    } catch (e) { setError(errorText(e)); }
    finally { setBusy(''); }
  }
  return <div className="vt-settings">
    <section className="vt-panel">
      <header className="vt-head"><Database size={19}/><h2>Milvus 연결</h2>
        {saved && <span className="ui-pill">{saved.origin === 'saved' ? '화면 저장값' : '서버 환경 설정'}</span>}
        <button className="button-quiet" disabled={!!busy} onClick={()=>setReload(v=>v+1)}><RefreshCw size={14}/>다시 불러오기</button>
      </header>
      {saved && draft && <fieldset disabled={!!busy}>
        <label>서버 주소<input type="url" value={draft.uri} placeholder="http://host:19530" spellCheck={false}
          onChange={e=>change({uri:e.target.value, token:''})}/></label>
        <div className="vt-pair">
          <label>데이터베이스<input value={draft.db} placeholder="default" maxLength={255} onChange={e=>change({db:e.target.value})}/></label>
          <label>응답 대기 시간(초)<input type="number" min={3} max={3600} value={draft.timeout || ''} onChange={e=>change({timeout:Number(e.target.value)})}/></label>
        </div>
        <label>인증 토큰<input type="password" disabled={draft.clear_token} autoComplete="new-password" value={draft.token ?? ''}
          placeholder={saved.token_set && saved.uri===draft.uri ? '비워 두면 기존 토큰 유지' : '선택 사항 · 사용자:비밀번호 또는 API 키'}
          onChange={e=>change({token:e.target.value})}/></label>
        <label className="vt-check"><input type="checkbox" checked={draft.clear_token} onChange={e=>change({clear_token:e.target.checked, token:''})}/>토큰 없이 연결</label>
        <p>서버 주소를 바꾸면 기존 토큰을 사용하지 않습니다. 사내 인증서 경로는 서버 환경에서 관리합니다.</p>
        <div className="vt-actions">
          {saved.origin==='saved' && <button className="button-quiet" onClick={()=>void send('env')}>서버 환경 설정으로 복원</button>}
          <button className="button-secondary" disabled={!draft.uri.trim()} onClick={()=>void send('probe')}><PlugZap size={15}/>{busy==='probe'?'확인 중…':'연결 확인'}</button>
          <button className="button-primary" disabled={!draft.uri.trim()} onClick={()=>void send('save')}><Save size={15}/>저장</button>
        </div>
      </fieldset>}
      {busy==='load' && <p role="status">설정을 불러오는 중입니다.</p>}
      {error && <p role="alert">{error}</p>}{message && <p role="status">{message}</p>}
    </section>
    <aside>
      <h3>현재 저장 위치</h3>
      {saved && <strong>{saved.configured ? `${saved.uri} · ${saved.db}` : '콘솔 PC · 로컬 저장소'}</strong>}
      <p>연결 확인은 목록만 조회합니다. 저장하면 이 콘솔에 접속한 모든 화면에 적용됩니다. 기존 벡터는 이동하지 않습니다.</p>
      <p>청크 작업에서 임베딩을 실행할 때 로컬 또는 Milvus를 선택합니다. 컬렉션은 모델과 차원별로 나뉩니다.</p>
      <WorkspaceLink onNavigate={onNavigate} to={{page:'models',modelTab:'embed'}}>임베딩 모델 설정 <ArrowUpRight size={14}/></WorkspaceLink>
      <WorkspaceLink onNavigate={onNavigate} to={{page:'vectordb',vectorTab:'collections'}}>Milvus 컬렉션 관리 <ArrowUpRight size={14}/></WorkspaceLink>
      <WorkspaceLink onNavigate={onNavigate} to={{page:'vectordb'}}>문서별 벡터 상태 <ArrowUpRight size={14}/></WorkspaceLink>
      {doc && <WorkspaceLink onNavigate={onNavigate} to={{page:'chunks',doc}}>청크 작업으로 돌아가기 <ArrowUpRight size={14}/></WorkspaceLink>}
    </aside>
  </div>;
}
