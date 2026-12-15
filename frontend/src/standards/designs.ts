import { json, send, standardsUrl } from './api';
import type { Shape, PasteRequest } from './api';
import type { Column, Receipt, SourceTarget } from './governance';
import type { Choices } from './columnFilters';

export const states = {missing:'보완 필요', ready:'사전 추천', ai:'AI 초안', reviewed:'검토 완료', linked:'기존 매핑', pending:'승인 대기', rejected:'반려', approved:'승인 완료'};
export type Design = {id:number; label:string; created:string; total:number; area:string; source?:number; revision:number};
export type Draft = Pick<Column,'name'|'abbr'|'definition'|'basis'|'citation'|'target'> & {words:string; domain:string; reason:string};
export type Version = {line:number; version:number};
export type Row = Column & Version & {state:keyof typeof states; domain:string; words:string; draft?:Draft; batch?:number; note?:string};
export type Edit = Version & {values?:Record<string,string>; accept?:boolean; target?:SourceTarget; inference?:string; clear_target?:boolean};
export type Page = {design:Design; matched:number; ready:number; counts:Partial<Record<keyof typeof states,number>>; systems:Record<string,number>; rows:Row[]};
export type Filter = {q:string; state:string; system:string; column_filter:string};
export const emptyFilter: Filter = {q:'', state:'', system:'', column_filter:''};
export const pageSize = 100;
export const canSubmit = (r:Row) => r.state === 'ready' || r.state === 'reviewed';
export const locked = (r:Row) => ['pending','approved'].includes(r.state);
const root = '/api/standards/designs';
const path = (id:number) => root+'/'+id;
export const list = () => send<Design[]>(root);
export const shape = (request:PasteRequest) => send<Shape>('/api/standards/columns/shape',json('POST',request));
export const create = (input:PasteRequest & {label:string; samples:boolean; system:string; table:string; area:string; source?:number}) =>
  send<Page & {samples:Record<number,string>}>('/api/standards/columns',json('POST',{...input,shared:true}));
export const load = (id:number,filter:Filter,page:number) =>
  send<Page>(path(id)+'?'+new URLSearchParams({...filter,offset:String(page*pageSize)}));
export const choices = (id:number,filter:Filter,facet:string,valueQuery:string) =>
  send<Choices>(path(id)+'?'+new URLSearchParams({...filter,facet,value_q:valueQuery}));
export const save = (id:number,edits:Edit[]) => send<Design>(path(id),json('PATCH',{edits}));
export const apply = (id:number,revision:number,author:string,note:string,scope:{lines:number[]}|{filters:Filter;count:number}) =>
  send<Receipt>(path(id)+'/requests',json('POST',{revision,author,note,...scope}));
export const targets = (id:number,filter:Filter) => send<Version[]>(path(id)+'/targets?'+new URLSearchParams(filter));
export const suggest = (id:number,row:Version,sample:string,allow:boolean) =>
  send<Design>(path(id)+'/suggest',json('POST',{...row,sample,allow_inference:allow,allow_name:allow && !sample}));
export const excel = (id:number) => standardsUrl(path(id)+'/xlsx');
