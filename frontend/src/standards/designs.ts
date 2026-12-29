import { json, send, standardsUrl } from './api';
import type { Shape, PasteRequest } from './api';
import type { Column, Receipt, SourceTarget } from './governance';
import type { Choices } from './columnFilters';

export const states = {missing:'입력 필요', ready:'사전으로 채움', ai:'AI 초안', reviewed:'검토 완료', linked:'이미 매핑됨', pending:'승인 대기', rejected:'반려', approved:'승인 완료', deleted:'삭제'};
/** 상태 칩에 띄우는 한 줄 뜻. 자세한 것은 표준 규칙 화면의 '원천 매핑 상태'. */
export const stateHelp: Record<keyof typeof states, string> = {
  missing: '용어·영문 약어·원천 테이블 중 빈 칸이 있습니다. 용어가 비었으면 용어 등록 신청으로 넘깁니다.',
  ready: '컬럼명·기존 한글명을 단어 사전으로 풀어 채웠습니다. 신청 전에 목록에서 검토합니다.',
  ai: '예전 AI 초안이 붙어 있습니다. 적용하거나 기존 값을 유지합니다.',
  reviewed: '사람이 고치거나 골라 확인했습니다. 신청할 수 있습니다.',
  linked: '승인된 용어의 원천 매핑에 있는 원천입니다. 새로 신청할 것이 없습니다.',
  pending: '용어 신청이 승인 관리에서 처리를 기다립니다. 처리 전까지 잠깁니다.',
  rejected: '반려됐습니다. 원천 컬럼을 눌러 의견을 보고 고친 뒤 다시 신청합니다.',
  approved: '신청한 용어가 승인돼 사전에 들어갔습니다.',
  deleted: '삭제(DEL_YN=Y)한 행입니다. 관리자가 복원할 수 있습니다.',
};
export type Design = {id:number; label:string; created:string; total:number; area:string; source?:number; revision:number};
export type Draft = Pick<Column,'name'|'abbr'|'definition'|'basis'|'citation'|'target'> & {words:string; domain:string; reason:string};
export type Version = {line:number; version:number};
export const originLabels = {term:'용어 사전', words:'단어 조합', domain:'도메인 사전', dictionary:'사전값', manual:'직접 입력', ai:'AI 추천'};
export type Row = Column & Version & {origins?:Record<string, keyof typeof originLabels>; state:keyof typeof states; domain:string; words:string; draft?:Draft; batch?:number; note?:string;
  english?:string; area?:string; deleted?:string; deleted_by?:string; deleted_at?:string;
  /** 용어 사전에만 있던 원천을 동기화하며 더한 때 */ synced?:string};
export type Edit = Version & {values?:Record<string,string>; accept?:boolean; target?:SourceTarget; inference?:string; clear_target?:boolean};
export type Page = {design:Design; matched:number; ready:number; available?:number; empty?:number; counts:Partial<Record<keyof typeof states,number>>; systems:Record<string,number>; rows:Row[]};
/** empty: 용어가 빈 행만. state가 'deleted'일 때만 삭제(DEL_YN=Y)한 행이 보인다. */
export type Filter = {q:string; state:string; system:string; column_filter:string; empty:boolean};
export const emptyFilter: Filter = {q:'', state:'', system:'', column_filter:'', empty:false};
const query = ({empty, ...rest}: Filter) => new URLSearchParams({...rest, ...(empty ? {empty:'true'} : {})});
export const pageSize = 100;
export const canSubmit = (r:Row) => r.state === 'ready' || r.state === 'reviewed';
export const locked = (r:Row) => ['pending','approved','deleted'].includes(r.state);
const root = '/api/standards/designs';
const path = (id:number) => root+'/'+id;
export const list = () => send<Design[]>(root);
export const shape = (request:PasteRequest) => send<Shape>('/api/standards/columns/shape',json('POST',request));
export const load = (id:number,filter:Filter,page:number,readyOnly=false,signal?:AbortSignal) =>
  send<Page>(path(id)+'?'+new URLSearchParams([...query(filter),['offset',String(page*pageSize)]]) + (readyOnly ? '&ready_only=true' : ''), {signal});
