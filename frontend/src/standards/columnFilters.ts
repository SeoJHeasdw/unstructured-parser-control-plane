export type ColumnRule = {mode:'contains'; text:string} | {mode:'values'; values:string[]};
export type ColumnRules = Record<string, ColumnRule>;
export type Choices = {values:string[]; partial:boolean};
/** 열 머리글 필터가 쓰는 조건과 선택지 조회. 조회는 자기 열을 뺀 나머지 조건으로 한다. */
export type FilterSource = {rules:ColumnRules; change:(rules:ColumnRules)=>void; choices:(column:string, query:string)=>Promise<Choices>};

export const encodeRules = (rules:ColumnRules) => Object.keys(rules).length ? JSON.stringify(rules) : '';
export function decodeRules(text:string):ColumnRules {
  try {
    const value = JSON.parse(text || '{}');
    return value && typeof value === 'object' && !Array.isArray(value) ? value : {};
  } catch { return {}; }
}
export function withRule(rules:ColumnRules, column:string, rule?:ColumnRule):ColumnRules {
  const rest = {...rules};
  delete rest[column];
  return rule ? {...rest, [column]:rule} : rest;
}
