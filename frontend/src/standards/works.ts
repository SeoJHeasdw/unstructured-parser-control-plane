import { toast } from '../ui';
import { json, send } from './api';

/** work: 용어 등록 신청, bulk: 대량 추천 */
export type WorkKind = 'work' | 'bulk';
const path = (kind: WorkKind, id: number) => '/api/standards/' + (kind === 'work' ? 'registrations/' : 'recommendations/') + id;
export const workName = (kind: WorkKind, id: number) => (kind === 'work' ? '작업 #' : '대량 추천 #') + id;

/** 원천 테이블 이름만으로는 여러 사람의 작업이 똑같이 보인다. 앞의 둘과 나머지 수만 쓴다. */
export const tableNames = (tables: string[]) => tables.slice(0, 2).join(', ') + (tables.length > 2 ? ' 외 ' + (tables.length - 2) + '개 테이블' : '');

export const renameWork = (kind: WorkKind, id: number, name: string) => send<{name: string}>(path(kind, id), json('PATCH', {name}));

export async function restoreWork(kind: WorkKind, id: number) {
  await send(path(kind, id) + '/restore', {method: 'POST'});
  toast(workName(kind, id) + ' 한 건을 목록에 되돌렸습니다.');
}

/** 신청하지 않고 목록에서만 뺀다. 원천 행과 저장한 용어는 그대로라 묻지 않고 지우고, 알림에서 바로 되돌린다. */
export async function closeWork(kind: WorkKind, id: number, restored?: () => void) {
  await send(path(kind, id), {method: 'DELETE'});
  toast('목록에서 ' + workName(kind, id) + ' 한 건을 지웠습니다. 저장한 용어는 원천 매핑 현황에 남습니다.', {action: {label: '되돌리기', run: () => {
    restoreWork(kind, id).then(restored, error => toast((error as Error).message, {tone: 'warn', hold: true}));
  }}});
}
