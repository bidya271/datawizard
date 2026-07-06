export function findLabelAndNumeric(columns, metrics) {
  if (!columns || !metrics || metrics.length === 0) return null
  const toNumberOrNull = v => {
    if (v === null || v === undefined || v === '') return null
    if (typeof v === 'string') {
      const cleaned = v.trim().replace(/,/g, '').replace(/%$/, '')
      if (cleaned === '') return null
      const n = Number(cleaned)
      return Number.isFinite(n) ? n : null
    }
    const n = Number(v)
    return Number.isFinite(n) ? n : null
  }
  const nonNumericCols = []
  const numericCols = columns.filter(c => {
    let numericCount = 0
    for (const r of metrics) {
      if (toNumberOrNull(r[c]) !== null) numericCount += 1
    }
    // Allow sparse numeric series (e.g., MoM first row is null), but still require signal.
    const requiredCount = metrics.length === 1 ? 1 : Math.min(2, metrics.length)
    const requiredRatio = Math.max(0.3, 1 / metrics.length)
    const isNumeric = numericCount >= requiredCount && (numericCount / metrics.length) >= requiredRatio
    if (!isNumeric) nonNumericCols.push(c)
    return isNumeric
  })
  const labelCol = nonNumericCols[0]

  if (labelCol && numericCols.length > 0) {
    return { labelCol, numericCols }
  }

  // Fallback: all/mostly numeric output. Use first numeric as X labels, rest as series.
  if (!labelCol && numericCols.length >= 2) {
    return { labelCol: numericCols[0], numericCols: numericCols.slice(1) }
  }

  // Fallback: single numeric column; generate synthetic labels to still show chart.
  if (!labelCol && numericCols.length === 1) {
    const syntheticLabels = metrics.length === 1
      ? ['Value']
      : metrics.map((_, i) => `Row ${i + 1}`)
    return { labelCol: '__row__', numericCols, syntheticLabels }
  }

  return null
}

const CHART_THEMES = {
  neon: {
    palette: ['#3b82f6', '#14b8a6', '#8b5cf6', '#f59e0b', '#ef4444', '#22c55e'],
    tooltipBg: 'rgba(3, 18, 33, 0.92)',
    tooltipBorder: '#0a4d66',
    tooltipText: '#d8e9ee',
    axis: '#9eb6be',
    split: 'rgba(14, 72, 97, 0.45)',
    legend: '#c3d6dc',
  },
  sunset: {
    palette: ['#fb7185', '#f97316', '#f59e0b', '#eab308', '#a855f7', '#06b6d4'],
    tooltipBg: 'rgba(32, 12, 8, 0.92)',
    tooltipBorder: '#7c2d12',
    tooltipText: '#ffe7d6',
    axis: '#fcd9b6',
    split: 'rgba(124, 45, 18, 0.45)',
    legend: '#ffd7bf',
  },
  emerald: {
    palette: ['#10b981', '#22d3ee', '#34d399', '#84cc16', '#14b8a6', '#2dd4bf'],
    tooltipBg: 'rgba(4, 30, 27, 0.92)',
    tooltipBorder: '#065f46',
    tooltipText: '#ddfff5',
    axis: '#a7f3d0',
    split: 'rgba(6, 95, 70, 0.45)',
    legend: '#b9f8e3',
  },
  mono: {
    palette: ['#94a3b8', '#e2e8f0', '#64748b', '#cbd5e1', '#475569', '#f8fafc'],
    tooltipBg: 'rgba(15, 23, 42, 0.92)',
    tooltipBorder: '#334155',
    tooltipText: '#e2e8f0',
    axis: '#cbd5e1',
    split: 'rgba(51, 65, 85, 0.45)',
    legend: '#dbe2ea',
  },
  slate: {
    palette: ['#60a5fa', '#93c5fd', '#a78bfa', '#c4b5fd', '#38bdf8', '#7dd3fc'],
    tooltipBg: 'rgba(17, 24, 39, 0.92)',
    tooltipBorder: '#475569',
    tooltipText: '#e5e7eb',
    axis: '#cbd5e1',
    split: 'rgba(71, 85, 105, 0.42)',
    legend: '#e2e8f0',
  },
  ocean: {
    palette: ['#38bdf8', '#22d3ee', '#67e8f9', '#0ea5e9', '#2dd4bf', '#5eead4'],
    tooltipBg: 'rgba(8, 31, 45, 0.92)',
    tooltipBorder: '#0e7490',
    tooltipText: '#e0f2fe',
    axis: '#bae6fd',
    split: 'rgba(14, 116, 144, 0.4)',
    legend: '#cffafe',
  },
  forest: {
    palette: ['#34d399', '#6ee7b7', '#22c55e', '#4ade80', '#86efac', '#65a30d'],
    tooltipBg: 'rgba(8, 34, 23, 0.92)',
    tooltipBorder: '#166534',
    tooltipText: '#dcfce7',
    axis: '#bbf7d0',
    split: 'rgba(22, 101, 52, 0.4)',
    legend: '#d1fae5',
  },
  sand: {
    palette: ['#f59e0b', '#fbbf24', '#fcd34d', '#fb923c', '#fca5a5', '#fdba74'],
    tooltipBg: 'rgba(41, 24, 9, 0.92)',
    tooltipBorder: '#9a3412',
    tooltipText: '#ffedd5',
    axis: '#fed7aa',
    split: 'rgba(154, 52, 18, 0.36)',
    legend: '#ffedd5',
  },
}

