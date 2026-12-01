import { useEffect, useMemo, useRef, useState } from "react";
import { scaleLinear, scaleTime } from "d3-scale";
import { formatPacificDatePT, formatUsd, type PriceSeries } from "../lib/idleCompute";

const SERIES_PALETTE = [
  "#c8f135",
  "#7fc4ec",
  "#f0b56a",
  "#d7b0f0",
  "#8ee0c2",
  "#f3a7a0",
  "#b7c0ff",
  "#f2d16b",
];

export type IdleRange = "7D" | "30D" | "90D" | "Max";
export const IDLE_RANGES: IdleRange[] = ["7D", "30D", "90D", "Max"];

function cutoffForRange(range: IdleRange, maxMs: number): number {
  const day = 86_400_000;
  if (range === "7D") return maxMs - 7 * day;
  if (range === "30D") return maxMs - 30 * day;
  if (range === "90D") return maxMs - 90 * day;
  return 0;
}

export function IdlePriceChart({
  series,
  range,
  chip,
}: {
  series: PriceSeries[];
  range: IdleRange;
  chip: string;
}) {
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [boxW, setBoxW] = useState(640);
  const [hoverIdx, setHoverIdx] = useState<{ sIdx: number; pIdx: number } | null>(null);

  useEffect(() => {
    const node = svgRef.current;
    if (!node) return;
    const measure = () => {
      const w = Math.round(node.clientWidth);
      if (w > 120) setBoxW(w);
    };
    measure();
    const obs = new ResizeObserver(measure);
    obs.observe(node);
    return () => obs.disconnect();
  }, [series.length]);

  const parsed = useMemo(() => {
    const withMs = series
      .map((s, idx) => ({
        ...s,
        color: SERIES_PALETTE[idx % SERIES_PALETTE.length],
        pts: s.points
          .map((p) => ({ ms: Date.parse(p.t_utc), t_utc: p.t_utc, v: p.v }))
          .filter((p) => Number.isFinite(p.ms) && Number.isFinite(p.v))
          .sort((a, b) => a.ms - b.ms),
      }))
      .filter((s) => s.pts.length > 0);

    if (withMs.length === 0) return [];
    const maxMs = Math.max(...withMs.flatMap((s) => s.pts.map((p) => p.ms)));
    const minCut = cutoffForRange(range, maxMs);

    return withMs
      .map((s) => ({
        ...s,
        pts: s.pts.filter((p) => p.ms >= minCut),
      }))
      .filter((s) => s.pts.length > 0);
  }, [series, range]);

  if (parsed.length === 0) {
    return (
      <p className="cm-status">
        No price points recorded in this range for {chip}.
      </p>
    );
  }

  const allPts = parsed.flatMap((s) => s.pts);
  const tMinRaw = Math.min(...allPts.map((p) => p.ms));
  const tMaxRaw = Math.max(...allPts.map((p) => p.ms));
  const tMin = tMinRaw === tMaxRaw ? tMinRaw - 86_400_000 : tMinRaw;
  const tMax = tMinRaw === tMaxRaw ? tMaxRaw + 86_400_000 : tMaxRaw;

  const vMinRaw = Math.min(...allPts.map((p) => p.v));
  const vMaxRaw = Math.max(...allPts.map((p) => p.v));
  const span = vMaxRaw === vMinRaw ? Math.max(vMaxRaw * 0.15, 0.5) : (vMaxRaw - vMinRaw) * 0.14;
  const yMin = Math.max(0, vMinRaw - span);
  const yMax = vMaxRaw + span;
  const ticks = [yMin, (yMin + yMax) / 2, yMax];

  const width = Math.max(300, boxW);
  const height = Math.max(210, Math.min(280, Math.round(width * 0.44)));
  const pad = { l: 58, r: 18, t: 18, b: 32 };

  const x = scaleTime().domain([new Date(tMin), new Date(tMax)]).range([pad.l, width - pad.r]);
  const y = scaleLinear().domain([yMin, yMax]).range([height - pad.b, pad.t]);

  const hoverSeries = hoverIdx ? parsed[hoverIdx.sIdx] : null;
  const hoverPt = hoverSeries && hoverIdx ? hoverSeries.pts[hoverIdx.pIdx] : null;

  return (
    <figure className="cm-chart">
      <svg
        ref={svgRef}
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={`${chip} per-source USD per GPU-hour price series. Sources are plotted separately and never averaged.`}
        onPointerLeave={() => setHoverIdx(null)}
      >
        {ticks.map((val, idx) => (
          <g key={idx}>
            <line x1={pad.l} y1={y(val)} x2={width - pad.r} y2={y(val)} className="cm-chart__grid" />
            <text x={pad.l - 8} y={y(val) + 4} textAnchor="end" className="cm-chart__tick">
              {formatUsd(val)}
            </text>
          </g>
        ))}

        <text x={pad.l} y={height - 10} textAnchor="start" className="cm-chart__tick">
          {formatPacificDatePT(new Date(tMinRaw).toISOString()).replace(" PT", "")}
        </text>
        {tMaxRaw !== tMinRaw && (
          <text x={width - pad.r} y={height - 10} textAnchor="end" className="cm-chart__tick">
            {formatPacificDatePT(new Date(tMaxRaw).toISOString()).replace(" PT", "")}
          </text>
        )}

        {parsed.map((s, sIdx) => {
          const d =
            s.pts.length >= 2
              ? s.pts
                  .map(
                    (p, i) =>
                      `${i === 0 ? "M" : "L"}${x(new Date(p.ms)).toFixed(1)},${y(p.v).toFixed(1)}`,
                  )
                  .join(" ")
              : "";
          const last = s.pts[s.pts.length - 1];
          return (
            <g key={s.id}>
              {d && (
                <path
                  d={d}
                  fill="none"
                  stroke={s.color}
                  className="cm-chart__line"
                  strokeDasharray={s.kind === "transacted_index" ? undefined : s.unofficial ? "4 3" : undefined}
                />
              )}
              <circle
                cx={x(new Date(last.ms))}
                cy={y(last.v)}
                r={s.pts.length === 1 ? 4.2 : 3.2}
                fill={s.color}
                onPointerEnter={() => setHoverIdx({ sIdx, pIdx: s.pts.length - 1 })}
              />
            </g>
          );
        })}
      </svg>

      {hoverSeries && hoverPt && (
        <div className="cm-tip" style={{ left: "12px" }} role="status">
          <p>{formatPacificDatePT(hoverPt.t_utc)}</p>
          <p>
            <span className="cm-chart__swatch" style={{ background: hoverSeries.color }} />
            {hoverSeries.name}
          </p>
          <p>{formatUsd(hoverPt.v)}/GPU-hour</p>
        </div>
      )}

      <ul className="cm-chart__legend">
        {parsed.map((s) => {
          const last = s.pts[s.pts.length - 1];
          return (
            <li key={s.id}>
              <span className="cm-chart__swatch" style={{ background: s.color }} />
              <span>
                {s.name}: <strong>{formatUsd(last.v)}</strong>
                {s.pts.length === 1 ? " (1 snapshot)" : ` (${s.pts.length} pts)`}
                {s.unofficial ? " [UNOFFICIAL]" : ""}
              </span>
            </li>
          );
        })}
      </ul>
      <p className="cm-note">
        Each line or dot is one source in USD/GPU-hour. Lines are never averaged across sources. Dates in PT.
      </p>
    </figure>
  );
}

