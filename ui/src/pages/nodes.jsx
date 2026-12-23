import { useCallback, useEffect, useState } from 'react';
import { Banner } from '@astryxdesign/core/Banner';
import { Button } from '@astryxdesign/core/Button';
import { ProgressBar } from '@astryxdesign/core/ProgressBar';
import { VStack } from '@astryxdesign/core/Stack';
import { Text } from '@astryxdesign/core/Text';
import { api, bytes } from '../api';
import { Actions, Page, Panel, Rows, Small, Status, useLoad, useUi } from '../kit';

const DISTRO = { ubuntu: 'Ubuntu', debian: 'Debian', almalinux: 'AlmaLinux', rocky: 'Rocky Linux' };
const osName = k => { const [d, v] = k.split('-'); return `${DISTRO[d] || d} ${v}`; };

function SyncProgress({ s }) {
  const c = s.current, pct = c?.size ? Math.floor(c.bytes * 100 / c.size) : null;
  const results = s.results || {};
  const failed = Object.entries(results).filter(([, r]) => r !== 'ok');
  const step = c && (c.stage === 'download' ? `downloading ${bytes(c.bytes)}${c.size ? ` of ${bytes(c.size)} (${pct}%)` : ''}`
    : c.stage === 'verify' ? 'verifying checksum' : 'checking signature');
  const status = k => {
    const r = results[k];
    if (r === 'ok') return <Status value="enabled" label="Ready" />;
    if (r) return <Status value="failed" label={`Failed: ${r}`} />;
    if (s.running && c?.key === k) return <Status value="busy" label={c.stage === 'download' ? `Downloading${pct === null ? '' : ` ${pct}%`}` : 'Checking'} />;
    return <Text color="secondary">{s.running ? 'Waiting' : 'Not done'}</Text>;
  };
  return (
    <VStack gap={3}>
      {s.running ? <>
        <Text>{c ? `Image ${s.done + 1} of ${s.total}: ${c.key}, ${step}` : 'Starting...'}</Text>
        {c && <ProgressBar label="Current image" isLabelHidden value={c.stage === 'download' ? pct || 0 : 100} />}
        {!!s.total && <ProgressBar label={`Total: ${s.done} of ${s.total} images done`} value={s.done} max={s.total} />}
      </> : <Text>{`Finished: ${Object.keys(results).length - failed.length} of ${s.total || 0} images ready.`}</Text>}
      {(s.keys || []).length
        ? <Rows data={s.keys.map(key => ({ key }))} id="key" empty="No images." columns={[
            [`OS image (${s.total} total)`, r => <Text>{osName(r.key)}</Text>], ['Status', r => status(r.key)]]} />
        : failed.map(([k, r]) => <Banner key={k} status="error" title={`${k}: ${r}`} />)}
    </VStack>
  );
}

/* Shows the download state of one node: always while busy, and after a fetch started here. */
function NodeSync({ node, started }) {
  const [s, setState] = useState(null);
  const [busySeen, setBusySeen] = useState(false);
  const check = useCallback(() => api(`/nodes/${node.id}/image-status`).then(x => { setState(x); if (x.running) setBusySeen(true); }, () => {}), [node.id]);
  useEffect(() => { check(); }, [check, started]);
  useEffect(() => {
    if (!s?.running) return undefined;
    const t = setTimeout(check, 2000);
    return () => clearTimeout(t);
  }, [s, check]);
  if (!s || !(s.running || busySeen || started)) return null;
  return <Panel title={`OS images on ${node.name}`}><SyncProgress s={s} /></Panel>;
}

