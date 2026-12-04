import path from 'node:path';
import { SpreadsheetFile, Workbook } from '@oai/artifact-tool';

const output = process.argv[2];
const FONT = 'IBM Plex Sans KR';

function set(sheet, address, value) {
  sheet.getRange(address).values = [[value]];
}

function layout(sheet, range, header) {
  sheet.getRange(range).format.font = { name: FONT, size: 11 };
  sheet.getRange(range).format.rowHeight = 23;
  sheet.getRange(header).format.fill = '#233B50';
  sheet.getRange(header).format.font = { name: FONT, bold: true, color: '#FFFFFF' };
  sheet.showGridLines = true;
}

async function save(book, name) {
  const file = await SpreadsheetFile.exportXlsx(book);
  await file.save(path.join(output, name));
}

const questionnaire = Workbook.create();
const form = questionnaire.worksheets.add('협력사 실사');
layout(form, 'A1:D12', 'A1:C1');
form.getRange('A:A').format.columnWidth = 33;
form.getRange('B:B').format.columnWidth = 46;
form.getRange('C:C').format.columnWidth = 26;
form.getRange('A1:C9').values = [
  ['질문', '답안', '증빙'],
  ['장비 목록이 최신입니까?', null, 'INV-038'],
  ['승인되지 않은 임시 장비가 있습니까?', null, 'INV-041'],
  ['사용 중인 공급사 (복수 선택)', null, 'NET-009'],
  ['보조 회선 존재 여부', null, null],
  ['접근 로그 보관 확인', true, '확인 완료'],
  ['외부 반출 허용', false, '금지'],
  ['예외 승인 증빙', null, null],
  ['대상 장비 분류', 'Cisco', '목록 선택'],
];
form.getRange('B9').dataValidation = { rule: { type: 'list', values: ['Cisco', 'Juniper', 'Other'] } };
const exception = form.shapes.add({
  name: 'Approval memo', geometry: 'textbox', fill: '#E2EAF0',
  anchor: { from: { row: 7, col: 1, rowOffsetPx: 3, colOffsetPx: 5 }, extent: { widthPx: 285, heightPx: 25 } },
});
exception.text = '별도 승인번호 EX-26-014';
await save(questionnaire, '01_협력사실사_다중체크.xlsx');

const ledger = Workbook.create();
const register = ledger.worksheets.add('교정 대장');
const archive = ledger.worksheets.add('보관');
const approval = ledger.worksheets.add('승인 규칙');
layout(register, 'A1:G8', 'A2:G2');
register.getRange('A:E').format.columnWidth = 21;
register.getRange('F:F').format.columnWidth = 15;
register.getRange('G:G').format.columnWidth = 8;
register.getRange('A1:G1').merge();
set(register, 'A1', '교정 이력 2026년 4분기');
register.getRange('A2:G8').values = [
  ['설비', '성적서', '실측값', '이전 값', '상태', '편차', '검토 메모'],
  ['PX-01', 47, 0, 'OLD-047', '유효', 0.00037, '서명 회수 완료'],
  ['PX-02', '00048-A', null, 'OLD-048', '보존', null, '종료'],
  ['PX-03', '00049', null, 'OLD-049', '유효', null, null],
  ['PX-04', '00050', null, 'OLD-050', '유효', null, null],
  ['PX-05', '00051', null, null, '유효', 10203.45, null],
  ['PX-06', '00102', 1.25, null, '유효', null, '원본 대조 필요'],
];
register.getRange('B3').setNumberFormat('00000');
register.getRange('C3:C8').setNumberFormat('0.00" bar"');
register.getRange('C5').formulas = [['=IF(1=1,"",0)']];
register.getRange('C6').formulas = [['=1/0']];
register.getRange('F3').setNumberFormat('0.00%');
register.getRange('F7').setNumberFormat('#,##0.00 "ppm"');
register.getRange('G3').format.font = { name: FONT, color: '#FFFFFF' };
set(archive, 'A1', '보존용 ARCH-884');
set(approval, 'A1', '예비 규칙 RULE-773');
await save(ledger, '02_교정대장_숨김과표시값.xlsx');

const batches = Workbook.create();
for (let i = 1; i <= 1001; i += 1) {
  const tab = `기록_${String(i).padStart(4, '0')}`;
  const sheet = batches.worksheets.add(tab);
  sheet.getRange('A:A').format.columnWidth = 23;
  sheet.getRange('B:B').format.columnWidth = 34;
  sheet.getRange('A1:B2').values = [['항목', '값'], ['회차', i]];
  if (i === 1 || i >= 999) {
    sheet.getRange('A3:B3').values = [['종결 번호', `END-${String(i).padStart(4, '0')}-Q`]];
  }
  if (i === 1001) {
    set(sheet, 'AA120', '최종 검토 승인 ST-1001-Z');
  }
}
await save(batches, '03_설비기록_1001시트.xlsx');
