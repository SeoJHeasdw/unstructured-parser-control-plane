/**
 * Word 변경 추적의 '이동'(w:moveFrom·w:moveTo). docx-preview는 이동한 글을 그리지 않아 옮겨 온 판정 문구가 원본 보기에서 사라진다.
 * 최종본은 새 자리만 남기고(파서 사본 보정과 같은 기준), 변경 보기는 새 자리를 삽입·옛 자리를 삭제로 바꿔 docx-preview가 그리게 한다.
 */
const MARK = /<w:move(?:From|To)\b[^>]*\/>/g;
const FROM = /<w:moveFrom\b((?:[^>]*[^/])?)>([\s\S]*?)<\/w:moveFrom>/g;
const TO = /<w:moveTo\b((?:[^>]*[^/])?)>([\s\S]*?)<\/w:moveTo>/g;

export const hasMoves = (xml: string) => /<w:move(?:From|To)\b/.test(xml);

export function rewriteMoves(xml: string, showChanges: boolean): string {
  if (!hasMoves(xml)) return xml;
  const out = showChanges
    ? xml.replace(FROM, (_, attrs: string, body: string) => `<w:del${attrs}>${body.replace(/<w:t\b([^>]*)>/g, '<w:delText$1>').replace(/<\/w:t>/g, '</w:delText>')}</w:del>`)
      .replace(TO, '<w:ins$1>$2</w:ins>')
    : xml.replace(FROM, '').replace(TO, '$2');
  return out.replace(MARK, '');
}

/** word/ 아래 본문·머리말·각주 XML의 이동을 바꾼 사본. 이동이 없거나 읽지 못하면 원본 그대로. */
export async function withMoves(data: ArrayBuffer, showChanges: boolean): Promise<ArrayBuffer> {
  try {
    const { default: JSZip } = await import('jszip');
    const zip = await JSZip.loadAsync(data);
    let changed = false;
    for (const name of Object.keys(zip.files)) {
      if (!/^word\/[^/]+\.xml$/.test(name)) continue;
      const xml = await zip.file(name)?.async('string');
      if (!xml || !hasMoves(xml)) continue;
      zip.file(name, rewriteMoves(xml, showChanges));
      changed = true;
    }
    return changed ? await zip.generateAsync({ type: 'arraybuffer' }) : data;
  } catch {
    return data;
  }
}
