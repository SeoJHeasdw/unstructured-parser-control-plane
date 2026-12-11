import { useEffect, useId, useState } from 'react';
import { ArrowUpRight, Check, LoaderCircle, RotateCcw } from 'lucide-react';
import { getParseSettings, saveParseSettings } from './api/live';
import type { ParsePolicy, PolicyKey } from './api/live';
import { WorkspaceLink } from './WorkspaceLink';
import type { WorkspaceRoute } from './navigation';
import './parseSettings.css';

const ORIGIN: Record<ParsePolicy['origin'], string> = { saved: '이 화면에서 저장', env: '.env 값', default: '추천 기본값' };

/** '빼기 — Excel 화면에 보이는 칸만' → ['빼기', 'Excel 화면에 보이는 칸만'] */
function split(label: string): [string, string] {
  const at = label.indexOf(' — ');
  return at < 0 ? [label, ''] : [label.slice(0, at), label.slice(at + 3)];
}

function PolicyRow({ policy, busy, saving, saved, target, onChange, onNavigate }: {
  policy: ParsePolicy; busy: boolean; saving: boolean; saved: boolean; target: boolean;
  onChange: (value: string | null) => void; onNavigate: (route: WorkspaceRoute) => void;
}) {
  const name = useId();
  const off = policy.value !== policy.default;
  return <section id={`ps-${policy.key}`} className={'ps-row' + (off ? ' is-off' : '') + (target ? ' is-target' : '')} aria-labelledby={`${name}-label`}>
    <div className="ps-what">
      <div className="ps-name"><h3 id={`${name}-label`}>{policy.label}</h3><span className="ps-formats">{policy.formats.join(' · ')}</span></div>
      <p className="ps-reason"><span>추천 이유</span>{policy.reason}</p>
      {!policy.checked_by_source && <p className="ps-note">자동 대조의 원본 글자는 이 값을 따르지 않습니다(원본에 없는 글).</p>}
      {!!policy.edge_cases?.length && <p className="ps-cases">{policy.edge_cases.map(item =>
        <WorkspaceLink key={item.id} to={{ page: 'edgecases', edge: item.id }} onNavigate={onNavigate} data-tip="엣지 케이스에서 이 함정과 근거 시험 보기">
          엣지 케이스 · {item.title}<ArrowUpRight size={12} aria-hidden="true" /></WorkspaceLink>)}</p>}
    </div>
    <div className="ps-choices" role="radiogroup" aria-labelledby={`${name}-label`} aria-busy={saving || undefined}>
      {policy.choices.map(choice => {
        const [head, tail] = split(choice.label);
        const on = policy.value === choice.value;
        return <label key={choice.value} className={'ps-choice' + (on ? ' is-on' : '')}>
          <input type="radio" name={name} value={choice.value} checked={on} disabled={busy} onChange={() => onChange(choice.value)} />
          <span className="ps-choice-text"><b>{head}</b>{tail && <small>{tail}</small>}</span>
          {choice.value === policy.default && <em className="ps-recommended">추천</em>}
        </label>;
      })}
    </div>
    <div className="ps-state">
      <span className={'ps-origin is-' + policy.origin}>{ORIGIN[policy.origin]}</span>
      {off && <span className="ps-off">추천과 다름</span>}
      {saving && <span className="ps-saving"><LoaderCircle size={13} className="ui-spin" aria-hidden="true" />저장 중</span>}
      {saved && !saving && <span className="ps-saved" role="status"><Check size={13} aria-hidden="true" />저장함 · 새 파싱부터</span>}
      {policy.origin === 'saved' && <button type="button" className="ps-reset" disabled={busy} onClick={() => onChange(null)}
        data-tip={'저장값을 지우면 .env 값이나 추천 기본값으로 돌아갑니다'}><RotateCcw size={13} aria-hidden="true" />저장값 지우기</button>}
    </div>
  </section>;
}

