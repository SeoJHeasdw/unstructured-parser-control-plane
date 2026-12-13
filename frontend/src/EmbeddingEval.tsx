import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { AlertCircle, ArrowDownWideNarrow, CheckCircle2, ChevronRight, CircleHelp, Pin, SlidersHorizontal, Play, Square } from 'lucide-react';
import { cancelRun, getConfig, getQuestions, getRun, getRunById, getSamples, listDocuments, planRun, sampleDocId, startRun } from './api/retrieval';
import type { Candidate, Combo, PlanResult, Preset, Question, QuestionKind, RetrievalConfig, RetrievalDoc, Run, Sample } from './api/retrieval';
import { Modal, Segmented } from './ui';
import { QUESTION_KIND_META, QUESTION_KINDS } from './retrieval/elements';
import { STORE, describeParams, errorText, fmtBytes, fmtInt, loadPresets, usesChat, usePersistent } from './retrieval/shared';
import { BASIS_LABEL, KIND_SHORT, METRICS, defaultCandidates, fmtMetric, isCandidate, metricLabel, metricsOf, modelName, normalizeCandidate, samePreset, specFor } from './retrieval/eval-common';
import type { Basis, KindKey, MetricKey } from './retrieval/eval-common';
import { ModelFacts } from './retrieval/eval-setup';
import { EvalConditions, type EvalSetup } from './retrieval/EvalConditions';
import { ResultModal } from './retrieval/eval-result';
import './retrieval.css';
import './embedding.css';

type Ui = { metric: MetricKey; basis: Basis; sort?: 'setup' | 'score'; pinnedModel?: string };
type Setup = EvalSetup;
type Pick = { candidateId: string; kind: KindKey };
type PlanState = { key: string; data: PlanResult | null; error: string | null };
type Dialog = 'conditions' | 'connection' | null;

const SETUP_KEY = `${STORE.candidates}:v3`;
const POLL_MS = 1500;
const PLAN_DELAY = 300;
const TOP_K = 10;
const COLS: KindKey[] = [...QUESTION_KINDS, 'all'];

