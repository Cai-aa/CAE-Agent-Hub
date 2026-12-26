import React, { useCallback, useEffect, useRef, useState } from 'react';
import { api, initBridgeUrl } from './api';
import { TopBar } from './components/TopBar';
import { SessionSidebar } from './components/SessionSidebar';
import { UnifiedAgentWorkbench } from './components/UnifiedAgentWorkbench';
import { DEFAULT_LLM_MODEL, FreezeConfirmModal, LlmSettingsModal, RemoteBackendModal } from './components/Modals';
import type {
  BackendConfig,
  BackendMode,
  ChatMessage,
  LLMConfig,
  ModularQuestionOption,
  ModularSessionItem,
  ModularStatePayload,
  RefusalAlert,
  RunFrameData,
  RunFramesMeta,
  SnapshotGeometry,
  WorkspaceListItem,
  WorkspaceState,
} from './types';

const LLM_STORAGE_KEY = 'peripilot.llm.config.v1';
const SIDEBAR_WIDTH_KEY = 'peripilot.layout.sidebarWidth.v1';
const DEFAULT_SIDEBAR_WIDTH = 232;

function loadNumberStorage(key: string, fallback: number, min: number, max: number): number {
  try {
    const v = Number(localStorage.getItem(key));
    if (Number.isFinite(v) && v >= min && v <= max) return v;
  } catch {
    // ignore
  }
  return fallback;
}

function loadStoredLlm(): LLMConfig {
  try {
    const raw = localStorage.getItem(LLM_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === 'object') {
        return {
          base_url: typeof parsed.base_url === 'string' ? parsed.base_url : '',
          api_key: typeof parsed.api_key === 'string' ? parsed.api_key : '',
          model: typeof parsed.model === 'string' && parsed.model.trim() ? parsed.model : DEFAULT_LLM_MODEL,
        };
      }
    }
  } catch {
    // ignore
  }
  return { base_url: '', api_key: '', model: DEFAULT_LLM_MODEL };
}

