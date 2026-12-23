import { useState } from 'react';
import { Banner } from '@astryxdesign/core/Banner';
import { Button } from '@astryxdesign/core/Button';
import { DropdownMenu } from '@astryxdesign/core/DropdownMenu';
import { Grid } from '@astryxdesign/core/Grid';
import { SegmentedControl, SegmentedControlItem } from '@astryxdesign/core/SegmentedControl';
import { Tab, TabList } from '@astryxdesign/core/TabList';
import { TextInput } from '@astryxdesign/core/TextInput';
import { Link } from '@astryxdesign/core/Link';
import { MetadataList, MetadataListItem } from '@astryxdesign/core/MetadataList';
import { ProgressBar } from '@astryxdesign/core/ProgressBar';
import { HStack, VStack } from '@astryxdesign/core/Stack';
import { Text } from '@astryxdesign/core/Text';
import { api, bytes, planLabel, uniqueOS } from '../api';
import { Page, Panel, RowMenu, Rows, Small, Status, useLoad, useUi } from '../kit';

const BUSY = ['creating', 'reinstalling', 'booting', 'busy', 'deleting'];
const addresses = v => [v.ip4, v.ip6].filter(Boolean).join(', ') || '-';

export function ServerList({ me }) {
  const ui = useUi();
  const admin = me.role === 'admin';
  const load = useLoad(() => api('/vms'), [], vs => vs.some(v => BUSY.includes(v.status)) ? 4000 : 0);
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('all');
  const all = load.data || [];
  const bad = v => v.suspended || ['error', 'failed', 'unreachable', 'missing'].includes(v.status);
  const shown = all.filter(v => (filter === 'all' || (filter === 'attention' ? bad(v) : v.status === 'active' && !v.suspended))
    && `${v.name} ${v.owner || ''} ${v.ip4 || ''} ${v.ip6 || ''}`.toLowerCase().includes(query.toLowerCase()));
  const create = () => ui.run(async () => {
    const [plans, images, users] = await Promise.all([api('/plans'), api('/images'), admin ? api('/users') : []]);
    const os = uniqueOS(images.filter(i => i.enabled !== 0));
    if (!plans.length || !os.length) { ui.toast('No plans or operating systems are available yet.', 'error'); return; }
    ui.form({ title: admin ? 'Create VM' : 'New server', button: 'Create', fields: [
      ...(admin ? [{ name: 'user_id', label: 'Owner', type: 'select', options: users.map(u => [u.id, u.email]) }] : []),
      { name: 'image', label: 'Operating system and version', type: 'select', options: os },
      { name: 'plan_id', label: 'Plan', type: 'select', options: plans.map(p => [p.id, planLabel(p)]) },
      { name: 'name', label: 'Hostname', req: 1, ph: 'web01' },
      { name: 'password', label: 'Root / Administrator password (10+ characters, blank = generate)' },
      { name: 'ssh_key', label: 'SSH public key (optional)', type: 'textarea' }],
      submit: async d => { const r = await api('/vms', 'POST', d); ui.secret('Your server is being created', [`Hostname: ${d.name}`, 'Login: root (Windows: Administrator)', `Password: ${r.password}`]); load.reload(); } });
  });
  return (
    <Page title={admin ? 'Virtual machines' : 'My servers'} load={load} actions={<Button label={admin ? 'Create VM' : 'New server'} variant="primary" onClick={create} />}>
      <HStack gap={3} wrap="wrap" align="center">
        <TextInput label="Search servers" isLabelHidden type="search" placeholder={admin ? 'Search name, owner or IP' : 'Search name or IP'} value={query} onChange={setQuery} width={280} />
        <SegmentedControl label="Show" value={filter} onChange={setFilter}>
          <SegmentedControlItem value="all" label={`All ${all.length}`} />
          <SegmentedControlItem value="active" label="Active" />
          <SegmentedControlItem value="attention" label={`Needs attention ${all.filter(bad).length}`} />
        </SegmentedControl>
      </HStack>
      <Rows data={shown} empty={all.length ? 'No server matches.' : admin ? 'No virtual machines yet.' : 'You have no servers yet. Use "New server" to create one.'} columns={[
        ['Server', v => <VStack><Link href={`#/vms/${v.id}`} weight="semibold">{v.name}</Link><Text type="supporting">{v.image_label}, {v.plan_name}</Text></VStack>, 180],
        ['Status', v => <Status value={v.suspended ? 'suspended' : v.status} />],
        ['IP address', v => <VStack><Text type="code">{addresses(v)}</Text>{v.ip_priv && <Text type="supporting">private {v.ip_priv}</Text>}</VStack>],
        ...(admin ? [['Owner', v => <VStack><Text>{v.owner}</Text><Text type="supporting">on {v.node_name}</Text></VStack>]] : [])]} />
    </Page>
  );
}

