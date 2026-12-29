import type { ModelChoice } from './ai';
import { json, send } from './api';
import type { Candidate, Proposal } from './register';
import type { Filter } from './designs';

export type Scope = {revision:number} & ({lines:number[]} | {filters:Filter;exclude_lines:number[]});
export type Input = Scope & ModelChoice & {compact:boolean;documents?:number[];prompt:string;include_linked:boolean};
export type Summary = ModelChoice & {
  compact?:boolean;
  revision:number; matched:number; excluded:number; locked:number; linked:number; retained:number; target:number;
  groups:number; group_size:number; documents:number[]; with_evidence:number; without_evidence:number;
  failed_documents:number; empty_documents:number; scope_digest:string;
  estimate:{logical_calls_before_retries:number; billing_tokens:null; currency_cost:null};
};
export type Preview = Summary & {linked_documents:{id:number;rows:number}[]; requires_document_choice:boolean};
export type Job = Summary & {id:number; name?:string; closed?:boolean; author?:string; status:string; created:string; job_revision:number};
type Frozen = {line:number; group_id:number; version:number; system:string; schema:string; table:string; column:string; name:string};
const path = (id:number) => '/api/standards/designs/'+id+'/recommendations';
const job = (id:number) => '/api/standards/recommendations/'+id;
export const preview = (id:number, data:Input) => send<Preview>(path(id)+'/preview',json('POST',data));
export const create = (id:number, data:Input, scope_digest:string, request_key:string, author='') =>
  send<Job>(path(id),json('POST',{...data,scope_digest,request_key,...(author ? {author} : {})}));
export const recent = (id:number,closed=false) => send<Job[]>(path(id)+(closed ? '?closed=true' : ''));
export const view = (id:number) => send<Detail>(job(id));

const labels:Record<string,string> = {
  retry_output:'출력 한도 확대 후 재시도',search:'업무 자료 검색',dictionary:'사전 조회',verify:'인용 대조',
  received:'응답 수신',option_retry:'옵션 재전송',sending:'전송 중',http:'HTTP 오류',response:'응답 오류',
  timeout:'시간 초과',transport:'연결 오류',draft:'초안', queued:'대기', running:'진행 중', pausing:'응답 대기 후 정지', paused:'일시 정지', cancelled:'취소',
  partial:'일부 완료', completed:'완료', stale:'판 변경', failed:'실패', unknown_delivery:'전송 미확인', needs_review:'검토 미완료',
  plan:'검색 계획', standard:'표준 용어 추천', nonstandard:'비표준 용어 추천', review:'자체 검토', reconcile:'의미 대조',
  claimed:'시작', done:'완료', no_evidence:'근거 없음', applied:'원천 적용', submitted:'신청', resuggest:'재추천',
  user:'담당자 요청', recovery:'서버 복구', connection:'모델 연결 확인', inputs:'입력 변경', documents:'자료 변경',
  budget_attempts:'전송 횟수 한도', budget_seconds:'실행 시간 한도', budget_request_bytes:'전송량 한도', backoff:'재시도 대기',
  confirm_before_retry:'재전송 확인 필요', invalid_response:'응답 형식 오류', context_limit:'모델 입력 한도 초과',
  thinking_only:'추론 후 답변 없음', incomplete_reply:'응답 잘림 또는 예상 밖 도구 호출', model:'모델 오류', execution:'실행 오류',
  duplicate:'중복', different_tables:'다른 테이블', different_names:'동일 설명 · 다른 이름', same_abbr:'같은 약어', same_english:'같은 영문명',
  schema:'스키마 충돌', abbr:'약어', definition:'용어 설명', domain:'도메인', english:'영문명', words:'단어 조합', name:'용어',
};
export const label = (key:string) => labels[key] ?? key;
export const key = () => crypto.getRandomValues(new Uint32Array(4)).join('-');
export type Budget = Partial<Record<'attempts'|'request_bytes'|'seconds',number>>;
export type Step = {group_id:number; line:number; stage:string; reason:string; status:string; conflict?:string};
export type Event = Pick<Step,'group_id'|'line'|'stage'|'reason'> & {seq:number; kind:string; at:string};
export type Detail = Job & {
  prompt:string; counts:Record<string,number>; last_seq:number; reason:string; applied:number; submitted:number;
  usage:Required<Budget> & {reserved:number;prompt_tokens:number|null;completion_tokens:number|null};
  remaining:Budget; budget:Budget; retryable:Step[]; progress:{group_id:number;total:number;done:number}[];
  group_scopes:{group_id:number;table:string;area:string;documents:number[]}[];
};
export type Values = Pick<Candidate,'name'|'english'|'abbr'|'domain'|'definition'>;
export type Applied = Values & {blocked?:string; basis:string;citation:string;words:string};
export type BoardRow = Omit<Frozen,'version'> & {
  design?:number; blocked?:string; execution_state:string; applied_version:number|null; batch:number|null; selected:Applied|null;
  dictionary?:string[];composed?:string[];standard:string[]; nonstandard:string[]; ready:boolean;
};
export type RowDetail = {
  input:Frozen & Values; selected:Applied|null; choice:{applied_version:number;generation:number;batch:number|null}|null;
  candidate_revision:string|null; state:string; proposal:Proposal|null; instructions:Record<number,string>;
  steps:{generation:number;stage:string;status:string;reason:string;result:Proposal|null}[];
};
type Affected = {line:number;path:string;applied_version:number|null};
export type Answer = {message:string} & (
  {action:'clarify'} | {action:'filter';filter:string} |
  {action:'answer';rows:(Affected & Pick<Proposal,'dictionary'|'standard'|'nonstandard'|'review'>)[]} |
  {action:'suggest';rows:Affected[];estimate:number;scope_digest:string;job_revision:number}
);
export type Conflict = {id:string;reasons:string[];lines:number[];
  members:(Values & {line:number;system:string;schema:string;table:string;column:string;citation:string;origin:string;estimates:string[]})[];
  review:null|{status:string;opinion:null|{note:string;citations:{quote:string;id:number}[]}}};
export type Report = {job_revision:number;total:number;items:Conflict[];missing:{line:number;state:string}[]};
export const events = (id:number, after:number) => send<{after:number;events:Event[]}>(job(id)+'/events?after='+after);
export const board = (id:number, filter:string, page:number) =>
  send<{total:number;rows:BoardRow[]}>(job(id)+'/board?filter='+filter+'&offset='+page*100);
export const detail = (id:number,line:number) => send<RowDetail>(job(id)+'/rows/'+line);
export const conflicts = (id:number,page:number) => send<Report>(job(id)+'/conflicts?limit=10&offset='+page*10);
export const post = <T=Job>(id:number,path:string,body:object) => send<T>(job(id)+'/'+path,json('POST',body));
export const message = (id:number,message:string,lines:number[]) => post<Answer>(id,'messages',{message,lines});

type Latency = {p50:number|null;p95:number|null;p99:number|null};
export type Metrics = {
  status:string; rows:number; states:Record<string,number>; first_review_ms:number|null; usage:Detail['usage'];
  latency_ms:Latency; timed:number; http_429:number; http_5xx:number; outcomes:Record<string,number>;
  conflict_reasons:Record<string,number>; missing:number; choices:Record<string,number>;
  stages:Record<string,{attempts:number; request_bytes:number; latency_ms:Latency}>;
};
export const metrics = (id:number) => send<Metrics>(job(id)+'/metrics');
