import React from 'react';
import { Activity } from 'lucide-react';
import type { RunEntry, RunFramesMeta } from '../types';

interface QoIChartsProps {
  run: RunEntry | null;
  runMeta: RunFramesMeta | null;
  currentStep: number;
  onSelectStep: (step: number) => void;
}

interface Series {
  label: string;
  color: string;
  x: number[];
  y: number[];
}

function MiniLineChart({
  title,
  xUnit,
  yUnit,
  series,
  cursorX,
  markerX,
  markerLabel,
  onClickFraction,
}: {
  title: string;
  xUnit: string;
  yUnit: string;
  series: Series[];
  cursorX?: number;
  markerX?: number;
  markerLabel?: string;
  onClickFraction?: (frac: number) => void;
}) {
  const W = 340;
  const H = 132;
  const padL = 42;
  const padR = 12;
  const padT = 18;
  const padB = 24;
  const pw = W - padL - padR;
  const ph = H - padT - padB;

  const allX = series.flatMap((s) => s.x);
  const allY = series.flatMap((s) => s.y);
  if (allX.length === 0 || allY.length === 0) {
    return (
      <div className="card" style={{ marginBottom: 0, height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--text-muted)' }}>
        暂无 {title} 数据
      </div>
    );
  }
  const xmin = Math.min(...allX);
  const xmax = Math.max(...allX) || 1;
  let ymin = Math.min(...allY);
  let ymax = Math.max(...allY);
  if (Math.abs(ymax - ymin) < 1e-18) {
    ymin -= 1;
    ymax += 1;
  } else {
    const pad = (ymax - ymin) * 0.08;
    ymin -= pad;
    ymax += pad;
  }

  const sx = (v: number) => padL + ((v - xmin) / Math.max(xmax - xmin, 1e-18)) * pw;
  const sy = (v: number) => padT + ph - ((v - ymin) / Math.max(ymax - ymin, 1e-18)) * ph;

  return (
    <div
      style={{
        flex: 1,
        minWidth: 0,
        background: 'var(--bg-elevated)',
        border: '1px solid var(--border)',
        borderRadius: 8,
        padding: '6px 8px',
        display: 'flex',
        flexDirection: 'column',
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 2 }}>
        <span style={{ fontSize: 11.5, fontWeight: 700 }}>{title}</span>
        <div style={{ display: 'flex', gap: 8, fontSize: 10.5, color: 'var(--text-muted)' }}>
          {series.map((s) => (
            <span key={s.label} style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
              <span style={{ width: 8, height: 2.5, background: s.color, display: 'inline-block' }} />
              {s.label}
            </span>
          ))}
        </div>
      </div>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        style={{ width: '100%', height: '100%', flex: 1, cursor: onClickFraction ? 'crosshair' : 'default' }}
        onClick={(e) => {
          if (!onClickFraction) return;
          const rect = e.currentTarget.getBoundingClientRect();
          const rx = ((e.clientX - rect.left) / rect.width) * W;
          const frac = Math.max(0, Math.min(1, (rx - padL) / pw));
          onClickFraction(frac);
        }}
      >
        {/* Grid lines */}
        {[0, 0.5, 1].map((g) => {
          const y = padT + ph * g;
          const val = ymax - (ymax - ymin) * g;
          return (
            <g key={g}>
              <line x1={padL} x2={W - padR} y1={y} y2={y} stroke="var(--border)" strokeDasharray="3 3" strokeWidth={0.8} />
              <text x={padL - 5} y={y + 3} textAnchor="end" fontSize={9} fill="var(--text-muted)" className="mono">
                {Math.abs(val) < 1e-3 && val !== 0 ? val.toExponential(1) : val.toFixed(2)}
              </text>
            </g>
          );
        })}

        {/* Axes */}
        <line x1={padL} x2={W - padR} y1={padT + ph} y2={padT + ph} stroke="var(--border-strong)" strokeWidth={1} />
        <line x1={padL} x2={padL} y1={padT} y2={padT + ph} stroke="var(--border-strong)" strokeWidth={1} />

        {/* Marker e.g. crack initiation time */}
        {markerX !== undefined && markerX >= xmin && markerX <= xmax && (
          <g>
            <line
              x1={sx(markerX)}
              x2={sx(markerX)}
              y1={padT}
              y2={padT + ph}
              stroke="#ef4444"
              strokeWidth={1.2}
              strokeDasharray="4 2"
            />
            <text x={sx(markerX) + 3} y={padT + 9} fontSize={9} fill="#ef4444" fontWeight={700} className="mono">
              {markerLabel}
            </text>
          </g>
        )}

        {/* Curves */}
        {series.map((s) => {
          const step = Math.max(1, Math.floor(s.x.length / 260));
          const pts: string[] = [];
          for (let i = 0; i < s.x.length; i += step) {
            pts.push(`${sx(s.x[i]).toFixed(1)},${sy(s.y[i]).toFixed(1)}`);
          }
          if (s.x.length > 1) {
            const last = s.x.length - 1;
            pts.push(`${sx(s.x[last]).toFixed(1)},${sy(s.y[last]).toFixed(1)}`);
          }
          return (
            <polyline
              key={s.label}
              fill="none"
              stroke={s.color}
              strokeWidth={1.9}
              strokeLinejoin="round"
              points={pts.join(' ')}
            />
          );
        })}

        {/* Current step playhead */}
        {cursorX !== undefined && cursorX >= xmin && cursorX <= xmax && (
          <line x1={sx(cursorX)} x2={sx(cursorX)} y1={padT} y2={padT + ph} stroke="#38bdf8" strokeWidth={1.5} />
        )}

        {/* X ticks */}
        <text x={padL} y={H - 5} fontSize={9} fill="var(--text-muted)" className="mono">
          {xmin.toFixed(1)} {xUnit}
        </text>
        <text x={W - padR} y={H - 5} textAnchor="end" fontSize={9} fill="var(--text-muted)" className="mono">
          {xmax.toFixed(2)} {xUnit} ({yUnit})
        </text>
      </svg>
    </div>
  );
}

export const QoICharts: React.FC<QoIChartsProps> = ({ run, runMeta, currentStep, onSelectStep }) => {
  const qoi = run?.qoi?.qoi || {};
  const curTimeUs = runMeta?.times?.[currentStep] !== undefined ? runMeta.times[currentStep] * 1e6 : undefined;
  const totalSteps = runMeta?.num_steps || 1;
  const handleFrac = (frac: number) => {
    if (totalSteps > 1) {
      onSelectStep(Math.round(frac * (totalSteps - 1)));
    }
  };

  const tip = qoi.crack_tip_history;
  const initTimeUs = qoi.crack_initiation_time?.value ? qoi.crack_initiation_time.value * 1e6 : undefined;
  const dispHist = qoi.displacement_history;
  const dmgMax = runMeta?.damage_max_per_step || [];

  return (
    <section className="panel qoi-panel">
      <div className="panel-header">
        <div className="panel-title">
          <Activity size={14} />
          <span>独立 QoI 物理响应曲线（M8 提取，与 3D 帧联动）</span>
        </div>
        <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
          {initTimeUs !== undefined && (
            <span className="badge badge-pass mono">起裂 t_init = {initTimeUs.toFixed(4)} µs</span>
          )}
          {qoi.damage_field?.final_max !== undefined && (
            <span className="badge badge-info mono">D_final_max = {Number(qoi.damage_field.final_max).toFixed(4)}</span>
          )}
        </div>
      </div>

      <div
        className="panel-body"
        style={{ display: 'flex', gap: 8, padding: '8px 10px', overflow: 'hidden' }}
      >
        {tip ? (
          <>
            <MiniLineChart
              title="裂尖位置 x_tip(t)"
              xUnit="µs"
              yUnit="mm"
              series={[
                {
                  label: 'x_tip (mm)',
                  color: '#38bdf8',
                  x: tip.t.map((t: number) => t * 1e6),
                  y: tip.x_tip.map((v: number) => v * 1e3),
                },
              ]}
              cursorX={curTimeUs}
              markerX={initTimeUs}
              markerLabel={initTimeUs ? `t_init=${initTimeUs.toFixed(2)}µs` : undefined}
              onClickFraction={handleFrac}
            />
            <MiniLineChart
              title="全场最大损伤 D_max(t)"
              xUnit="µs"
              yUnit="D"
              series={[
                {
                  label: 'max(Damage)',
                  color: '#f97316',
                  x: (runMeta?.times || []).map((t) => t * 1e6),
                  y: dmgMax,
                },
              ]}
              cursorX={curTimeUs}
              markerX={initTimeUs}
              markerLabel="起裂"
              onClickFraction={handleFrac}
            />
          </>
        ) : dispHist ? (
          <MiniLineChart
            title="两点弹性振子位移时程 u_x(t)（T0 解析解基准）"
            xUnit="µs"
            yUnit="nm"
            series={Object.entries(dispHist.region_mean_u || {}).map(([name, arr]: [string, any], idx) => ({
              label: `Particle ${name} u_x`,
              color: idx === 0 ? '#38bdf8' : '#f59e0b',
              x: dispHist.t.map((t: number) => t * 1e6),
              y: arr.map((v: number[]) => v[0] * 1e9),
            }))}
            cursorX={curTimeUs}
            onClickFraction={handleFrac}
          />
        ) : (
          <div
            style={{
              flex: 1,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: 'var(--text-muted)',
              fontSize: 12,
            }}
          >
            当前工作区尚无已提取的 QoI 曲线。完成求解后 M8 将自动独立提取位移、反力、起裂时间与裂纹路径。
          </div>
        )}
      </div>
    </section>
  );
};
