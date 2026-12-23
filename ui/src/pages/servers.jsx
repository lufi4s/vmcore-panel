import { useState } from 'react';
import { Banner } from '@astryxdesign/core/Banner';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { Divider } from '@astryxdesign/core/Divider';
import { DropdownMenu } from '@astryxdesign/core/DropdownMenu';
import { Grid } from '@astryxdesign/core/Grid';
import { Heading } from '@astryxdesign/core/Heading';
import { Icon } from '@astryxdesign/core/Icon';
import { Link } from '@astryxdesign/core/Link';
import { MoreMenu } from '@astryxdesign/core/MoreMenu';
import { SegmentedControl, SegmentedControlItem } from '@astryxdesign/core/SegmentedControl';
import { HStack, VStack } from '@astryxdesign/core/Stack';
import { Selector } from '@astryxdesign/core/Selector';
import { useMediaQuery } from '@astryxdesign/core/hooks';
import { Tab, TabList } from '@astryxdesign/core/TabList';
import { Text } from '@astryxdesign/core/Text';
import { ArrowPathIcon, CircleStackIcon, ClipboardDocumentIcon, CommandLineIcon, CpuChipIcon, PowerIcon, Square3Stack3DIcon } from '@heroicons/react/24/outline';
import { api, bytes, planLabel, uniqueOS } from '../api';
import { Page, Panel, RowMenu, Rows, Small, Status, useLoad, useUi } from '../kit';
import { Gauge } from '../gauge';
import { History } from '../history';

const BUSY = ['creating', 'reinstalling', 'booting', 'busy', 'deleting'];
const PHONE = '(max-width: 600px)';
const addresses = v => [v.ip4, v.ip6].filter(Boolean).join(', ') || '-';

const openConsole = (ui, id) => ui.run(async () => {
  sessionStorage.setItem('con', JSON.stringify(await api(`/vms/${id}/console`, 'POST')));
  window.open(`/console/${id}`, '_blank');
});

/* The "Create" button lives in the bar above every page. */
export function useCreateVm(me, done) {
  const ui = useUi();
  const admin = me.role === 'admin';
  return () => ui.run(async () => {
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
      submit: async d => { const r = await api('/vms', 'POST', d); ui.secret('Your server is being created', [`Hostname: ${d.name}`, 'Login: root (Windows: Administrator)', `Password: ${r.password}`]); done(); } });
  });
}

export function ServerList({ me, query, version }) {
  const ui = useUi();
  const admin = me.role === 'admin';
  const load = useLoad(() => api('/vms'), [version], vs => vs.some(v => BUSY.includes(v.status)) ? 4000 : 0);
  const [filter, setFilter] = useState('all');
  const phone = useMediaQuery(PHONE);
  const all = load.data || [];
  const bad = v => v.suspended || ['error', 'failed', 'unreachable', 'missing'].includes(v.status);
  const shown = all.filter(v => (filter === 'all' || (filter === 'attention' ? bad(v) : filter === 'busy' ? BUSY.includes(v.status) : v.status === 'active' && !v.suspended))
    && `${v.name} ${v.owner || ''} ${v.ip4 || ''} ${v.ip6 || ''}`.toLowerCase().includes(query.toLowerCase()));
  const power = (v, action, label) => [label, () => ui.run(async () => { await api(`/vms/${v.id}/action`, 'POST', { action }); ui.toast(`${label} sent to ${v.name}`); load.reload(); })];
  const filters = [['all', `All ${all.length}`], ['active', `Active ${all.filter(v => v.status === 'active' && !v.suspended).length}`],
    ['busy', `Busy ${all.filter(v => BUSY.includes(v.status)).length}`], ['attention', `Needs attention ${all.filter(bad).length}`]];
  return (
    <Page title={admin ? 'Virtual machines' : 'My servers'} load={load}
      status={phone
        ? <Selector label="Show" isLabelHidden value={filter} onChange={setFilter} options={filters.map(([value, label]) => ({ value, label }))} />
        : <SegmentedControl label="Show" value={filter} onChange={setFilter}>
          {filters.map(([value, label]) => <SegmentedControlItem key={value} value={value} label={label} />)}
        </SegmentedControl>}>
      <Rows data={shown} empty={all.length ? 'No server matches' : admin ? 'No virtual machines yet' : 'You have no servers yet. Use "New server" to create one.'} columns={[
        ['Server', v => <VStack><Link href={`#/vms/${v.id}`} weight="semibold">{v.name}</Link><Text type="supporting">{v.image_label}, {v.plan_name}</Text></VStack>, 165],
        ['Status', v => <Status value={v.suspended ? 'suspended' : v.status} />],
        ['IP address', v => <VStack><Text type="code">{addresses(v)}</Text>{v.ip_priv && <Text type="supporting">private {v.ip_priv}</Text>}</VStack>],
        ...(admin ? [['Owner', v => <VStack><Text wordBreak="break-word">{v.owner}</Text><Text type="supporting">on {v.node_name}</Text></VStack>, 160]] : []),
        ['', v => {
          const up = ['active', 'unreachable'].includes(v.status) && (!v.suspended || admin);
          return <HStack gap={2} justify="end">
            <Button size="sm" variant="ghost" label="Console" isDisabled={!up} onClick={() => openConsole(ui, v.id)} />
            <MoreMenu size="sm" alignment="end" isDisabled={!up || !!v.suspended}
              items={[power(v, 'start', 'Power on'), power(v, 'shutdown', 'Power off'), power(v, 'reboot', 'Reboot')].map(([label, onClick]) => ({ label, onClick }))} />
          </HStack>;
        }, 140]]} />
    </Page>
  );
}