export function Nodes() {
  const ui = useUi();
  const load = useLoad(() => api('/nodes'));
  const [started, setStarted] = useState({});
  const nodes = load.data || [];
  const add = () => ui.form({ title: 'Add node', button: 'Add', fields: [
    { name: 'name', label: 'Name', req: 1 }, { name: 'url', label: 'Agent URL', req: 1, ph: 'https://192.0.2.10:8765' },
    { name: 'key', label: 'Agent key', type: 'password', req: 1 }, { name: 'fingerprint', label: 'Certificate SHA-256 fingerprint', req: 1 },
    { name: 'bridge', label: 'Default bridge', value: 'br0', req: 1 }, { name: 'ram_ratio', label: 'RAM overcommit ratio', value: '1.0' },
    { name: 'cpu_ratio', label: 'vCPU overcommit ratio', value: '4' }, { name: 'disk_reserve_gb', label: 'Disk reserve (GB)', value: '20' },
    { name: 'verify_mode', label: 'Guest verification', type: 'select', options: [['tcp', 'Require SSH/RDP to answer'], ['none', 'Skip (shown as unverified)']] }],
    submit: async d => { await api('/nodes', 'POST', d); ui.close(); load.reload(); } });
  const health = n => ui.run(async () => {
    const h = await api(`/nodes/${n.id}/health`);
    ui.secret('Node health', [`KVM: ${h.kvm ? 'available' : 'NOT AVAILABLE'}`, `libvirt: ${h.libvirt ? 'ok' : 'FAILED'}`, `CPUs: ${h.cpus}`,
      `Memory: ${bytes(h.mem_total)}`, `Disk free: ${bytes(h.disk_free)}`, `Bridges: ${h.bridges.join(', ')}`,
      `VLAN support: ${h.vlan ? 'yes' : 'no parent interface configured'}`], '');
  });
  const fetchImages = n => ui.run(async () => {
    const r = await api(`/nodes/${n.id}/sync-images`, 'POST');
    ui.toast(r.running ? 'Image download started on the node; it can take several minutes.' : 'Image list refreshed');
    setStarted(s => ({ ...s, [n.id]: (s[n.id] || 0) + 1 }));
  });
  return (
    <Page title="Nodes" load={load} actions={<Button label="Add node" variant="primary" onClick={add} />}>
      {nodes.map(n => <NodeSync key={n.id} node={n} started={started[n.id]} />)}
      <Panel title="Compute nodes">
        <Rows data={nodes} empty="No nodes yet." columns={[
          ['Name', n => <Text>{n.name}</Text>], ['Agent', n => <Text type="code">{n.url}</Text>], ['Bridge', n => <Text>{n.bridge}</Text>],
          ['Status', n => <Status value={n.enabled ? 'enabled' : 'disabled'} />],
          ['', n => <Actions>
            <Small label="Health" onClick={() => health(n)} />
            <Small label="Fetch OS images" onClick={() => fetchImages(n)} />
            <Small label={n.enabled ? 'Disable' : 'Enable'} onClick={() => ui.run(async () => { await api(`/nodes/${n.id}`, 'PUT', { enabled: !n.enabled }); load.reload(); })} />
            <Small label="Delete" variant="destructive" onClick={() => ui.run(async () => {
              if (await ui.confirm('Delete node?', n.name, 'Delete')) { await api(`/nodes/${n.id}`, 'DELETE'); load.reload(); }
            })} />
          </Actions>, 400]]} />
      </Panel>
      <Text color="secondary">On a new node run <Text type="code">install.sh --node-only</Text>; it prints the URL, key and certificate fingerprint to enter here.</Text>
    </Page>
  );
}

export function Images() {
  const ui = useUi();
  const load = useLoad(() => api('/images'));
  const put = (i, body) => ui.run(async () => { await api(`/images/${i.id}`, 'PUT', body); load.reload(); });
  return (
    <Page title="OS templates" load={load}>
      <Rows data={load.data || []} empty='No images yet. Use "Fetch OS images" on the Nodes page.' columns={[
        ['Operating system', i => <Text>{i.label}</Text>], ['Key', i => <Text type="code">{i.key}</Text>], ['Node', i => <Text>{i.node_name}</Text>],
        ['Verified by', i => <Text>{i.verification}</Text>], ['Status', i => <Status value={i.enabled ? 'enabled' : 'disabled'} />],
        ['', i => <Actions>
          <Small label="Rename" onClick={() => ui.form({ title: 'Rename image', fields: [{ name: 'label', label: 'Label', value: i.label, req: 1 }],
            submit: async d => { await api(`/images/${i.id}`, 'PUT', d); ui.close(); load.reload(); } })} />
          <Small label={i.enabled ? 'Disable' : 'Enable'} onClick={() => put(i, { enabled: !i.enabled })} />
        </Actions>]]} />
      <Text color="secondary">Windows templates are imported on the node with <Text type="code">vmagent.py images import-windows</Text> (see docs/WINDOWS.md).</Text>
    </Page>
  );
}
