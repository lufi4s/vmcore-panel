import { Button } from '@astryxdesign/core/Button';
import { VStack } from '@astryxdesign/core/Stack';
import { Text } from '@astryxdesign/core/Text';
import { api } from '../api';
import { Actions, Page, Panel, Rows, Small, useLoad, useUi } from '../kit';

export function Email() {
  const ui = useUi();
  const load = useLoad(() => api('/settings/email'));
  const c = load.data;
  const settings = () => ui.form({ title: 'SMTP settings', fields: [
    { name: 'host', label: 'SMTP server', value: c.host || 'smtp.gmail.com', req: 1 }, { name: 'port', label: 'Port (587 or 465)', type: 'number', value: c.port || 587 },
    { name: 'user', label: 'Email address', type: 'email', value: c.user, req: 1 },
    { name: 'password', label: c.configured ? 'Password (blank = keep)' : 'App password', type: 'password' }],
    submit: async d => { await api('/settings/email', 'PUT', d); ui.close(); load.reload(); } });
  const test = () => ui.form({ title: 'Send test email', button: 'Send', fields: [{ name: 'to', label: 'Send to', type: 'email', value: c.user, req: 1 }],
    submit: async d => { await api('/settings/email/test', 'POST', d); ui.close(); ui.toast('Test email sent'); } });
  return (
    <Page title="Email" load={load} actions={c && <>{c.configured && <Button label="Send test email" onClick={test} />}<Button label="SMTP settings" variant="primary" onClick={settings} /></>}>
      {c && <Panel title="Outgoing mail">
        <Text>{c.configured ? `Sending through ${c.host}:${c.port} as ${c.user}.` : 'Email is not set up yet.'}</Text>
        <Text color="secondary">Customers get an email when a new server is ready. Passwords are never emailed. For Gmail use an app password, not the account password.</Text>
      </Panel>}
    </Page>
  );
}

export function Audit() {
  const load = useLoad(() => api('/audit'));
  const rows = (load.data || []).map((r, i) => ({ ...r, row: i }));
  return (
    <Page title="Audit log" load={load}>
      <Rows data={rows} id="row" empty="Empty." columns={[['Time (UTC)', 'ts'], ['Actor', 'actor'], ['From', 'ip'], ['Action', 'action'], ['Target', 'target'], ['Detail', 'detail']]
        .map(([header, key]) => [header, r => <Text wordBreak="break-word">{String(r[key] ?? '')}</Text>])} />
    </Page>
  );
}

export function Account({ me }) {
  const ui = useUi();
  const load = useLoad(() => api('/tokens'));
  const password = () => ui.form({ title: 'Change password', fields: [{ name: 'current', label: 'Current password', type: 'password', req: 1 },
    { name: 'new', label: 'New password (min 10)', type: 'password', req: 1 }],
    submit: async d => { await api('/me/password', 'POST', d); ui.close(); ui.toast('Password changed'); } });
  const create = () => ui.form({ title: 'Create API token', button: 'Create', fields: [{ name: 'name', label: 'Name', value: 'api' }],
    submit: async d => { const r = await api('/tokens', 'POST', d); ui.secret('API token', [r.token]); load.reload(); } });
  return (
    <Page title="Account">
      <Panel title="Profile" actions={<Button size="sm" label="Change password" onClick={password} />}>
        <VStack gap={1}><Text weight="semibold">{me.name}</Text><Text color="secondary">{me.email}</Text></VStack>
      </Panel>
      <Panel title="API tokens" actions={<Button size="sm" label="Create token" onClick={create} />}>
        <Rows data={load.data || []} empty="No API tokens." columns={[
          ['Name', t => <Text>{t.name}</Text>], ['Created', t => <Text>{t.created}</Text>], ['Last used', t => <Text>{t.last_used || 'never'}</Text>],
          ['', t => <Actions><Small label="Revoke" variant="destructive" onClick={() => ui.run(async () => {
            if (await ui.confirm('Revoke token?', t.name, 'Revoke')) { await api(`/tokens/${t.id}`, 'DELETE'); load.reload(); }
          })} /></Actions>]]} />
        <Text color="secondary">Send a token as <Text type="code">{'Authorization: Bearer <token>'}</Text>. See docs/API.md.</Text>
      </Panel>
    </Page>
  );
}
