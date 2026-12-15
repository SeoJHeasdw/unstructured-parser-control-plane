import type { Progress } from './api';

export function Transfer({value}: {value?: Progress}) {
  if (!value) return null;
  return <div role="status" className="std-transfer">
    <progress aria-label={value.stage} max={100} value={value.percent}/>
    <span>{value.stage} {value.percent != null && value.percent + '%'}</span>
  </div>;
}
