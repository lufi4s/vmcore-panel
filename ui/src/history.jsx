import { useEffect, useRef, useState } from 'react';
import { SegmentedControl, SegmentedControlItem } from '@astryxdesign/core/SegmentedControl';
import { Grid } from '@astryxdesign/core/Grid';
import { Divider } from '@astryxdesign/core/Divider';
import { Selector } from '@astryxdesign/core/Selector';
import { HStack, VStack } from '@astryxdesign/core/Stack';
import { Text } from '@astryxdesign/core/Text';
import { api } from './api';
import { Panel, Rows, useLoad } from './kit';

const HEIGHT = 180;
const LEFT = 68;
const FOOT = 20;
const TOP = 8;

const scaled = (n, base, units) => {
  if (n == null) return '-';
  let i = 0;
  while (n >= base && i < units.length - 1) { n /= base; i += 1; }
  return `${n >= 100 || n === 0 || i === 0 ? Math.round(n) : n.toFixed(1)} ${units[i]}`;
};
const percent = n => n == null ? '-' : `${(n * 100).toFixed(n < 0.1 ? 1 : 0)}%`;
const memory = n => scaled(n, 1024, ['B', 'KB', 'MB', 'GB', 'TB']);
const bits = n => scaled(n, 1000, ['b/s', 'kb/s', 'Mb/s', 'Gb/s']);
const bytesPerSecond = n => scaled(n, 1024, ['B/s', 'KB/s', 'MB/s', 'GB/s']);

/* The next round number (1, 2 or 5 times a power of the unit step) at or above the largest value. */
const ceiling = (n, base) => {
  n = Math.max(n, base);        // never zoom in so far that idle noise looks like load
  const unit = base ** Math.floor(Math.log(n) / Math.log(base));
  const lead = n / unit;
  const p = 10 ** Math.floor(Math.log10(lead));
  return ([1, 2, 5, 10].find(m => m * p >= lead) || 10) * p * unit;
};

