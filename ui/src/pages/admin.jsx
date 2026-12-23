import { useState } from 'react';
import { Banner } from '@astryxdesign/core/Banner';
import { Button } from '@astryxdesign/core/Button';
import { Link } from '@astryxdesign/core/Link';
import { HStack, VStack } from '@astryxdesign/core/Stack';
import { Text } from '@astryxdesign/core/Text';
import { api, cap } from '../api';
import { Actions, Page, Rows, Small, Status, useLoad, useUi } from '../kit';

export function Plans() {
  const ui = useUi();
  const load = useLoad(() => api('/plans'));
  const fields = p => [{ name: 'name', label: 'Name', req: 1, value: p?.name }, { name: 'cores', label: 'vCPU cores', req: 1, value: p?.cores ?? 1, type: 'number' },
    { name: 'ram', label: 'RAM (MB)', req: 1, value: p?.ram ?? 2048, type: 'number' }, { name: 'disk', label: 'Disk (GB)', req: 1, value: p?.disk ?? 40, type: 'number' },
    { name: 'net_mbps', label: 'Port speed limit, Mbps (0 = unlimited)', value: p?.net_mbps ?? 0, type: 'number' },
    { name: 'bandwidth_gb', label: 'Monthly traffic, GB (0 = unlimited; over limit = 1 Mbps)', value: p?.bandwidth_gb ?? 0, type: 'number' },
    { name: 'iops', label: 'Disk IOPS limit (0 = unlimited)', value: p?.iops ?? 0, type: 'number' },
    { name: 'public', label: 'Customers can order this plan', type: 'checkbox', value: p ? p.public : 1 }];
  const edit = p => ui.form({ title: p ? 'Edit plan' : 'Create plan', button: p ? 'Save' : 'Create', fields: fields(p),
    submit: async d => { await api(p ? `/plans/${p.id}` : '/plans', p ? 'PUT' : 'POST', d); ui.close(); load.reload(); } });
  return (
    <Page title="Plans" load={load} actions={<Button label="Create plan" variant="primary" onClick={() => edit()} />}>
      <Rows data={load.data || []} empty="No plans yet." columns={[
        ['Name', p => <Text>{p.name}</Text>], ['vCPU', p => <Text>{p.cores}</Text>], ['RAM', p => <Text>{p.ram} MB</Text>], ['Disk', p => <Text>{p.disk} GB</Text>],
        ['Speed', p => <Text>{p.net_mbps ? `${p.net_mbps} Mbps` : 'Unlimited'}</Text>],
        ['Traffic', p => <Text>{p.bandwidth_gb ? `${p.bandwidth_gb} GB` : 'Unlimited'}</Text>], ['Public', p => <Text>{p.public ? 'Yes' : 'No'}</Text>],
        ['', p => <Actions><Small label="Edit" onClick={() => edit(p)} /><Small label="Delete" variant="destructive" onClick={() => ui.run(async () => {
          if (await ui.confirm('Delete plan?', p.name, 'Delete')) { await api(`/plans/${p.id}`, 'DELETE'); load.reload(); }
        })} /></Actions>]]} />
    </Page>
  );
}

export function Users() {
  const ui = useUi();
  const load = useLoad(() => api('/users'));
  const put = (u, body) => api(`/users/${u.id}`, 'PUT', body);
  const add = () => ui.form({ title: 'Add user', button: 'Create', fields: [
    { name: 'name', label: 'Name' }, { name: 'email', label: 'Email', type: 'email', req: 1 },
    { name: 'role', label: 'Role', type: 'select', options: [['customer', 'Customer'], ['admin', 'Administrator']] },
    { name: 'vm_limit', label: 'Server limit (customers)', type: 'number', value: 1 }, { name: 'password', label: 'Password (blank = generate)' }],
    submit: async d => { const r = await api('/users', 'POST', d); ui.secret('User created', [`Email: ${d.email}`, `Password: ${r.password}`]); load.reload(); } });
  return (
    <Page title="Users" load={load} actions={<Button label="Add user" variant="primary" onClick={add} />}>
      <Rows data={load.data || []} empty="No users." columns={[
        ['Name', u => <Text>{u.name}</Text>], ['Email', u => <Text>{u.email}</Text>], ['Role', u => <Text>{cap(u.role)}</Text>],
        ['Servers / limit', u => <Text>{u.vms} / {u.role === 'admin' ? '-' : u.vm_limit}</Text>],
        ['Status', u => u.active ? <Status value="enabled" label="Active" /> : <Status value="disabled" />],
        ['', u => <Actions>
          <Small label="Limit" onClick={() => ui.form({ title: 'Server limit', fields: [{ name: 'vm_limit', label: 'Maximum servers', type: 'number', value: u.vm_limit }],
            submit: async d => { await put(u, d); ui.close(); load.reload(); } })} />
          <Small label="Reset password" onClick={() => ui.run(async () => {
            if (await ui.confirm('Reset password?', u.email, 'Reset', 'primary')) { const r = await put(u, { reset_password: true }); ui.secret('New password', [`Password: ${r.password}`]); }
          })} />
          <Small label={u.active ? 'Disable' : 'Enable'} onClick={() => ui.run(async () => { await put(u, { active: !u.active }); load.reload(); })} />
          <Small label="Delete" variant="destructive" onClick={() => ui.run(async () => {
            if (await ui.confirm('Delete user?', u.email, 'Delete')) { await api(`/users/${u.id}`, 'DELETE'); load.reload(); }
          })} />
        </Actions>, 390]]} />
    </Page>
  );
}

