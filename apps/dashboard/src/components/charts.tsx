"use client";

// Chart marks follow the dataviz spec: single validated series hue, bars <= 24px with a
// 4px rounded data-end, 2px lines, >= 8px markers with a surface ring, hairline solid
// grid, crosshair tooltip on lines and per-mark tooltip on bars. Every chart sits beside
// a table with the same numbers (tooltips never gate a value).
import { BarChart, LineChart } from "echarts/charts";
import { GridComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { SVGRenderer } from "echarts/renderers";
import { useEffect, useRef } from "react";

echarts.use([LineChart, BarChart, GridComponent, TooltipComponent, SVGRenderer]);

const INK = {
  series: "#2a78d6",
  surface: "#ffffff",
  grid: "#e1e0d9",
  axis: "#c3c2b7",
  muted: "#898781",
  secondary: "#52514e",
  primary: "#0b0b0b",
};

const FONT = "system-ui, -apple-system, 'Segoe UI', sans-serif";

function useChart(option: echarts.EChartsCoreOption) {
  const ref = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    if (!ref.current) return;
    chart.current = echarts.init(ref.current, undefined, { renderer: "svg" });
    const observer = new ResizeObserver(() => chart.current?.resize());
    observer.observe(ref.current);
    return () => {
      observer.disconnect();
      chart.current?.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    chart.current?.setOption(option, { notMerge: true });
  }, [option]);

  return ref;
}

const axisCommon = {
  axisLine: { lineStyle: { color: INK.axis, width: 1 } },
  axisTick: { show: false },
  axisLabel: { color: INK.muted, fontFamily: FONT, fontSize: 11 },
  splitLine: { lineStyle: { color: INK.grid, width: 1, type: "solid" as const } },
};

const tooltipBase = {
  backgroundColor: INK.surface,
  borderColor: "rgba(11,11,11,0.10)",
  borderWidth: 1,
  padding: [6, 10],
  textStyle: { color: INK.secondary, fontFamily: FONT, fontSize: 12 },
  extraCssText: "box-shadow: 0 2px 8px rgba(11,11,11,0.08); border-radius: 6px;",
};

function tooltipHtml(label: string, value: string): string {
  // Labels come from data: escape before composing markup.
  const esc = (s: string) => s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
  return (
    `<div style="color:${INK.muted};font-size:11px">${esc(label)}</div>` +
    `<div style="display:flex;align-items:center;gap:6px">` +
    `<span style="display:inline-block;width:10px;height:2px;background:${INK.series}"></span>` +
    `<strong style="color:${INK.primary};font-size:13px">${esc(value)}</strong></div>`
  );
}

interface Point {
  label: string;
  value: number | null;
}

export function TrendLine({
  points,
  ariaLabel,
  format,
  yMax,
}: {
  points: Point[];
  ariaLabel: string;
  format: (v: number) => string;
  yMax?: number;
}) {
  const ref = useChart({
    animation: false,
    grid: { left: 40, right: 24, top: 16, bottom: 28 },
    xAxis: { type: "category", data: points.map((p) => p.label), boundaryGap: false, ...axisCommon, splitLine: { show: false } },
    yAxis: { type: "value", min: 0, max: yMax, ...axisCommon, axisLine: { show: false } },
    tooltip: {
      ...tooltipBase,
      trigger: "axis",
      axisPointer: { type: "line", lineStyle: { color: INK.axis, width: 1 } },
      formatter: (params: { axisValueLabel: string; value: number | null }[]) =>
        tooltipHtml(params[0].axisValueLabel, params[0].value === null ? "—" : format(params[0].value)),
    },
    series: [
      {
        type: "line",
        data: points.map((p) => p.value),
        lineStyle: { width: 2, color: INK.series, cap: "round", join: "round" },
        itemStyle: { color: INK.series, borderColor: INK.surface, borderWidth: 2 },
        symbol: "circle",
        symbolSize: 9,
        showSymbol: points.length <= 24,
        areaStyle: { color: INK.series, opacity: 0.1 },
        endLabel: {
          show: true,
          color: INK.secondary,
          fontFamily: FONT,
          fontSize: 11,
          formatter: (p: { value: number | null }) => (p.value === null ? "" : format(p.value)),
        },
      },
    ],
  });
  return <div ref={ref} role="img" aria-label={ariaLabel} className="h-56 w-full" />;
}

export function Columns({
  points,
  ariaLabel,
  format,
  horizontal = false,
  height = "h-56",
}: {
  points: Point[];
  ariaLabel: string;
  format: (v: number) => string;
  horizontal?: boolean;
  height?: string;
}) {
  const category = {
    type: "category" as const,
    data: points.map((p) => p.label),
    ...axisCommon,
    splitLine: { show: false },
    inverse: horizontal,
  };
  const value = { type: "value" as const, ...axisCommon, axisLine: { show: false } };
  const ref = useChart({
    animation: false,
    grid: { left: horizontal ? 140 : 40, right: 48, top: 12, bottom: 28 },
    xAxis: horizontal ? value : category,
    yAxis: horizontal ? category : value,
    tooltip: {
      ...tooltipBase,
      trigger: "item",
      formatter: (p: { name: string; value: number | null }) =>
        tooltipHtml(p.name, p.value === null ? "—" : format(p.value)),
    },
    series: [
      {
        type: "bar",
        data: points.map((p) => p.value),
        barMaxWidth: 24,
        barCategoryGap: "35%",
        itemStyle: { color: INK.series, borderRadius: horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0] },
        emphasis: { itemStyle: { color: "#3987e5" } },
        label: horizontal
          ? {
              show: true,
              position: "right",
              color: INK.secondary,
              fontFamily: FONT,
              fontSize: 11,
              formatter: (p: { value: number | null }) => (p.value === null ? "" : format(p.value)),
            }
          : { show: false },
      },
    ],
  });
  return <div ref={ref} role="img" aria-label={ariaLabel} className={`${height} w-full`} />;
}
