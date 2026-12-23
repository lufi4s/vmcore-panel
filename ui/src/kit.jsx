import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { AlertDialog } from '@astryxdesign/core/AlertDialog';
import { Banner } from '@astryxdesign/core/Banner';
import { Button } from '@astryxdesign/core/Button';
import { Card } from '@astryxdesign/core/Card';
import { Divider } from '@astryxdesign/core/Divider';
import { MoreMenu } from '@astryxdesign/core/MoreMenu';
import { CheckboxInput } from '@astryxdesign/core/CheckboxInput';
import { Dialog, DialogHeader } from '@astryxdesign/core/Dialog';
import { EmptyState } from '@astryxdesign/core/EmptyState';
import { FormLayout } from '@astryxdesign/core/FormLayout';
import { Heading } from '@astryxdesign/core/Heading';
import { Icon } from '@astryxdesign/core/Icon';
import { Selector } from '@astryxdesign/core/Selector';
import { MetadataList, MetadataListItem } from '@astryxdesign/core/MetadataList';
import { HStack, StackItem, VStack } from '@astryxdesign/core/Stack';
import { StatusDot } from '@astryxdesign/core/StatusDot';
import { Table, pixel, proportional } from '@astryxdesign/core/Table';
import { Text } from '@astryxdesign/core/Text';
import { TextArea } from '@astryxdesign/core/TextArea';
import { TextInput } from '@astryxdesign/core/TextInput';
import { useToast } from '@astryxdesign/core/Toast';
import { cap } from './api';

const Ui = createContext(null);
export const useUi = () => useContext(Ui);

/* One place for toasts, forms, confirmations and one-time secrets. */
export function UiProvider({ children }) {
  const showToast = useToast();
  const [dialog, setDialog] = useState(null);
  const [question, setQuestion] = useState(null);
  const toast = useCallback((body, type = 'info') => showToast({ body, type }), [showToast]);
  const fail = useCallback(e => toast(e.message, 'error'), [toast]);
  const close = useCallback(() => setDialog(null), []);
  const ui = useRef({});
  Object.assign(ui.current, {
    toast, fail, close,
    run: fn => Promise.resolve().then(fn).catch(fail),
    form: spec => setDialog({ kind: 'form', key: Date.now(), ...spec }),
    secret: (title, lines, note = 'This is shown only once. Copy it now.') => setDialog({ kind: 'secret', key: Date.now(), title, lines, note }),
    confirm: (title, description, actionLabel = 'Continue', actionVariant = 'destructive') =>
      new Promise(resolve => setQuestion({ title, description, actionLabel, actionVariant, resolve })),
  });
  const answer = v => { question?.resolve(v); setQuestion(null); };
  useEffect(() => { window.addEventListener('hashchange', close); return () => window.removeEventListener('hashchange', close); }, [close]);
  return (
    <Ui.Provider value={ui.current}>
      {children}
      {dialog?.kind === 'form' && <FormDialog {...dialog} />}
      {dialog?.kind === 'secret' && <SecretDialog {...dialog} />}
      {question && <AlertDialog isOpen onOpenChange={o => o || answer(false)} title={question.title} description={question.description}
        actionLabel={question.actionLabel} actionVariant={question.actionVariant} onAction={() => answer(true)} />}
    </Ui.Provider>
  );
}

/* fields: {name, label, type: text|password|email|number|select|textarea|checkbox, value, options, req, ph} */
function FormDialog({ title, fields, submit, button = 'Save' }) {
  const ui = useUi();
  const [values, setValues] = useState(() => Object.fromEntries(fields.map(f =>
    [f.name, f.type === 'checkbox' ? !!f.value : String(f.value ?? (f.type === 'select' ? f.options?.[0]?.[0] ?? '' : ''))])));
  const [busy, setBusy] = useState(false);
  const onSubmit = async e => {
    e.preventDefault();
    if (busy) return;                                     // a slow request must not be sent twice
    setBusy(true);
    try { await submit(values); } catch (err) { ui.fail(err); } finally { setBusy(false); }
  };
  return (
    <Dialog isOpen onOpenChange={o => o || ui.close()} purpose="form" width={520}>
      <VStack gap={4}>
        <DialogHeader title={title} onOpenChange={ui.close} />
        <form onSubmit={onSubmit}>
          <VStack gap={4}>
            <FormLayout>
              {fields.map((f, i) => <Field key={f.name} f={f} first={i === 0} value={values[f.name]}
                onChange={v => setValues(s => ({ ...s, [f.name]: v }))} />)}
            </FormLayout>
            <HStack gap={2} justify="end">
              <Button label="Cancel" onClick={ui.close} />
              <Button label={button} type="submit" variant="primary" isLoading={busy} />
            </HStack>
          </VStack>
        </form>
      </VStack>
    </Dialog>
  );
}

