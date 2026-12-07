"use client";

import { Area, CartesianGrid, ComposedChart, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { fixed } from "@/lib/v2/format";
import { t } from "@/lib/v2/i18n";
import { ChartFrame, type BandDatum, type ChartStatus } from "@/ui/kit";
import "./forecastchart.css";

const tick = { fill: "var(--mx-chart-axis)", fontSize: 11 };
const n1 = (v: unknown) => (typeof v === "number" ? fixed(v, 1) : "");

/**
 * Composite score per run, then the projection with its labelled forecast range. Both axes show, the band uses the
 * chart band token, and a tooltip names each reading. The kit BandChart hides its axes, so this one stays local.
 */
export function ForecastChart({ data, label, target, height = 200, ...status }: {
  data: BandDatum[]; label: string; target?: number | null; height?: number;
} & ChartStatus) {
  const rows = data.map((d) => ({ ...d, band: d.low != null && d.high != null ? [d.low, d.high] : null }));
  const seen = data.filter((d) => d.value != null);
  const reading = seen.length ? t("Latest {v}, with {n} points shown", { v: fixed(seen[seen.length - 1].value ?? 0, 1), n: String(data.length) }) : t("{n} points shown", { n: String(data.length) });
  const hasBand = data.some((d) => d.low != null && d.high != null);
  return (
    <ChartFrame label={label} reading={reading} height={height} rowKey={(d) => d.axis} rows={data} {...status}
      columns={[
        { key: "axis", label: t("Point") },
        { key: "value", label: t("Value"), align: "end", render: (d) => n1(d.value) },
        { key: "point", label: t("Projected"), align: "end", render: (d) => n1(d.point) },
        { key: "low", label: t("Low"), align: "end", render: (d) => n1(d.low) },
        { key: "high", label: t("High"), align: "end", render: (d) => n1(d.high) },
      ]}>
      <div role="img" aria-label={`${label}. ${reading}`} className="mx-trend fc-plot" style={{ blockSize: height }}>
        <ResponsiveContainer width="100%" height={height} initialDimension={{ width: 320, height }}>
          <ComposedChart data={rows} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
            <CartesianGrid vertical={false} stroke="var(--mx-chart-grid)" />
            <XAxis dataKey="axis" tick={tick} tickLine={false} axisLine={{ stroke: "var(--mx-chart-grid)" }} interval="preserveStartEnd" minTickGap={48} />
            <YAxis tick={tick} tickLine={false} axisLine={false} width={36} domain={["auto", "auto"]} tickFormatter={(v: number) => fixed(v, 0)} />
            <Tooltip cursor={{ stroke: "var(--mx-ink-3)" }} contentStyle={{ background: "var(--mx-surface)", border: "1px solid var(--mx-border)", borderRadius: "var(--mx-r-control)", fontSize: 11 }}
              formatter={(v: unknown, name: unknown) => (Array.isArray(v) ? [`${n1(v[0])} - ${n1(v[1])}`, t("Forecast range")] : [n1(v), String(name)])} />
            <Area dataKey="band" name={t("Forecast range")} stroke="none" fill="var(--mx-chart-band)" isAnimationActive={false} />
            <Line dataKey="value" name={t("Score")} stroke="var(--mx-chart-1)" strokeWidth={1.5} dot={false} isAnimationActive={false} />
            <Line dataKey="point" name={t("Projected")} stroke="var(--mx-aletheia)" strokeWidth={1.5} strokeDasharray="4 3" dot={false} isAnimationActive={false} />
            {target != null ? <ReferenceLine y={target} stroke="var(--mx-ink-2)" strokeDasharray="2 2" /> : null}
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      <ul className="fc-legend" aria-label={t("Legend")}>
        <li><span className="fc-key" data-k="score" />{t("Score")}</li>
        <li><span className="fc-key" data-k="proj" />{t("Projected")}</li>
        {hasBand ? <li><span className="fc-key" data-k="band" />{t("Forecast range")}</li> : null}
      </ul>
    </ChartFrame>
  );
}