const when = (t, span) => new Date(t * 1000).toLocaleString([], span > 86400
  ? { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' } : { hour: '2-digit', minute: '2-digit' });
const tick = (t, span) => new Date(t * 1000).toLocaleString([], span > 86400 ? { month: 'short', day: 'numeric' } : { hour: '2-digit', minute: '2-digit' });

/* series: [{ name, values }] aligned with data.points. A missing sample breaks the line. */
function Chart({ title, series, data, format, max, colors, quarters }) {
  const box = useRef(null);
  const [width, setWidth] = useState(0);
  const [at, setAt] = useState(null);
  useEffect(() => {
    const seen = new ResizeObserver(([e]) => setWidth(e.contentRect.width));
    seen.observe(box.current);
    return () => seen.disconnect();
  }, []);
  const { points, start, end, step } = data;
  const x = t => LEFT + (t - start) / (end - start) * Math.max(width - LEFT - 8, 1);
  const y = v => TOP + (1 - Math.min(v / max, 1)) * (HEIGHT - TOP - FOOT);
  const runs = values => values.reduce((all, v, i) => {
    if (v == null) return all;
    const last = all[all.length - 1];
    const joined = last && i > 0 && values[i - 1] != null && points[i].t - points[i - 1].t <= step * 1.5;
    if (joined) last.push(i); else all.push([i]);
    return all;
  }, []);
  const line = (values, run) => run.map((i, n) => `${n ? 'L' : 'M'}${x(points[i].t)},${y(values[i])}`).join('');
  const newest = points.length - 1;
  const shown = at == null || at > newest ? newest : at;
  const point = e => {
    const px = e.clientX - box.current.getBoundingClientRect().left;
    let best = null;
    points.forEach((p, i) => { if (best == null || Math.abs(x(p.t) - px) < Math.abs(x(points[best].t) - px)) best = i; });
    setAt(best);
  };
  const key = e => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    e.preventDefault();
    setAt(Math.max(0, Math.min(newest, shown + (e.key === 'ArrowLeft' ? -1 : 1))));
  };
  return (
    <VStack gap={2}>
      <HStack justify="between" align="center" gap={3} wrap="wrap">
        <Text weight="bold">{title}</Text>
        <HStack gap={4} wrap="wrap">
          {shown >= 0 && <Text type="supporting">{when(points[shown].t, end - start)}</Text>}
          {series.map((s, n) => <HStack key={s.name} gap={1.5} align="center">
            {series.length > 1 && <svg width="12" height="2" aria-hidden="true"><rect width="12" height="2" fill={colors[n]} /></svg>}
            <Text type="supporting">{s.name}</Text><Text type="code">{format(s.values[shown])}</Text>
          </HStack>)}
        </HStack>
      </HStack>
      <Divider />
      <svg ref={box} width="100%" height={HEIGHT} tabIndex={0} role="img" aria-label={`${title} over time. Arrow keys move through the samples.`}
        onPointerMove={point} onPointerLeave={() => setAt(null)} onKeyDown={key} onBlur={() => setAt(null)}>
        {width > 0 && <>
          {(quarters ? [0, 0.25, 0.5, 0.75, 1] : [0, 0.5, 1]).map(f => <g key={f}>
            <line x1={LEFT} x2={width - 8} y1={y(max * f)} y2={y(max * f)} stroke="var(--color-border)" strokeDasharray={f ? '6 6' : undefined} />
            <text x={LEFT - 8} y={y(max * f) + 4} textAnchor="end" fontSize="11" fill="var(--color-text-secondary)">{f ? format(max * f) : '0'}</text>
          </g>)}
          {(width > 420 ? [0, 0.25, 0.5, 0.75, 1] : [0, 0.5, 1]).map(f => <text key={f} x={x(start + (end - start) * f)} y={HEIGHT - 4} fontSize="11"
            textAnchor={f === 0 ? 'start' : f === 1 ? 'end' : 'middle'} fill="var(--color-text-secondary)">{tick(start + (end - start) * f, end - start)}</text>)}
          {series.map((s, n) => runs(s.values).map(run => run.length === 1
            ? <circle key={`${n}-${run[0]}`} cx={x(points[run[0]].t)} cy={y(s.values[run[0]])} r="2" fill={colors[n]} />
            : <g key={`${n}-${run[0]}`}>
              {<path d={`${line(s.values, run)}L${x(points[run[run.length - 1]].t)},${y(0)}L${x(points[run[0]].t)},${y(0)}Z`} fill={colors[n]} opacity={series.length === 1 ? 0.8 : 0.3} />}
              <path d={line(s.values, run)} fill="none" stroke={colors[n]} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
            </g>))}
          {at != null && shown >= 0 && <>
            <line x1={x(points[shown].t)} x2={x(points[shown].t)} y1={TOP} y2={HEIGHT - FOOT} stroke="var(--color-text-secondary)" />
            {series.map((s, n) => s.values[shown] != null && <circle key={s.name} cx={x(points[shown].t)} cy={y(s.values[shown])} r="4"
              fill={colors[n]} stroke="var(--color-background-card)" strokeWidth="2" />)}
          </>}
        </>}
      </svg>
    </VStack>
  );
}

export function History({ id }) {
  const [range, setRange] = useState('12h');
  const [view, setView] = useState('graphs');
  const load = useLoad(() => api(`/vms/${id}/metrics?range=${range}`), [id, range], () => 60000);
  const data = load.data;
  const col = (key, times = 1) => data.points.map(p => p[key] == null ? null : p[key] * times);
  const top = (base, ...all) => ceiling(Math.max(0, ...all.flat().filter(v => v != null)), base);
  const charts = () => {
    const rx = col('rx', 8), tx = col('tx', 8), rd = col('rd'), wr = col('wr');
    return (
      <Grid columns={{ minWidth: 280, max: 2 }} gap={6}>
        <Chart quarters title="CPU (%)" colors={['var(--vm-blue)']} data={data} format={percent} max={1} series={[{ name: 'Used', values: col('cpu') }]} />
        <Chart quarters title="RAM" colors={['var(--vm-violet)']} data={data} format={memory} max={data.ram} series={[{ name: 'Used', values: col('mem') }]} />
        <Chart title="Network (bits/s)" colors={['var(--vm-green)', 'var(--vm-violet)']} data={data} format={bits} max={top(1000, rx, tx)} series={[{ name: 'In', values: rx }, { name: 'Out', values: tx }]} />
        <Chart title="Disk I/O (bytes/s)" colors={['var(--vm-orange)', 'var(--vm-blue)']} data={data} format={bytesPerSecond} max={top(1024, rd, wr)} series={[{ name: 'Read', values: rd }, { name: 'Write', values: wr }]} />
      </Grid>
    );
  };
  return (
    <Panel title="Resource usage" actions={<>
      <Selector label="Time range" isLabelHidden size="sm" value={range} onChange={setRange}
        options={[['1h', 'Last hour'], ['12h', 'Last 12 hours'], ['24h', 'Last 24 hours'], ['7d', 'Last 7 days']].map(([value, label]) => ({ value, label }))} />
      <SegmentedControl label="Show as" value={view} onChange={setView}>
        <SegmentedControlItem value="graphs" label="Graphs" />
        <SegmentedControlItem value="table" label="Table" />
      </SegmentedControl>
    </>}>
      {load.error && <Text color="secondary">{load.error.message}</Text>}
      {data && !data.points.length && <Text color="secondary">No samples in this period. One is taken every minute while the server runs</Text>}
      {data && !!data.points.length && (view === 'graphs' ? charts() : <Rows id="t" empty="No samples" data={[...data.points].reverse()} columns={[
        ['Time', p => <Text>{when(p.t, data.end - data.start)}</Text>, 140], ['CPU', p => <Text>{percent(p.cpu)}</Text>],
        ['RAM', p => <Text>{memory(p.mem)}</Text>], ['In', p => <Text>{bits(p.rx == null ? null : p.rx * 8)}</Text>],
        ['Out', p => <Text>{bits(p.tx == null ? null : p.tx * 8)}</Text>], ['Read', p => <Text>{bytesPerSecond(p.rd)}</Text>],
        ['Write', p => <Text>{bytesPerSecond(p.wr)}</Text>]]} />)}
    </Panel>
  );
}
