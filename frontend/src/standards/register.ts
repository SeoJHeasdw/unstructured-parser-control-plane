import { registrationRequest } from './stream';
import type { ModelChoice } from './ai';
import type { LiveRequest } from './stream';
import { json, send } from './api';
import type { Design, Row } from './designs';
import type { Receipt } from './governance';

export type Similar = {relation: string; name: string; abbr: string; domain: string; id: string; sources: number; line: number};
type Quote = {source: number; passage: number; quote: string; token?: string};
export type Candidate = {
  basis?: string; origins?: Row['origins']; name: string; origin: 'standard' | 'nonstandard' | 'dictionary'; definition: string; reason: string; words: string; abbr: string; english: string;
  draft_fields?: Partial<Record<'english' | 'abbr' | 'domain', string>>; comparison?: string;
  unknown: string[]; domain: string; domains: string[]; compare: Similar[]; citation?: string; target?: Quote;
};
export type Proposal = {context?:string;dictionary?:Candidate[];version?:number; prompt?:string; standard: Candidate[]; nonstandard: Candidate[]; errors: {standard?: string; nonstandard?: string; review?:string}; review?:string; hits?:number; matches?:number; queries?:string[]; instruction?:string; at: string; documents: number[]};
export type RegistrationField = 'standard' | 'nonstandard' | 'name' | 'english' | 'abbr' | 'definition';
export type WorkRow = Row & {recommendation_context?:string;manual_column?:'name'|'standard'|'nonstandard'; compare?: Similar[]; proposal?: Proposal | null};
export type Linked = {id: number; tokens: string[]; rows: number; 자료?: string};
export type WorkView = {
  context?:string; id: number; name?: string; design: Design; author: string; created: string; closed?: boolean; prompt: string; documents: number[];
  linked: Linked[]; names: Record<string, string>; rows: WorkRow[];
};
export type Choice = {line: number; version: number; name: string; english: string; abbr: string; definition: string; domain: string;
  origin: 'standard' | 'nonstandard' | 'dictionary' | 'manual'; context?:string; target?: Quote};

const root = '/api/standards/registrations/';
export const getWork = (id: number) => send<WorkView>(root + id);
export const configureWork = (id: number, prompt: string, documents: number[], context?:string) => send<WorkView>(root + id, json('PUT', {prompt, documents, context}));
export type Plan = {action:'suggest'|'answer'|'filter'; message:string; citation?:string; target?:Quote; instruction:string;
  lines:number[]; queries:Record<number,string[]>};
export const planWork = (id:number, message:string, history:string, lines:number[], initial:boolean, live:LiveRequest, context?:string) =>
  registrationRequest<Plan>(root+id,'/agent',{message,history,lines,initial,compact:true,context},live);
export const suggestRow = (id:number, row:WorkRow, queries:string[], instruction:string, live:LiveRequest, context?:string) =>
  registrationRequest<Proposal>(root+id,'/rows/'+row.line+'/suggest',{version:row.version,queries,instruction,compact:true,context},live);
export const editRegistrationCell = (id:number,row:WorkRow,field:RegistrationField,value:string) =>
  send<WorkRow>(root+id+'/rows/'+row.line,json('PATCH',{version:row.version,field,value}));
export const chooseRow = (id: number, choice: Choice) => send<WorkRow>(root + id + '/rows/' + choice.line + '/choose', json('POST', choice));
export const submitWork = (id: number, author: string, note: string, rows: Row[], context?:string) =>
  send<Receipt>(root + id + '/submit', json('POST', {author, note, context, lines: rows.map(r => r.line),
    versions: Object.fromEntries(rows.map(r => [r.line, r.version]))}));

export const englishDraft=(id:number,row:WorkRow,item:Candidate,choice:ModelChoice)=>
  send<Candidate>(root+id+'/rows/'+row.line+'/english',json('POST',{
    version:row.version,context:row.proposal?.context,origin:item.origin,name:item.name,...choice,
  }));
