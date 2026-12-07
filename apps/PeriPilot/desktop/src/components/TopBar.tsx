import React from 'react';
import {
  Cpu,
  HardDrive,
  Server,
  Settings,
  Sun,
  Moon,
  RefreshCw,
  PanelLeft,
} from 'lucide-react';
import type { BackendConfig, BackendMode } from '../types';

interface TopBarProps {
  sidebarOpen: boolean;
  onToggleSidebar: () => void;
  activeTitle: string;
  activeSubtitle?: string;
  backend: BackendConfig | null;
  connected: boolean;
  onChangeBackendMode: (mode: BackendMode) => void;
  onOpenRemoteModal: () => void;
  onOpenLlmModal: () => void;
  llmConfigured: boolean;
  theme: 'dark' | 'light';
  onToggleTheme: () => void;
  onRefresh: () => void;
}

export const TopBar: React.FC<TopBarProps> = ({
  sidebarOpen,
  onToggleSidebar,
  activeTitle,
  activeSubtitle,
  backend,
  connected,
  onChangeBackendMode,
  onOpenRemoteModal,
  onOpenLlmModal,
  llmConfigured,
  theme,
  onToggleTheme,
  onRefresh,
}) => {
  const mode = backend?.mode || 'wsl_local';

  return (
    <header className="topbar">
      <div className="topbar-left">
        <button
          className={`icon-btn ${sidebarOpen ? 'active-subtle' : ''}`}
          style={{ padding: '5px 7px' }}
          onClick={onToggleSidebar}
          title={sidebarOpen ? '收起算例侧边栏' : '展开算例侧边栏'}
        >
          <PanelLeft size={15} />
        </button>

        <div className="brand-compact">
          <div className="brand-mark-sm">PP</div>
          <span className="brand-title">PeriPilot</span>
        </div>

        {activeTitle && (
          <>
            <span className="topbar-slash">/</span>
            <span className="topbar-case-title" title={activeSubtitle || activeTitle}>
              {activeTitle}
            </span>
          </>
        )}
      </div>

      <div className="topbar-right">
        <div className="backend-select" title="计算后端（本地 WSL / 远程 Linux / 离线回放）">
          <span className={`status-dot ${connected ? (mode === 'offline_replay' ? 'offline' : 'online') : 'error'}`} />
          {mode === 'wsl_local' && <Cpu size={13} />}
          {mode === 'remote_linux' && <Server size={13} />}
          {mode === 'offline_replay' && <HardDrive size={13} />}
          <select
            value={mode}
            onChange={(e) => {
              const next = e.target.value as BackendMode;
              if (next === 'remote_linux' && !backend?.remote_url) {
                onOpenRemoteModal();
              } else {
                onChangeBackendMode(next);
              }
            }}
          >
            <option value="wsl_local">WSL Local Peridigm</option>
            <option value="remote_linux">Remote Linux Compute</option>
            <option value="offline_replay">Offline Replay</option>
          </select>
        </div>

        {mode === 'remote_linux' && (
          <button className="icon-btn" onClick={onOpenRemoteModal} title="配置远程 Linux 求解节点">
            <Server size={13} />
          </button>
        )}

        <button className="icon-btn" onClick={onOpenLlmModal} title="配置 OpenAI 兼容模型 API">
          <Settings size={13} />
          <span>{llmConfigured ? 'API 模型' : '内核智能体'}</span>
        </button>

        <button className="icon-btn" onClick={onToggleTheme} title="切换深色 / 浅色论文主题">
          {theme === 'dark' ? <Sun size={13} /> : <Moon size={13} />}
        </button>

        <button className="icon-btn" onClick={onRefresh} title="刷新状态">
          <RefreshCw size={13} />
        </button>
      </div>
    </header>
  );
};