/** 파싱 설정: 문서마다 답이 갈릴 수 있는 처리(숨김·접힘·메모·메일 대체 본문 등)의 기본값. 항목은 서버(app/parse_policy.py) 목록 그대로. */
export default function ParseSettings({ active = true, focus, onNavigate }: { active?: boolean; focus?: string; onNavigate: (route: WorkspaceRoute) => void }) {
  const [policies, setPolicies] = useState<ParsePolicy[]>();
  const [error, setError] = useState<string>();
  const [saving, setSaving] = useState<PolicyKey>();
  const [saved, setSaved] = useState<PolicyKey>();
  const [onlyOff, setOnlyOff] = useState(false);
  useEffect(() => {
    if (!active) { setSaved(undefined); return; }
    const controller = new AbortController();
    getParseSettings(controller.signal).then(next => { setPolicies(next); setError(undefined); }).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : '파싱 설정을 읽지 못했습니다.');
    });
    return () => controller.abort();
  }, [active]);
  useEffect(() => {
    if (!focus || !policies?.some(policy => policy.key === focus)) return;
    setOnlyOff(false);
    const frame = requestAnimationFrame(() => document.getElementById(`ps-${focus}`)?.scrollIntoView?.({ block: 'center' }));
    return () => cancelAnimationFrame(frame);
  }, [focus, policies]);
  async function change(policy: ParsePolicy, value: string | null) {
    setSaving(policy.key); setSaved(undefined); setError(undefined);
    try {
      setPolicies(await saveParseSettings({ [policy.key]: value }));
      setSaved(policy.key);
    } catch (reason) {
      setError(`${policy.label}: ${reason instanceof Error ? reason.message : '저장하지 못했습니다.'}`);
    } finally {
      setSaving(undefined);
    }
  }
  const off = policies?.filter(policy => policy.value !== policy.default) ?? [];
  const count = (origin: ParsePolicy['origin']) => policies?.filter(policy => policy.origin === origin).length ?? 0;
  const shown = onlyOff ? (policies ?? []).filter(policy => policy.value !== policy.default || policy.key === saved) : policies ?? [];
  const groups = [...new Set(shown.map(policy => policy.group))];
  return <div className="ps-root">
    <p className="ps-intro">문서마다 답이 갈릴 수 있는 처리의 기본값입니다. 고르면 바로 저장되고 <b>새로 파싱하는 문서</b>부터 쓰입니다. 이미 만든 결과는 다시 파싱해야 바뀌고,
      한 문서만 다르게 하려면 문서 상세 자동 대조 칸의 '파싱 옵션'에서 고릅니다. 실행마다 쓴 값은 판정 근거에 남습니다.</p>
    {policies && <div className="ps-summary">
      <span><b className="ui-num">{policies.length}</b>개 항목</span>
      <span className={off.length ? 'is-off' : ''}>추천과 다름 <b className="ui-num">{off.length}</b></span>
      <span>이 화면에서 저장 <b className="ui-num">{count('saved')}</b></span>
      {count('env') > 0 && <span>.env 값 <b className="ui-num">{count('env')}</b></span>}
      <label className="ps-filter"><input type="checkbox" checked={onlyOff} disabled={!off.length && !onlyOff} onChange={event => setOnlyOff(event.target.checked)} />추천과 다른 항목만</label>
    </div>}
    {error && <p className="ps-message is-error" role="alert">{error}</p>}
    {!policies && !error && <p className="ps-message" role="status"><LoaderCircle size={14} className="ui-spin" aria-hidden="true" />파싱 설정을 불러오는 중입니다.</p>}
    {policies && !shown.length && <p className="ps-message">추천과 다른 항목이 없습니다.</p>}
    {groups.length > 0 && <div className="ps-table">
      <div className="ps-head" aria-hidden="true"><span>항목</span><span>값</span><span>지금 값</span></div>
      {groups.map(group => <section key={group} className="ps-group" aria-label={group}>
        <h2>{group}</h2>
        {shown.filter(policy => policy.group === group).map(policy => <PolicyRow key={policy.key} policy={policy} busy={saving !== undefined}
          saving={saving === policy.key} saved={saved === policy.key} target={focus === policy.key} onChange={value => change(policy, value)} onNavigate={onNavigate} />)}
      </section>)}
    </div>}
  </div>;
}