export const choices = (id:number,filter:Filter,facet:string,valueQuery:string) =>
  send<Choices>(path(id)+'?'+new URLSearchParams([...query(filter),['facet',facet],['value_q',valueQuery]]));
export const save = (id:number,edits:Edit[]) => send<Design>(path(id),json('PATCH',{edits}));
export const apply = (id:number,revision:number,author:string,note:string,scope:{lines:number[]}|{filters:Filter;count:number},check?:RequestCheck) =>
  send<Receipt>(path(id)+'/requests',json('POST',{revision,author,note,...scope,dictionary_version:check?.dictionary_version,...(check?.held ? {held:check.held,held_lines:check.held_lines} : {})}));
export type Conflict = {name:string; message:string; lines:number[]; count:number;
  fields:{label:string; total:number; values:{value:string; count:number; line:number}[]}[]};
export type RequestCheck = {dictionary_version?:number; rows:number; ready:number; terms:number; held:number; held_lines:number[]; conflicts_total:number; conflicts:Conflict[]};
/** 함께 신청할 수 없는 행을 미리 모두 찾는다. 저장하지 않는다. */
export const checkRequest = (id:number,revision:number,scope:{lines:number[]}|{filters:Filter;count:number}) =>
  send<RequestCheck>(path(id)+'/requests/check',json('POST',{revision,...scope}));
export const excel = (id:number) => standardsUrl(path(id)+'/xlsx');
export const template = (mode:'add'|'remove') => standardsUrl(root+'/template?mode='+mode);
export const master = () => send<{design:number}>(root+'/master');
type Scope = {lines:number[]} | {filters:Filter; count:number};
export type RowsInput = PasteRequest & {samples?:boolean; system?:string; table?:string; area?:string};
/** filled: 동기화로 용어 사전에서 온 행 가운데 빈 자료형·기존 한글명 등을 채울 행 */
export type Added = {added:number; filled?:number; same:number; deleted:number; invalid:number[]; invalid_count:number;
  sample:Partial<Row>[]; samples?:Record<number,string>};
export type Listed = {preview:string; found:number; pending:number; missing:number; invalid_count:number};
/** 원천 컬럼 더하기. apply가 거짓이면 새 행·이미 있는 행·삭제된 행 수만 센다. */
export const addRows = (id:number,input:RowsInput,apply:boolean) =>
  send<Added>(path(id)+'/rows'+(apply ? '?apply=true' : ''),json('POST',input));
/** Excel로 받은 원천 목록의 행을 DEL_YN=Y로. apply가 거짓이면 찾은 행 수만 센다. */
export const removeListed = (id:number,input:RowsInput,apply:boolean,author:string,preview="") =>
  send<Listed>(path(id)+'/rows/remove'+(apply ? '?'+new URLSearchParams({apply:'true',author,preview}) : ''),json('POST',input));
export const remove = (id:number,revision:number,author:string,scope:Scope) =>
  send<{count:number}>(path(id)+'/remove',json('POST',{revision,author,...scope}));
export function restore(id:number,key:string,lines:number[]) {
  const options=json('POST',{lines});
  return send<{count:number}>(path(id)+'/restore',{...options,headers:{...options.headers,'X-Standards-Key':key.trim()}});
}
export const handover = (id:number,scope:({lines:number[]}|{filters:Filter}) & {author?:string}) =>
  send<{id:number;count:number;skipped:number;reused?:boolean}>(path(id)+'/registrations',json('POST',scope));
/** states: 넘긴 행의 상태별 수, tables: 넘긴 행이 걸친 원천 테이블(시스템.테이블) */
export type Work = {id:number; name?:string; author:string; origin?:string; created:string; count:number; total:number;
  states?:Partial<Record<keyof typeof states,number>>; tables?:string[]};
export const recentWork = (id:number,closed=false) => send<Work[]>(path(id)+'/registrations'+(closed ? '?closed=true' : ''));
