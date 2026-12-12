import type { EdgeCase } from '../api/live';

type Example = { file: string; label: string; title: string; detail: string; failure: string; check?: string };
const sheet = '02_교정대장_숨김과표시값.xlsx';
export const examples: Record<string, Example> = {
  'pdf-hidden-layer': {
    file: '05_교정성적서_불일치_글자층.pdf', label: '숨은 글자층',
    title: '스캔과 숨은 글자층의 값이 다를 때',
    detail: '교정성적서의 스캔 위에 검색용 텍스트가 투명하게 겹쳐 있다.',
    failure: '그림에 적힌 0.47 bar 대신 숨은 글자층의 0.74 bar를 읽는다.',
    check: '같은 그림에 서로 다른 값이 겹치면 자동으로 통과시키지 않는다.',
  },
  'xlsx-number-format': {
    file: sheet, label: '셀 표시 형식', title: '번호 앞의 0이 사라질 때',
    detail: '성적서 번호 00047을 숫자 47로 저장하고 셀 서식을 적용했다.',
    failure: '저장된 숫자만 읽으면 00047로 검색할 때 성적서를 놓친다.',
  },
  'docx-tracked-changes': {
    file: '11_교정절차_변경추적과중첩표.docx', label: '변경 추적', title: '삭제한 값이 최종본에 섞일 때',
    detail: '교정 절차서의 기준값을 변경 추적으로 수정했다.',
    failure: '삭제한 15.0 bar와 새로 입력한 10.5 bar가 함께 남는다.',
  },
  'xlsx-hidden-rows': {
    file: sheet, label: '숨긴 행과 열', title: '숨겨 둔 이전 값이 검색될 때',
    detail: '교정 대장에서 이전 값이 담긴 D열과 4행을 숨겼다.',
    failure: '숨김을 무시하면 원본 화면에 보이지 않는 OLD-047까지 검색된다.',
  },
};

export function exampleOf(item: EdgeCase) {
  const example = examples[item.id];
  return example && item.samples.some(path => path === 'samples/ocr-edge-cases/inputs/' + example.file) ? example : undefined;
}

export function exampleText(item: EdgeCase) {
  const example = exampleOf(item);
  return example ? [example.title, example.detail, example.failure, example.check, example.label] : [];
}
