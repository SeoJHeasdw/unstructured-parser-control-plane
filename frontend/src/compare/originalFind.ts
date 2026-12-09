import { createContext } from 'react';
import type { FindQuery } from './textSearch';

/** 텍스트 찾기가 원본 보기에 알리는 지금 찾는 글자와 고른 자리(쪽, 그 쪽 안에서 몇 번째). 쪽 그림 위에 칠하는 원본(PDF)이 쓴다. */
export type OriginalFindState = { query: FindQuery; page: number | null; occurrence: number };
export const OriginalFind = createContext<OriginalFindState | null>(null);
