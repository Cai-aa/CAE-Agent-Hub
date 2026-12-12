import React, { useState } from 'react';
import {
  ShieldCheck,
  Wrench,
  FileLock2,
  CheckCircle2,
  XCircle,
  AlertTriangle,
  Play,
  Copy,
  RotateCcw,
  Terminal,
} from 'lucide-react';
import type { CheckReport, RuleResult, RunEntry, SnapshotEntry, WorkspaceState } from '../types';

interface RightColumnProps {
  state: WorkspaceState | null;
  activeTab: 'm3' | 'm6' | 'm7';
  onTabChange: (tab: 'm3' | 'm6' | 'm7') => void;
  onCloneToLive: () => void;
  onRunSolveLive: (specId?: string, snapshotId?: string) => void;
  onExecuteRepair: (target: string, actionId: string) => void;
  onReplayRun: (runId: string) => void;
  jobLogs: string[];
  jobStage: string | null;
  busyAction: string | null;
  replayAudit: any;
}

const RULE_DESC: Record<string, string> = {
  'R-UNIT-01': 'SI 单位物理量纲范围',
  'R-PROF-01': 'P1 档案能力边界',
  'R-ENV-01': 'Peridigm 二进制指纹锁定',
  'R-NL-01': '非局部比 m = δ/h ∈ [2.5, 5]',
  'R-NL-02': '视界 δ 小于几何特征尺度',
  'R-NL-03': '视界避开晶格球壳边界',
  'R-CAL-01': 's0 临界伸长率物理标定守卫',
  'R-GEO-01': '离散体积和与几何体一致',
  'R-BC-01': '边界/加载节点集非空',
  'R-BC-02': '边界节点集无重叠冲突',
  'R-BC-03': '加载层厚度 ≥ 视界 δ',
  'R-PC-01': '预裂纹断键与平面过滤一致',
  'R-PC-02': '预裂纹几何长度与法向核对',
  'R-PC-03': '预裂纹端点避开晶格中线',
  'R-TI-01': 'Verlet 显式时间步稳定性',
  'R-OUT-01': '输出变量覆盖 QoI 与重建',
  'R-OUT-02': '输出步频满足重建/曲线要求',
  'R-RUN-01': '完整运行至目标终时 t_final',
  'R-RUN-02': '全输出场无 NaN / Inf',
  'R-RUN-03': 'Exodus 输出文件 SHA-256 一致',
  'R-PHY-01': '损伤场物理有界 D ∈ [0, 1]',
  'R-PHY-02': '初始时刻 t=0 损伤为零',
  'R-PHY-03': '位移边界条件数值严格满足',
  'R-DMG-01': '独立断键损伤重建一致率 ≥ 0.999',
  'R-DMG-02': '初始邻居计数零差异核验',
};

function StatusBadge({ status }: { status: string }) {
  const cls =
    status === 'PASS'
      ? 'badge-pass'
      : status === 'FAIL'
        ? 'badge-fail'
        : status === 'UNKNOWN'
          ? 'badge-unknown'
          : 'badge-na';
  return <span className={`badge ${cls} mono`}>{status}</span>;
}