export function buildChartOption(columns, metrics, preferredType = 'auto', themeKey = 'neon') {
  if (!columns || !metrics || metrics.length === 0) return null
  const toNumberOrNull = v => {
    if (v === null || v === undefined || v === '') return null
    if (typeof v === 'string') {
      const cleaned = v.trim().replace(/,/g, '').replace(/%$/, '')
      if (cleaned === '') return null
      const n = Number(cleaned)
      return Number.isFinite(n) ? n : null
    }
    const n = Number(v)
    return Number.isFinite(n) ? n : null
  }
  const shape = findLabelAndNumeric(columns, metrics)
  if (!shape) return null
  const { labelCol, numericCols, syntheticLabels } = shape
  const theme = CHART_THEMES[themeKey] || CHART_THEMES.neon

  const labels = Array.isArray(syntheticLabels) && syntheticLabels.length === metrics.length
    ? syntheticLabels
    : metrics.map(r => String(r[labelCol]))
  const resolvedType = preferredType === 'auto'
    ? (metrics.length > 12 ? 'line' : 'bar')
    : preferredType

  if (resolvedType === 'pie') {
    const valueCol = numericCols[0]
    return {
      color: theme.palette,
      tooltip: {
        trigger: 'item',
        backgroundColor: theme.tooltipBg,
        borderColor: theme.tooltipBorder,
        textStyle: { color: theme.tooltipText },
      },
      legend: { top: 0, textStyle: { color: theme.legend } },
      series: [{
        name: valueCol,
        type: 'pie',
        radius: ['35%', '70%'],
        data: metrics
          .map(r => ({
          name: String(r[labelCol]),
          value: toNumberOrNull(r[valueCol]),
          }))
          .filter(item => item.value !== null),
      }],
      backgroundColor: 'transparent',
    }
  }

  const series = numericCols.slice(0, 4).map(col => ({
    name: col,
    type: resolvedType === 'area' ? 'line' : resolvedType,
    data: metrics.map(r => toNumberOrNull(r[col])),
    smooth: true,
    areaStyle: resolvedType === 'area' ? {} : undefined,
    connectNulls: false,
  }))

  return {
    color: theme.palette,
    tooltip: {
      trigger: 'axis',
      backgroundColor: theme.tooltipBg,
      borderColor: theme.tooltipBorder,
      textStyle: { color: theme.tooltipText },
    },
    legend: { top: 0, textStyle: { color: theme.legend } },
    grid: { left: 50, right: 20, bottom: 30, top: 40 },
    xAxis: { type: 'category', data: labels, axisLabel: { color: theme.axis, fontSize: 11 }, axisLine: { lineStyle: { color: theme.split } } },
    yAxis: { type: 'value', axisLabel: { color: theme.axis, fontSize: 11 }, splitLine: { lineStyle: { color: theme.split } } },
    series,
    backgroundColor: 'transparent',
  }
}
