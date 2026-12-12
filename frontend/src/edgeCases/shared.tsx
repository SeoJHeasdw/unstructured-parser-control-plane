import { Fragment } from 'react';
import { CheckCheck, CircleCheck, FileImage, FileText, FolderOpen, Mail, Presentation, ScanText, Settings2, Sheet, Table2, TextCursorInput, UserRound } from 'lucide-react';
import type { EdgeCase, EdgeCaseKind } from '../api/live';
import type { WorkspaceRoute } from '../navigation';

export type Navigate = (route: WorkspaceRoute) => void;
export const KINDS = {
  rule: { label: '고정 규칙', icon: CircleCheck, note: '항상 같은 규칙으로 처리합니다.' },
  setting: { label: '파싱 설정', icon: Settings2, note: '문서에 맞게 파싱 설정에서 값을 선택합니다.' },
  person: { label: '사람 확인', icon: UserRound, note: '사람이 원본과 대조해 결과를 확인합니다.' },
} satisfies Record<EdgeCaseKind, { label: string; icon: typeof Settings2; note: string }>;
export const KIND_ORDER: EdgeCaseKind[] = ['rule', 'setting', 'person'];
export const GROUP_ICONS: Record<string, typeof FileText> = {
  Excel: Sheet, PowerPoint: Presentation, Word: FileText, PDF: ScanText, '웹·메일': Mail,
  '텍스트·CSV': Table2, 그림: FileImage, 글자: TextCursorInput, 파일: FolderOpen, '자동 대조': CheckCheck,
};

export function pattern(words: string[]) {
  return words.length ? new RegExp(`(${words.map(word => word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})`, 'gi') : null;
}

export function Marked({ text, find }: { text: string; find: RegExp | null }) {
  if (!find) return <>{text}</>;
  return <>{text.split(find).map((part, index) => index % 2 ? <mark key={index}>{part}</mark> : <Fragment key={index}>{part}</Fragment>)}</>;
}

export function haystack(item: EdgeCase) {
  return [item.id, item.group, item.title, item.trap, item.failure, item.handling, item.check, item.policy?.label, ...item.tests, ...item.samples].join(' ').toLowerCase();
}

export function PolicyNow({ item }: { item: EdgeCase }) {
  const policy = item.policy;
  if (!policy) return null;
  const current = policy.choices.find(choice => choice.value === policy.value);
  const off = policy.value !== undefined && policy.value !== policy.default;
  return <span className="ec-now">현재 <b>{current?.label.split(' — ')[0] ?? policy.value ?? '—'}</b>
    {off && <small>추천과 다름</small>}</span>;
}

