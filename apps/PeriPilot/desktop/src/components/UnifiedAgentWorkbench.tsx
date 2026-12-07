import React, { useEffect, useRef, useState } from 'react';
import {
  ArrowUp,
  Sparkles,
  Copy,
  Download,
  Play,
  ShieldCheck,
  ShieldAlert,
  Terminal,
  Box,
  FileCode2,
  Code2,
  Plus,
  Wand2,
  ChevronRight,
  ChevronDown,
  Grid3x3,
  Atom,
  Flame,
  Boxes,
  Magnet,
  ArrowDownToLine,
  Timer,
  BarChart3,
  CheckCircle2,
  Loader2,
  Check,
  Sliders,
  Activity,
} from 'lucide-react';
import { Viewport3D } from './Viewport3D';
import { QoICharts } from './QoICharts';
import { RightColumn } from './RightColumn';
import type {
  ChatMessage,
  ModularQuestionOption,
  ModularStatePayload,
  RefusalAlert,
  RunFrameData,
  RunFramesMeta,
  SnapshotGeometry,
  WorkspaceState,
} from '../types';

export type CanvasSubView = '3d' | 'config' | 'audit';

interface UnifiedAgentWorkbenchProps {
  kind: 'modular' | 'archived';
  theme: 'dark' | 'light';
  // Modular session props
  modState: ModularStatePayload | null;
  modPreviewGeom: SnapshotGeometry | null;
  // Archived P1 benchmark props (rendered seamlessly inside the same Agent UX)
  p1State: WorkspaceState | null;
  p1LiveRefusal: RefusalAlert | null;
  p1RightTab: 'm3' | 'm6' | 'm7';
  onP1RightTabChange: (t: 'm3' | 'm6' | 'm7') => void;
  onP1TestS0Refusal: () => void;
  onP1AcceptRec: (specId: string, recId: string, path: string, value: any) => void;
  onP1RequestFreeze: (specId: string) => void;
  onP1CloneToLive: () => void;
  onP1RunSolveLive: (specId?: string, snapshotId?: string) => void;
  onP1ExecuteRepair: (target: string, actionId: string) => void;
  onP1ReplayRun: (runId: string) => void;
  p1ReplayAudit: any;
  // Shared conversation & execution state
  messages: ChatMessage[];
  sending: boolean;
  busyAction: string | null;
  jobStage: string | null;
  jobLogs: string[];
  selectedBlock: string;
  onSelectBlock: (blockId: string) => void;
  onSendChat: (text: string) => void;
  onApplyOption: (opt: ModularQuestionOption, blockTitle: string) => void;
  onAutoFillAll: () => void;
  onCreateNewSession: () => void;
  onRunCheck: () => void;
  onRunSolve: () => void;
  onLoadModularRun3D: (runId: string) => void;
  // Shared 3D viewer state
  runMeta: RunFramesMeta | null;
  snapshotGeom: SnapshotGeometry | null;
  currentStep: number;
  onStepChange: (step: number) => void;
  frameData: RunFrameData | null;
  isPlaying: boolean;
  onTogglePlay: () => void;
  playSpeed: number;
  onChangeSpeed: (s: number) => void;
  loading3D: boolean;
}

const BLOCK_META: Record<string, { name: string; accent: string; icon: React.ReactNode }> = {
  discretization: { name: '1. 离散与几何 (Discretization)', accent: '#38bdf8', icon: <Grid3x3 size={14} /> },
  materials: { name: '2. 材料本构 (Materials)', accent: '#818cf8', icon: <Atom size={14} /> },
  damage_models: { name: '3. 断裂损伤 (Damage)', accent: '#f43f5e', icon: <Flame size={14} /> },
  blocks: { name: '4. 材料块与视界 (Blocks)', accent: '#10b981', icon: <Boxes size={14} /> },
  contact: { name: '5. 接触边界 (Contact)', accent: '#f59e0b', icon: <Magnet size={14} /> },
  boundary_conditions: { name: '6. 非接触边界 (BCs)', accent: '#a855f7', icon: <ArrowDownToLine size={14} /> },
  solver: { name: '7. 求解器与时长 (Solver)', accent: '#06b6d4', icon: <Timer size={14} /> },
  output: { name: '8. 输出配置 (Output)', accent: '#ec4899', icon: <BarChart3 size={14} /> },
};

