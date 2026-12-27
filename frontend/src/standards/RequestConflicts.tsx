import { TriangleAlert } from 'lucide-react';
import { LoadBar } from '../ui';
import type { RequestCheck } from './designs';

/** 신청 전 검사: 함께 신청할 수 없는 용어와 다른 칸. 그 용어의 행으로 이동하거나, 보류하고 나머지를 신청한다. */
export default function RequestConflicts({result, error, hold, setHold, find, busy}: {
  result?:RequestCheck; error?:string; hold:boolean; setHold:(value:boolean)=>void; find:(name:string)=>void; busy:boolean;
}) {
  if (error) return <p className="std-error" role="alert">신청 전 검사를 하지 못했습니다. {error}</p>;
  if (!result) return <LoadBar compact label="함께 신청할 수 없는 행이 있는지 확인하는 중입니다."/>;
  if (!result.held) return null;
  return <section className="request-conflicts" aria-label="함께 신청할 수 없는 행">
    <header><TriangleAlert size={15} aria-hidden="true"/><strong>용어 {result.conflicts_total.toLocaleString()}개의 {result.held.toLocaleString()}행은 값이 서로 달라 함께 신청할 수 없습니다</strong>
      <span className="std-spacer"/>
      <label className="std-check"><input type="checkbox" checked={hold} disabled={busy || !result.ready} onChange={e => setHold(e.target.checked)}/>
        {result.held.toLocaleString()}행은 보류하고 나머지 {result.ready.toLocaleString()}행만 신청</label></header>
    <div className="std-table-wrap"><table className="std-table"><thead><tr><th>용어</th><th>행</th><th>서로 다른 값</th><th aria-label="이동"/></tr></thead>
      <tbody>{result.conflicts.map(item => <tr key={item.name + item.lines[0]}>
        <td><b>{item.name}</b></td>
        <td>{item.lines.slice(0,3).join(', ')}{item.count > 3 && ' 외 ' + (item.count-3).toLocaleString()}</td>
        <td>{item.fields.length ? item.fields.map(field => <div className="request-difference" key={field.label}><small>{field.label}</small>
          <ul>{field.values.map(value => <li key={value.value}>{value.value}<span> · {value.count.toLocaleString()}행 (첫 행 {value.line})</span></li>)}
            {field.total > field.values.length && <li>다른 값 {field.total-field.values.length}개 더</li>}</ul></div>) : item.message}</td>
        <td><button className="text-button" disabled={busy} onClick={() => find(item.name)}>이 용어 행 보기</button></td>
      </tr>)}</tbody></table></div>
    {result.conflicts_total > result.conflicts.length && <p className="std-note">앞 {result.conflicts.length}개만 보입니다. 보류하면 나머지도 함께 보류합니다.</p>}
  </section>;
}
