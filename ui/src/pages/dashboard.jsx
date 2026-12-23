import { useEffect } from 'react';
import { Banner } from '@astryxdesign/core/Banner';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { Divider } from '@astryxdesign/core/Divider';
import { Grid } from '@astryxdesign/core/Grid';
import { Heading } from '@astryxdesign/core/Heading';
import { Link } from '@astryxdesign/core/Link';
import { HStack, VStack } from '@astryxdesign/core/Stack';
import { Text } from '@astryxdesign/core/Text';
import { api, bytes } from '../api';
import { Page, Panel, Rows, Status, useLoad, useUi } from '../kit';

/* A heading with a rule under it and a way to the full list. */
const Section = ({ title, children }) => (
  <VStack gap={2}>
    <HStack justify="between" align="end" gap={2}><Heading level={3}>{title}</Heading><Link href="#/vms">View servers</Link></HStack>
    <Divider />
    {children}
  </VStack>
);

export function Dashboard() {
  const ui = useUi();
  const load = useLoad(async () => { const [d, u, vms] = await Promise.all([api('/dashboard'), api('/update'), api('/vms')]); return { d, u, vms }; });
  const { d, u, vms = [] } = load.data || {};
  const pending = vms.filter(v => ['creating', 'reinstalling', 'booting', 'busy', 'deleting'].includes(v.status));
  const broken = vms.filter(v => ['error', 'failed', 'unreachable', 'missing'].includes(v.status));
  useEffect(() => {                                       // the panel restarts while it updates: wait, then reload
    if (!u?.updating) return undefined;
    const t = setInterval(() => api('/update').then(x => x.updating || location.reload(), () => {}), 5000);
    return () => clearInterval(t);
  }, [u?.updating]);
  const short = c => c ? c.slice(0, 7) : 'unknown';
  const update = () => ui.run(async () => {
    if (!await ui.confirm('Update VMCore now?', 'The panel and node agent restart. Running servers stay up.', 'Update', 'primary')) return;
    await api('/update', 'POST'); load.reload();
  });
  return (
    <Page title="Dashboard" bare load={load} summary={d && <Grid columns={{ minWidth: 130, max: 4 }} gap={4}>
      {[['Virtual machines', d.vms, '#/vms'], ['Customers', d.customers, '#/users'], ['IPs in use', d.ips_used, '#/ippools'],
        ['Jobs needing attention', d.stalled_jobs, '#/vms']].map(([label, n, href]) => (
        <VStack key={label}><Link href={href} color="secondary">{label}</Link><Heading level={1} accessibilityLevel={2}>{String(n)}</Heading></VStack>
      ))}
    </Grid>}>
      {d && <>
        <Card padding={4}><Grid columns={{ minWidth: 280, max: 2 }} gap={8}>
          <Section title="Pending actions">
            {!pending.length && <Text color="secondary">Nothing is running right now</Text>}
            {pending.map(v => <HStack key={v.id} justify="between" gap={3}><Link href={`#/vms/${v.id}`} weight="semibold">{v.name}</Link><Status value={v.status} /></HStack>)}
          </Section>
          <Section title="Needs attention">
            {!broken.length && <Text color="secondary">No server has a problem</Text>}
            {broken.map(v => <HStack key={v.id} justify="between" gap={3}>
              <VStack><Link href={`#/vms/${v.id}`} weight="semibold">{v.name}</Link>{v.error && <Text type="supporting">{v.error}</Text>}</VStack>
              <Status value={v.status} /></HStack>)}
          </Section>
        </Grid></Card>
        <Panel title="Nodes">
          <Rows data={d.nodes} id="name" empty="No nodes yet. Add one on the Nodes page." columns={[
            ['Node', n => <Text>{n.name}</Text>],
            ['Status', n => <VStack gap={1}><Status value={n.online ? 'online' : 'offline'} />{n.error && <Text type="supporting">{n.error}</Text>}</VStack>],
            ['CPUs', n => <Text>{n.online ? n.cpus : '-'}</Text>],
            ['Memory', n => <Text>{n.online ? bytes(n.mem_total) : '-'}</Text>],
            ['Disk free', n => <Text>{n.online ? `${bytes(n.disk_free)} of ${bytes(n.disk_total)}` : '-'}</Text>],
            ['KVM', n => <Text>{n.online ? (n.kvm ? 'Yes' : 'No') : '-'}</Text>],
          ]} />
        </Panel>
        <Panel title={`Panel version ${short(u.current)}`} actions={<>
          <Button size="sm" label="Check for updates" isDisabled={u.updating} onClick={() => ui.run(async () => { await api('/update?check=1'); load.reload(); })} />
          <Button size="sm" label="Update now" variant="primary" isDisabled={u.updating || !u.available} onClick={update} />
        </>}>
          <Text color="secondary">{u.updating ? 'Updating now. The panel restarts during the update; this page reloads when it is done.'
            : u.available ? `New version ${short(u.latest.commit)}: ${u.latest.message}`
            : u.error ? u.error : u.current ? 'Up to date.' : 'Installed version is unknown (not installed from git).'}</Text>
          {u.failed && !u.updating && <Banner status="error" title="The last update failed. See /root/vmcore/logs/update.log on the server." />}
        </Panel>
      </>}
    </Page>
  );
}