const CHECK_SHORT: Record<string, string> = {
  'M-BLK-01': '8 块完整',
  'M-MAT-01': '材料物性',
  'M-NL-01': '视界比 δ/h',
  'M-GEO-01': '网格与节点集',
  'M-CON-01': '接触块对',
  'M-TI-01': 'Verlet步长',
  'M-DMG-01': '损伤绑定',
};

const CHAT_PCT_KEY = 'peripilot.layout.chatPct.v1';
const DEFAULT_CHAT_PCT = 44;

function loadChatPct(): number {
  try {
    const v = Number(localStorage.getItem(CHAT_PCT_KEY));
    if (Number.isFinite(v) && v >= 24 && v <= 74) return v;
  } catch {
    // ignore
  }
  return DEFAULT_CHAT_PCT;
}

function renderFormattedText(text: string): React.ReactNode {
  const parts = text.split(/(\*\*`[^`]+`\*\*|\*\*[^*]+\*\*|`[^`]+`)/g);
  return parts.map((part, idx) => {
    if (part.startsWith('**`') && part.endsWith('`**')) {
      return (
        <strong key={idx}>
          <code className="mono inline-code">{part.slice(3, -3)}</code>
        </strong>
      );
    }
    if (part.startsWith('**') && part.endsWith('**')) {
      return <strong key={idx}>{part.slice(2, -2)}</strong>;
    }
    if (part.startsWith('`') && part.endsWith('`')) {
      return (
        <code key={idx} className="mono inline-code">
          {part.slice(1, -1)}
        </code>
      );
    }
    return <React.Fragment key={idx}>{part}</React.Fragment>;
  });
}

