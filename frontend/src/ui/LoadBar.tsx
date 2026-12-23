/** 읽는 중 표시. 전체 수를 알면 채워지는 막대와 'n / 전체', 모르면 움직이는 막대다. 금방 끝나는 읽기에서는 보이지 않는다. */
export function LoadBar({label, done, total, unit = '개', compact}: {label: string; done?: number; total?: number; unit?: string; compact?: boolean}) {
  const known = !!total && done !== undefined;
  const percent = known ? Math.min(100, Math.floor(done * 100 / total)) : undefined;
  return <div className={'ui-load' + (compact ? ' is-compact' : '')} role="status">
    <span className="ui-load-text">{label}{known && <b> {done.toLocaleString()} / {total.toLocaleString()}{unit}</b>}</span>
    <span className="ui-load-track" role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
      <i className={known ? undefined : 'is-moving'} style={known ? {transform:`scaleX(${percent! / 100})`} : undefined}/></span>
  </div>;
}