function Field({ f, value, onChange, first }) {
  const common = { label: f.label, value, onChange, htmlName: f.name, isRequired: !!f.req };
  if (f.type === 'checkbox') return <CheckboxInput label={f.label} value={value} onChange={onChange} htmlName={f.name} />;
  if (f.type === 'select') return <Selector {...common} options={f.options.map(o => ({ value: String(o[0]), label: String(o[1]) }))} />;
  if (f.type === 'textarea') return <TextArea {...common} rows={3} />;
  return <TextInput {...common} type={f.type === 'number' ? 'text' : f.type || 'text'} inputMode={f.type === 'number' ? 'decimal' : undefined}
    placeholder={f.ph} autoComplete="off" hasAutoFocus={first} />;
}

function SecretDialog({ title, lines, note }) {
  const ui = useUi();
  return (
    <Dialog isOpen onOpenChange={o => o || ui.close()} purpose="required" width={520}>
      <VStack gap={4}>
        <DialogHeader title={title} />
        <Card variant="muted">
          <VStack gap={1}>{lines.map(l => <Text key={l} type="code" wordBreak="break-all">{l}</Text>)}</VStack>
        </Card>
        {note && <Text color="secondary">{note}</Text>}
        <HStack gap={2} justify="end">
          <Button label="Copy" onClick={() => ui.run(async () => { await navigator.clipboard.writeText(lines.join('\n')); ui.toast('Copied'); })} />
          <Button label="Done" variant="primary" onClick={ui.close} />
        </HStack>
      </VStack>
    </Dialog>
  );
}

/* Loads data, reloads every `every(data)` milliseconds while that returns a number. */
export function useLoad(load, deps = [], every) {
  const [state, setState] = useState({ data: undefined, error: null, tick: 0 });
  const [tick, setTick] = useState(0);
  const loader = useRef(load);
  loader.current = load;
  useEffect(() => { setState({ data: undefined, error: null, tick: 0 }); }, deps);   // eslint-disable-line
  useEffect(() => {
    let live = true;
    loader.current().then(data => live && setState({ data, error: null, tick }), error => live && setState(s => ({ ...s, error })));
    return () => { live = false; };
  }, [...deps, tick]);                                                               // eslint-disable-line
  const reload = useCallback(() => setTick(t => t + 1), []);
  const delay = state.data !== undefined && every ? every(state.data) : 0;
  useEffect(() => {
    if (!delay) return undefined;
    const t = setTimeout(reload, delay);
    return () => clearTimeout(t);
  }, [delay, state, reload]);
  return { data: state.data, error: state.error, reload };
}

/* The white panel with the page title, its counts and its actions. A list lives inside it;
   a "bare" page puts its own panels underneath. */
export function Page({ title, icon, actions, status, summary, load, bare, children }) {
  const ready = !load || load.data !== undefined;
  const waiting = load && load.data === undefined && !load.error;
  return (
    <VStack gap={4}>
      {load?.error && <Banner status="error" title={load.error.message} />}
      <Card padding={4}>
        <VStack gap={4}>
          <HStack justify="between" align="center" gap={3} wrap="wrap">
            <HStack gap={4} align="center" wrap="wrap">
              <HStack gap={2} align="center">{icon && <Icon icon={icon} color="accent" size="lg" />}<Heading level={1}>{title}</Heading></HStack>
              {status}
            </HStack>
            <HStack gap={2} wrap="wrap">{actions}</HStack>
          </HStack>
          {ready && summary}
          {!bare && ready && children}
          {waiting && <Text color="secondary">Loading...</Text>}
        </VStack>
      </Card>
      {bare && ready && children}
    </VStack>
  );
}

