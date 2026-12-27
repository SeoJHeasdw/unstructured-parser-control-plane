import { useState } from 'react';
import { LoaderCircle, ScanText } from 'lucide-react';
import { rereadSpot } from '../api/live';
import type { SpotReading, VerifySpot } from '../api/live';

const listed = (values: string[]) => values.slice(0, 8).join(', ') + (values.length > 8 ? ` 외 ${values.length - 8}개` : '');

/** 의심점 자리를 OCR 모델로 다시 읽는다. 누를 때만 부르고, 답은 참고로만 보인다(결과·판정은 그대로다). */
export function SpotReread({ docId, runId, spot }: { docId: string; runId?: string; spot: VerifySpot }) {
  const [state, setState] = useState<{ reading?: SpotReading; busy?: boolean; error?: string }>({ reading: spot.reading });
  const { reading, busy, error } = state;
  async function read() {
    setState({ reading, busy: true });
    try { setState({ reading: await rereadSpot(docId, spot.id ?? spot.key, runId) }); }
    catch (reason) { setState({ reading, error: reason instanceof Error ? reason.message : '다시 읽지 못했습니다.' }); }
  }
  return <div className="rc-reread">
    <button type="button" className="button-quiet" disabled={busy} onClick={() => void read()}
      data-tip="원본에서 이 자리만 오려 OCR 모델에 보냅니다. 지금 값은 알리지 않습니다. 결과는 바뀌지 않습니다.">
      {busy ? <LoaderCircle size={14} className="ui-spin" aria-hidden="true" /> : <ScanText size={14} aria-hidden="true" />}{busy ? '읽는 중' : reading ? '모델로 다시 읽기' : '이 자리를 모델로 읽어 보기'}</button>
    {error && <p className="rc-error" role="alert">{error}</p>}
    {reading && <dl className="rc-evidence" aria-label="모델이 읽은 글">
      <div><dt>모델이 읽은 글</dt><dd>{reading.text || '읽은 글이 없습니다'}</dd></div>
      <div><dt>견준 결과</dt><dd>
        {!reading.source_absent.length && !reading.result_absent.length ? '원본 글자와 결과의 값이 모두 모델의 답에도 있습니다.' : <>
          {!!reading.result_absent.length && <span>결과에만 있는 값: <b>{listed(reading.result_absent)}</b> </span>}
          {!!reading.source_absent.length && <span>원본 글자에만 있는 값: <b>{listed(reading.source_absent)}</b></span>}</>}
        <small> · {reading.model} · {reading.same_model ? '파싱에 쓴 모델과 같아 별도 근거로 세지 않습니다' : '모델도 틀릴 수 있으니 원본 화면으로 확인하고 판정하세요'}</small></dd></div>
    </dl>}
  </div>;
}