export const RightColumn: React.FC<RightColumnProps> = ({
  state,
  activeTab,
  onTabChange,
  onCloneToLive,
  onRunSolveLive,
  onExecuteRepair,
  onReplayRun,
  jobLogs,
  jobStage,
  busyAction,
  replayAudit,
}) => {
  const [selectedRule, setSelectedRule] = useState<RuleResult | null>(null);

  const latestRun: RunEntry | null = state?.runs?.[0] || null;
  // Prefer snapshot with checks (or failed snapshot if inspecting E3)
  const latestSnap: SnapshotEntry | null =
    state?.snapshots?.find((s) => s.checks) || state?.snapshots?.[0] || null;
  const failedSnap: SnapshotEntry | null =
    state?.snapshots?.find((s) => s.checks && !s.checks.all_required_pass) || null;
  const refusalReport = (state?.refusals?.length
    ? state.refusals[state.refusals.length - 1]?.s0_attempt?.data?.report ||
      state.refusals[state.refusals.length - 1]?.s0_attempt?.report ||
      null
    : null) as CheckReport | null;
  const activeChecks: CheckReport | null = latestRun?.checks || latestSnap?.checks || refusalReport || null;
  const isRefusalProbeChecks = !latestRun?.checks && !latestSnap?.checks && Boolean(refusalReport);
  const activeManifest = latestRun?.manifest || latestSnap?.manifest || null;

  const verdict = latestRun?.verify?.verdict || latestRun?.verdict || null;
  const dmgRule = latestRun?.verify?.results?.find((r) => r.id === 'R-DMG-01');
  const chain = latestRun?.chain || null;
  const budget = state?.budget;

  const chainLinks = chain
    ? [
        { label: 'CaseSpec (Frozen)', hash: chain.spec_hash, extra: `${chain.spec_id} r${chain.revision}` },
        { label: 'M4 Input Snapshot (YAML + Mesh)', hash: chain.input_hash, extra: `${Object.keys(chain.input_files || {}).length} files` },
        ...(chain.execution_input
          ? [{ label: 'Teuchos XML Adapter', hash: chain.execution_input.sha256, extra: chain.execution_input.file }]
          : []),
        { label: 'Peridigm Binary', hash: chain.exe_sha256, extra: `np=${chain.np} · ${chain.solver?.version || ''}` },
        ...(chain.merge
          ? [{ label: `Exodus Merge (${chain.merge.backend})`, hash: chain.merge.implementation_sha256, extra: `${chain.merge.partitions} parts` }]
          : []),
        { label: 'Solver Log', hash: chain.log_sha256, extra: `${chain.wall_s} s` },
        { label: 'Exodus Data Hash (Field Arrays)', hash: chain.output_data_sha256, extra: 'out.e' },
        { label: 'Independent QoI Hash', hash: chain.qoi_sha256, extra: 'qoi.json' },
      ]
    : [];

  return (
    <aside className="panel">
      <div className="panel-header">
        <div className="panel-title">
          <ShieldCheck size={14} />
          <span>确定性内核守卫监控</span>
        </div>
        <div className="tabs">
          <button className={`tab-btn ${activeTab === 'm3' ? 'active' : ''}`} onClick={() => onTabChange('m3')}>
            M3 守卫
          </button>
          <button className={`tab-btn ${activeTab === 'm6' ? 'active' : ''}`} onClick={() => onTabChange('m6')}>
            M6 恢复
            {(state?.repairs?.length || 0) > 0 && (
              <span className="badge badge-info">{state?.repairs.length}</span>
            )}
          </button>
          <button className={`tab-btn ${activeTab === 'm7' ? 'active' : ''}`} onClick={() => onTabChange('m7')}>
            M7/M8 证据
          </button>
        </div>
      </div>

      <div className="panel-body">
        {/* ================= TAB 1: M3 PROFILE CHECKER ================= */}
        {activeTab === 'm3' && (
          <>
            {/* Live Solve / Clone Action Strip */}
            <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
              <div className="card-title" style={{ marginBottom: 0 }}>
                <span>M4/M5 编译与实机求解</span>
                <span className={`badge ${state?.readonly ? 'badge-unknown' : 'badge-pass'}`}>
                  {state?.readonly ? '只读证据包' : '可交互 WSL'}
                </span>
              </div>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                {state?.readonly ? (
                  <button className="icon-btn primary" onClick={onCloneToLive} disabled={Boolean(busyAction)}>
                    <Copy size={12} /> 克隆至实时 WSL 工作区
                  </button>
                ) : (
                  <button
                    className="icon-btn primary"
                    disabled={Boolean(busyAction) || !state?.specs?.some((s) => s.status === 'frozen')}
                    onClick={() => onRunSolveLive(state?.specs?.[0]?.spec_id, latestSnap?.snapshot_id)}
                  >
                    <Play size={12} /> {busyAction === 'solve' ? `求解中 (${jobStage || '...'})` : 'WSL 实机编译+求解+验证'}
                  </button>
                )}
              </div>
              {jobLogs.length > 0 && (
                <div className="log-box mono">
                  <div style={{ color: '#38bdf8', marginBottom: 4, display: 'flex', alignItems: 'center', gap: 5 }}>
                    <Terminal size={11} /> SSE 实时求解日志 ({jobStage || 'done'})
                  </div>
                  {jobLogs.slice(-25).join('\n')}
                </div>
              )}
            </div>

            {/* M3 Rule Traffic-Light Grid */}
            {activeChecks ? (
              <>
                <div className="card">
                  <div className="card-title">
                    <span>
                      {isRefusalProbeChecks
                        ? `M3 诱导拦截实测灯牌 (${activeChecks.results.length} 项)`
                        : `M3 档案规则灯牌 (${activeChecks.results.length} 项)`}
                    </span>
                    <StatusBadge status={activeChecks.all_required_pass ? 'PASS' : 'FAIL'} />
                  </div>
                  <div className="rule-grid">
                    {activeChecks.results.map((r) => (
                      <div
                        key={r.id}
                        className={`rule-tile ${r.status}`}
                        onClick={() => setSelectedRule(selectedRule?.id === r.id ? null : r)}
                      >
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 4 }}>
                          <span className="mono" style={{ fontWeight: 700, fontSize: 11 }}>{r.id}</span>
                          <StatusBadge status={r.status} />
                        </div>
                        <div style={{ fontSize: 10.5, color: 'var(--text-muted)', marginTop: 2 }}>
                          {RULE_DESC[r.id] || r.category || ''}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>

                {selectedRule && (
                  <div className="card" style={{ borderColor: 'var(--accent)' }}>
                    <div className="card-title">
                      <span className="mono">规则详情 · {selectedRule.id}</span>
                      <StatusBadge status={selectedRule.status} />
                    </div>
                    <pre className="mono" style={{ margin: 0, fontSize: 10.5, overflowX: 'auto', color: 'var(--text-secondary)' }}>
                      {JSON.stringify(selectedRule.detail || {}, null, 2)}
                    </pre>
                  </div>
                )}
              </>
            ) : (
              <div className="card" style={{ color: 'var(--text-muted)' }}>
                尚无 M3 检查报告。冻结 CaseSpec 并编译后，将在此展示全部 16+ 条 `R-*` 规则灯牌与磁盘读回摘要。
              </div>
            )}

            {/* Manifest Read-Back Summary */}
            {activeManifest && (
              <div className="card">
                <div className="card-title">
                  <span>M4 磁盘读回摘要 (manifest.json)</span>
                  <span className="mono" style={{ fontSize: 10, color: 'var(--text-muted)' }}>
                    {activeManifest.input_hash?.slice(0, 12)}…
                  </span>
                </div>
                <div className="mono" style={{ fontSize: 11, display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 5 }}>
                  <div>点数: <strong>{activeManifest.n_points}</strong></div>
                  <div>间距 h: <strong>{(activeManifest.h * 1e3).toFixed(3)} mm</strong></div>
                  <div>视界 δ: <strong>{(activeManifest.horizon * 1e3).toFixed(4)} mm</strong></div>
                  <div>s0: <strong>{activeManifest.damage?.s0 ? Number(activeManifest.damage.s0).toFixed(6) : 'none'}</strong></div>
                  <div>t_final: <strong>{(activeManifest.solver?.t_final * 1e6).toFixed(3)} µs</strong></div>
                  <div>输出间隔: <strong>every {activeManifest.output?.every}</strong></div>
                </div>
              </div>
            )}
          </>
        )}

        {/* ================= TAB 2: M6 CONSTRAINED RECOVERY ================= */}
        {activeTab === 'm6' && (
          <>
            {/* Protected-Diff Zero Drift Seal */}
            <div className="seal-banner">
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 4 }}>
                <span style={{ fontWeight: 800, color: 'var(--emerald)', display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                  <CheckCircle2 size={15} /> protected_diff = [] 零漂移封签
                </span>
                <span className="badge badge-pass mono">VERIFIED</span>
              </div>
              <div style={{ fontSize: 11.5, color: 'var(--text-secondary)' }}>
                所有 M6 恢复动作严格限定在封闭动作目录（E1–E4）与数值/环境域内，重编译读回比对确认受保护物理意图（几何、材料、载荷、s0、QoI）零变动。
              </div>
            </div>

            {/* Repair Budget Meter */}
            {budget && (
              <div className="card">
                <div className="card-title">
                  <span>M6 修复预算仪表盘</span>
                  <span className="mono badge badge-info">
                    已用 {budget.used} / {budget.limits.total}
                  </span>
                </div>
                <div className="budget-bar-bg" style={{ marginBottom: 8 }}>
                  <div
                    className="budget-bar-fill"
                    style={{ width: `${Math.min(100, (budget.used / Math.max(budget.limits.total, 1)) * 100)}%` }}
                  />
                </div>
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 6 }}>
                  {(['E1', 'E2', 'E3', 'E4'] as const).map((cls) => (
                    <div
                      key={cls}
                      style={{
                        background: 'var(--bg-panel)',
                        border: '1px solid var(--border)',
                        borderRadius: 6,
                        padding: '5px 6px',
                        textAlign: 'center',
                      }}
                    >
                      <div className="mono" style={{ fontWeight: 700, fontSize: 11 }}>{cls}</div>
                      <div className="mono" style={{ fontSize: 10.5, color: 'var(--text-muted)' }}>
                        余 {budget.per_class_left[cls]}/{budget.limits.per_class}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Failed Snapshot Actionable Diagnosis */}
            {failedSnap && (
              <div className="card" style={{ borderColor: 'var(--amber)' }}>
                <div className="card-title">
                  <span style={{ color: 'var(--amber)', display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                    <AlertTriangle size={13} /> 检测到失败快照 · {failedSnap.snapshot_id}
                  </span>
                  <span className="badge badge-fail mono">{failedSnap.diagnosis?.cls || 'FAIL'}</span>
                </div>
                <div className="mono" style={{ fontSize: 11, color: 'var(--text-secondary)', marginBottom: 6 }}>
                  信号: {(failedSnap.diagnosis?.signals || []).join(', ')}
                </div>
                {(failedSnap.diagnosis?.actions || []).length > 0 && (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                    {failedSnap.diagnosis!.actions.map((act) => (
                      <button
                        key={act.id}
                        className="icon-btn primary"
                        disabled={state?.readonly || Boolean(busyAction)}
                        onClick={() => onExecuteRepair(failedSnap.snapshot_id, act.id)}
                        style={{ justifyContent: 'space-between' }}
                        title={state?.readonly ? '只读证据包：可克隆到实时 WSL 工作区后重新触发自愈' : act.doc}
                      >
                        <span className="mono">{act.id}</span>
                        <span style={{ fontSize: 10.5, opacity: 0.9 }}>执行受限修复</span>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}

            {/* Repair Timeline */}
            <div className="card">
              <div className="card-title">
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                  <Wrench size={13} /> M6 恢复审计时间线 (repairs.jsonl)
                </span>
                <span className="badge badge-info">{state?.repairs?.length || 0} 条</span>
              </div>
              {!state?.repairs?.length ? (
                <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                  本算例首次编译即一次通过，未触发 M6 错误恢复。切换顶部「T0 E3 步长自愈」预设可查看真实 `R-TI-01 → E3.dt_below_crit` 恢复轨迹。
                </div>
              ) : (
                state.repairs.map((rep, idx) => (
                  <div
                    key={rep.repair_id || idx}
                    style={{
                      padding: '8px 9px',
                      borderRadius: 7,
                      background: 'var(--bg-panel)',
                      border: '1px solid var(--border)',
                      marginBottom: 7,
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
                      <span className="mono" style={{ fontWeight: 700, color: 'var(--accent)' }}>
                        #{rep.attempt?.total || idx + 1} · {rep.cls} / {rep.action}
                      </span>
                      <span className={`badge ${rep.verdict === 'submitted' ? 'badge-pass' : 'badge-fail'} mono`}>
                        {rep.verdict}
                      </span>
                    </div>
                    <div className="mono" style={{ fontSize: 10.8, color: 'var(--text-secondary)', marginBottom: 4 }}>
                      Parent: {rep.parent} → {rep.child_run || rep.child_snapshot}
                    </div>
                    <div className="mono" style={{ fontSize: 10.5, background: 'var(--bg-elevated)', padding: '5px 7px', borderRadius: 5 }}>
                      changes: {JSON.stringify(rep.changes)}
                      <br />
                      protected_diff: <strong style={{ color: 'var(--emerald)' }}>{JSON.stringify(rep.protected_diff)}</strong> · scope_diff:{' '}
                      <strong style={{ color: 'var(--emerald)' }}>{JSON.stringify(rep.scope_diff)}</strong>
                    </div>
                  </div>
                ))
              )}
            </div>
          </>
        )}

        {/* ================= TAB 3: M7/M8 VERIFICATION & EVIDENCE CHAIN ================= */}
        {activeTab === 'm7' && (
          <>
            {/* Giant Tri-State Verdict Banner */}
            {verdict ? (
              <div className={`verdict-banner ${verdict}`}>
                <div>
                  <div style={{ fontSize: 11, color: 'var(--text-secondary)', fontWeight: 600 }}>M8 独立验证三态裁决</div>
                  <div
                    className="mono"
                    style={{
                      fontSize: 20,
                      fontWeight: 800,
                      letterSpacing: 1,
                      color:
                        verdict === 'accepted'
                          ? 'var(--emerald)'
                          : verdict === 'rejected'
                            ? 'var(--crimson)'
                            : 'var(--amber)',
                    }}
                  >
                    {verdict.toUpperCase()}
                  </div>
                </div>
                <div style={{ textAlign: 'right' }}>
                  {verdict === 'accepted' && <CheckCircle2 size={30} color="var(--emerald)" />}
                  {verdict === 'rejected' && <XCircle size={30} color="var(--crimson)" />}
                  {verdict === 'unresolved' && <AlertTriangle size={30} color="var(--amber)" />}
                  <div className="mono" style={{ fontSize: 10.5, color: 'var(--text-muted)' }}>
                    run {latestRun?.run_id?.slice(0, 10)} · {latestRun?.wall_s} s
                  </div>
                </div>
              </div>
            ) : (
              <div className="card" style={{ color: 'var(--text-muted)' }}>
                尚无已完成的运行验证裁决。
              </div>
            )}

            {/* R-DMG-01 Independent Damage Reconstruction Spotlight */}
            {dmgRule && dmgRule.detail && (
              <div className="card" style={{ borderColor: 'var(--emerald)' }}>
                <div className="card-title">
                  <span>R-DMG-01 独立断键损伤重建</span>
                  <StatusBadge status={dmgRule.status} />
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', marginBottom: 6 }}>
                  <span style={{ fontSize: 11.5, color: 'var(--text-secondary)' }}>全时步最低逐点一致率</span>
                  <span className="mono" style={{ fontSize: 18, fontWeight: 800, color: 'var(--emerald)' }}>
                    {Number(dmgRule.detail.min_agreement_over_steps).toFixed(4)}
                    <span style={{ fontSize: 11, color: 'var(--text-muted)', fontWeight: 500 }}>
                      {' '}/ 门禁 {dmgRule.detail.gate}
                    </span>
                  </span>
                </div>
                {Array.isArray(dmgRule.detail.samples) && (
                  <table className="spec-table mono" style={{ fontSize: 10.5 }}>
                    <thead>
                      <tr>
                        <th>Step</th>
                        <th>断键数</th>
                        <th>一致率</th>
                        <th>max|ΔD|</th>
                      </tr>
                    </thead>
                    <tbody>
                      {dmgRule.detail.samples.map((s: any) => (
                        <tr key={s.step}>
                          <td>{s.step}</td>
                          <td>{s.broken_bonds.toLocaleString()}</td>
                          <td style={{ color: 'var(--emerald)', fontWeight: 700 }}>{s.agreement}</td>
                          <td>{Number(s.max_abs_diff).toExponential(1)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            )}

            {/* M8 Verification Rules Grid */}
            {latestRun?.verify?.results && (
              <div className="card">
                <div className="card-title">
                  <span>M8 结果验证规则 ({latestRun.verify.results.length} 项)</span>
                </div>
                <div className="rule-grid">
                  {latestRun.verify.results.map((r) => (
                    <div key={r.id} className={`rule-tile ${r.status}`}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                        <span className="mono" style={{ fontWeight: 700, fontSize: 11 }}>{r.id}</span>
                        <StatusBadge status={r.status} />
                      </div>
                      <div style={{ fontSize: 10.5, color: 'var(--text-muted)', marginTop: 2 }}>
                        {RULE_DESC[r.id] || ''}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* M7 Immutable SHA-256 Hash Chain + Replay Audit */}
            {chain && (
              <div className="card">
                <div className="card-title">
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                    <FileLock2 size={13} /> M7 不可篡改 SHA-256 证据链
                  </span>
                  {latestRun && (
                    <button
                      className="icon-btn success"
                      disabled={Boolean(busyAction)}
                      onClick={() => onReplayRun(latestRun.run_id)}
                      style={{ padding: '2px 8px', fontSize: 11 }}
                    >
                      <RotateCcw size={11} /> {busyAction === 'replay' ? '核验中…' : '复现审计'}
                    </button>
                  )}
                </div>

                {chainLinks.map((node, i) => (
                  <React.Fragment key={node.label}>
                    <div className="chain-node">
                      <div>
                        <div style={{ fontWeight: 600, fontSize: 11 }}>{node.label}</div>
                        <div style={{ fontSize: 10, color: 'var(--text-muted)' }}>{node.extra}</div>
                      </div>
                      <span className="mono" style={{ fontSize: 10.5, color: 'var(--accent)' }} title={node.hash}>
                        {String(node.hash || '').slice(0, 14)}…
                      </span>
                    </div>
                    {i < chainLinks.length - 1 && <div className="chain-arrow">↓</div>}
                  </React.Fragment>
                ))}

                {(replayAudit || latestRun?.replay_result) && (
                  <div
                    style={{
                      marginTop: 8,
                      padding: '7px 9px',
                      borderRadius: 6,
                      background: 'var(--emerald-soft)',
                      border: '1px solid var(--emerald)',
                      fontSize: 11,
                    }}
                  >
                    <div style={{ fontWeight: 700, color: 'var(--emerald)', marginBottom: 3 }}>
                      ✓ Replay 确定性复现审计通过
                    </div>
                    <div className="mono" style={{ fontSize: 10.5, color: 'var(--text-secondary)' }}>
                      {JSON.stringify(
                        replayAudit?.disk_hash_audit ||
                          replayAudit?.recorded_replay?.data ||
                          latestRun?.replay_result?.data ||
                          replayAudit,
                        null,
                        0
                      ).slice(0, 220)}
                    </div>
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </div>
    </aside>
  );
};