function Usage({ label, value, max, text }) {
  return <ProgressBar label={label} value={Math.min(value || 0, max || 1)} max={max || 1} hasValueLabel formatValueLabel={() => text} />;
}

export function ServerDetail({ id, me }) {
  const ui = useUi();
  const admin = me.role === 'admin';
  const [tab, setTab] = useState('overview');
  const load = useLoad(async () => {
    const v = await api(`/vms/${id}`);
    const up = ['active', 'unreachable'].includes(v.status) && (!v.suspended || admin);
    let live = {}, snaps = [], backups = [], fw = { default_in: 'accept', rules: [] };
    if (up) [live, snaps, backups, fw] = await Promise.all([api(`/vms/${id}/live`).catch(() => ({})), api(`/vms/${id}/snapshots`).catch(() => []),
      api(`/vms/${id}/backups`).catch(() => []), api(`/vms/${id}/firewall`)]);
    return { v, up, live, snaps, backups, fw };
  }, [id], d => BUSY.includes(d.v.status) ? 4000 : 0);
  if (!load.data) return <Page title="Server" load={load} />;
  const { v, up, live, snaps, backups, fw } = load.data;

  const call = (path, method, body, message) => ui.run(async () => { await api(`/vms/${id}${path}`, method, body); if (message) ui.toast(message); load.reload(); });
  const ask = async (title, text, label, then) => { if (await ui.confirm(title, text, label)) await then(); };
  const power = (action, label) => ({ label, isDisabled: !up || !!v.suspended, onClick: () => ui.run(async () => {
    if (action === 'stop' && !await ui.confirm('Force power off?', 'Unsaved data in the server is lost.', 'Force off')) return;
    await call('/action', 'POST', { action }, `${action} sent`);
  }) });
  const openConsole = () => ui.run(async () => {
    const r = await api(`/vms/${id}/console`, 'POST');
    sessionStorage.setItem('con', JSON.stringify(r));
    window.open(`/console/${id}`, '_blank');
  });
  const resetPassword = () => ui.form({ title: 'Reset password', button: 'Reset', fields: [{ name: 'password', label: 'New password (blank = generate)' }],
    submit: async d => { const r = await api(`/vms/${id}/password`, 'POST', d); ui.secret('New password', [`Password: ${r.password}`, r.reboot ? 'The server is restarting to apply it.' : 'Applied.']); load.reload(); } });
  const rebuild = () => ui.run(async () => {
    const os = uniqueOS((await api('/images')).filter(i => !admin || i.node_id === v.node_id));
    ui.form({ title: 'Rebuild (ALL DATA ON THE DISK IS ERASED)', button: 'Erase and rebuild', fields: [
      { name: 'image', label: 'Operating system', type: 'select', options: os, value: v.image_key },
      { name: 'password', label: 'New password (blank = generate)' }, { name: 'ssh_key', label: 'SSH public key (optional)', type: 'textarea' }],
      submit: async d => { const r = await api(`/vms/${id}/rebuild`, 'POST', d); ui.secret('Rebuilding', [`Password: ${r.password}`]); load.reload(); } });
  });
  const changePlan = () => ui.run(async () => {
    const plans = await api('/plans');
    ui.form({ title: 'Change plan (disk can only grow)', button: 'Apply', fields: [
      { name: 'plan_id', label: 'New plan', type: 'select', options: plans.map(p => [p.id, planLabel(p)]) },
      { name: 'reboot', label: 'Power cycle now to apply CPU/RAM', type: 'checkbox' }],
      submit: async d => { await api(`/vms/${id}/resize`, 'POST', d); ui.close(); load.reload(); } });
  });
  const addRule = () => ui.form({ title: 'Add firewall rule', button: 'Add', fields: [
    { name: 'action', label: 'Action', type: 'select', options: [['accept', 'Allow'], ['drop', 'Block']] },
    { name: 'proto', label: 'Protocol', type: 'select', options: [['tcp', 'TCP'], ['udp', 'UDP'], ['icmp', 'ICMP'], ['any', 'Any']] },
    { name: 'ports', label: 'Port or range (TCP/UDP)', ph: '22 or 8000-8100' }, { name: 'source', label: 'Source CIDR (blank = any)', ph: '203.0.113.0/24' }],
    submit: async d => { await api(`/vms/${id}/firewall`, 'PUT', { default_in: fw.default_in, rules: [...fw.rules, d] }); ui.close(); load.reload(); } });
  const toggleDefault = () => ui.run(async () => {
    const next = fw.default_in === 'accept' ? 'drop' : 'accept';
    if (next === 'drop' && !await ui.confirm('Block everything else?', 'Only traffic allowed by your rules will reach the server, including SSH.', 'Block')) return;
    await call('/firewall', 'PUT', { default_in: next, rules: fw.rules });
  });
  const forceDelete = () => ui.run(() => ask('Force delete?', 'Only for a node that is gone. The record is removed; the disk on the node is NOT deleted and its IP stays reserved.', 'Force delete',
    async () => { await api(`/vms/${id}?force=1`, 'DELETE'); location.hash = '#/vms'; }));
  const remove = () => ui.run(() => ask('Delete this server?', 'The server, its disk and its backups are deleted permanently.', 'Delete',
    async () => { await api(`/vms/${id}`, 'DELETE'); location.hash = '#/vms'; }));

  const used = (v.rx_total || 0) + (v.tx_total || 0);
  const state = v.suspended ? 'suspended' : v.status === 'active' && live.state === 'shut off' ? 'stopped' : v.status;
  return (
    <Page title={v.name} load={load}
      status={<HStack gap={3} wrap="wrap" align="center">
        <Status value={state} /><Text type="code">{addresses(v)}</Text>
        <Text color="secondary">{v.image_label}, {v.plan_name}</Text>
      </HStack>}
      actions={<>
        <Button label="Open console" variant="primary" isDisabled={!up} onClick={openConsole} />
        <DropdownMenu button={{ label: 'Power', isDisabled: !up || !!v.suspended }}
          items={[power('start', 'Start'), power('shutdown', 'Shut down'), power('reboot', 'Reboot'), power('stop', 'Force off')]} />
        <DropdownMenu button={{ label: 'Actions' }} items={[
          { label: 'Reset password', isDisabled: !up, onClick: resetPassword },
          { label: 'Rebuild', isDisabled: !(up || v.status === 'error'), onClick: rebuild },
          ...(admin ? [
            { label: 'Change plan', isDisabled: !up, onClick: changePlan },
            { label: 'Re-verify', isDisabled: !up, onClick: () => call('/verify', 'POST') },
            { label: v.suspended ? 'Unsuspend' : 'Suspend', onClick: () => call('/suspend', 'POST', { suspend: !v.suspended }) },
            { type: 'divider' },
            { label: 'Delete server', variant: 'destructive', onClick: remove },
            ...(['deleting', 'error', 'unreachable', 'missing'].includes(v.status) ? [{ label: 'Force delete (node lost)', variant: 'destructive', onClick: forceDelete }] : []),
          ] : []),
        ]} />
      </>}>
      {v.error && <Banner status="error" title={v.error} />}
      {!!v.needs_reboot && <Banner status="warning" title="New CPU and RAM values apply after a full stop and start." />}
      {admin && v.job && ['stalled', 'failed_verify'].includes(v.job.state) && <Banner status="warning"
        title={`${v.job.kind} stopped at step ${v.job.step}: ${v.job.error || v.job.state}`}
        endContent={<HStack gap={2}>
          <Small label="Retry" onClick={() => ui.run(async () => { await api(`/jobs/${v.job.id}/retry`, 'POST'); load.reload(); })} />
          {v.job.kind === 'create' && <Small label="Roll back" onClick={() => ui.run(async () => { await api(`/jobs/${v.job.id}/rollback`, 'POST'); load.reload(); })} />}
        </HStack>} />}
      <TabList value={tab} onChange={setTab} hasDivider>
        <Tab value="overview" label="Overview" />
        <Tab value="firewall" label="Firewall" />
        <Tab value="recovery" label="Snapshots and backups" />
      </TabList>
      {tab !== 'overview' && !up && <Text color="secondary">Available while the server is active.</Text>}
      {tab === 'overview' && <Grid columns={{ minWidth: 320, max: 2 }} gap={8}>
        <Panel title="Usage">
          <VStack gap={4}>
            <Usage label="CPU" value={live.cpu} max={1} text={live.cpu != null ? `${(live.cpu * 100).toFixed(0)}%` : '-'} />
            <Usage label="RAM" value={live.mem} max={live.maxmem} text={live.mem != null ? `${bytes(live.mem)} / ${bytes(live.maxmem)}` : '-'} />
            <Usage label="Disk on host" value={live.disk_used} max={live.disk_total} text={live.disk_used != null ? `${bytes(live.disk_used)} / ${bytes(live.disk_total)}` : '-'} />
            <Usage label="Traffic this month" value={v.bandwidth_gb ? used : 0} max={v.bandwidth_gb ? v.bandwidth_gb * 1e9 : 1}
              text={`${bytes(used)}${v.bandwidth_gb ? ` / ${v.bandwidth_gb} GB` : ''}${v.throttled ? ' (limited)' : ''}`} />
          </VStack>
        </Panel>
        <Panel title="Configuration">
          <MetadataList label={{ position: 'start', width: 140 }}>
            <MetadataListItem label="Public IP"><Text type="code">{addresses(v)}</Text></MetadataListItem>
            {v.ip_priv && <MetadataListItem label="Private IP"><Text type="code">{v.ip_priv}</Text></MetadataListItem>}
            <MetadataListItem label="vCPU">{String(v.cores)}</MetadataListItem>
            <MetadataListItem label="RAM">{`${v.ram} MB`}</MetadataListItem>
            <MetadataListItem label="Disk">{`${v.disk} GB`}</MetadataListItem>
            <MetadataListItem label="Operating system">{v.image_label}</MetadataListItem>
            {admin && <MetadataListItem label="Owner">{v.owner}</MetadataListItem>}
            {admin && <MetadataListItem label="Node">{v.node_name}</MetadataListItem>}
            {admin && v.job && <MetadataListItem label="Last job">{`${v.job.kind}: ${v.job.state}`}</MetadataListItem>}
          </MetadataList>
        </Panel>
      </Grid>}
      {up && tab === 'firewall' && <>
        <Panel title="Inbound firewall" actions={<><Small label={fw.default_in === 'accept' ? 'Block everything else' : 'Allow everything else'} onClick={toggleDefault} /><Small label="Add rule" onClick={addRule} /></>}>
          <Rows data={fw.rules.map((r, row) => ({ ...r, row }))} id="row" empty="No rules." columns={[
            ['Action', r => <Text>{r.action === 'accept' ? 'Allow' : 'Block'}</Text>], ['Protocol', r => <Text>{r.proto.toUpperCase()}</Text>],
            ['Ports', r => <Text>{r.ports || 'All'}</Text>], ['Source', r => <Text>{r.source || 'Any'}</Text>],
            ['', r => <RowMenu items={[['Remove', () => call('/firewall', 'PUT', { default_in: fw.default_in, rules: fw.rules.filter((_, i) => i !== r.row) })]]} />]]} />
          <Text color="secondary">Everything else is {fw.default_in === 'accept' ? 'allowed' : 'blocked'}.</Text>
        </Panel>
      </>}
      {up && tab === 'recovery' && <>
        <Grid columns={{ minWidth: 420, max: 2 }} gap={8}>
          <Panel title="Snapshots" actions={<Small label="Take snapshot" onClick={() => call('/snapshots', 'POST', {}, 'Snapshot started')} />}>
            <Rows data={snaps.map(name => ({ name }))} id="name" empty="No snapshots." columns={[
              ['Name', s => <Text type="code">{s.name}</Text>],
              ['', s => <RowMenu items={[
                ['Revert', () => ui.run(() => ask('Revert to this snapshot?', 'Newer data on the disk is lost.', 'Revert', () => call(`/snapshots/${s.name}/revert`, 'POST')))],
                ['Delete', () => ui.run(() => ask('Delete snapshot?', s.name, 'Delete', () => call(`/snapshots/${s.name}`, 'DELETE'))), 'destructive']]} />]]} />
          </Panel>
          <Panel title="Backups" actions={<Small label="Back up now" onClick={() => call('/backups', 'POST', {}, 'Backup started')} />}>
            <Rows data={backups} id="name" empty="No backups." columns={[
              ['Name', b => <Text type="code">{b.name}</Text>], ['Size', b => <Text>{bytes(b.size)}</Text>],
              ['', b => <RowMenu items={[
                ['Restore', () => ui.run(() => ask('Restore this backup?', 'The current disk and its snapshots are replaced.', 'Restore', () => call(`/backups/${b.name}/restore`, 'POST')))],
                ['Delete', () => ui.run(() => ask('Delete backup?', b.name, 'Delete', () => call(`/backups/${b.name}`, 'DELETE'))), 'destructive']]} />]]} />
          </Panel>
        </Grid>
      </>}
    </Page>
  );
}
