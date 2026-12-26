import React, { useState } from 'react';
import { X, Server, Settings, Snowflake, CheckCircle2, AlertTriangle, Lock, Sliders } from 'lucide-react';
import type { BackendConfig, LLMConfig } from '../types';

export const DEFAULT_LLM_MODEL = 'gpt-6-luna';

export const LlmSettingsModal: React.FC<{
  open: boolean;
  config: LLMConfig;
  onClose: () => void;
  onSave: (cfg: LLMConfig) => void;
}> = ({ open, config, onClose, onSave }) => {
  const [baseUrl, setBaseUrl] = useState(config.base_url);
  const [apiKey, setApiKey] = useState(config.api_key);
  const [model, setModel] = useState(config.model || DEFAULT_LLM_MODEL);

  if (!open) return null;
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-box" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 7 }}>
            <Settings size={15} /> OpenAI 兼容 API 设置（严格绑定 20 个 peri_* 工具）
          </span>
          <button className="icon-btn" onClick={onClose}><X size={13} /></button>
        </div>
        <div className="modal-body">
          <div className="card" style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
            支持任意 OpenAI 兼容接口（OpenAI / DeepSeek / Qwen / 本地 Ollama / vLLM）。
            <strong>留空 API Key 时自动使用零配置「内核引导离线演示模式」</strong>，所有操作均经过真实 `peri_*` 守卫，无裸 YAML 写权限。
          </div>
          <div className="form-field">
            <label>Base URL</label>
            <input
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
              placeholder="例如: https://api.openai.com/v1 或 http://127.0.0.1:11434/v1"
            />
          </div>
          <div className="form-field">
            <label>API Key（仅保存在本机浏览器本地存储，不写入代码仓）</label>
            <input
              type="password"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              placeholder="sk-...（留空则使用离线内核引导模式）"
            />
          </div>
          <div className="form-field">
            <label>Model</label>
            <input value={model} onChange={(e) => setModel(e.target.value)} placeholder="gpt-6-luna / deepseek-chat / qwen2.5" />
          </div>
        </div>
        <div className="modal-footer">
          <button
            className="icon-btn"
            onClick={() => {
              setBaseUrl('');
              setApiKey('');
              onSave({ base_url: '', api_key: '', model: model.trim() || DEFAULT_LLM_MODEL });
              onClose();
            }}
          >
            切回离线内核引导
          </button>
          <button
            className="icon-btn primary"
            onClick={() => {
              onSave({ base_url: baseUrl.trim(), api_key: apiKey.trim(), model: model.trim() || DEFAULT_LLM_MODEL });
              onClose();
            }}
          >
            保存配置
          </button>
        </div>
      </div>
    </div>
  );
};

export const RemoteBackendModal: React.FC<{
  open: boolean;
  backend: BackendConfig | null;
  onClose: () => void;
  onApply: (url: string, token: string, switchNow: boolean) => Promise<any>;
}> = ({ open, backend, onClose, onApply }) => {
  const [url, setUrl] = useState(backend?.remote_url || 'http://127.0.0.1:8766');
  const [token, setToken] = useState('');
  const [probe, setProbe] = useState<any>(null);
  const [testing, setTesting] = useState(false);

  if (!open) return null;
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-box" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 7 }}>
            <Server size={15} /> 远程 Linux / HPC 求解节点配置（SolverBackend）
          </span>
          <button className="icon-btn" onClick={onClose}><X size={13} /></button>
        </div>
        <div className="modal-body">
          <div className="card" style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
            在远程 Linux 服务器运行相同桥接服务（建议通过 SSH 端口转发），即可将桌面端无缝切换到多核/集群 Peridigm 求解节点：
            <pre className="mono" style={{ margin: '6px 0 0', padding: '6px 8px', background: 'var(--bg-panel)', borderRadius: 5, fontSize: 10.5, overflowX: 'auto' }}>
              {backend?.ssh_hint || 'ssh -L 8766:127.0.0.1:8765 user@hpc-node ...'}
            </pre>
          </div>
          <div className="form-field">
            <label>Remote Bridge URL</label>
            <input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="http://127.0.0.1:8766" />
          </div>
          <div className="form-field">
            <label>Bearer Token（可选）</label>
            <input type="password" value={token} onChange={(e) => setToken(e.target.value)} placeholder="可选鉴权令牌" />
          </div>
          {probe && (
            <div className="card" style={{ borderColor: probe.reachable ? 'var(--emerald)' : 'var(--crimson)' }}>
              <div style={{ fontWeight: 700, color: probe.reachable ? 'var(--emerald)' : 'var(--crimson)', display: 'flex', alignItems: 'center', gap: 5 }}>
                {probe.reachable ? <CheckCircle2 size={14} /> : <AlertTriangle size={14} />}
                {probe.reachable ? '远程求解节点连接正常' : '远程节点未连通'}
              </div>
              {probe.error && <div className="mono" style={{ fontSize: 11, marginTop: 4 }}>{probe.error}</div>}
            </div>
          )}
        </div>
        <div className="modal-footer">
          <button
            className="icon-btn"
            disabled={testing}
            onClick={async () => {
              setTesting(true);
              try {
                const res = await onApply(url, token, false);
                setProbe(res?.remote_probe || { reachable: false, error: '无响应' });
              } finally {
                setTesting(false);
              }
            }}
          >
            {testing ? '探测中…' : '测试连通性'}
          </button>
          <button
            className="icon-btn primary"
            disabled={testing}
            onClick={async () => {
              setTesting(true);
              try {
                await onApply(url, token, true);
                onClose();
              } finally {
                setTesting(false);
              }
            }}
          >
            切换至远程 Linux 后端
          </button>
        </div>
      </div>
    </div>
  );
};