export default function EmbeddingEval({ active }: { active: boolean }) {
  const [rawUi, setUi] = usePersistent<Ui>(STORE.evalUi, { metric: 'hit@5', basis: 'doc' });
  const ui: Ui = { metric: METRICS.some(m => m.key === rawUi.metric) ? rawUi.metric : 'hit@5', basis: rawUi.basis === 'span' ? 'span' : 'doc', sort: rawUi.sort === 'score' ? 'score' : 'setup', pinnedModel: rawUi.pinnedModel };
  const [setup, setSetup] = usePersistent<Setup>(SETUP_KEY, { candidates: null, docIds: null, presetId: null });
  const [config, setConfig] = useState<RetrievalConfig | null>(null);
  const [docs, setDocs] = useState<RetrievalDoc[]>([]);
  const [samples, setSamples] = useState<Sample[]>([]);
  const [questions, setQuestions] = useState<Question[] | null>(null);
  const [run, setRun] = useState<Run | null>(null);
  const [presets, setPresets] = useState<Preset[]>(loadPresets);
  const [ready, setReady] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [plan, setPlan] = useState<PlanState | null>(null);
  const [busy, setBusy] = useState(false);
  const [starting, setStarting] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [dialog, setDialog] = useState<Dialog>(null);
  const [pick, setPick] = useState<Pick | null>(null);
  const loaded = useRef(false);

  const load = useCallback(async () => {
    setLoadError(null);
    const [c, d, s, q, r] = await Promise.allSettled([getConfig(), listDocuments(), getSamples(), getQuestions(), getRun()]);
    if (c.status === 'fulfilled') setConfig(c.value); else setLoadError(errorText(c.reason));
    if (d.status === 'fulfilled') setDocs(d.value);
    if (s.status === 'fulfilled') setSamples(s.value);
    if (q.status === 'fulfilled') setQuestions(q.value.questions);
    if (r.status === 'fulfilled') setRun(r.value);
    setReady(true);
  }, []);
  useEffect(() => { if (active && !loaded.current) { loaded.current = true; void load(); } }, [active, load]);
  useEffect(() => { if (active) setPresets(loadPresets()); }, [active]);

  const running = run?.status === 'running';
  const runId = run?.id ?? null;
  useEffect(() => {
    if (!active || !running || !runId) return;
    let stopped = false;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      try {
        const next = await getRunById(runId, controller.signal);
        if (stopped) return;
        setRun(next);
        if (next?.status === 'running') timer = setTimeout(tick, POLL_MS);
      } catch {
        if (!stopped) timer = setTimeout(tick, POLL_MS * 3);
      }
    };
    timer = setTimeout(tick, POLL_MS);
    return () => { stopped = true; clearTimeout(timer); controller.abort(); };
  }, [active, running, runId]);

  const caps = config?.caps ?? run?.caps ?? null;
  const candidates = useMemo<Candidate[]>(() => Array.isArray(setup.candidates) ? setup.candidates.filter(isCandidate).map(normalizeCandidate) : defaultCandidates(config), [setup.candidates, config]);
  const preset = presets.find(p => p.id === setup.presetId) ?? presets.find(p => p.kind === 'element') ?? presets[0] ?? null;
  const docIds = useMemo(() => {
    const sampleIds = samples.map(s => sampleDocId(s.id));
    if (Array.isArray(setup.docIds)) { const known = new Set([...sampleIds, ...docs.map(d => d.id)]); return setup.docIds.filter(id => known.has(id)); }
    const asked = new Set((questions ?? []).map(q => q.doc_id));
    return [...sampleIds, ...docs.filter(d => asked.has(d.id)).map(d => d.id)].slice(0, caps?.max_documents ?? 200);
  }, [setup.docIds, samples, docs, questions, caps]);
  const sampleCount = docIds.filter(id => id.startsWith('sample:')).length;
  const models = [...new Set(candidates.map(c => c.model.trim()).filter(Boolean))];

  const planBody = useMemo(() => preset && docIds.length && models.length ? { doc_ids: docIds, preset, models } : null, [preset, docIds, models.join('\n')]); // eslint-disable-line react-hooks/exhaustive-deps
  const planKey = JSON.stringify([planBody, questions?.map(q => [q.doc_id, q.answer, q.kind])]);
  useEffect(() => {
    if (!active || !ready || !planBody) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      planRun(planBody, controller.signal).then(
        data => { if (!controller.signal.aborted) setPlan({ key: planKey, data, error: null }); },
        error => { if (!controller.signal.aborted) setPlan({ key: planKey, data: null, error: errorText(error) }); });
    }, PLAN_DELAY);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [active, ready, planKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const currentPlan = planBody && plan?.key === planKey ? plan : null;
  const planData = currentPlan?.data ?? null;
  const planPending = ready && !!planBody && !currentPlan;
  const planError = currentPlan?.error ?? planData?.errors[0] ?? null;
  const docSet = new Set(docIds);
  const activeQuestions = (questions ?? []).filter(q => docSet.has(q.doc_id));
  const questionTotal = activeQuestions.length;

  const connOk = (c: Candidate) => !!config?.connections.find(x => x.key === c.connection && x.configured);
  const reason = !config ? (loadError ?? (ready ? '설정을 불러오지 못했습니다' : null))
    : !config.configured ? '임베딩 연결이 없습니다'
    : !candidates.length ? '비교할 모델이 없습니다'
    : candidates.some(c => !c.model.trim()) ? '모델 ID가 빈 모델이 있습니다'
    : candidates.some(c => !connOk(c)) ? '연결이 없는 모델이 있습니다'
    : !preset ? '청킹이 없습니다'
    : !docIds.length ? '고른 문서가 없습니다'
    : questions === null ? '질문을 불러오지 못했습니다'
    : !questionTotal ? '고른 문서에 질문이 없습니다'
    : caps && questionTotal > caps.max_questions ? `질문은 한 번에 ${fmtInt(caps.max_questions)}개까지입니다` : null;
  const start = async () => {
    if (!preset) return;
    const generate = usesChat(preset.kind);
    if (generate && !window.confirm(`평가 문서 ${docIds.length}개의 문맥을 나누기 위해 아직 처리하지 않은 본문을 생성 모델로 보냅니다. 청크와 질문은 임베딩 모델로 보냅니다. 실행할까요?`)) return;
    setBusy(true); setStarting(true); setActionError(null); setPick(null);
    try { setRun(await startRun({ doc_ids: docIds, presets: [preset], ...(generate ? {generate:true} : {}), candidates, top_k: Math.max(TOP_K, caps?.top_k_min ?? TOP_K) })); }
    catch (error) { setActionError(errorText(error)); }
    finally { setBusy(false); setStarting(false); }
  };
  const cancel = async () => {
    setActionError(null);
    if (starting) {
      // 시작 요청이 끝나기 전(청킹·문장 임베딩 준비 중)에는 실행 ID가 없다: 서버의 준비 중 평가를 취소하면 시작 요청이 409로 끝난다.
      try { await cancelRun('current'); }
      catch (error) { setActionError(errorText(error)); }
      return;
    }
    if (!run) return;
    setBusy(true);
    try { await cancelRun(run.id); setRun(await getRunById(run.id)); }
    catch (error) { setActionError(errorText(error)); }
    finally { setBusy(false); }
  };

  const runPreset = run?.request.presets[0] ?? null;
  const shown = run && runPreset && samePreset(runPreset, preset) ? run : null;
  const comboOf = useCallback((candidate: Candidate): Combo | undefined => {
    if (!shown) return;
    const matches = (previous: Candidate) => previous.model === candidate.model.trim() && previous.connection === candidate.connection
      && previous.query_prefix === candidate.query_prefix && previous.doc_prefix === candidate.doc_prefix
      && (candidate.max_tokens === null || previous.max_tokens === candidate.max_tokens);
    const configured = shown.request.candidates.find(c => c.id === candidate.id && matches(c)) ?? shown.request.candidates.find(matches);
    return configured && shown.results.find(r => r.candidate_id === configured.id);
  }, [shown]);
  const valueOf = useCallback((combo: Combo | undefined, kind: KindKey) => {
    const v = metricsOf(combo, kind, ui.basis).metrics?.[ui.metric];
    return typeof v === 'number' && Number.isFinite(v) ? v : null;
  }, [ui.basis, ui.metric]);
  const best = useMemo(() => {
    const out = {} as Record<KindKey, number | null>;
    for (const k of COLS) {
      const values = candidates.map(c => valueOf(comboOf(c), k)).filter((v): v is number => v !== null);
      out[k] = values.length > 1 ? Math.max(...values) : null;
    }
    return out;
  }, [candidates, comboOf, valueOf]);
  const picked = pick && shown ? candidates.find(c => c.id === pick.candidateId) : undefined;
  const pickedCombo = picked ? comboOf(picked) : undefined;
  const otherDocs = !!shown && (shown.request.documents.length !== docIds.length || shown.request.documents.some(d => !docSet.has(d.id)));
  const otherQuestions = !!shown && questions !== null && (shown.questions.length !== questionTotal || shown.questions.some((previous, index) => {
    const q = activeQuestions[index];
    return previous.doc_id !== q.doc_id || previous.question !== q.question || previous.answer !== q.answer || (!!q.kind && q.kind !== previous.kind);
  }));
  const hasScores = candidates.some(c => valueOf(comboOf(c), 'all') !== null);
  const kindCount = (kind: QuestionKind) => hasScores && shown
    ? shown.questions.filter(question => question.kind === kind).length : planData?.questions.by_kind[kind] ?? null;
  const sortedRows = ui.sort === 'score' && hasScores ? [...candidates].sort((a, b) => (valueOf(comboOf(b), 'all') ?? -1) - (valueOf(comboOf(a), 'all') ?? -1)) : candidates;
  const rows = [...sortedRows.filter(c => c.id === ui.pinnedModel), ...sortedRows.filter(c => c.id !== ui.pinnedModel)];
  const runPresetLocal = runPreset ? presets.find(p => samePreset(p, runPreset)) ?? null : null;

  let status: { tone: '' | 'bad' | 'warn' | 'ok'; body: ReactNode };
  if (actionError) status = { tone: 'bad', body: actionError };
  else if (running && run) {
    const pct = run.progress.total > 0 ? Math.min(100, Math.round(run.progress.done / run.progress.total * 100)) : 0;
    status = { tone: '', body: <><span className="ee-progress" aria-hidden="true"><i style={{ width: `${pct}%` }} /></span>
      <span><b className="ee-num">{fmtInt(run.progress.done)} / {fmtInt(run.progress.total)}</b>{run.progress.phase ? ` · ${modelName(run.progress.phase)}` : ''}{run.progress.detail ? ` ${run.progress.detail}` : ''}</span></> };
  } else if (run?.status === 'failed') status = { tone: 'bad', body: run.error ?? '평가하지 못했습니다' };
  else if (reason) status = { tone: 'warn', body: <>{reason}
    {loadError && <button type="button" className="ee-link" onClick={() => void load()}>다시 불러오기</button>}
    {config && !config.configured && <button type="button" className="ee-link" aria-haspopup="dialog" onClick={() => openDialog('connection')}>연결 설정 방법 <ChevronRight size={14} aria-hidden="true" /></button>}
  </> };
  else if (run && !shown && runPreset) status = { tone: '', body: runPresetLocal
    ? <>이전 결과는 {runPreset.name} 기준<button type="button" className="ee-link" onClick={() => setSetup(prev => ({ ...prev, presetId: runPresetLocal.id }))}>그 청킹으로 보기</button></>
    : `이전 결과 · ${runPreset.name} 기준` };
  else if (planError) status = { tone: 'warn', body: `청크를 계산하지 못했습니다 · ${planError}` };
  else if (shown) status = { tone: shown.status === 'cancelled' ? '' : 'ok', body: `${shown.status === 'cancelled' ? '평가 취소' : '최근 측정'} · ${fmtTime(shown.finished_at ?? shown.created_at)}` };
  else status = { tone: '', body: ready ? '평가 실행 준비 완료' : '평가 구성을 불러오는 중입니다' };

  const docsLabel = [sampleCount ? `예시 ${sampleCount}` : '', docIds.length - sampleCount ? `실제 ${docIds.length - sampleCount}` : ''].filter(Boolean).join(' · ') || '없음';
  const openDialog = setDialog;

  return <div className="ee-root">
    <section className="ee-bar" aria-label="평가 설정과 실행">
      <div className="conditions-summary"><div><h2>{preset?.name ?? '청킹 전략 미선택'}</h2><p>문서 {docsLabel} · 질문 {fmtInt(questionTotal)}개 · 모델 {fmtInt(candidates.length)}개</p>
        {preset && <small>{describeParams(preset.params)}</small>}</div><button className="ee-btn" disabled={!ready} aria-haspopup="dialog" onClick={() => openDialog('conditions')}><SlidersHorizontal size={17}/>평가 조건</button></div>
      <div className="ee-run">
        <span className={`ee-status${status.tone ? ` is-${status.tone}` : ''}`} role="status">
          {!running && <span className="ee-status-glyph">{status.tone === 'ok' ? <CheckCircle2 size={17} aria-hidden="true" /> : status.tone ? <AlertCircle size={17} aria-hidden="true" /> : <CircleHelp size={17} aria-hidden="true" />}</span>}
          {status.body}
        </span>
        {starting
          ? <button type="button" className="ee-btn is-danger" onClick={cancel}><Square size={15} aria-hidden="true" />준비 취소</button>
          : running
          ? <button type="button" className="ee-btn is-danger" onClick={cancel} disabled={busy}><Square size={15} aria-hidden="true" />평가 취소</button>
          : <button type="button" className="ee-btn is-primary" onClick={start} disabled={!config || !!reason || busy}><Play size={16} aria-hidden="true" />평가 실행</button>}
      </div>
    </section>

    <section className="ee-board" aria-label="모델 비교">
      <div className="ee-board-head"><div><h2>모델 비교</h2><p>{hasScores ? '정확도를 선택하면 질문별 순위와 근거 청크를 볼 수 있습니다.' : '평가를 실행하면 본문·표·그림 질문의 정확도를 비교할 수 있습니다.'}</p></div>
        {hasScores && <button type="button" className="ee-btn" aria-pressed={ui.sort === 'score'} onClick={() => setUi(prev => ({ ...prev, sort: ui.sort === 'score' ? 'setup' : 'score' }))}><ArrowDownWideNarrow size={16} aria-hidden="true" />전체 점수순</button>}
      </div>
      {shown && (otherDocs || otherQuestions) && <p className="ee-board-note"><CircleHelp size={16} aria-hidden="true" />정확도는 이전 {otherDocs && otherQuestions ? '문서와 질문' : otherDocs ? '문서' : '질문'} 구성으로 측정한 결과입니다. {shown.request.documents.map(d => d.name).join(', ')} · 질문 {fmtInt(shown.questions.length)}개</p>}
      <div className="ee-board-bar">
        <div className="ee-control"><span>정확도 지표</span><Segmented label="지표" value={ui.metric} onChange={metric => setUi(prev => ({ ...prev, metric }))} options={METRICS.map(m => ({ id: m.key, label: m.label }))} /></div>
        <div className="ee-control"><span>채점 기준</span><Segmented label="기준" value={ui.basis} onChange={basis => setUi(prev => ({ ...prev, basis }))} options={(['doc', 'span'] as Basis[]).map(b => ({ id: b, label: BASIS_LABEL[b] }))} /></div>
      </div>
      <div className="ee-scroll" tabIndex={0} role="region" aria-label="모델 점수와 입력 한도">
        <table className="ee-table" aria-label="모델별 정확도와 운영 지표">
          <colgroup><col className="ee-c-model" />{COLS.map(k => <col key={k} className="ee-c-acc" />)}<col className="ee-c-over" /><col className="ee-c-size" /><col className="ee-c-lat" /></colgroup>
          <thead><tr>
            <th scope="col">모델</th>
            {QUESTION_KINDS.map(k => <th scope="col" key={k} className="is-num"><i className="ee-sw" style={{ background: QUESTION_KIND_META[k].color }} />{QUESTION_KIND_META[k].label}
              {kindCount(k) !== null && <span className="ee-th-count">{fmtInt(kindCount(k))}</span>}</th>)}
            <th scope="col" className="is-num">전체</th>
            <th scope="col" className="is-num is-gap">입력 한도 초과 청크</th>
            <th scope="col" className="is-num">벡터 용량</th>
            <th scope="col" className="is-num">지연</th>
          </tr></thead>
          <tbody>{rows.map(c => {
            const spec = specFor(config?.specs, c.model);
            const pm = planData?.models.find(m => m.model === c.model.trim());
            const combo = comboOf(c);
            const storage = pm?.storage_bytes ?? null;
            const customLimit = c.max_tokens !== null && c.max_tokens !== pm?.max_tokens;
            return <tr key={c.id}>
              <th scope="row"><div className="ee-model"><button className="ee-pin" aria-pressed={ui.pinnedModel === c.id} aria-label={`${modelName(c.model)} 상단 고정`}
                  onClick={() => setUi(prev => ({...prev, pinnedModel:prev.pinnedModel === c.id ? undefined : c.id}))}><b>{modelName(c.model)}</b><Pin size={13}/></button><ModelFacts spec={spec} dims={pm?.dims} limit={c.max_tokens ?? pm?.max_tokens} /></div></th>
              {combo?.status === 'failed' ? <td colSpan={COLS.length} className="ee-failed">평가하지 못했습니다{combo.error ? ` · ${combo.error}` : ''}</td>
                : COLS.map(k => {
                  const m = metricsOf(combo, k, ui.basis);
                  const v = valueOf(combo, k);
                  const none = m.questions === 0 || (m.questions === null && k !== 'all' && kindCount(k) === 0);
                  if (v === null) return <td key={k} className="is-num ee-empty">{none && (planData?.questions.total ?? 0) > 0 ? '질문 없음' : combo && m.questions ? '구절 없음' : <Dash />}</td>;
                  const label = `${modelName(c.model)} · ${k === 'all' ? '전체' : KIND_SHORT[k]} · ${metricLabel(ui.metric)} ${fmtMetric(ui.metric, v)}`;
                  return <td key={k} className="is-num ee-hit">
                    <button type="button" className={`ee-cell${best[k] !== null && v === best[k] ? ' is-best' : ''}`} aria-label={label}
                      onClick={() => setPick({ candidateId: c.id, kind: k })}>
                      {best[k] !== null && v === best[k] && <small>최고</small>}<span className="ee-val">{fmtMetric(ui.metric, v)}</span>
                    </button>
                  </td>;
                })}
              {!pm || pm.max_tokens === null || customLimit ? <td className="is-num is-gap ee-empty"><Dash /></td>
                : <td className={`is-num is-gap${pm.over_limit > 0 ? ' ee-over' : ' ee-zero'}`}>{fmtInt(pm.over_limit)}</td>}
              {storage === null ? <td className="is-num ee-empty"><Dash /></td> : <td className="is-num">{fmtBytes(storage)}</td>}
              {combo?.latency_ms != null ? <td className="is-num">{fmtInt(combo.latency_ms)} ms</td> : <td className="is-num ee-empty"><Dash /></td>}
            </tr>;
          })}</tbody>
        </table>
        {!candidates.length && <div className="ee-none"><p>비교할 모델이 없습니다.</p><button type="button" className="ee-btn" onClick={() => openDialog('conditions')}>비교 대상 고르기</button></div>}
      </div>
      {planPending && <p className="ee-foot">현재 구성으로 청크 수와 예상 벡터 용량을 계산하고 있습니다.</p>}
      {planData && planData.chunks > 0 && <p className="ee-foot">청크 {fmtInt(planData.chunks)}개 · 중앙값 {fmtInt(planData.median_chunk_tokens)}토큰 · 가장 긴 청크 {fmtInt(planData.max_chunk_tokens)}토큰</p>}
    </section>


    {dialog === 'connection' && <Modal open title="임베딩 연결 설정" size="sm" onClose={() => setDialog(null)}
      subtitle="서버의 .env에서 임베딩 게이트웨이를 지정하세요."
      footer={<button type="button" className="ee-btn is-primary" onClick={() => { setDialog(null); void load(); }}>설정 다시 읽기</button>}>
      <dl className="ee-connection-guide">
        <div><dt><code>EMBED_BASE_URL</code></dt><dd>임베딩 API를 제공하는 게이트웨이 주소</dd></div>
        <div><dt><code>EMBED_API_KEY</code></dt><dd>인증을 사용하는 게이트웨이의 API 키</dd></div>
        <div><dt><code>EMBED_MODELS</code></dt><dd>사용할 모델 ID를 쉼표로 구분해 입력</dd></div>
      </dl>
      <p className="ee-quiet">설정을 저장하고 앱 서버를 다시 시작한 뒤 설정을 다시 읽으세요.</p>
    </Modal>}
    {shown && pick && pickedCombo && <ResultModal key={`${pickedCombo.key}:${pick.kind}`} run={shown} combo={pickedCombo} kind={pick.kind} metric={ui.metric} basis={ui.basis} onClose={() => setPick(null)} />}
    {active && dialog === 'conditions' && <EvalConditions setup={setup} docIds={docIds} candidates={candidates} questions={questions} docs={docs}
      samples={samples} config={config} presets={presets} preset={preset} onClose={() => setDialog(null)}
      onApply={(next, updated) => { setSetup(next); setQuestions(updated); setDialog(null); }}/>}
  </div>;
}

/** 아직 값이 없는 칸. 글자보다 옅게 둬서 값이 있는 칸이 먼저 읽히게 한다. */
const Dash = () => <span className="ee-dash">미측정</span>;

function fmtTime(iso: string | null | undefined) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const p = (n: number) => String(n).padStart(2, '0');
  return `${p(d.getMonth() + 1)}.${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}
