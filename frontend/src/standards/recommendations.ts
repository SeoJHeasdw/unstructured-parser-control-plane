import { json, send } from './api';
import type { Filter } from './designs';

export type Scope = {revision:number} & ({lines:number[]} | {filters:Filter;exclude_lines:number[]});
export type Input = Scope & {documents?:number[];prompt:string;include_linked:boolean};
export type Summary = {
  revision:number; matched:number; excluded:number; locked:number; linked:number; retained:number; target:number;
  groups:number; group_size:number; documents:number[]; with_evidence:number; without_evidence:number;
  failed_documents:number; empty_documents:number; scope_digest:string;
  estimate:{logical_calls_before_retries:number; billing_tokens:null; currency_cost:null};
};
export type Preview = Summary & {linked_documents:{id:number;rows:number}[]; requires_document_choice:boolean};
export type Job = Summary & {id:number; status:string; created:string; job_revision:number};
type Frozen = {line:number; group_id:number; version:number; system:string; schema:string; table:string; column:string; name:string};
const path = (id:number) => '/api/standards/designs/'+id+'/recommendations';
const job = (id:number) => '/api/standards/recommendations/'+id;
export const preview = (id:number, data:Input) => send<Preview>(path(id)+'/preview',json('POST',data));
export const create = (id:number, data:Input, scope_digest:string, request_key:string) =>
  send<Job>(path(id),json('POST',{...data,scope_digest,request_key}));
export const recent = (id:number) => send<Job[]>(path(id));
export const view = (id:number) => send<Job & {prompt:string}>(job(id));
export const rows = (id:number, after:number) => send<{rows:Frozen[]}>(job(id)+'/rows?after_line='+after+'&limit=100');