export const UnifiedAgentWorkbench: React.FC<UnifiedAgentWorkbenchProps> = ({
  kind,
  theme,
  modState,
  modPreviewGeom,
  p1State,
  p1LiveRefusal,
  p1RightTab,
  onP1RightTabChange,
  onP1TestS0Refusal,
  onP1AcceptRec,
  onP1RequestFreeze,
  onP1CloneToLive,
  onP1RunSolveLive,
  onP1ExecuteRepair,
  onP1ReplayRun,
  p1ReplayAudit,
  messages,
  sending,
  busyAction,
  jobStage,
  jobLogs,
  selectedBlock,
  onSelectBlock,
  onSendChat,
  onApplyOption,
  onAutoFillAll,
  onCreateNewSession,
  onRunCheck,
  onRunSolve,
  onLoadModularRun3D,
  runMeta,
  snapshotGeom,
  currentStep,
  onStepChange,
  frameData,
  isPlaying,
  onTogglePlay,
  playSpeed,
  onChangeSpeed,
  loading3D,
}) => {
  const [input, setInput] = useState('');
  const [canvasView, setCanvasView] = useState<CanvasSubView>('3d');
  const [codeFormat, setCodeFormat] = useState<'yaml' | 'xml'>('yaml');
  const [showQoi, setShowQoi] = useState<boolean>(false);
  const [copied, setCopied] = useState(false);
  const [expandedTraces, setExpandedTraces] = useState<Record<string, boolean>>({});
  const [chatPct, setChatPct] = useState<number>(loadChatPct);
  const [draggingSplit, setDraggingSplit] = useState<boolean>(false);
  const stageRef = useRef<HTMLDivElement | null>(null);
  const chatEndRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const lineRefs = useRef<Record<string, HTMLDivElement | null>>({});

  useEffect(() => {
    try {
      localStorage.setItem(CHAT_PCT_KEY, String(chatPct));
    } catch {
      // ignore
    }
  }, [chatPct]);

  const startResizeSplit = (e: React.MouseEvent) => {
    e.preventDefault();
    const stageEl = stageRef.current;
    if (!stageEl) return;
    const rect = stageEl.getBoundingClientRect();
    setDraggingSplit(true);
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';

    const onMove = (ev: MouseEvent) => {
      const relX = ev.clientX - rect.left - 10;
      const usableW = Math.max(rect.width - 20, 400);
      const pct = (relX / usableW) * 100;
      const minPct = Math.max(24, (320 / usableW) * 100);
      const maxPct = Math.min(74, 100 - (340 / usableW) * 100);
      setChatPct(Math.max(minPct, Math.min(maxPct, Number(pct.toFixed(2)))));
    };
    const onUp = () => {
      setDraggingSplit(false);
      document.body.style.cursor = '';
      document.body.style.userSelect = '';
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  };

  const evalData = modState?.assembled?.evaluation;
  const blocks = evalData?.blocks || [];
  const activeQ = kind === 'modular' ? (modState?.questions?.[0] || null) : null;
  const lastCheck = modState?.draft?.last_check || null;
  const modRuns = modState?.draft?.runs || [];
  const readonly = kind === 'modular' ? Boolean(modState?.readonly) : Boolean(p1State?.readonly);

  const effectiveSnapGeom = kind === 'modular' ? (runMeta ? null : modPreviewGeom) : snapshotGeom;
  const has3D = Boolean(runMeta || effectiveSnapGeom);

  // Blank fresh session: show full-width centered ChatGPT Desktop stage with ZERO right-pane clutter!
  const isFreshBlank =
    kind === 'modular' &&
    messages.length === 0 &&
    !has3D &&
    (evalData?.done_count ?? 0) === 0;

  // Reset to 3D viewport whenever switching sessions or completing a new solve
  const sessionKey = kind === 'modular' ? `m:${modState?.workspace_id || ''}` : `p:${p1State?.workspace_id || ''}`;
  const prevSessionRef = useRef<string>(sessionKey);
  useEffect(() => {
    if (sessionKey !== prevSessionRef.current) {
      prevSessionRef.current = sessionKey;
      setCanvasView('3d');
      setShowQoi(false);
    }
  }, [sessionKey]);

  const lastRunIdRef = useRef<string | null>(null);
  useEffect(() => {
    if (runMeta?.run_id && runMeta.run_id !== lastRunIdRef.current) {
      lastRunIdRef.current = runMeta.run_id;
      setCanvasView('3d');
    }
  }, [runMeta?.run_id]);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages.length, busyAction, jobStage]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 132)}px`;
  }, [input]);

  useEffect(() => {
    if (canvasView !== 'config' || codeFormat !== 'yaml' || !selectedBlock) return;
    const el = lineRefs.current[selectedBlock];
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }, [selectedBlock, canvasView, codeFormat]);

  const submitPrompt = () => {
    const t = input.trim();
    if (!t || sending) return;
    setInput('');
    onSendChat(t);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      submitPrompt();
    }
  };

  const getActiveYamlText = () => {
    if (kind === 'modular') {
      return codeFormat === 'xml'
        ? (modState?.assembled?.xml_preview || '')
        : (modState?.assembled?.clean_yaml || modState?.assembled?.yaml_text || '');
    }
    return p1State?.snapshots?.[0]?.input_yaml || '# 当前归档算例尚未编译 input.yaml';
  };

  const handleCopyCode = async () => {
    const content = getActiveYamlText();
    if (!content) return;
    try {
      await navigator.clipboard.writeText(content);
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      // ignore
    }
  };

  const handleDownloadCode = () => {
    const content = getActiveYamlText();
    if (!content) return;
    const blob = new Blob([content], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = codeFormat === 'xml' ? 'input.xml' : 'input.yaml';
    a.click();
    URL.revokeObjectURL(url);
  };

  // P1 archived guard / recommendation info (subsumed cleanly into Agent thread!)
  const p1LatestRefusal = p1LiveRefusal || (p1State?.refusals?.length ? p1State.refusals[p1State.refusals.length - 1] : null);
  const p1ActiveSpec = p1State?.specs?.[0] || null;
  const p1LatestRun = p1State?.runs?.[0] || null;
  const p1PendingRecs = React.useMemo(() => {
    if (kind !== 'archived' || !p1ActiveSpec?.recommendations) return [];
    const out: Array<{ recId: string; path: string; value: any; impact: string }> = [];
    for (const [recId, rec] of Object.entries(p1ActiveSpec.recommendations)) {
      if (rec && typeof rec === 'object' && rec.path) {
        out.push({ recId, path: rec.path, value: rec.value, impact: rec.impact || '' });
      }
    }
    return out;
  }, [kind, p1ActiveSpec]);

  const renderComposer = (centered: boolean) => (
    <div className={`gpt-composer-wrap ${centered ? 'centered' : 'docked'}`}>
      <div className="gpt-composer-box">
        <textarea
          ref={textareaRef}
          rows={centered ? 2 : 1}
          placeholder={
            kind === 'archived'
              ? '向 PeriPilot 提问此基准算例，或试试「把临界伸长 s0 直接改成 0.02」触发内核守卫...'
              : evalData?.ready_to_solve
                ? '告诉我需要微调的参数，或直接说「重新求解」...'
                : activeQ
                  ? '告诉我你的修改意见，或直接说「确认，开始求解」...'
                  : '描述你的近场动力学仿真想法（如：钢球高速撞击脆性圆盘发生断裂）...'
          }
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={handleKeyDown}
          disabled={sending}
        />
        <div className="gpt-composer-toolbar">
          <div className="gpt-composer-left">
            <button
              type="button"
              className="gpt-tool-btn"
              onClick={onCreateNewSession}
              disabled={sending || readonly}
              title="开启新的仿真会话"
            >
              <Plus size={14} />
              <span>新仿真</span>
            </button>
            {kind === 'modular' && !isFreshBlank && !evalData?.ready_to_solve && (
              <button
                type="button"
                className="gpt-tool-btn"
                onClick={onAutoFillAll}
                disabled={sending || readonly}
                title="按工程经验补全剩余配置"
              >
                <Wand2 size={13} />
                <span>自动补全</span>
              </button>
            )}
            {kind === 'archived' && (
              <button
                type="button"
                className="gpt-tool-btn"
                onClick={onP1TestS0Refusal}
                disabled={sending}
                title="现场验证 R-CAL-01 物理标定守卫拦截"
              >
                <ShieldAlert size={13} style={{ color: 'var(--crimson)' }} />
                <span>测试 s0 守卫</span>
              </button>
            )}
          </div>
          <button
            type="button"
            className={`gpt-send-btn ${input.trim() && !sending ? 'ready' : ''}`}
            onClick={submitPrompt}
            disabled={!input.trim() || sending}
            title="发送 (Enter)"
          >
            {sending ? <Loader2 size={15} className="spin" /> : <ArrowUp size={16} strokeWidth={2.5} />}
          </button>
        </div>
      </div>
    </div>
  );

  // Full-width Centered ChatGPT Stage when starting a brand new empty simulation
  if (isFreshBlank) {
    return (
      <div className="unified-stage single">
        <section className="gpt-chat-pane full-width">
          <div className="gpt-hero-stage">
            <div className="gpt-hero-inner">
              <div className="gpt-hero-badge">
                <Sparkles size={15} />
                <span>PeriPilot · 近场动力学仿真智能体</span>
              </div>
              <h1 className="gpt-hero-heading">今天想仿真什么力学问题？</h1>
              {renderComposer(true)}
              <div className="gpt-starter-row">
                {(modState?.starters || []).slice(0, 4).map((st) => (
                  <button
                    key={st.id}
                    className="gpt-starter-chip"
                    onClick={() => onSendChat(st.prompt)}
                    disabled={sending || readonly}
                    title={st.subtitle}
                  >
                    <span>{st.title}</span>
                  </button>
                ))}
              </div>
            </div>
          </div>
        </section>
      </div>
    );
  }

  return (
    <div ref={stageRef} className="unified-stage split">
      {/* LEFT: Unified ChatGPT-style Agent Conversation Pane */}
      <section className="gpt-chat-pane" style={{ width: `${chatPct}%`, flexShrink: 0 }}>
        <div className="gpt-thread-scroll">
          <div className="gpt-thread-inner">
            {/* Archived case inline guard / refusal banner inside Agent stream */}
            {kind === 'archived' && p1LatestRefusal && (
              <div className="agent-guard-card">
                <div className="agent-guard-head">
                  <ShieldAlert size={15} />
                  <span>内核物理守卫红牌拦截 · {p1LatestRefusal.rule}</span>
                  <button
                    type="button"
                    className="artifact-chip-mini"
                    onClick={() => {
                      onP1RightTabChange('m3');
                      setCanvasView('audit');
                    }}
                  >
                    查看审计 ↗
                  </button>
                </div>
                <div style={{ fontSize: 12, color: 'var(--text-secondary)', marginTop: 4 }}>
                  拦截代码 <code className="mono inline-code">{p1LatestRefusal.provenance_code || 'SPEC_PROVENANCE'}</code> +{' '}
                  <code className="mono inline-code">{p1LatestRefusal.code || 'CHECK_FAILED:R-CAL-01'}</code> · 公式{' '}
                  <code className="mono inline-code">
                    {typeof p1LatestRefusal.formula === 'string'
                      ? p1LatestRefusal.formula
                      : p1LatestRefusal.formula?.expression || 's0 = sqrt(5*G0 / (9*K*delta))'}
                  </code>
                </div>
              </div>
            )}

            {/* Archived case pending recommendations cleanly embedded as inline chips */}
            {kind === 'archived' && p1ActiveSpec?.status === 'draft' && p1PendingRecs.length > 0 && (
              <div className="agent-trace-card" style={{ width: '100%', padding: '10px 12px' }}>
                <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6, color: 'var(--indigo)' }}>
                  待确认的内核物理参数推荐（零静默填充）
                </div>
                <div className="agent-inline-actions">
                  {p1PendingRecs.map((rec) => (
                    <button
                      key={rec.recId}
                      className="agent-inline-btn"
                      onClick={() => onP1AcceptRec(p1ActiveSpec.spec_id, rec.recId, rec.path, rec.value)}
                      disabled={readonly}
                    >
                      <CheckCircle2 size={12} style={{ color: 'var(--emerald)' }} />
                      <span className="mono">{rec.path} = {JSON.stringify(rec.value)}</span>
                    </button>
                  ))}
                  {p1ActiveSpec.gaps?.ready_to_freeze && !readonly && (
                    <button
                      className="agent-inline-btn primary"
                      onClick={() => onP1RequestFreeze(p1ActiveSpec.spec_id)}
                    >
                      冻结物理规范
                    </button>
                  )}
                </div>
              </div>
            )}

            {/* Conversation turns */}
            {messages.map((m, idx) => {
              const isLastAssistant = m.role === 'assistant' && idx === messages.length - 1;
              const traceOpen = Boolean(expandedTraces[m.id]);
              return (
                <div key={m.id} className={`gpt-turn ${m.role}`}>
                  {m.role === 'user' ? (
                    <div className="gpt-user-pill">{m.content}</div>
                  ) : (
                    <div className="gpt-assistant-block">
                      <div className="gpt-avatar">
                        <Sparkles size={13} />
                      </div>
                      <div className="gpt-assistant-body">
                        {m.action_pills && m.action_pills.length > 0 && (
                          <div className="agent-trace-card">
                            <button
                              type="button"
                              className="agent-trace-toggle"
                              onClick={() =>
                                setExpandedTraces((prev) => ({ ...prev, [m.id]: !prev[m.id] }))
                              }
                            >
                              <CheckCircle2 size={12} style={{ color: 'var(--emerald)' }} />
                              <span>已自主执行 {m.action_pills.length} 项内部建模与校验</span>
                              {traceOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                            </button>
                            {traceOpen && (
                              <ul className="agent-trace-list">
                                {m.action_pills.map((step, i) => (
                                  <li key={i}>{step}</li>
                                ))}
                              </ul>
                            )}
                          </div>
                        )}

                        <div className="gpt-assistant-prose">{renderFormattedText(m.content)}</div>

                        {/* Inline Artifacts on latest Assistant message — YAML & Audit are subsumed here! */}
                        {isLastAssistant && (
                          <div className="artifact-chip-row">
                            <button
                              type="button"
                              className={`artifact-chip ${canvasView === '3d' ? 'active' : ''}`}
                              onClick={() => setCanvasView('3d')}
                            >
                              <Box size={12} />
                              <span>{runMeta ? '3D 物理云图' : '3D 几何预览'}</span>
                            </button>
                            <button
                              type="button"
                              className={`artifact-chip ${canvasView === 'config' ? 'active' : ''}`}
                              onClick={() => setCanvasView('config')}
                            >
                              <FileCode2 size={12} />
                              <span>
                                {kind === 'modular'
                                  ? `内部 YAML (${evalData?.done_count ?? 0}/8)`
                                  : '输入配置 (YAML)'}
                              </span>
                            </button>
                            <button
                              type="button"
                              className={`artifact-chip ${canvasView === 'audit' ? 'active' : ''}`}
                              onClick={() => setCanvasView('audit')}
                            >
                              <ShieldCheck size={12} />
                              <span>
                                {kind === 'archived'
                                  ? `证据与审计 (${p1LatestRun?.verdict || 'M3/M6/M7'})`
                                  : lastCheck
                                    ? `校验 (${lastCheck.all_required_pass ? 'PASS' : 'FAIL'})`
                                    : '校验与运行审计'}
                              </span>
                            </button>
                          </div>
                        )}

                        {/* Inline 1-turn Confirmation Actions (for modular sessions) */}
                        {isLastAssistant && activeQ && !sending && !busyAction && (
                          <div className="agent-inline-actions">
                            {activeQ.options.map((opt) => (
                              <button
                                key={opt.id}
                                className={`agent-inline-btn ${opt.primary ? 'primary' : ''}`}
                                onClick={() => onApplyOption(opt, activeQ.block_title)}
                                disabled={sending || readonly}
                                title={opt.desc}
                              >
                                {opt.auto_solve && <Play size={12} />}
                                <span>{opt.label}</span>
                              </button>
                            ))}
                          </div>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              );
            })}

            {/* Live Solving Progress Card inside Agent Thread */}
            {(sending || busyAction === 'solve') && (
              <div className="gpt-turn assistant">
                <div className="gpt-assistant-block">
                  <div className="gpt-avatar">
                    <Loader2 size={13} className="spin" />
                  </div>
                  <div className="gpt-assistant-body">
                    <div className="agent-live-card">
                      <div className="agent-live-head">
                        <span style={{ fontWeight: 600 }}>
                          {busyAction === 'solve'
                            ? `正在调用 WSL Peridigm 求解 (${jobStage || 'running'})...`
                            : 'PeriPilot 正在思考并更新模型...'}
                        </span>
                        {jobLogs.length > 0 && (
                          <button
                            type="button"
                            className="raw-toggle-btn"
                            onClick={() => setCanvasView('audit')}
                          >
                            查看完整日志 ↗
                          </button>
                        )}
                      </div>
                      {busyAction === 'solve' && jobLogs.length > 0 && (
                        <div className="agent-live-tail mono">{jobLogs[jobLogs.length - 1]}</div>
                      )}
                    </div>
                  </div>
                </div>
              </div>
            )}

            <div ref={chatEndRef} />
          </div>
        </div>

        {renderComposer(false)}
      </section>

      <div
        className={`pane-resizer split-resizer ${draggingSplit ? 'dragging' : ''}`}
        onMouseDown={startResizeSplit}
        onDoubleClick={() => setChatPct(DEFAULT_CHAT_PCT)}
        title="左右拖动调整对话栏与 3D 画布宽度（双击恢复默认比例）"
      />

      {/* RIGHT: Unified 3D-First Simulation Canvas (Config YAML & Evidence Audit neatly tucked inside!) */}
      <section className="panel canvas-pane" style={{ flex: 1, minWidth: 340 }}>
        <div className="canvas-header">
          {/* Left: Clean View Switcher (3D Default · Config · Audit) */}
          <div className="tabs">
            <button
              className={`tab-btn ${canvasView === '3d' ? 'active' : ''}`}
              onClick={() => setCanvasView('3d')}
            >
              <Box size={12} /> 3D 视口
            </button>
            <button
              className={`tab-btn ${canvasView === 'config' ? 'active' : ''}`}
              onClick={() => setCanvasView('config')}
              title="展开 Agent 内部生成的 Peridigm YAML / XML 配置"
            >
              <Sliders size={12} /> 配置
            </button>
            <button
              className={`tab-btn ${canvasView === 'audit' ? 'active' : ''}`}
              onClick={() => setCanvasView('audit')}
              title="展开确定性物理校验、受限修复与哈希证据链审计"
            >
              <ShieldCheck size={12} /> 审计
            </button>
          </div>

          {/* Right: Contextual Actions */}
          <div className="canvas-header-right">
            {canvasView === '3d' && kind === 'archived' && p1LatestRun && (
              <button
                className={`icon-btn ${showQoi ? 'active-subtle' : ''}`}
                style={{ padding: '4px 8px', fontSize: 11.5 }}
                onClick={() => setShowQoi((v) => !v)}
              >
                <Activity size={12} /> QoI 曲线
              </button>
            )}

            {canvasView === 'config' && (
              <>
                {kind === 'modular' && (
                  <div className="tabs">
                    <button className={`tab-btn ${codeFormat === 'yaml' ? 'active' : ''}`} onClick={() => setCodeFormat('yaml')}>
                      YAML
                    </button>
                    <button className={`tab-btn ${codeFormat === 'xml' ? 'active' : ''}`} onClick={() => setCodeFormat('xml')}>
                      XML
                    </button>
                  </div>
                )}
                <button className="icon-btn" style={{ padding: '4px 7px' }} onClick={handleCopyCode} title="复制">
                  {copied ? <Check size={12} style={{ color: 'var(--emerald)' }} /> : <Copy size={12} />}
                </button>
                <button className="icon-btn" style={{ padding: '4px 7px' }} onClick={handleDownloadCode} title="导出">
                  <Download size={12} />
                </button>
              </>
            )}

            {kind === 'modular' && (
              <button
                className="icon-btn primary"
                style={{ padding: '4px 10px' }}
                onClick={onRunSolve}
                disabled={!evalData?.ready_to_solve || Boolean(busyAction) || readonly}
                title={evalData?.ready_to_solve ? '启动 4 核 WSL Peridigm 求解' : '请先在左侧确认核心物理条件'}
              >
                {busyAction === 'solve' ? <Loader2 size={12} className="spin" /> : <Play size={12} />}
                <span>{busyAction === 'solve' ? '求解中' : '运行求解'}</span>
              </button>
            )}

            {kind === 'archived' && p1State?.readonly && (
              <button
                className="icon-btn primary"
                style={{ padding: '4px 10px' }}
                onClick={onP1CloneToLive}
              >
                <Copy size={12} /> 克隆为实时算例
              </button>
            )}
          </div>
        </div>

        {/* SUB-VIEW 1: 3D Physics / Geometry Preview (Default Hero!) */}
        {canvasView === '3d' && (
          <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
            <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
              <Viewport3D
                theme={theme}
                runMeta={runMeta}
                snapshotGeom={effectiveSnapGeom}
                currentStep={currentStep}
                onStepChange={onStepChange}
                frameData={frameData}
                isPlaying={isPlaying}
                onTogglePlay={onTogglePlay}
                playSpeed={playSpeed}
                onChangeSpeed={onChangeSpeed}
                loading={loading3D}
              />
            </div>
            {kind === 'archived' && showQoi && p1LatestRun && (
              <div style={{ height: 225, flexShrink: 0, borderTop: '1px solid var(--border)' }}>
                <QoICharts
                  run={p1LatestRun}
                  runMeta={runMeta}
                  currentStep={currentStep}
                  onSelectStep={onStepChange}
                />
              </div>
            )}
          </div>
        )}

        {/* SUB-VIEW 2: Internal Config Inspector (with 8-Block Semantic Icon Bar tucked cleanly inside!) */}
        {canvasView === 'config' && (
          <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
            {kind === 'modular' && (
              <div className="config-icon-subbar">
                <div className="canvas-icon-strip">
                  {blocks.map((blk) => {
                    const meta = BLOCK_META[blk.id];
                    const isSel = blk.id === selectedBlock;
                    return (
                      <button
                        key={blk.id}
                        type="button"
                        className={`block-icon-btn status-${blk.status} ${isSel ? 'selected' : ''}`}
                        style={isSel ? { borderColor: meta?.accent, color: meta?.accent } : undefined}
                        onClick={() => {
                          onSelectBlock(blk.id);
                          setCodeFormat('yaml');
                        }}
                        title={`${meta?.name || blk.short}\n当前：${blk.summary}${blk.missing.length ? `\n待确认：${blk.missing.join('；')}` : ''}`}
                      >
                        {meta?.icon}
                        <span className={`block-icon-dot dot-${blk.status}`} />
                      </button>
                    );
                  })}
                </div>
                <span className="mono" style={{ fontSize: 11, color: evalData?.ready_to_solve ? 'var(--emerald)' : 'var(--text-muted)' }}>
                  {BLOCK_META[selectedBlock]?.name || ''} · {evalData?.done_count ?? 0}/8
                </span>
              </div>
            )}

            {kind === 'modular' && codeFormat === 'yaml' ? (
              <div className="yaml-code-container mono">
                {(modState?.assembled?.annotated_lines || []).map((ln) => {
                  const isFirstOfBlock =
                    ln.block_id !== 'header' &&
                    modState?.assembled?.block_ranges?.[ln.block_id]?.start === ln.line_no;
                  const isSelectedBlk = ln.block_id === selectedBlock;
                  const accent = BLOCK_META[ln.block_id]?.accent || 'transparent';
                  return (
                    <div
                      key={ln.line_no}
                      ref={(el) => {
                        if (isFirstOfBlock) lineRefs.current[ln.block_id] = el;
                      }}
                      className={`yaml-line state-${ln.state} ${isSelectedBlk ? 'in-selected-block' : ''}`}
                      onClick={() => {
                        if (ln.block_id !== 'header') onSelectBlock(ln.block_id);
                      }}
                    >
                      <span className="yaml-gutter-bar" style={{ background: accent }} />
                      <span className="yaml-lineno">{ln.line_no}</span>
                      <span className="yaml-diff-mark">
                        {ln.state === 'added' ? '+' : ln.state === 'placeholder' ? '?' : ' '}
                      </span>
                      <span className="yaml-code-text">{ln.text || ' '}</span>
                    </div>
                  );
                })}
              </div>
            ) : (
              <div className="yaml-code-container mono" style={{ padding: 14, whiteSpace: 'pre', fontSize: 11.5, color: 'var(--text-secondary)' }}>
                {getActiveYamlText()}
              </div>
            )}
          </div>
        )}

        {/* SUB-VIEW 3: Embedded Evidence, Guardrails & Audit Panel (Full M3/M6/M7/Replay subsumed cleanly!) */}
        {canvasView === 'audit' && (
          <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
            {kind === 'archived' ? (
              <RightColumn
                state={p1State}
                activeTab={p1RightTab}
                onTabChange={onP1RightTabChange}
                onCloneToLive={onP1CloneToLive}
                onRunSolveLive={onP1RunSolveLive}
                onExecuteRepair={onP1ExecuteRepair}
                onReplayRun={onP1ReplayRun}
                jobLogs={jobLogs}
                jobStage={jobStage}
                busyAction={busyAction}
                replayAudit={p1ReplayAudit}
              />
            ) : (
              <div className="panel-body" style={{ gap: 12 }}>
                <div className="card">
                  <div className="card-title">
                    <span>确定性物理与一致性预检</span>
                    <button
                      className="icon-btn"
                      style={{ padding: '3px 8px', fontSize: 11 }}
                      onClick={onRunCheck}
                      disabled={Boolean(busyAction) || readonly}
                    >
                      <ShieldCheck size={12} /> {busyAction === 'check' ? '检查中' : '重新预检'}
                    </button>
                  </div>
                  {lastCheck ? (
                    <div className="drawer-check-row">
                      {lastCheck.results.map((r) => (
                        <span key={r.id} className="drawer-check-chip" title={JSON.stringify(r.detail)}>
                          <span className="mono">{r.id}</span>
                          <span>{CHECK_SHORT[r.id] || ''}</span>
                          <span className={`badge mono ${r.status === 'PASS' ? 'badge-pass' : r.status === 'FAIL' ? 'badge-fail' : 'badge-na'}`}>
                            {r.status}
                          </span>
                        </span>
                      ))}
                    </div>
                  ) : (
                    <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>点击右上角「重新预检」或直接运行求解时将自动执行确定性预检。</div>
                  )}
                </div>

                {modRuns.length > 0 && (
                  <div className="card">
                    <div className="card-title">
                      <span>求解历史记录（点击加载 3D 云图）</span>
                      <span className="badge badge-info">{modRuns.length}</span>
                    </div>
                    <div className="drawer-runs-row">
                      {modRuns.map((r) => (
                        <button
                          key={r.run_id}
                          className={`drawer-run-chip ${runMeta?.run_id === r.run_id ? 'active' : ''}`}
                          onClick={() => {
                            onLoadModularRun3D(r.run_id);
                            setCanvasView('3d');
                          }}
                        >
                          <Box size={12} />
                          <span className="mono">{r.run_id.slice(0, 8)}</span>
                          <span>{r.wall_s}s · {r.solver?.n_steps ?? '—'}步</span>
                          <span className={`badge mono ${r.state === 'verified' ? 'badge-pass' : 'badge-fail'}`}>
                            {r.state === 'verified' ? 'PASS' : 'ERR'}
                          </span>
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                {jobLogs.length > 0 && (
                  <div className="card">
                    <div className="card-title">
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                        <Terminal size={12} /> Peridigm 求解器实时日志
                      </span>
                    </div>
                    <pre className="solver-log-mini mono" style={{ maxHeight: 280 }}>
                      {jobLogs.slice(-120).join('\n')}
                    </pre>
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </section>
    </div>
  );
};