export function Panel({ title, actions, children }) {
  return (
    <Card padding={4}>
      <VStack gap={3}>
        <HStack justify="between" align="end" gap={2} wrap="wrap">
          <Heading level={3}>{title}</Heading>
          <HStack gap={2} wrap="wrap">{actions}</HStack>
        </HStack>
        <Divider />
        {children}
      </VStack>
    </Card>
  );
}

/* Narrowest a column may get. Its share of the width equals this floor, so the table only scrolls
   when the floors together really do not fit. */
const FLOOR = { Status: 120, Name: 130, Server: 180, Email: 200, Owner: 200, 'IP address': 140, Source: 140, Detail: 180, 'Time (UTC)': 160, Agent: 190, Range: 200, '': 64 };

/* columns: [header, render(row), minimum width?]. A table while its columns fit; where they do not (a phone,
   a half-width panel) each row becomes a labelled block, so nothing is ever scrolled sideways or cut off. */
export function Rows({ data, columns, empty, id = 'id' }) {
  const box = useRef(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const measure = () => setWidth(box.current.clientWidth);
    measure();
    const seen = new ResizeObserver(measure);
    seen.observe(box.current);
    return () => seen.disconnect();
  }, []);
  const floor = ([header, , min]) => min || FLOOR[header] || 90;
  const stacked = width > 0 && width < columns.reduce((sum, c) => sum + floor(c), 0);
  const [first, ...rest] = columns;
  const fields = rest.filter(([header]) => header);
  const actions = rest.find(([header]) => !header);
  return (
    <VStack ref={box} width="100%">
      {!stacked && <Table data={data} hasHover idKey={id} emptyState={<EmptyState title={empty} isCompact />}
        columns={columns.map((c, i) => ({ key: c[0] || `c${i}`, header: c[0], renderCell: c[1],
          // the action column is fixed; the others share what is left
          width: c[0] ? proportional(floor(c), { minWidth: floor(c) }) : pixel(floor(c)) }))} />}
      {stacked && !data.length && <EmptyState title={empty} isCompact />}
      {stacked && data.map((row, i) => (
        <VStack key={row[id] ?? i} gap={3} paddingBlock={3}>
          {i > 0 && <Divider />}
          <HStack justify="between" align="center" gap={2} wrap="wrap">
            <StackItem size="fill">{first[1](row)}</StackItem>
            {actions?.[1](row)}
          </HStack>
          <MetadataList label={{ position: 'start', width: 112 }}>
            {fields.map(([header, render]) => <MetadataListItem key={header} label={header}>{render(row)}</MetadataListItem>)}
          </MetadataList>
        </VStack>
      ))}
    </VStack>
  );
}

const TONE = { active: 'success', running: 'success', online: 'success', enabled: 'success', free: 'success',
  creating: 'warning', reinstalling: 'warning', rebooting: 'warning', booting: 'warning', deleting: 'warning', busy: 'warning', reserved: 'warning', stalled: 'warning',
  error: 'error', failed: 'error', unreachable: 'error', missing: 'error', suspended: 'error', offline: 'error' };
export function Status({ value, label }) {
  const text = label ?? cap(value);
  return (
    <HStack gap={1.5} align="center">
      <StatusDot variant={TONE[value] || 'neutral'} label={text} />
      <Text>{text}</Text>
    </HStack>
  );
}

/* The rounded "• RUNNING" mark. */
export const Pill = ({ value, label }) => (
  <Card variant="muted" padding={1.5}>
    <HStack gap={2} align="center" paddingInline={1}>
      <StatusDot variant={TONE[value] || 'neutral'} label={label} />
      <Text type="supporting" weight="bold">{label.toUpperCase()}</Text>
    </HStack>
  </Card>
);

export const Small = ({ label, onClick, variant, isDisabled }) =>
  <Button size="sm" label={label} onClick={onClick} variant={variant} isDisabled={isDisabled} />;
export const Actions = ({ children }) => <HStack gap={2} justify="end">{children}</HStack>;
/* Row actions live in one menu: [label, onClick, 'destructive'?] */
export const RowMenu = ({ items }) => <Actions><MoreMenu size="sm" alignment="end"
  items={items.filter(Boolean).map(([label, onClick, variant]) => ({ label, onClick, variant }))} /></Actions>;
