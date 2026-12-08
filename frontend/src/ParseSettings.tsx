import { useEffect, useId, useState } from 'react';
import { LoaderCircle, RotateCcw } from 'lucide-react';
import { getParseSettings, saveParseSettings } from './api/live';
import type { ParsePolicy, PolicyKey } from './api/live';
import './parseSettings.css';

const ORIGIN: Record<ParsePolicy['origin'], string> = { saved: '이 화면에서 저장한 값', env: '.env 값', default: '추천 기본값' };

function PolicyItem({ policy, busy, onChange }: { policy: ParsePolicy; busy: boolean; onChange: (value: string | null) => void }) {
  const name = useId();
  return <fieldset className="ps-item" disabled={busy}>
    <legend><strong>{policy.label}</strong><span className="ps-formats">{policy.formats.join(' · ')}</span></legend>
    <div className="ps-choices">
      {policy.choices.map(choice => <label key={choice.value} className={'ps-choice' + (policy.value === choice.value ? ' is-on' : '')}>
        <input type="radio" name={name} value={choice.value} checked={policy.value === choice.value}
          onChange={() => onChange(choice.value)} />
        <span>{choice.label}</span>
        {choice.value === policy.default && <em className="ui-pill is-accent">추천</em>}
      </label>)}
    </div>
    <p className="ps-reason">추천 이유 · {policy.reason}</p>
    <footer>
      <span className={'ps-origin is-' + policy.origin}>지금 값: {ORIGIN[policy.origin]}</span>
      {policy.origin === 'saved' && <button type="button" className="button-secondary" onClick={() => onChange(null)}>
        <RotateCcw size={13} aria-hidden="true" />저장값 지우기</button>}
    </footer>
  </fieldset>;
}

/** 파싱 설정: 문서마다 답이 갈릴 수 있는 처리(숨김·접힘·메모·메일 대체 본문 등)의 기본값. 항목은 서버(app/parse_policy.py) 목록 그대로. */
export default function ParseSettings() {
  const [policies, setPolicies] = useState<ParsePolicy[]>();
  const [error, setError] = useState<string>();
  const [saving, setSaving] = useState<PolicyKey>();
  const [saved, setSaved] = useState<string>();
  useEffect(() => {
    const controller = new AbortController();
    getParseSettings(controller.signal).then(setPolicies).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : '파싱 설정을 읽지 못했습니다.');
    });
    return () => controller.abort();
  }, []);
  async function change(policy: ParsePolicy, value: string | null) {
    setSaving(policy.key); setSaved(undefined); setError(undefined);
    try {
      setPolicies(await saveParseSettings({ [policy.key]: value }));
      setSaved(`${policy.label}: ${value === null ? '저장값을 지웠습니다' : '저장했습니다'}. 새로 파싱하는 문서부터 적용됩니다.`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '저장하지 못했습니다.');
    } finally {
      setSaving(undefined);
    }
  }
  const groups = [...new Set(policies?.map(policy => policy.group) ?? [])];
  return <div className="ps-root">
    <p className="ps-intro">문서마다 답이 갈릴 수 있는 처리의 기본값입니다. <b>새로 파싱하는 문서</b>에 쓰이고, 이미 만든 결과는 문서에서 다시 파싱해야 바뀝니다.
      한 문서만 다르게 하려면 문서 상세의 자동 대조 칸에 있는 '파싱 옵션'에서 고르세요. 실행마다 쓴 값이 판정 근거에 남고, 자동 대조도 그 값으로 원본을 읽습니다.</p>
    {error && <p className="ps-message is-error" role="alert">{error}</p>}
    {saved && <p className="ps-message" role="status">{saved}</p>}
    {!policies && !error && <p className="ps-message" role="status"><LoaderCircle size={14} className="ui-spin" aria-hidden="true" />파싱 설정을 불러오는 중입니다.</p>}
    {groups.map(group => <section key={group} className="ps-group" aria-label={group}>
      <h2>{group}</h2>
      {policies!.filter(policy => policy.group === group).map(policy =>
        <PolicyItem key={policy.key} policy={policy} busy={saving !== undefined} onChange={value => change(policy, value)} />)}
    </section>)}
  </div>;
}
