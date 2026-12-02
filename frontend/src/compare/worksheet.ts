export const MAX_WORKSHEET_ROW = 1_048_576;
export const MAX_WORKSHEET_COLUMN = 16_384;

export function cellCoordinates(address: string) {
  const match = /^([A-Z]{1,3})([1-9][0-9]{0,6})$/.exec(address);
  if (!match) return;
  const column = Array.from(match[1]).reduce((value, letter) => value * 26 + letter.charCodeAt(0) - 64, 0);
  const row = Number(match[2]);
  if (row <= MAX_WORKSHEET_ROW && column <= MAX_WORKSHEET_COLUMN) return { row, column };
}

export function columnName(column: number): string {
  let label = '';
  for (let index = column; index > 0; index = Math.floor((index - 1) / 26)) {
    label = String.fromCharCode(65 + (index - 1) % 26) + label;
  }
  return label;
}

export const COLUMN_MIN_PX = 28;
export const COLUMN_MAX_PX = 960;
const FIT_MIN_PX = 40;
const FIT_MAX_PX = 480;
const CELL_PADDING_PX = 20;

const textPx = (line: string) => Array.from(line).reduce((sum, ch) => sum + ((ch.codePointAt(0) ?? 0) >= 0x1100 ? 13 : 7), 0);

/** 12px 글꼴 기준 어림값: 한글·한자 13px, 그 밖 7px. 긴 글은 FIT_MAX_PX에서 멈추고 칸 안에서 줄을 바꾼다. */
export function fitColumnWidth(values: string[], header = ''): number {
  const longest = Math.max(textPx(header), ...values.flatMap(value => value.split('\n').map(textPx)));
  return Math.min(FIT_MAX_PX, Math.max(FIT_MIN_PX, longest + CELL_PADDING_PX));
}

export const clampColumnWidth = (width: number) => Math.min(COLUMN_MAX_PX, Math.max(COLUMN_MIN_PX, Math.round(width)));
