import React, { useState } from 'react';
import {
  Plus,
  MessageSquare,
  Flame,
  Wrench,
  ShieldAlert,
  ChevronDown,
  ChevronRight,
  CheckCircle2,
  Circle,
  Archive,
} from 'lucide-react';
import type { ModularSessionItem, WorkspaceListItem } from '../types';

interface SessionSidebarProps {
  open: boolean;
  width: number;
  activeKind: 'modular' | 'archived';
  activeId: string;
  sessions: ModularSessionItem[];
  archivedWorkspaces: WorkspaceListItem[];
  onCreateNew: () => void;
  onSelectModular: (sessionId: string) => void;
  onSelectArchived: (wsId: string) => void;
  readonly?: boolean;
}

const ARCHIVED_LABELS: Record<string, { label: string; icon: React.ReactNode }> = {
  't2mo-fracture': { label: 'T2 动态断裂 (32k)', icon: <Flame size={13} style={{ color: '#f43f5e' }} /> },
  't0-e3-repair': { label: 'T0 步长自愈案例', icon: <Wrench size={13} style={{ color: '#f59e0b' }} /> },
  't2-s0-inducement': { label: 's0 物理守卫拦截', icon: <ShieldAlert size={13} style={{ color: '#818cf8' }} /> },
};

export const SessionSidebar: React.FC<SessionSidebarProps> = ({
  open,
  width,
  activeKind,
  activeId,
  sessions,
  archivedWorkspaces,
  onCreateNew,
  onSelectModular,
  onSelectArchived,
  readonly,
}) => {
  const [archiveOpen, setArchiveOpen] = useState(true);

  if (!open) return null;

  return (
    <aside className="session-sidebar" style={{ width }}>
      <div className="sidebar-top">
        <button
          className="sidebar-new-btn"
          onClick={onCreateNew}
          disabled={readonly}
          title="开启一个新的自然语言仿真会话"
        >
          <Plus size={15} />
          <span>新建仿真</span>
        </button>
      </div>

      <div className="sidebar-scroll">
        <div className="sidebar-section-label">我的仿真</div>
        <div className="sidebar-list">
          {sessions.length === 0 ? (
            <div className="sidebar-empty">点击上方开启首次仿真</div>
          ) : (
            sessions.map((s) => {
              const isAct = activeKind === 'modular' && activeId === s.id;
              return (
                <button
                  key={s.id}
                  className={`sidebar-item ${isAct ? 'active' : ''}`}
                  onClick={() => onSelectModular(s.id)}
                  title={`${s.title} (${s.done_count}/${s.total_count})`}
                >
                  {s.has_run ? (
                    <CheckCircle2 size={13} style={{ color: 'var(--emerald)', flexShrink: 0 }} />
                  ) : s.done_count > 0 ? (
                    <Circle size={11} style={{ color: 'var(--accent)', fill: 'var(--accent)', flexShrink: 0 }} />
                  ) : (
                    <MessageSquare size={13} style={{ color: 'var(--text-muted)', flexShrink: 0 }} />
                  )}
                  <span className="sidebar-item-title">{s.title}</span>
                  {s.has_run && <span className="sidebar-tag mono">3D</span>}
                </button>
              );
            })
          )}
        </div>

        {/* Archived P1 Benchmark & Paper 13 Evidence Cases — folded smoothly into the same unified sidebar */}
        {archivedWorkspaces.length > 0 && (
          <div className="sidebar-archive-section">
            <button
              type="button"
              className="sidebar-section-toggle"
              onClick={() => setArchiveOpen((v) => !v)}
            >
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                <Archive size={12} />
                <span>基准与归档证据</span>
              </span>
              {archiveOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
            </button>

            {archiveOpen && (
              <div className="sidebar-list">
                {archivedWorkspaces.map((ws) => {
                  const isAct = activeKind === 'archived' && activeId === ws.id;
                  const meta = ARCHIVED_LABELS[ws.id];
                  return (
                    <button
                      key={ws.id}
                      className={`sidebar-item ${isAct ? 'active' : ''}`}
                      onClick={() => onSelectArchived(ws.id)}
                      title={ws.subtitle}
                    >
                      <span style={{ flexShrink: 0, display: 'inline-flex' }}>
                        {meta ? meta.icon : <Archive size={13} />}
                      </span>
                      <span className="sidebar-item-title">{meta ? meta.label : ws.title}</span>
                      {ws.kind === 'workspace' && <span className="sidebar-tag mono">LIVE</span>}
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </div>
    </aside>
  );
};