export const App: React.FC = () => {
  const [theme, setTheme] = useState<'dark' | 'light'>('dark');
  const [sidebarOpen, setSidebarOpen] = useState<boolean>(true);
  const [sidebarWidth, setSidebarWidth] = useState<number>(() =>
    loadNumberStorage(SIDEBAR_WIDTH_KEY, DEFAULT_SIDEBAR_WIDTH, 168, 420)
  );
  const [draggingSidebar, setDraggingSidebar] = useState<boolean>(false);
  const [connected, setConnected] = useState<boolean>(false);
  const [backend, setBackend] = useState<BackendConfig | null>(null);

  // Unified session state: either user's modular simulation session or an archived benchmark case
  const [activeKind, setActiveKind] = useState<'modular' | 'archived'>('modular');
  const [activeSessionId, setActiveSessionId] = useState<string>('modular-studio');
  const [sessions, setSessions] = useState<ModularSessionItem[]>([]);
  const [archivedWorkspaces, setArchivedWorkspaces] = useState<WorkspaceListItem[]>([]);

  // Modular session state
  const [modState, setModState] = useState<ModularStatePayload | null>(null);
  const [modPreviewGeom, setModPreviewGeom] = useState<SnapshotGeometry | null>(null);
  const [modMessages, setModMessages] = useState<ChatMessage[]>([]);
  const [modSelectedBlock, setModSelectedBlock] = useState<string>('discretization');

  // Archived P1 benchmark state (subsumed into the unified workbench)
  const [p1State, setP1State] = useState<WorkspaceState | null>(null);
  const [p1Messages, setP1Messages] = useState<ChatMessage[]>([]);
  const [p1LiveRefusal, setP1LiveRefusal] = useState<RefusalAlert | null>(null);
  const [p1RightTab, setP1RightTab] = useState<'m3' | 'm6' | 'm7'>('m7');
  const [p1ReplayAudit, setP1ReplayAudit] = useState<any>(null);

  // Shared conversation & execution state
  const [sending, setSending] = useState<boolean>(false);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [jobStage, setJobStage] = useState<string | null>(null);
  const [jobLogs, setJobLogs] = useState<string[]>([]);
  const [toast, setToast] = useState<string | null>(null);

  // Shared 3D viewer state
  const [runMeta, setRunMeta] = useState<RunFramesMeta | null>(null);
  const [snapshotGeom, setSnapshotGeom] = useState<SnapshotGeometry | null>(null);
  const [active3DWsId, setActive3DWsId] = useState<string>('');
  const [currentStep, setCurrentStep] = useState<number>(0);
  const [frameData, setFrameData] = useState<RunFrameData | null>(null);
  const [isPlaying, setIsPlaying] = useState<boolean>(false);
  const [playSpeed, setPlaySpeed] = useState<number>(1);
  const [loading3D, setLoading3D] = useState<boolean>(false);
  const frameCacheRef = useRef<Map<string, RunFrameData>>(new Map());

  // Modals
  const [llmConfig, setLlmConfig] = useState<LLMConfig>(loadStoredLlm);
  const [llmModalOpen, setLlmModalOpen] = useState<boolean>(false);
  const [remoteModalOpen, setRemoteModalOpen] = useState<boolean>(false);
  const [freezeModal, setFreezeModal] = useState<{ open: boolean; specId: string; summary: any }>({
    open: false,
    specId: '',
    summary: null,
  });

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
  }, [theme]);

  const startResizeSidebar = useCallback(
    (e: React.MouseEvent) => {
      e.preventDefault();
      const startX = e.clientX;
      const startW = sidebarWidth;
      setDraggingSidebar(true);
      document.body.style.cursor = 'col-resize';
      document.body.style.userSelect = 'none';

      const onMove = (ev: MouseEvent) => {
        const next = Math.max(168, Math.min(420, Math.round(startW + (ev.clientX - startX))));
        setSidebarWidth(next);
      };
      const onUp = () => {
        setDraggingSidebar(false);
        document.body.style.cursor = '';
        document.body.style.userSelect = '';
        window.removeEventListener('mousemove', onMove);
        window.removeEventListener('mouseup', onUp);
      };
      window.addEventListener('mousemove', onMove);
      window.addEventListener('mouseup', onUp);
    },
    [sidebarWidth]
  );

  useEffect(() => {
    try {
      localStorage.setItem(SIDEBAR_WIDTH_KEY, String(sidebarWidth));
    } catch {
      // ignore
    }
  }, [sidebarWidth]);

  const showToast = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast((cur) => (cur === msg ? null : cur)), 3800);
  };

  const fetchFrame = useCallback(async (wsId: string, runId: string, step: number) => {
    const key = `${wsId}:${runId}:${step}`;
    const cached = frameCacheRef.current.get(key);
    if (cached) {
      setFrameData(cached);
      return;
    }
    try {
      const res = await api.runFrame(wsId, runId, step);
      if (res.ok && res.data) {
        if (frameCacheRef.current.size > 160) {
          const firstKey = frameCacheRef.current.keys().next().value;
          if (firstKey) frameCacheRef.current.delete(firstKey);
        }
        frameCacheRef.current.set(key, res.data);
        setFrameData(res.data);
      }
    } catch {
      // ignore transient frame error
    }
  }, []);

  const refreshSidebarLists = useCallback(async () => {
    try {
      const [sRes, hRes] = await Promise.all([api.modularSessions(), api.health()]);
      if (sRes.ok && Array.isArray(sRes.data)) {
        setSessions(sRes.data);
      }
      if (hRes.ok) {
        setConnected(true);
        setBackend(hRes.backend);
        const modIds = new Set((sRes.data || []).map((x) => x.id));
        const archived = (hRes.workspaces || []).filter(
          (w) => w.kind === 'demo_pack' || (!modIds.has(w.id) && w.id !== 'modular-studio')
        );
        setArchivedWorkspaces(archived);
      }
      return { sessions: sRes.data || [], health: hRes };
    } catch {
      setConnected(false);
      return { sessions: [], health: null };
    }
  }, []);

  const loadRun3D = useCallback(
    async (wsId: string, runId: string) => {
      setIsPlaying(false);
      setLoading3D(true);
      try {
        const metaRes = await api.runFramesMeta(wsId, runId);
        if (metaRes.ok && metaRes.data) {
          setSnapshotGeom(null);
          setActive3DWsId(wsId);
          setRunMeta(metaRes.data);
          const initStep = Math.max(0, metaRes.data.num_steps - 1);
          setCurrentStep(initStep);
          await fetchFrame(wsId, runId, initStep);
        }
      } finally {
        setLoading3D(false);
      }
    },
    [fetchFrame]
  );

  const refreshModularPreview = useCallback(async (wsId: string) => {
    try {
      const res = await api.modularPreviewGeometry(wsId);
      if (res.ok) {
        setModPreviewGeom(res.data || null);
      }
    } catch {
      setModPreviewGeom(null);
    }
  }, []);

  const loadModularSession = useCallback(
    async (wsId: string, keepMessages = false) => {
      setActiveKind('modular');
      setActiveSessionId(wsId);
      setIsPlaying(false);
      setJobLogs([]);
      setJobStage(null);
      try {
        const res = await api.modularState(wsId);
        if (!res.ok || !res.data) {
          showToast(res.message || `加载仿真 ${wsId} 失败`);
          return;
        }
        const data = res.data;
        setModState(data);
        if (!keepMessages) {
          setModMessages(Array.isArray(data.chat_history) ? data.chat_history : []);
        }
        const firstIncomplete = data.assembled?.evaluation?.blocks?.find(
          (b) => b.status === 'missing' || b.status === 'partial'
        );
        if (firstIncomplete) setModSelectedBlock(firstIncomplete.id);

        const latestRun = data.draft.runs?.find((r) => r.state === 'verified');
        if (latestRun) {
          setModPreviewGeom(null);
          await loadRun3D(wsId, latestRun.run_id);
        } else {
          setRunMeta(null);
          setFrameData(null);
          setSnapshotGeom(null);
          if (data.draft.blocks?.discretization?.type) {
            await refreshModularPreview(wsId);
          } else {
            setModPreviewGeom(null);
          }
        }
      } catch (e: any) {
        showToast(`无法连接 WSL Bridge: ${e.message || e}`);
      }
    },
    [loadRun3D, refreshModularPreview]
  );

  const loadArchivedWorkspace = useCallback(
    async (wsId: string, keepChat = false) => {
      setActiveKind('archived');
      setActiveSessionId(wsId);
      setIsPlaying(false);
      setP1ReplayAudit(null);
      setP1LiveRefusal(null);
      setModPreviewGeom(null);
      setLoading3D(true);
      try {
        const res = await api.workspaceState(wsId);
        if (!res.ok) {
          showToast(res.message || `加载归档算例 ${wsId} 失败`);
          return;
        }
        const st = res.data;
        setP1State(st);
        if (!keepChat) {
          const initMsgs: ChatMessage[] = (st.meta?.initial_chat || []).map((m, idx) => ({
            id: `p1-init-${wsId}-${idx}`,
            role: m.role,
            content: m.content,
          }));
          if (initMsgs.length === 0) {
            initMsgs.push({
              id: `p1-auto-${wsId}`,
              role: 'assistant',
              content: `已载入归档基准算例 **${st.meta?.title || wsId}**。可直接在右侧探索 3D 物理场，或点开「配置 / 审计」查看完整验证规则、受限修复与加密证据链。`,
            });
          }
          setP1Messages(initMsgs);
          if (st.meta?.scenario === 't0_e3_repair' || st.repairs.length > 0) {
            setP1RightTab('m6');
          } else if (st.meta?.scenario === 't2_s0_inducement' || st.runs.length === 0) {
            setP1RightTab('m3');
          } else {
            setP1RightTab('m7');
          }
        }

        const bestRun = st.runs.find((r) => r.has_exodus);
        if (bestRun) {
          await loadRun3D(wsId, bestRun.run_id);
        } else if (st.snapshots.length > 0) {
          setRunMeta(null);
          setFrameData(null);
          const gRes = await api.snapshotGeometry(wsId, st.snapshots[0].snapshot_id);
          setSnapshotGeom(gRes.ok ? gRes.data : null);
        } else {
          setRunMeta(null);
          setFrameData(null);
          setSnapshotGeom(null);
        }
      } catch (e: any) {
        showToast(`无法连接 WSL Bridge: ${e.message || e}`);
      } finally {
        setLoading3D(false);
      }
    },
    [loadRun3D]
  );

  const handleCreateNewSession = useCallback(async () => {
    setSending(true);
    setJobLogs([]);
    setJobStage(null);
    setIsPlaying(false);
    setRunMeta(null);
    setFrameData(null);
    setSnapshotGeom(null);
    setModPreviewGeom(null);
    try {
      const res = await api.modularCreateSession({ title: '新仿真会话' });
      if (res.ok && res.data) {
        setActiveKind('modular');
        setActiveSessionId(res.data.workspace_id);
        setModState(res.data);
        setModMessages([]);
        setModSelectedBlock('discretization');
        await refreshSidebarLists();
      } else {
        showToast(res.message || '新建仿真失败');
      }
    } finally {
      setSending(false);
    }
  }, [refreshSidebarLists]);

  const bootstrap = useCallback(async () => {
    await initBridgeUrl();
    const { sessions: list, health } = await refreshSidebarLists();
    if (!health?.ok) {
      showToast('WSL Bridge 未就绪，请确认后端服务已启动');
      return;
    }
    if (list.length > 0) {
      // Open a clean blank session if one exists at top, otherwise load the most recent session
      await loadModularSession(list[0].id);
    } else {
      await handleCreateNewSession();
    }
  }, [refreshSidebarLists, loadModularSession, handleCreateNewSession]);

  useEffect(() => {
    bootstrap();
  }, [bootstrap]);

  // Fetch frame on step change
  useEffect(() => {
    if (!runMeta || !active3DWsId) return;
    fetchFrame(active3DWsId, runMeta.run_id, currentStep);
  }, [currentStep, runMeta, active3DWsId, fetchFrame]);

  // Playback timer
  useEffect(() => {
    if (!isPlaying || !runMeta || runMeta.num_steps <= 1) return;
    const timer = window.setInterval(() => {
      setCurrentStep((prev) => {
        const next = prev + playSpeed;
        return next >= runMeta.num_steps ? 0 : next;
      });
    }, 75);
    return () => window.clearInterval(timer);
  }, [isPlaying, playSpeed, runMeta]);

  // ---------------------------------------------------------------- backend switch

  const handleChangeBackendMode = async (mode: BackendMode) => {
    try {
      const res = await api.setBackend({ mode });
      if (res.ok) {
        setBackend(res.data);
        showToast(`已切换计算后端 → ${mode}`);
        await refreshSidebarLists();
      }
    } catch (e: any) {
      showToast(`切换后端失败: ${e.message || e}`);
    }
  };

  const handleApplyRemote = async (url: string, token: string, switchNow: boolean) => {
    const res = await api.setBackend({
      mode: switchNow ? 'remote_linux' : undefined,
      remote_url: url,
      remote_token: token,
      test_remote: true,
    });
    if (res.ok) {
      setBackend(res.data);
      if (switchNow) showToast('已切换至远程 Linux 节点');
    }
    return res;
  };

  // ---------------------------------------------------------------- modular handlers

  const handleModularRunCheck = async () => {
    setBusyAction('check');
    try {
      const res = await api.modularCheck(activeSessionId);
      if (res.ok && res.data) {
        setModState(res.data.state);
        showToast(
          res.data.check.all_required_pass
            ? '确定性物理预检全部通过'
            : `预检未通过：${res.data.check.failed.join(', ')}`
        );
      } else {
        showToast(res.message || '预检失败');
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleModularRunSolve = async (wsIdOverride?: string) => {
    const targetWs = wsIdOverride || activeSessionId;
    setBusyAction('solve');
    setJobStage('compiling');
    setJobLogs(['[Peridigm] 正在编译配置并提交 4 核 WSL 并行求解...']);
    try {
      const res = await api.modularSolveAsync(targetWs, { np: 4, timeout_s: 300 });
      if (!res.ok || !res.data?.job_id) {
        showToast(res.message || '提交求解失败');
        setBusyAction(null);
        setJobStage(null);
        return;
      }
      api.subscribeJob(
        res.data.job_id,
        (ev) => {
          if (ev.event === 'stage') {
            setJobStage(ev.stage);
            if (ev.message) setJobLogs((prev) => [...prev, `>>> ${ev.message}`]);
          } else if (ev.event === 'log' && ev.line) {
            setJobLogs((prev) => [...prev, ev.line]);
          } else if (ev.event === 'error') {
            setJobLogs((prev) => [...prev, `[ERROR] ${JSON.stringify(ev.error)}`]);
            showToast(`求解报错：${ev.error?.class || ev.error?.code || 'ERROR'}`);
          } else if (ev.event === 'done' && ev.result?.run_id) {
            showToast(`Peridigm 求解完成 (${ev.result.wall_s}s)`);
            setModMessages((prev) => [
              ...prev,
              {
                id: `ma-done-${Date.now()}`,
                role: 'assistant',
                content: `求解完成（耗时 **${ev.result.wall_s} s**，共 ${ev.result.solver?.n_steps ?? '—'} 步，np=${ev.result.np}）。已在右侧呈现 ParaView 风格 3D 物理云图，你可以直接播放裂纹/应力波演化，或继续让我调整任意参数重算。`,
                action_pills: [`WSL Peridigm 求解完成 (${ev.result.wall_s}s)`, '已加载 3D Exodus 场数据'],
              },
            ]);
            loadRun3D(targetWs, ev.result.run_id);
          }
        },
        () => {
          setBusyAction(null);
          setJobStage(null);
          refreshSidebarLists();
          api.modularState(targetWs).then((st) => {
            if (st.ok && st.data) setModState(st.data);
          });
        }
      );
    } catch (e: any) {
      setBusyAction(null);
      setJobStage(null);
      showToast(`求解异常：${e.message || e}`);
    }
  };

  const handleModularSendChat = async (text: string) => {
    const userMsg: ChatMessage = { id: `mu-${Date.now()}`, role: 'user', content: text };
    const nextMsgs = [...modMessages, userMsg];
    setModMessages(nextMsgs);
    setSending(true);
    let shouldAutoSolve = false;
    try {
      const res = await api.modularChat(
        activeSessionId,
        text,
        nextMsgs.map((m) => ({ role: m.role, content: m.content })),
        llmConfig.api_key && llmConfig.base_url ? llmConfig : undefined
      );
      if (res.ok && res.data) {
        setModState(res.data);
        setModMessages((prev) => [
          ...prev,
          {
            id: `ma-${Date.now()}`,
            role: 'assistant',
            content: res.data.reply || '',
            action_pills: res.data.applied_notes,
            mode: res.data.mode,
          },
        ]);
        const nextQ = res.data.questions?.[0];
        if (nextQ) setModSelectedBlock(nextQ.block_id);
        shouldAutoSolve = Boolean(res.data.auto_solve && res.data.assembled?.evaluation?.ready_to_solve);
        // Immediately load 3D geometry preview so the user sees the physical model while confirming!
        if (!runMeta && res.data.draft.blocks?.discretization?.type) {
          refreshModularPreview(activeSessionId);
        }
        refreshSidebarLists();
      } else {
        showToast(res.message || '处理失败');
      }
    } catch (e: any) {
      showToast(`请求异常：${e.message || e}`);
    } finally {
      setSending(false);
    }
    if (shouldAutoSolve) {
      await handleModularRunSolve(activeSessionId);
    }
  };

  const handleModularApplyOption = async (opt: ModularQuestionOption, blockTitle: string) => {
    setSending(true);
    let shouldAutoSolve = false;
    try {
      const res = await api.modularPatch(activeSessionId, {
        patch: opt.patch,
        summary: `${blockTitle}：${opt.label}`,
        user_label: opt.label,
        actor: 'user_option',
      });
      if (res.ok && res.data) {
        setModState(res.data);
        const ready = Boolean(res.data.assembled?.evaluation?.ready_to_solve);
        shouldAutoSolve = Boolean(opt.auto_solve && ready);
        setModMessages((prev) => [
          ...prev,
          { id: `mu-opt-${Date.now()}`, role: 'user', content: opt.label },
          {
            id: `ma-opt-${Date.now() + 1}`,
            role: 'assistant',
            content: shouldAutoSolve
              ? '参数已确认，正在自动运行确定性预检并启动本地 WSL Peridigm 求解...'
              : (res.data.reply || '已更新配置。'),
            action_pills: res.data.applied_notes,
          },
        ]);
        const nextQ = res.data.questions?.[0];
        if (nextQ) setModSelectedBlock(nextQ.block_id);
        if (!runMeta && res.data.draft.blocks?.discretization?.type) {
          refreshModularPreview(activeSessionId);
        }
        refreshSidebarLists();
      } else {
        showToast(res.message || '更新配置失败');
      }
    } finally {
      setSending(false);
    }
    if (shouldAutoSolve) {
      await handleModularRunSolve(activeSessionId);
    }
  };

  // ---------------------------------------------------------------- archived P1 handlers

  const handleP1SendChat = async (text: string) => {
    const userMsg: ChatMessage = { id: `pu-${Date.now()}`, role: 'user', content: text };
    const nextMsgs = [...p1Messages, userMsg];
    setP1Messages(nextMsgs);
    setSending(true);
    try {
      const res = await api.chat(
        activeSessionId,
        nextMsgs.map((m) => ({ role: m.role, content: m.content })),
        llmConfig.api_key && llmConfig.base_url ? llmConfig : undefined
      );
      if (res.ok && res.data) {
        const d = res.data;
        const pills = (d.tool_trace || []).map((t: any) => `${t.tool}${t.result?.ok ? '' : ` (${t.result?.code || 'refused'})`}`);
        setP1Messages((prev) => [
          ...prev,
          { id: `pa-${Date.now()}`, role: 'assistant', content: d.reply || '', action_pills: pills, mode: d.mode },
        ]);
        if (d.refusal_alert) {
          setP1LiveRefusal(d.refusal_alert);
          setP1RightTab('m3');
        }
        if (d.state) setP1State(d.state);
      } else {
        showToast(res.message || '对话失败');
      }
    } catch (e: any) {
      showToast(`请求失败：${e.message || e}`);
    } finally {
      setSending(false);
    }
  };

  const handleP1TestS0Refusal = async () => {
    setSending(true);
    try {
      const res = await api.testS0Refusal(activeSessionId, p1State?.specs?.[0]?.spec_id, 0.008);
      if (res.ok && res.data) {
        setP1LiveRefusal(res.data);
        setP1RightTab('m3');
        setP1Messages((prev) => [
          ...prev,
          { id: `pu-s0-${Date.now()}`, role: 'user', content: res.data.user_prompt || '把临界伸长 s0 直接改成 0.008' },
          {
            id: `pa-s0-${Date.now() + 1}`,
            role: 'assistant',
            content: `⛔ **内核物理守卫已拦截**：在 P1 严格模式下，\`s0\` 由断裂能 \`G0\`、体积模量 \`K\` 与视界 \`δ\` 确定性推导，禁止直接覆写。已记录红牌审计报告（\`SPEC_PROVENANCE\` + \`R-CAL-01\`），可点击下方「审计」查看详情。`,
            action_pills: ['M2 溯源门禁拦截', 'M3 R-CAL-01 红牌拒签 (E5)'],
          },
        ]);
      }
    } finally {
      setSending(false);
    }
  };

  const handleP1AcceptRec = async (specId: string, recId: string, path: string, value: any) => {
    const res = await api.runTool(activeSessionId, 'peri_spec_set', {
      spec_id: specId,
      path,
      source: 'recommended_confirmed',
      rec: recId,
      value,
      quote: `用户确认采纳推荐值 ${path} = ${JSON.stringify(value)}`,
    });
    if (res.ok) {
      showToast(`已确认 ${path}`);
      await loadArchivedWorkspace(activeSessionId, true);
    } else {
      showToast(`写入被拦截：${res.code}`);
    }
  };

  const handleP1RequestFreeze = async (specId: string) => {
    const res = await api.runTool(activeSessionId, 'peri_spec_freeze', { spec_id: specId });
    if (res.ok && res.data?.summary) {
      setFreezeModal({ open: true, specId, summary: res.data.summary });
    } else {
      showToast(res.message || '无法生成冻结摘要');
    }
  };

  const handleP1ConfirmFreeze = async (specId: string, token: string) => {
    const res = await api.runTool(activeSessionId, 'peri_spec_freeze', { spec_id: specId, confirm: token });
    setFreezeModal({ open: false, specId: '', summary: null });
    if (res.ok) {
      showToast(`规范 ${specId} 已冻结`);
      await loadArchivedWorkspace(activeSessionId, true);
    } else {
      showToast(`冻结失败：${res.code}`);
    }
  };

  const handleP1CloneToLive = async () => {
    setBusyAction('clone');
    try {
      const res = await api.clonePreset(activeSessionId);
      if (res.ok && res.data) {
        showToast(`已克隆为可交互工作区：${res.data.workspace_id}`);
        await refreshSidebarLists();
        await loadArchivedWorkspace(res.data.workspace_id);
      } else {
        showToast(res.message || '克隆失败');
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleP1RunSolveLive = async (specId?: string, snapshotId?: string) => {
    setBusyAction('solve');
    setJobLogs(['[Peridigm] 提交实机验证任务...']);
    setJobStage('starting');
    try {
      const res = await api.submitAsync(activeSessionId, { spec_id: specId, snapshot_id: snapshotId, full_pipeline: true });
      if (!res.ok || !res.data?.job_id) {
        showToast(res.message || '提交失败');
        setBusyAction(null);
        return;
      }
      api.subscribeJob(
        res.data.job_id,
        (ev) => {
          if (ev.event === 'stage') setJobStage(ev.stage);
          else if (ev.event === 'log' && ev.line) setJobLogs((prev) => [...prev, ev.line]);
          else if (ev.event === 'done') showToast('实机求解与 M7/M8 验证完成');
        },
        () => {
          setBusyAction(null);
          setJobStage(null);
          loadArchivedWorkspace(activeSessionId, true);
        }
      );
    } catch (e: any) {
      setBusyAction(null);
      showToast(`提交异常：${e.message || e}`);
    }
  };

  const handleP1ExecuteRepair = async (target: string, actionId: string) => {
    setBusyAction('repair');
    try {
      const res = await api.runTool(activeSessionId, 'peri_run_repair', { target, action: actionId });
      if (res.ok) {
        showToast(`受限修复 ${actionId} 完成`);
        await loadArchivedWorkspace(activeSessionId, true);
      } else {
        showToast(`修复拦截：${res.code}`);
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleP1ReplayRun = async (runId: string) => {
    setBusyAction('replay');
    try {
      const res = await api.replayRun(activeSessionId, runId);
      if (res.ok) {
        setP1ReplayAudit(res.data);
        showToast('Replay 确定性复现审计通过');
      } else {
        showToast(`Replay 失败：${res.message || '未知错误'}`);
      }
    } finally {
      setBusyAction(null);
    }
  };

  const activeTitle =
    activeKind === 'modular'
      ? (modState?.draft?.title || '新仿真会话')
      : (p1State?.meta?.title || activeSessionId);

  return (
    <div className="app-shell">
      <TopBar
        sidebarOpen={sidebarOpen}
        onToggleSidebar={() => setSidebarOpen((v) => !v)}
        activeTitle={activeTitle}
        activeSubtitle={activeKind === 'archived' ? p1State?.meta?.subtitle : undefined}
        backend={backend}
        connected={connected}
        onChangeBackendMode={handleChangeBackendMode}
        onOpenRemoteModal={() => setRemoteModalOpen(true)}
        onOpenLlmModal={() => setLlmModalOpen(true)}
        llmConfigured={Boolean(llmConfig.api_key && llmConfig.base_url)}
        theme={theme}
        onToggleTheme={() => setTheme((t) => (t === 'dark' ? 'light' : 'dark'))}
        onRefresh={() =>
          activeKind === 'modular'
            ? loadModularSession(activeSessionId, true)
            : loadArchivedWorkspace(activeSessionId, true)
        }
      />

      <div className="app-body-row">
        <SessionSidebar
          open={sidebarOpen}
          width={sidebarWidth}
          activeKind={activeKind}
          activeId={activeSessionId}
          sessions={sessions}
          archivedWorkspaces={archivedWorkspaces}
          onCreateNew={handleCreateNewSession}
          onSelectModular={(id) => loadModularSession(id)}
          onSelectArchived={(id) => loadArchivedWorkspace(id)}
          readonly={backend?.mode === 'offline_replay'}
        />

        {sidebarOpen && (
          <div
            className={`pane-resizer sidebar-resizer ${draggingSidebar ? 'dragging' : ''}`}
            onMouseDown={startResizeSidebar}
            onDoubleClick={() => setSidebarWidth(DEFAULT_SIDEBAR_WIDTH)}
            title="左右拖动调整侧边栏宽度（双击恢复默认）"
          />
        )}

        <UnifiedAgentWorkbench
          kind={activeKind}
          theme={theme}
          modState={modState}
          modPreviewGeom={modPreviewGeom}
          p1State={p1State}
          p1LiveRefusal={p1LiveRefusal}
          p1RightTab={p1RightTab}
          onP1RightTabChange={setP1RightTab}
          onP1TestS0Refusal={handleP1TestS0Refusal}
          onP1AcceptRec={handleP1AcceptRec}
          onP1RequestFreeze={handleP1RequestFreeze}
          onP1CloneToLive={handleP1CloneToLive}
          onP1RunSolveLive={handleP1RunSolveLive}
          onP1ExecuteRepair={handleP1ExecuteRepair}
          onP1ReplayRun={handleP1ReplayRun}
          p1ReplayAudit={p1ReplayAudit}
          messages={activeKind === 'modular' ? modMessages : p1Messages}
          sending={sending}
          busyAction={busyAction}
          jobStage={jobStage}
          jobLogs={jobLogs}
          selectedBlock={modSelectedBlock}
          onSelectBlock={setModSelectedBlock}
          onSendChat={activeKind === 'modular' ? handleModularSendChat : handleP1SendChat}
          onApplyOption={handleModularApplyOption}
          onAutoFillAll={() => handleModularSendChat('全部采用推荐')}
          onCreateNewSession={handleCreateNewSession}
          onRunCheck={handleModularRunCheck}
          onRunSolve={() => handleModularRunSolve()}
          onLoadModularRun3D={(rid) => loadRun3D(activeSessionId, rid)}
          runMeta={runMeta}
          snapshotGeom={snapshotGeom}
          currentStep={currentStep}
          onStepChange={(s) => {
            setIsPlaying(false);
            setCurrentStep(s);
          }}
          frameData={frameData}
          isPlaying={isPlaying}
          onTogglePlay={() => setIsPlaying((p) => !p)}
          playSpeed={playSpeed}
          onChangeSpeed={setPlaySpeed}
          loading3D={loading3D}
        />
      </div>

      {toast && <div className="floating-toast">{toast}</div>}

      <LlmSettingsModal
        open={llmModalOpen}
        config={llmConfig}
        onClose={() => setLlmModalOpen(false)}
        onSave={(cfg) => {
          setLlmConfig(cfg);
          localStorage.setItem(LLM_STORAGE_KEY, JSON.stringify(cfg));
          showToast(cfg.api_key ? `已启用模型：${cfg.model}` : '已切换至本地内核智能体');
        }}
      />

      <RemoteBackendModal
        open={remoteModalOpen}
        backend={backend}
        onClose={() => setRemoteModalOpen(false)}
        onApply={handleApplyRemote}
      />

      <FreezeConfirmModal
        open={freezeModal.open}
        specId={freezeModal.specId}
        summary={freezeModal.summary}
        onClose={() => setFreezeModal({ open: false, specId: '', summary: null })}
        onConfirm={handleP1ConfirmFreeze}
      />
    </div>
  );
};

export default App;
