import { useEffect, useState } from 'react';
import { AppShell } from '@astryxdesign/core/AppShell';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { FormLayout } from '@astryxdesign/core/FormLayout';
import { Heading } from '@astryxdesign/core/Heading';
import { SideNav, SideNavHeading, SideNavItem, SideNavSection } from '@astryxdesign/core/SideNav';
import { VStack } from '@astryxdesign/core/Stack';
import { Text } from '@astryxdesign/core/Text';
import { Theme } from '@astryxdesign/core/theme';
import { useMediaQuery } from '@astryxdesign/core/hooks';
import { vmcoreTheme } from './theme/vmcore.js';
import { TextInput } from '@astryxdesign/core/TextInput';
import { api, setSignedIn } from './api';
import { UiProvider, useUi } from './kit';
import { Audit, Account, Email } from './pages/system';
import { Dashboard } from './pages/dashboard';
import { Images, Nodes } from './pages/nodes';
import { IpPools, Plans, Users } from './pages/admin';
import { ServerDetail, ServerList } from './pages/servers';

const ADMIN = [['Overview', [['dashboard', 'Dashboard']]], ['Compute', [['vms', 'Virtual machines'], ['images', 'OS templates'], ['nodes', 'Nodes']]],
  ['Network', [['ippools', 'IP pools']]], ['Customers', [['users', 'Users'], ['plans', 'Plans']]],
  ['System', [['email', 'Email'], ['audit', 'Audit log'], ['account', 'Account']]]];
const CUSTOMER = [['Menu', [['vms', 'My servers'], ['account', 'Account']]]];
const ADMIN_PAGES = { dashboard: Dashboard, images: Images, nodes: Nodes, ippools: IpPools, users: Users, plans: Plans, email: Email, audit: Audit };

const useRoute = () => {
  const [hash, setHash] = useState(location.hash);
  useEffect(() => {
    const on = () => setHash(location.hash);
    window.addEventListener('hashchange', on);
    return () => window.removeEventListener('hashchange', on);
  }, []);
  return hash.slice(2).split('/');
};

export function App() {
  return <UiProvider><Root /></UiProvider>;
}

function Root() {
  const [me, setMe] = useState(undefined);
  useEffect(() => { api('/me').then(setMe, () => setMe(null)); }, []);
  useEffect(() => setSignedIn(!!me), [me]);
  if (me === undefined) return null;
  return me ? <Shell me={me} /> : <Login onLogin={setMe} />;
}

function Login({ onLogin }) {
  const ui = useUi();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const submit = async e => {
    e.preventDefault();
    setBusy(true);
    try { onLogin(await api('/login', 'POST', { email, password })); } catch (err) { ui.fail(err); setBusy(false); }
  };
  return (
    <VStack align="center" justify="center" minHeight="100dvh" padding={4}>
      <Card width="100%" maxWidth={380} padding={6}>
        <form onSubmit={submit}>
          <VStack gap={4}>
            <VStack gap={1}><Heading level={1}>VMCore</Heading><Text color="secondary">Sign in to manage your servers.</Text></VStack>
            <FormLayout>
              <TextInput label="Email" type="email" htmlName="email" value={email} onChange={setEmail} autoComplete="username" isRequired hasAutoFocus />
              <TextInput label="Password" type="password" htmlName="password" value={password} onChange={setPassword} autoComplete="current-password" isRequired />
            </FormLayout>
            <Button label="Sign in" type="submit" variant="primary" isLoading={busy} width="100%" />
          </VStack>
        </form>
      </Card>
    </VStack>
  );
}

function Shell({ me }) {
  // the dark sidebar is for wide screens; on a phone it would only half-cover the top bar
  const narrow = useMediaQuery('(max-width: 768px)');
  const ui = useUi();
  const admin = me.role === 'admin';
  const groups = admin ? ADMIN : CUSTOMER;
  const [first, arg] = useRoute();
  const page = first || groups[0][1][0][0];
  const [update, setUpdate] = useState(null);
  useEffect(() => { if (admin) api('/update').then(setUpdate, () => {}); }, [admin, page]);
  const label = groups.flatMap(g => g[1]).find(p => p[0] === page)?.[1];
  useEffect(() => { document.title = label ? `${label} - VMCore` : 'VMCore'; }, [label]);
  const Admin = admin ? ADMIN_PAGES[page] : null;
  const signOut = () => ui.run(async () => { await api('/logout', 'POST'); location.reload(); });
  return (
    <AppShell contentPadding={6} height="auto" variant="section" sideNav={
      <Theme theme={vmcoreTheme} mode={narrow ? 'system' : 'dark'}>
      <SideNav header={<SideNavHeading heading="VMCore" subheading={me.email} />}
        footer={
          <VStack gap={1}>
            {(update?.available || update?.updating) && <SideNavItem label={update.updating ? 'Updating...' : 'Update available'} href="#/dashboard" />}
            <SideNavItem label="Sign out" onClick={signOut} />
          </VStack>
        }>
        {groups.map(([group, pages]) => (
          <SideNavSection key={group} title={group} isHeaderHidden={pages.length === 1 && group !== 'Network'}>
            {pages.map(([id, name]) => <SideNavItem key={id} label={name} href={`#/${id}`} isSelected={page === id} />)}
          </SideNavSection>
        ))}
      </SideNav>
      </Theme>
    }>
      {Admin ? <Admin key={`${page}/${arg}`} arg={arg} me={me} />
        : page === 'account' ? <Account me={me} />
        : arg ? <ServerDetail key={arg} id={arg} me={me} />
        : <ServerList me={me} />}
    </AppShell>
  );
}