export function BreakevenChart({
  rentPerGpuHour,
  outputRevenueAt100Pct,
  revenueAt100Pct,
  utilizationPct,
  breakevenUtilPct,
}: {
  rentPerGpuHour: number;
  outputRevenueAt100Pct: number;
  revenueAt100Pct: number;
  utilizationPct: number;
  breakevenUtilPct: number | null;
}) {
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [boxW, setBoxW] = useState(560);

  useEffect(() => {
    const node = svgRef.current;
    if (!node) return;
    const measure = () => {
      const w = Math.round(node.clientWidth);
      if (w > 120) setBoxW(w);
    };
    measure();
    const obs = new ResizeObserver(measure);
    obs.observe(node);
    return () => obs.disconnect();
  }, []);

  const width = Math.max(290, boxW);
  const height = 225;
  const pad = { l: 58, r: 20, t: 24, b: 34 };

  const yMax = Math.max(rentPerGpuHour * 1.3, revenueAt100Pct * 1.15, 5);
  const x = scaleLinear().domain([0, 100]).range([pad.l, width - pad.r]);
  const y = scaleLinear().domain([0, yMax]).range([height - pad.b, pad.t]);

  const yTicks = [0, yMax / 2, yMax];
  const xTicks = [0, 25, 50, 75, 100];
  const curRev = (revenueAt100Pct * utilizationPct) / 100;
  const beVisible = breakevenUtilPct != null && breakevenUtilPct >= 0 && breakevenUtilPct <= 100;

  return (
    <figure className="cm-chart">
      <svg
        ref={svgRef}
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label="Estimated output-only and combined gross revenue per GPU-hour across 0 to 100 percent utilization compared with hourly rent and break-even utilization line."
      >
        {yTicks.map((val, i) => (
          <g key={i}>
            <line x1={pad.l} y1={y(val)} x2={width - pad.r} y2={y(val)} className="cm-chart__grid" />
            <text x={pad.l - 8} y={y(val) + 4} textAnchor="end" className="cm-chart__tick">
              {formatUsd(val)}
            </text>
          </g>
        ))}

        {xTicks.map((pct) => (
          <text key={pct} x={x(pct)} y={height - 10} textAnchor="middle" className="cm-chart__tick">
            {pct}%
          </text>
        ))}

        {/* Horizontal rent line */}
        <line
          x1={pad.l}
          y1={y(rentPerGpuHour)}
          x2={width - pad.r}
          y2={y(rentPerGpuHour)}
          stroke="#f3a7a0"
          strokeWidth="1.5"
          strokeDasharray="5 4"
        />
        <text
          x={width - pad.r - 4}
          y={Math.max(pad.t + 10, y(rentPerGpuHour) - 6)}
          textAnchor="end"
          className="cm-chart__tick"
          style={{ fill: "#f3a7a0" }}
        >
          Rent {formatUsd(rentPerGpuHour)}/hr
        </text>

        {/* Output (decode) only revenue line */}
        <line
          x1={x(0)}
          y1={y(0)}
          x2={x(100)}
          y2={y(outputRevenueAt100Pct)}
          stroke="#f0b56a"
          strokeWidth="1.5"
          strokeDasharray="4 3"
        />

        {/* Combined (output + input) gross revenue diagonal */}
        <line
          x1={x(0)}
          y1={y(0)}
          x2={x(100)}
          y2={y(revenueAt100Pct)}
          stroke="#c8f135"
          strokeWidth="2"
        />

        {/* Vertical break-even utilization line */}
        {beVisible && breakevenUtilPct != null && (
          <g>
            <line
              x1={x(breakevenUtilPct)}
              y1={pad.t}
              x2={x(breakevenUtilPct)}
              y2={height - pad.b}
              stroke="#7fc4ec"
              strokeWidth="1.5"
              strokeDasharray="3 3"
            />
            <circle cx={x(breakevenUtilPct)} cy={y(rentPerGpuHour)} r="4" fill="#7fc4ec" />
            <text
              x={x(breakevenUtilPct)}
              y={pad.t - 6}
              textAnchor={breakevenUtilPct > 78 ? "end" : breakevenUtilPct < 20 ? "start" : "middle"}
              className="cm-chart__tick"
              style={{ fill: "#7fc4ec" }}
            >
              Break-even {breakevenUtilPct.toFixed(1)}%
            </text>
          </g>
        )}

        {/* Current utilization marker */}
        <circle cx={x(utilizationPct)} cy={y(curRev)} r="4.5" fill="#c8f135" stroke="#07080a" strokeWidth="1.5" />
      </svg>

      <ul className="cm-chart__legend">
        <li>
          <span className="cm-chart__swatch" style={{ background: "#c8f135" }} />
          Combined revenue: output + input (ESTIMATE)
        </li>
        <li>
          <span className="cm-chart__swatch" style={{ background: "#f0b56a" }} />
          Output (decode) revenue alone (ESTIMATE)
        </li>
        <li>
          <span className="cm-chart__swatch" style={{ background: "#f3a7a0" }} />
          Rent cost/GPU-hr (FACT input)
        </li>
        <li>
          <span className="cm-chart__swatch" style={{ background: "#7fc4ec" }} />
          Break-even utilization line
        </li>
      </ul>
    </figure>
  );
}
