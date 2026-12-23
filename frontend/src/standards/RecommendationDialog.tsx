import { useEffect, useState } from 'react';
import { LoadBar, Modal } from '../ui';
import { RequestError } from './api';
import { ModelPicker } from './AgentPanel';
import { useModels } from './ai';
import { ContextFields } from './ContextDialog';
import * as api from './recommendations';
import type { useSources } from './useSources';

function Counts({data}:{data:api.Summary}) {
  return <>
    <dl className="bulk-counts">
      {([['범위', data.matched], ['직접 제외', data.excluded], ['잠김', data.locked],
        ['기존 매핑 유지', data.retained], ['추천 대상', data.target]] as const).map(([label,n])=>
        <div key={label}><dt>{label}</dt><dd>{n.toLocaleString()}행</dd></div>)}
    </dl>
    <p className="std-note">검색어 일치 {data.with_evidence.toLocaleString()}행 · 일치 구간 없음 {data.without_evidence.toLocaleString()}행
      {' · '}{data.groups.toLocaleString()}묶음 (테이블별 최대 {data.group_size}행) · 예상 모델 요청 {data.estimate.logical_calls_before_retries.toLocaleString()}회</p>
    <p className="std-note">단어·용어 사전을 조회하고 각 행의 추천과 검토를 한 번에 요청합니다. 재시도와 추가 질문은 제외합니다.</p>
    {!!(data.failed_documents || data.empty_documents) && <p className="std-note is-warn">
      자료 추출 실패 {data.failed_documents}개 · 검색할 글 없음 {data.empty_documents}개</p>}
  </>;
}

type Props = {
  design:number; scope:api.Scope; catalog:ReturnType<typeof useSources>; stale:boolean;
  close:()=>void; saved:(job:api.Job)=>void;
};

export function RecommendationDialog({design,scope,catalog,stale,close,saved}:Props) {
  const models=useModels(true);
  const [input,setInput] = useState<api.Input>({...scope,prompt:'',include_linked:false,compact:true});
  const [preview,setPreview] = useState<api.Preview>();
  const [links,setLinks] = useState<api.Preview['linked_documents']>([]);
  const [error,setError] = useState('');
  const [busy,setBusy] = useState<'preview'|'saving'>();
  const [author,setAuthor] = useState('');
  const [key,setKey] = useState('');
  const [check,setCheck] = useState<api.Input>(input);
  const {reload} = catalog;
  useEffect(()=>{
    let live=true;
    setBusy('preview'); setError('');
    api.preview(design,check).then(result=>{
      if(!live) return;
      setPreview(result); setLinks(result.linked_documents);
      setInput({...check,documents:result.requires_document_choice ? undefined : result.documents});
      setKey(crypto.getRandomValues(new Uint32Array(4)).join('-'));
    }).catch(e=>{
      if(!live) return;
      setError(e.message);
      if(e instanceof RequestError && e.status===409) reload();
    }).finally(()=>{if(live)setBusy(undefined);});
    return ()=>{live=false;};
  },[design,check,reload]);

  function change(patch:Partial<api.Input>) {
    setInput({...input,...patch});
    setPreview(undefined); setError('');
  }
  async function save() {
    if(!preview || !key || busy || stale || preview.requires_document_choice) return;
    setBusy('saving'); setError('');
    try { saved(await api.create(design,input,preview.scope_digest,key,author.trim())); }
    catch(e) {
      setError((e as Error).message);
      if(e instanceof RequestError && e.status===409) {setPreview(undefined); catalog.reload();}
      setBusy(undefined);
    }
  }
  const problem = stale ? '원천 목록이 바뀌었습니다. 창을 닫고 최신 목록을 불러오세요.' : error || catalog.error;
  return <Modal open size="lg" title="대량 용어 추천 준비" onClose={()=>{if(busy!=='saving')close();}}
    subtitle="초안에 대상과 맥락을 고정합니다. 모델 실행과 승인 신청은 이 단계에 포함되지 않습니다."
    footer={<div className="std-dialog-foot">
      {problem && <p className="std-error" role="alert">{problem}</p>}
      <span>문서 {input.documents?.length ?? 0} / 60개</span><span className="std-spacer"/>
      <button className="button-quiet" disabled={busy==='saving'} onClick={close}>취소</button>
      {preview ? <button className="button-primary" disabled={!!busy || stale || !preview.target || !!catalog.error || preview.requires_document_choice} onClick={save}>
        {busy==='saving'?'저장 중…':preview.target.toLocaleString()+'행 초안 저장'}</button> :
        <button className="button-primary" disabled={!!busy || stale} onClick={()=>setCheck({...input})}>
          {busy==='preview'?'계산 중…':'대상 다시 계산'}</button>}
    </div>}>
    <fieldset className="bulk-fields" disabled={!!busy}>
      {preview ? <Counts data={preview}/> : busy ? <LoadBar label="대상과 자료를 확인하는 중…"/> : <p role="status">변경한 조건으로 대상을 다시 계산하세요.</p>}
      <label className="std-check"><input type="checkbox" checked={input.include_linked}
        onChange={e=>change({include_linked:e.target.checked})}/>이미 매핑된 행도 재검토{preview && ' · '+preview.linked+'행'}</label>
      {links.length>60 && input.documents===undefined && <p className="std-note is-warn">
        연결 문서가 {links.length}개여서 자동 선택하지 않았습니다. 사용할 문서를 60개 이내로 골라 주세요.{' '}
        <button className="text-button" onClick={()=>change({documents:[]})}>문서 없이 진행</button></p>}
      {input.documents?.length===0 && <p className="std-note is-warn">업무 자료 없이 사전 일치와 원천 정보 기반 추정만 확인합니다.</p>}
      {!!models.connections?.length && <div className="bulk-model"><strong>실행 모델 · 초안에 고정</strong>
        <ModelPicker models={models} choice={input} change={change}/></div>}
      <div className="gov-form"><label>작업 작성자 (선택)<input maxLength={40} value={author} onChange={e=>setAuthor(e.target.value)}/></label></div>
      <ContextFields catalog={catalog} links={links} picked={input.documents ?? []} setPicked={documents=>change({documents})}
        setError={setError}/>
      <div className="gov-form"><label className="wide">대량 작업에 고정할 지시 (선택)
        <textarea rows={2} maxLength={2000} value={input.prompt} onChange={e=>change({prompt:e.target.value})}/></label></div>
    </fieldset>
  </Modal>;
}