/* A small caption above its value. */
const Fact = ({ label, children }) => <VStack gap={1}><Text type="supporting">{label}</Text>{children}</VStack>;
const Value = ({ children }) => <Text wordBreak="break-word">{children}</Text>;

/* One line a person can copy and run. */
function Command({ label, value }) {
  const ui = useUi();
  return (
    <Fact label={label}>
      <HStack gap={1} align="center">
        <Text type="code" wordBreak="break-all">{value}</Text>
        <Button size="sm" variant="ghost" label={`Copy ${label}`} isIconOnly icon={<Icon icon={ClipboardDocumentIcon} />}
          onClick={() => navigator.clipboard.writeText(value).then(() => ui.toast('Copied'), () => ui.toast('Copy failed, select the text instead', 'error'))} />
      </HStack>
    </Fact>
  );
}

const Spec = ({ icon, text }) => <HStack gap={2} align="center"><Icon icon={icon} color="secondary" size="sm" /><Text>{text}</Text></HStack>;

export function ServerDetail({ id, me }) {
  const ui = useUi();
  const admin = me.role === 'admin';
  const [tab, setTab] = useState('overview');
  const phone = useMediaQuery(PHONE);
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
  const power = (action, label) => ui.run(async () => {
    if (action === 'stop' && !await ui.confirm('Force power off?', 'Unsaved data in the server is lost.', 'Force off')) return;
    await call('/action', 'POST', { action }, `${label} sent`);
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
  const off = live.state === 'shut off';
  const windows = /windows/i.test(v.image_label || '');
  const state = v.suspended ? 'suspended' : v.status === 'active' && live.state === 'shut off' ? 'stopped' : v.status;
  const actions = <>
    <Button variant={phone ? 'secondary' : 'ghost'} width={phone ? '100%' : undefined} icon={<Icon icon={PowerIcon} />} label={off ? 'Power on' : 'Power off'} isDisabled={!up || !!v.suspended}
      onClick={() => off ? power('start', 'Power on') : power('shutdown', 'Power off')} />
    <Button variant={phone ? 'secondary' : 'ghost'} width={phone ? '100%' : undefined} icon={<Icon icon={ArrowPathIcon} />} label="Reboot" isDisabled={!up || !!v.suspended || off} onClick={() => power('reboot', 'Reboot')} />
    <Button variant={phone ? 'secondary' : 'ghost'} width={phone ? '100%' : undefined} icon={<Icon icon={CommandLineIcon} />} label="Open console" isDisabled={!up} onClick={() => openConsole(ui, id)} />
  <DropdownMenu button={{ label: 'More actions', width: phone ? '100%' : undefined }} items={[
      { label: 'Force off', isDisabled: !up || !!v.suspended, onClick: () => power('stop', 'Force off') },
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
  </>;
  return (
    <VStack gap={4}>
      <Card padding={4}>
        <VStack gap={4}>
          <HStack justify="between" align="center" gap={3} wrap="wrap">
            <HStack gap={3} align="center" wrap="wrap">
              <Link href="#/vms">{admin ? 'Virtual machines' : 'My servers'}</Link><Text color="secondary">/</Text>
              <Heading level={1}>{v.name}</Heading>
              <Status value={state} />
            </HStack>
            {phone ? <Grid columns={2} gap={2} width="100%">{actions}</Grid> : <HStack gap={1} wrap="wrap">{actions}</HStack>}
          </HStack>
          <Divider />
          <Grid columns={{ minWidth: 240, max: 3 }} gap={4}>
            <Fact label="Resources">
              <HStack gap={4} wrap="wrap">
                <Spec icon={CpuChipIcon} text={`${v.cores} vCPU`} />
                <Spec icon={Square3Stack3DIcon} text={`${v.ram} MB RAM`} />
                <Spec icon={CircleStackIcon} text={`${v.disk} GB disk`} />
              </HStack>
            </Fact>
            <Fact label="IP address">
              {[v.ip4, v.ip6].filter(Boolean).map(ip => <Text key={ip} type="code" wordBreak="break-all">{ip}</Text>)}
              {!v.ip4 && !v.ip6 && <Text type="code">-</Text>}
              {v.ip_priv && <Text type="code" color="secondary">{v.ip_priv} (private)</Text>}
            </Fact>
            {v.ip4 && (windows ? <Command label="Remote Desktop" value={v.ip4} /> : <Command label="SSH access" value={`ssh root@${v.ip4}`} />)}
            {!v.ip4 && v.ip6 && <Command label="SSH access" value={`ssh root@${v.ip6}`} />}
          </Grid>
          <Divider />
          <Grid columns={{ minWidth: 140, max: admin ? 5 : 3 }} gap={4}>
            <Fact label="Operating system"><Value>{v.image_label}</Value></Fact>
            <Fact label="Plan"><Value>{v.plan_name}</Value></Fact>
            {admin && <Fact label="Node"><Value>{v.node_name}</Value></Fact>}
            {admin && <Fact label="Owner"><Value>{v.owner}</Value></Fact>}
            <Fact label="Created"><Value>{String(v.created || '').slice(0, 10)}</Value></Fact>
            {admin && v.job && <Fact label="Last job"><Value>{v.job.kind}, {v.job.state}</Value></Fact>}
          </Grid>
        </VStack>
      </Card>
      {v.error && <Banner status="error" title={v.error} />}
      {!!v.needs_reboot && <Banner status="warning" title="New CPU and RAM values apply after a full stop and start." />}
      {admin && v.job && ['stalled', 'failed_verify'].includes(v.job.state) && <Banner status="warning"
        title={`${v.job.kind} stopped at step ${v.job.step}: ${v.job.error || v.job.state}`}
        endContent={<HStack gap={2}>
          <Small label="Retry" onClick={() => ui.run(async () => { await api(`/jobs/${v.job.id}/retry`, 'POST'); load.reload(); })} />
          {v.job.kind === 'create' && <Small label="Roll back" onClick={() => ui.run(async () => { await api(`/jobs/${v.job.id}/rollback`, 'POST'); load.reload(); })} />}
        </HStack>} />}
      <TabList value={tab} onChange={setTab} hasDivider>
        <Tab value="overview" label="Usage" />
        <Tab value="firewall" label="Firewall" />
        <Tab value="recovery" label="Snapshots and backups" />
      </TabList>
      {tab !== 'overview' && !up && <Text color="secondary">Available while the server is active</Text>}
      {tab === 'overview' && <Panel title="Right now">
        {!up ? <Text color="secondary">Available while the server is active</Text> : <Grid columns={{ minWidth: 130, max: 4 }} gap={4}>
          <Gauge label="CPU" ratio={live.cpu} value={live.cpu != null ? `${(live.cpu * 100).toFixed(0)}%` : '-'} detail={`${v.cores} vCPU`} />
          <Gauge label="RAM" ratio={live.maxmem ? live.mem / live.maxmem : 0} value={bytes(live.mem)} detail={`of ${bytes(live.maxmem)}`} />
          <Gauge label="Disk on host" ratio={live.disk_total ? live.disk_used / live.disk_total : 0} value={bytes(live.disk_used)} detail={`of ${bytes(live.disk_total)}`} />
          <Gauge label="Traffic this month" ratio={v.bandwidth_gb ? used / (v.bandwidth_gb * 1e9) : 0} value={bytes(used)}
            detail={v.bandwidth_gb ? `of ${v.bandwidth_gb} GB${v.throttled ? ' (limited)' : ''}` : 'no limit'} />
        </Grid>}
      </Panel>}
      {tab === 'overview' && <History id={id} />}
      {up && tab === 'firewall' && <>
        <Panel title="Inbound firewall" actions={<><Small label={fw.default_in === 'accept' ? 'Block everything else' : 'Allow everything else'} onClick={toggleDefault} /><Small label="Add rule" onClick={addRule} /></>}>
          <Rows data={fw.rules.map((r, row) => ({ ...r, row }))} id="row" empty="No rules" columns={[
            ['Action', r => <Text>{r.action === 'accept' ? 'Allow' : 'Block'}</Text>], ['Protocol', r => <Text>{r.proto.toUpperCase()}</Text>],
            ['Ports', r => <Text>{r.ports || 'All'}</Text>], ['Source', r => <Text>{r.source || 'Any'}</Text>],
            ['', r => <RowMenu items={[['Remove', () => call('/firewall', 'PUT', { default_in: fw.default_in, rules: fw.rules.filter((_, i) => i !== r.row) })]]} />]]} />
          <Text color="secondary">Everything else is {fw.default_in === 'accept' ? 'allowed' : 'blocked'}.</Text>
        </Panel>
      </>}
      {up && tab === 'recovery' && <>
        <Grid columns={{ minWidth: phone ? 260 : 420, max: 2 }} gap={4}>
          <Panel title="Snapshots" actions={<Small label="Take snapshot" onClick={() => call('/snapshots', 'POST', {}, 'Snapshot started')} />}>
            <Rows data={snaps.map(name => ({ name }))} id="name" empty="No snapshots" columns={[
              ['Name', s => <Text type="code">{s.name}</Text>],
              ['', s => <RowMenu items={[
                ['Revert', () => ui.run(() => ask('Revert to this snapshot?', 'Newer data on the disk is lost.', 'Revert', () => call(`/snapshots/${s.name}/revert`, 'POST')))],
                ['Delete', () => ui.run(() => ask('Delete snapshot?', s.name, 'Delete', () => call(`/snapshots/${s.name}`, 'DELETE'))), 'destructive']]} />]]} />
          </Panel>
          <Panel title="Backups" actions={<Small label="Back up now" onClick={() => call('/backups', 'POST', {}, 'Backup started')} />}>
            <Rows data={backups} id="name" empty="No backups" columns={[
              ['Name', b => <Text type="code">{b.name}</Text>], ['Size', b => <Text>{bytes(b.size)}</Text>],
              ['', b => <RowMenu items={[
                ['Restore', () => ui.run(() => ask('Restore this backup?', 'The current disk and its snapshots are replaced.', 'Restore', () => call(`/backups/${b.name}/restore`, 'POST')))],
                ['Delete', () => ui.run(() => ask('Delete backup?', b.name, 'Delete', () => call(`/backups/${b.name}`, 'DELETE'))), 'destructive']]} />]]} />
          </Panel>
        </Grid>
      </>}
    </VStack>
  );
}
