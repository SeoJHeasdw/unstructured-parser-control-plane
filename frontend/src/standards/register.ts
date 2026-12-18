import { json, send } from './api';
import type { Design, Row } from './designs';
import type { Receipt } from './governance';

export type Similar = {relation: string; name: string; abbr: string; domain: string; id: string; sources: number; line: number};
type Quote = {source: number; passage: number; quote: string; token?: string};
/** origin: standard는 고른 업무 자료를 인용한 추천, nonstandard는 자료·지시 없이 컬럼 정보만으로 모델이 추정한 추천. 영문명·약어·도메인은 사전으로 계산한 값이다. */
export type Candidate = {
  name: string; origin: 'standard' | 'nonstandard'; definition: string; reason: string; words: string; abbr: string; english: string;
  draft_fields?: Partial<Record<'english' | 'abbr' | 'domain', string>>; comparison?: string;
  unknown: string[]; domain: string; domains: string[]; compare: Similar[]; citation?: string; target?: Quote;
};
export type Proposal = {standard: Candidate[]; nonstandard: Candidate[]; errors: {standard?: string; nonstandard?: string}; at: string; documents: number[]};
export type WorkRow = Row & {compare?: Similar[]; proposal?: Proposal | null};
export type Linked = {id: number; tokens: string[]; rows: number; 자료?: string};
export type WorkView = {
  id: number; design: Design; author: string; created: string; prompt: string; documents: number[];
  linked: Linked[]; names: Record<string, string>; rows: WorkRow[];
};
export type Choice = {line: number; version: number; name: string; english: string; abbr: string; definition: string; domain: string;
  origin: 'standard' | 'nonstandard' | 'manual'; target?: Quote};

const root = '/api/standards/registrations/';
export const getWork = (id: number) => send<WorkView>(root + id);
export const configureWork = (id: number, prompt: string, documents: number[]) => send<WorkView>(root + id, json('PUT', {prompt, documents}));
export const suggestRow = (id: number, line: number) => send<Proposal>(root + id + '/rows/' + line + '/suggest', {method: 'POST'});
export const chooseRow = (id: number, choice: Choice) => send<WorkRow>(root + id + '/rows/' + choice.line + '/choose', json('POST', choice));
export const submitWork = (id: number, author: string, note: string, rows: Row[]) =>
  send<Receipt>(root + id + '/submit', json('POST', {author, note, lines: rows.map(r => r.line),
    versions: Object.fromEntries(rows.map(r => [r.line, r.version]))}));
