import { useEffect, useState } from 'react';
import { AppShell } from '@astryxdesign/core/AppShell';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { FormLayout } from '@astryxdesign/core/FormLayout';
import { Heading } from '@astryxdesign/core/Heading';
import { TopNav, TopNavHeading, TopNavItem, TopNavMenu } from '@astryxdesign/core/TopNav';
import { Section } from '@astryxdesign/core/Section';
import { Icon } from '@astryxdesign/core/Icon';
import { ArrowRightStartOnRectangleIcon, CubeIcon, DocumentTextIcon, EnvelopeIcon, MagnifyingGlassIcon, PlusIcon, RectangleStackIcon,
  ServerStackIcon, UserCircleIcon, UsersIcon } from '@heroicons/react/24/outline';
import { HStack, StackItem, VStack } from '@astryxdesign/core/Stack';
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
import { ServerDetail, ServerList, useCreateVm } from './pages/servers';

/* [label, page] is a link in the top bar, [label, [[page, label], ...]] a menu. */
const ADMIN = [['Dashboard', 'dashboard'], ['Virtual machines', 'vms'], ['Compute', [['images', 'OS templates'], ['nodes', 'Nodes']]],
  ['IP pools', 'ippools'], ['Customers', [['users', 'Users'], ['plans', 'Plans']]], ['System', [['email', 'Email'], ['audit', 'Audit log']]]];
const CUSTOMER = [['My servers', 'vms']];
const MENU_ICONS = { images: RectangleStackIcon, nodes: ServerStackIcon, users: UsersIcon, plans: CubeIcon, email: EnvelopeIcon, audit: DocumentTextIcon };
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
    <AppShell contentPadding={0} height="auto" variant="wash">
    <VStack align="center" justify="center" minHeight="100dvh" padding={4}>
      <Card width="100%" maxWidth={380} padding={6}>
        <form onSubmit={submit}>
          <VStack gap={4}>
            <VStack gap={1}><Heading level={1}>VMCore</Heading><Text color="secondary">Sign in to manage your servers</Text></VStack>
            <FormLayout>
              <TextInput label="Email" type="email" htmlName="email" value={email} onChange={setEmail} autoComplete="username" isRequired hasAutoFocus />
              <TextInput label="Password" type="password" htmlName="password" value={password} onChange={setPassword} autoComplete="current-password" isRequired />
            </FormLayout>
            <Button label="Sign in" type="submit" variant="primary" isLoading={busy} width="100%" />
          </VStack>
        </form>
      </Card>
    </VStack>
    </AppShell>
  );
}

function Shell({ me }) {
  const ui = useUi();
  const admin = me.role === 'admin';
  const nav = admin ? ADMIN : CUSTOMER;
  const [first, arg] = useRoute();
  const page = first || (admin ? 'dashboard' : 'vms');
  const [update, setUpdate] = useState(null);
  const [query, setQuery] = useState('');
  const [version, setVersion] = useState(0);
  useEffect(() => { if (admin) api('/update').then(setUpdate, () => {}); }, [admin, page]);
  const names = Object.fromEntries(nav.flatMap(([label, to]) => Array.isArray(to) ? to : [[to, label]]));
  const label = names[page] || (page === 'account' ? 'Account' : '');
  useEffect(() => { document.title = label ? `${label} - VMCore` : 'VMCore'; }, [label]);
  const Admin = admin ? ADMIN_PAGES[page] : null;
  // below 1024px the top bar turns into a drawer, which only carries the main items: the account menu has to be one of them
  const narrow = useMediaQuery('(max-width: 1023px)');
  const create = useCreateVm(me, () => { setVersion(n => n + 1); location.hash = '#/vms'; });
  const search = text => { setQuery(text); if (text && (page !== 'vms' || arg)) location.hash = '#/vms'; };
  const signOut = () => ui.run(async () => { await api('/logout', 'POST'); location.reload(); });
  const go = id => () => { location.hash = `#/${id}`; };
  const account = <TopNavMenu label={narrow ? 'Account' : me.email} items={[{ title: 'Account', icon: <Icon icon={UserCircleIcon} />, onClick: go('account') }, { title: 'Sign out', icon: <Icon icon={ArrowRightStartOnRectangleIcon} />, onClick: signOut }]} />;
  return (
    <AppShell contentPadding={0} height="auto" variant="wash" mobileNav={{ breakpoint: 'lg' }} topNav={
      <Theme theme={vmcoreTheme} mode="dark">
        <TopNav label="Main" style={{ paddingInline: 'max(var(--spacing-4), calc((100% - 1240px) / 2))', '--color-text-accent': 'var(--color-text-primary)' }} heading={<TopNavHeading heading="VMCore" headingHref="#/" logo={<Icon icon={ServerStackIcon} />} />}
          startContent={<>{nav.map(([name, to]) => Array.isArray(to)
            ? <TopNavMenu key={name} label={name} items={to.map(([id, title]) => ({ title, onClick: go(id), icon: <Icon icon={MENU_ICONS[id]} /> }))} />
            : <TopNavItem key={name} label={name} href={`#/${to}`} isSelected={page === to} />)}{narrow && account}</>}
          endContent={narrow ? null : account} />
      </Theme>
    }>
      <Section padding={3}>
        <VStack align="center">
          <HStack gap={3} align="center" width="100%" maxWidth={1240} wrap="wrap">
            <Button variant="primary" label={admin ? 'Create VM' : 'New server'} icon={<Icon icon={PlusIcon} />} onClick={create} />
            <StackItem size="fill">
              <TextInput label="Search servers" isLabelHidden type="search" startIcon={MagnifyingGlassIcon} width="100%"
                placeholder="Search servers" value={query} onChange={search} />
            </StackItem>
            {(update?.available || update?.updating) && <Button label={update.updating ? 'Updating' : 'Update available'} href="#/dashboard" />}
          </HStack>
        </VStack>
      </Section>
      <VStack align="center" padding={4}>
        <VStack width="100%" maxWidth={1240} gap={4}>
          {Admin ? <Admin key={`${page}/${arg}`} arg={arg} me={me} />
            : page === 'account' ? <Account me={me} />
            : arg ? <ServerDetail key={arg} id={arg} me={me} />
            : <ServerList me={me} query={query} version={version} />}
        </VStack>
      </VStack>
    </AppShell>
  );
}