export const FreezeConfirmModal: React.FC<{
  open: boolean;
  specId: string;
  summary: any;
  onClose: () => void;
  onConfirm: (specId: string, token: string) => void;
}> = ({ open, specId, summary, onClose, onConfirm }) => {
  if (!open || !summary) return null;
  const rows: any[] = summary.rows || [];
  const prot = rows.filter((r) => r.path.startsWith('protected.'));
  const num = rows.filter((r) => !r.path.startsWith('protected.'));
  const missing: string[] = summary.missing_protected || [];

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-box" style={{ width: 640 }} onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 7 }}>
            <Snowflake size={15} color="var(--accent)" /> M2 两步冻结确认 · {specId}
          </span>
          <button className="icon-btn" onClick={onClose}><X size={13} /></button>
        </div>
        <div className="modal-body">
          {missing.length > 0 ? (
            <div className="refusal-banner">
              <h4>仍有缺失的受保护物理字段，暂不允许冻结</h4>
              <div className="mono" style={{ fontSize: 11.5 }}>{missing.join(', ')}</div>
            </div>
          ) : (
            <div className="seal-banner">
              <strong>Confirm Token: </strong>
              <span className="mono">{summary.confirm_token}</span> — 确认后将生成不可变修订版快照，受保护物理意图在后续 M6 修复中将被严格锁定。
            </div>
          )}

          <div className="card">
            <div className="card-title"><span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}><Lock size={12} color="var(--amber)" /> 受保护物理意图域 ({prot.length})</span></div>
            <table className="spec-table mono" style={{ fontSize: 11 }}>
              <tbody>
                {prot.map((r) => (
                  <tr key={r.path}>
                    <td>{r.path.replace(/^protected\./, '')}</td>
                    <td>{JSON.stringify(r.value)}</td>
                    <td><span className="badge badge-pass">{r.source || r.status}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="card">
            <div className="card-title"><span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}><Sliders size={12} color="var(--accent)" /> 数值与环境域 ({num.length})</span></div>
            <table className="spec-table mono" style={{ fontSize: 11 }}>
              <tbody>
                {num.map((r) => (
                  <tr key={r.path}>
                    <td>{r.path}</td>
                    <td>{JSON.stringify(r.value)}</td>
                    <td><span className="badge badge-info">{r.source || r.status}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
        <div className="modal-footer">
          <button className="icon-btn" onClick={onClose}>取消</button>
          <button
            className="icon-btn primary"
            disabled={missing.length > 0 || !summary.confirm_token}
            onClick={() => onConfirm(specId, summary.confirm_token)}
          >
            <Snowflake size={13} /> 确认并冻结修订版
          </button>
        </div>
      </div>
    </div>
  );
};