export function IpPools({ arg }) {
  return arg ? <PoolAddresses sid={arg} /> : <PoolList />;
}

function PoolList() {
  const ui = useUi();
  const load = useLoad(async () => { const [subnets, nodes] = await Promise.all([api('/subnets'), api('/nodes')]); return { subnets, nodes }; });
  const { subnets = [], nodes = [] } = load.data || {};
  const add = () => ui.form({ title: 'Add subnet / IP pool', button: 'Add', fields: [
    { name: 'name', label: 'Name', req: 1, ph: 'Public IPv4' }, { name: 'cidr', label: 'Subnet (CIDR)', req: 1, ph: '203.0.113.0/24' },
    { name: 'gateway', label: 'Gateway', ph: '203.0.113.1' }, { name: 'range_start', label: 'Pool start (required for public and IPv6 pools)' },
    { name: 'range_end', label: 'Pool end (required for public and IPv6 pools)' },
    { name: 'node_id', label: 'Restrict to node', type: 'select', options: [['', 'Any node'], ...nodes.map(n => [n.id, n.name])] },
    { name: 'bridge', label: 'Bridge override (optional)' }, { name: 'vlan', label: 'VLAN tag (optional)', type: 'number' },
    { name: 'dns', label: 'DNS servers (comma separated)', value: '1.1.1.1' }, { name: 'isolated', label: 'Block direct VM-to-VM traffic on the bridge', type: 'checkbox' }],
    submit: async d => { await api('/subnets', 'POST', d); ui.close(); load.reload(); } });
  return (
    <Page title="IP pools" load={load} actions={<Button label="Add subnet" variant="primary" onClick={add} />}>
      {subnets.filter(s => s.problem).map(s => <Banner key={s.id} status="error" title={`${s.name} is not used: ${s.problem}`} />)}
      <Rows data={subnets} empty="No subnets yet." columns={[
        ['Name', s => <Link href={`#/ippools/${s.id}`} weight="semibold" hasUnderline>{s.name}</Link>], ['CIDR', s => <Text type="code">{s.cidr}</Text>],
        ['Gateway', s => <Text type="code">{s.gateway || '-'}</Text>], ['Range', s => <Text type="code">{s.range_start || 'auto'} - {s.range_end || 'auto'}</Text>],
        ['Node', s => <Text>{s.node_name || 'any'}</Text>], ['Bridge / VLAN', s => <Text>{s.bridge || 'node default'}{s.vlan ? ` / VLAN ${s.vlan}` : ''}</Text>],
        ['Used', s => <Text>{s.used} / {s.total}</Text>],
        ['', s => <Actions><Small label="Delete" variant="destructive" onClick={() => ui.run(async () => {
          if (await ui.confirm('Delete subnet?', s.name, 'Delete')) { await api(`/subnets/${s.id}`, 'DELETE'); load.reload(); }
        })} /></Actions>]]} />
    </Page>
  );
}

function PoolAddresses({ sid }) {
  const ui = useUi();
  const [page, setPage] = useState(0);
  const load = useLoad(async () => {
    const [r, all] = await Promise.all([api(`/subnets/${sid}/ips?page=${page}`), api('/subnets')]);
    return { r, s: all.find(x => String(x.id) === sid) };
  }, [sid, page]);
  const { r, s } = load.data || {};
  const reserve = () => ui.form({ title: 'Reserve IP', button: 'Reserve', fields: [{ name: 'ip', label: 'IP address', req: 1 }, { name: 'note', label: 'Note' }],
    submit: async d => { await api(`/subnets/${sid}/reserve`, 'POST', d); ui.close(); load.reload(); } });
  return (
    <Page title={s ? `${s.name} ${s.cidr}` : 'IP pool'} load={load} actions={<><Button label="Back" href="#/ippools" /><Button label="Reserve IP" variant="primary" onClick={reserve} /></>}>
      {r && <VStack gap={3}>
        <Rows data={r.ips} id="ip" empty="No addresses." columns={[
          ['Address', i => <Text type="code">{i.ip}</Text>], ['Status', i => <Status value={i.status} />],
          ['Used by', i => <Text>{i.status === 'used' ? i.vm_name || 'VM' : i.note || ''}</Text>],
          ['', i => i.status === 'reserved' ? <Actions><Small label="Release" onClick={() => ui.run(async () => { await api(`/ips/${i.ip_id}`, 'DELETE'); load.reload(); })} /></Actions> : null]]} />
        <HStack gap={2} align="center">
          <Text>Page {page + 1} of {r.pages}</Text>
          <Small label="Previous" isDisabled={!page} onClick={() => setPage(page - 1)} />
          <Small label="Next" isDisabled={page + 1 >= r.pages} onClick={() => setPage(page + 1)} />
        </HStack>
      </VStack>}
    </Page>
  );
}
