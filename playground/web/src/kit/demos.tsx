// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// /kit component demos. Each renders once per theme, so ids come from useId (via the components).
import { useState, type ReactNode } from 'react';
import {
  AlertDialog, Breadcrumb, Button, Callout, Card, CheckboxRow, Chip, CodeBlock, Combobox, CopyButton, DataTable, Dialog,
  Disclosure, DropZone, EmptyState, ErrorView, Field, Grid, Icon, ICON_NAMES, IconButton, Inline, InlineStatus, KeyValue,
  LinkButton, ListRow, LiveLog, Menu, NativeSelect, OptionButton, Popover, RadioGroup, SearchInput, SecretInput, Segmented, Select,
  Spinner, Stack, StatusDot, StatusIcon, StatusLine, Stepper, Switch, SwitchChip, TabPanel, Tabs, Text, TextArea, TextInput,
  TextLink, Tile, ZoomControls, type NwError, type RunStatus, type Status,
} from '../ui';
import { StepCard, type StepCardProps } from '../canvas/StepCard';
import css from './kit.module.css';

export type Theme = 'light' | 'dark';
export interface DemoProps { theme: Theme }

const noop = () => {};

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className={css.row}>
      <span className={css.rowLabel}>{label}</span>
      {children}
    </div>
  );
}

/* --------------------------------- Actions --------------------------------- */

export function ButtonDemo() {
  return (
    <>
      <Row label="variant · md">
        <Inline gap={3}>
          <Button variant="primary">Run action</Button>
          <Button variant="outline">Save</Button>
          <Button variant="text">Cancel</Button>
          <Button variant="danger" icon="trash">Delete</Button>
        </Inline>
      </Row>
      <Row label="size=sm · icons">
        <Inline gap={3}>
          <Button variant="primary" size="sm" icon="play">Run</Button>
          <Button size="sm" icon="plus">Add step</Button>
          <Button size="sm" iconRight="arrow-right">Next</Button>
          <Button variant="text" size="sm" icon="rotate-ccw">Retry</Button>
        </Inline>
      </Row>
      <Row label="loading · disabled">
        <Inline gap={3}>
          <Button variant="primary" loading>Running</Button>
          <Button loading>Saving</Button>
          <Button variant="primary" disabled>Run action</Button>
          <Button disabled>Save</Button>
        </Inline>
      </Row>
      <Row label="variant=quiet · iconTone">
        <Inline gap={3}>
          <Button variant="quiet" size="sm" icon="alert-triangle" iconTone="run">1 step needs a config</Button>
          <Button variant="quiet" size="sm" icon="ban" iconTone="fail">Run failed at step 5</Button>
          <Button variant="quiet" size="sm" iconRight="external-link">Open run view</Button>
        </Inline>
      </Row>
      <Row label="variant=select">
        <Button variant="select" full iconRight="chevron-down"><span>Post message</span><Text role="code" tone="muted" as="span">post_message</Text></Button>
      </Row>
      <Row label="full">
        <Button variant="primary" full icon="sparkles">Build with AI</Button>
      </Row>
    </>
  );
}

export function LinkDemo() {
  return (
    <>
      <Row label="LinkButton">
        <Inline gap={3}>
          <LinkButton to="/connectors" variant="primary" icon="plug">Connectors</LinkButton>
          <LinkButton to="/circuits" iconRight="arrow-right">Circuits</LinkButton>
          <LinkButton to="/kit" variant="text" size="sm">Kit</LinkButton>
        </Inline>
      </Row>
      <Row label="TextLink">
        <Inline gap={4}>
          <TextLink to="/tenants">Manage tenants</TextLink>
          <TextLink to="/chat" tone="muted">Open chat</TextLink>
          <TextLink href="https://github.com/" external>GitHub</TextLink>
          <TextLink to="/circuits" tone="title">Active patient summary</TextLink>
        </Inline>
      </Row>
    </>
  );
}

export function IconButtonDemo() {
  const [pressed, setPressed] = useState(true);
  return (
    <>
      <Row label="variant · md">
        <Inline gap={3}>
          <IconButton icon="settings" label="Settings" />
          <IconButton icon="moon" label="Switch theme" variant="outline" />
          <IconButton icon="send" label="Send" variant="solid" />
          <IconButton icon="braces" glyph="{ }" label="Bind a value" variant="outline" />
        </Inline>
      </Row>
      <Row label="size=sm · pressed · disabled">
        <Inline gap={3}>
          <IconButton icon="more-horizontal" label="More" size="sm" variant="outline" />
          <IconButton icon="filter" label="Errors only" size="sm" variant="outline" pressed={pressed} onClick={() => setPressed((p) => !p)} />
          <IconButton icon="trash" label="Delete (disabled)" size="sm" variant="outline" disabled />
        </Inline>
      </Row>
    </>
  );
}

/* --------------------------------- Inputs ---------------------------------- */

export function InputDemo() {
  const [url, setUrl] = useState('https://fhir.epic.com/api/FHIR/R4');
  const [q, setQ] = useState('');
  const [notes, setNotes] = useState('Pulls the patient, then posts a summary to #care-team.');
  const [secret, setSecret] = useState('xoxb-not-a-real-token');
  return (
    <>
      <Field label="Base URL" hint="Where requests go. No trailing slash.">
        <TextInput mono value={url} onChange={(e) => setUrl(e.target.value)} />
      </Field>
      <Field label="Display name" optional>
        <TextInput placeholder="Epic sandbox" />
      </Field>
      <Field label="Client id" required error="Required: the connector cannot authenticate without it.">
        <TextInput mono defaultValue="" />
      </Field>
      <Field label="Bot token" hint="Stored as a secret, never shown again." suffix={<TextLink href="#kit-components">Where do I find it?</TextLink>}>
        <SecretInput value={secret} onChange={(e) => setSecret(e.target.value)} />
      </Field>
      <Row label="size=sm · disabled">
        <Inline gap={3}>
          <TextInput size="sm" aria-label="Compact input" placeholder="Compact" />
          <TextInput aria-label="Disabled input" value="Read only" disabled readOnly />
        </Inline>
      </Row>
      <Row label="SearchInput">
        <SearchInput label="Search connectors" placeholder="Search connectors" value={q} onChange={setQ} />
      </Row>
      <Field label="Notes">
        <TextArea value={notes} onChange={(e) => setNotes(e.target.value)} autoGrow />
      </Field>
      <Field label="Payload" hint="mono, invalid">
        <TextArea mono invalid defaultValue={'{ "channel": '} rows={2} />
      </Field>
    </>
  );
}

export function NativeSelectDemo() {
  const [sort, setSort] = useState('name');
  const [run, setRun] = useState('3');
  const opts = [{ value: 'name', label: 'Name' }, { value: 'recent', label: 'Recently used' }];
  return (
    <Inline gap={4}>
      <NativeSelect label="Sort" value={sort} onChange={setSort} options={opts} />
      <NativeSelect label="Run" hideLabel mono size="sm" value={run} onChange={setRun} options={[
        { value: '3', label: 'Run #3 · failed · just now' }, { value: '2', label: 'Run #2 · ok · 4 min ago' },
      ]} />
      <NativeSelect label="Disabled" value="name" onChange={noop} options={opts} disabled />
    </Inline>
  );
}

/* --------------------------------- Toggles --------------------------------- */

export function ToggleDemo() {
  const [on, setOn] = useState(true);
  const [off, setOff] = useState(false);
  const [chip, setChip] = useState(true);
  const [wheels, setWheels] = useState(true);
  const [docker, setDocker] = useState(false);
  return (
    <>
      <Row label="Switch">
        <Inline gap={5}>
          <Switch label="Enabled" checked={on} onChange={setOn} stateLabels={['On', 'Off']} />
          <Switch label="Verbose logs" checked={off} onChange={setOff} />
          <Switch label="Hidden label" hideLabel checked={on} onChange={setOn} />
          <Switch label="Locked" checked disabled onChange={noop} />
        </Inline>
      </Row>
      <Row label="SwitchChip">
        <Inline gap={3}>
          <SwitchChip label="Set up only" checked={chip} onChange={setChip} />
          <SwitchChip label="Errors only" checked={!chip} onChange={(v) => setChip(!v)} />
          <SwitchChip label="Disabled" checked={false} disabled onChange={noop} />
        </Inline>
      </Row>
      <Row label="CheckboxRow">
        <Stack gap={3}>
          <CheckboxRow title="Python wheels" description="Needs Docker on the server" checked={wheels} onChange={setWheels} />
          <CheckboxRow title="Docker image" checked={docker} onChange={setDocker} />
          <CheckboxRow title="SBOM" description="Not available on this server" checked={false} disabled onChange={noop} />
        </Stack>
      </Row>
    </>
  );
}

export function ChoiceDemo() {
  const [model, setModel] = useState('sonnet');
  const [filter, setFilter] = useState('all');
  const [size, setSize] = useState('read');
  return (
    <>
      <RadioGroup label="Model" value={model} onChange={setModel} options={[
        { value: 'sonnet', label: 'Balanced', description: 'Good default for building connectors' },
        { value: 'opus', label: 'Thorough', description: 'Slower, better on large specs' },
        { value: 'haiku', label: 'Unavailable', description: 'Not configured on this server', disabled: true },
      ]} />
      <Row label="Segmented · md / sm">
        <Stack gap={3} align="start">
          <Segmented label="Category" value={filter} onChange={setFilter} options={[
            { value: 'all', label: 'All' }, { value: 'health', label: 'Healthcare' }, { value: 'msg', label: 'Messaging' },
          ]} />
          <Segmented label="Actions to serve" size="sm" value={size} onChange={setSize} options={[
            { value: 'read', label: 'Read only' }, { value: 'all', label: 'All actions' }, { value: 'none', label: 'None', disabled: true },
          ]} />
        </Stack>
      </Row>
    </>
  );
}

export function TabsDemo() {
  const [tab, setTab] = useState('overview');
  return (
    <Tabs
      label="Connector sections"
      value={tab}
      onValueChange={setTab}
      items={[
        { value: 'overview', label: 'Overview' },
        { value: 'actions', label: 'Actions', badge: 42 },
        { value: 'configs', label: 'Configs', badge: 2 },
        { value: 'logs', label: 'Logs', disabled: true },
      ]}
      end={<StatusLine status="fail">Last run · failed at step 5</StatusLine>}
    >
      <TabPanel value="overview"><Text role="small" tone="fg2">Overview panel.</Text></TabPanel>
      <TabPanel value="actions"><Text role="small" tone="fg2">42 actions.</Text></TabPanel>
      <TabPanel value="configs"><Text role="small" tone="fg2">sandbox, production.</Text></TabPanel>
    </Tabs>
  );
}

/* --------------------------------- Status ---------------------------------- */

const STATUSES: Status[] = ['ok', 'fail', 'run', 'skip', 'idle'];
const RUN_STATUSES: RunStatus[] = ['ok', 'failed', 'skipped', 'running', 'not_run', 'waiting', 'cancelled'];

export function StatusDemo() {
  return (
    <>
      <Row label="StatusDot · mono">
        <Inline gap={4}>
          {STATUSES.map((s) => <Inline key={s} gap={1}><StatusDot status={s} /><Text role="small" as="span">{s}</Text></Inline>)}
          <Inline gap={1}><StatusDot status="warn" /><Text role="small" as="span">warn</Text></Inline>
          <Inline gap={1}><StatusDot status="ok" mono /><Text role="small" as="span">mono</Text></Inline>
          <StatusDot status="fail" label="Failed (labelled dot)" />
        </Inline>
      </Row>
      <Row label="StatusIcon · 16 / 20">
        <Inline gap={4}>
          {RUN_STATUSES.map((s) => <Inline key={s} gap={1}><StatusIcon status={s} decorative /><Text role="small" as="span">{s.replace('_', ' ')}</Text></Inline>)}
        </Inline>
        <Inline gap={3}>{RUN_STATUSES.map((s) => <StatusIcon key={s} status={s} size={20} />)}</Inline>
      </Row>
      <Row label="StatusLine · Spinner">
        <Inline gap={5}>
          <StatusLine status="ok">Agent online · MCP via ToolHive</StatusLine>
          <StatusLine status="ok" mono>Saved automatically</StatusLine>
          <StatusLine status="run">Building wheels</StatusLine>
          <StatusLine status="idle">Not run</StatusLine>
          <Spinner label="Loading connectors" />
          <Spinner size={20} />
        </Inline>
      </Row>
    </>
  );
}

export function ChipDemo() {
  const [n, setN] = useState(0);
  return (
    <>
      <Row label="tone=status">
        <Inline gap={2}>
          <Chip tone="status" status="ok" mono>Ready</Chip>
          <Chip tone="status" status="idle">Not configured</Chip>
          <Chip tone="status" status="ok">ok</Chip>
          <Chip tone="status" status="fail">failed</Chip>
          <Chip tone="status" status="run">running</Chip>
          <Chip tone="status" status="skip">skipped</Chip>
        </Inline>
      </Row>
      <Row label="inverse · code · type · neutral · dashed">
        <Inline gap={2}>
          <Chip tone="inverse">Healthcare</Chip>
          <Chip tone="code">slack.post_message</Chip>
          <Chip tone="type">string</Chip>
          <Chip icon="globe">REST</Chip>
          <Chip tone="dashed" icon="plus" onClick={() => setN((x) => x + 1)} label="Add a docs link">Add a docs link{n ? ` (${n})` : ''}</Chip>
        </Inline>
      </Row>
    </>
  );
}

/* -------------------------------- Surfaces --------------------------------- */

export function CardDemo() {
  return (
    <>
      <Row label="variant · padding">
        <Stack gap={3}>
          <Card>
            <Inline gap={3} wrap={false} align="start">
              <Tile text="E" />
              <Stack gap={1}>
                <Inline justify="between"><Text role="body" as="span" strong>Epic FHIR</Text><Chip tone="status" status="ok" mono>Ready</Chip></Inline>
                <Text role="small" tone="fg2">Standardized patient data exchange for Epic environments.</Text>
              </Stack>
            </Inline>
          </Card>
          <Card variant="interactive" padding="sm"><TextLink to="/connectors">interactive · sm (wraps a link)</TextLink></Card>
          <Card variant="feature" padding="lg"><Text role="small">feature · lg</Text></Card>
          <Card variant="sunken" padding="sm"><Text role="small">sunken · sm</Text></Card>
        </Stack>
      </Row>
      <Row label="Tile · md / sm / lg / icon">
        <Inline gap={3}>
          <Tile text="E" /><Tile text="Sl" /><Tile text="GD" /><Tile icon="globe" /><Tile text="E" size="sm" /><Tile icon="zap" size="sm" /><Tile text="E" size="lg" />
        </Inline>
      </Row>
    </>
  );
}

export function CalloutDemo() {
  return (
    <>
      <Callout kind="ready" title="Ready to run">Credentials saved and the connection test passed.</Callout>
      <Callout kind="error" title="Connection failed" action={<Button size="sm" icon="rotate-ccw">Retry</Button>}>
        The server answered 401. Check the client secret.
      </Callout>
      <Callout kind="warning" title="Config missing">Step 3 has no config selected.</Callout>
      <Callout kind="info" noIcon>Tip: press / to search actions.</Callout>
      <InlineStatus>Saved. Test the connection to make sure it works.</InlineStatus>
      <InlineStatus kind="info">Switched to acme-health.</InlineStatus>
      <InlineStatus kind="error">Could not save.</InlineStatus>
    </>
  );
}

export function EmptyDemo() {
  return (
    <>
      <EmptyState icon="workflow" title="No circuits yet" body="Chain connector actions into a circuit." action={<Button variant="primary" icon="plus" size="sm">New circuit</Button>} />
      <Disclosure summary="Raw response"><CodeBlock code={'{ "ok": true }'} bare /></Disclosure>
      <Disclosure summary="slack.post_message · 120 ms" variant="row" defaultOpen>
        <Text role="small" tone="fg2">Tool call details (open by default).</Text>
      </Disclosure>
      <EmptyState size="lg" title="No configs for acme-health yet" body="A config holds the URL and credentials Slack needs." action={<Button variant="primary">Create first config</Button>} />
      <Disclosure summary="send_email · POST" variant="list">
        <Text role="small" tone="fg2">Action fields and Try it (list variant).</Text>
      </Disclosure>
      <KeyValue items={[{ key: 'Transport', value: 'stdio' }, { key: 'Package', value: 'node-wire-slack', mono: true }]} />
      <KeyValue layout="grid" items={[{ key: 'Status', value: 'failed' }, { key: 'Duration', value: '1.2 s' }, { key: 'Started', value: 'just now' }]} />
    </>
  );
}

/* --------------------------------- Code ------------------------------------ */

const LONG = Array.from({ length: 14 }, (_, i) => `line ${i + 1}: ${'{"k": "v"}'.repeat(2)}`).join('\n');

export function CodeDemo() {
  return (
    <>
      <CodeBlock title="Command" code="nw gen-all specs/slack.yaml --out out/slack" />
      <CodeBlock title="Response" code={LONG} maxLines={4} />
      <CodeBlock title="wrap" wrap code={'a very long line that wraps instead of scrolling '.repeat(4)} copy={false} />
      <CodeBlock bare code="pip install node-wire-slack" />
      <Inline gap={3}><CopyButton text="trace-1234" /><CopyButton text="x" label="Copy id" /></Inline>
    </>
  );
}

export function FeedDemo() {
  const [files, setFiles] = useState([{ name: 'openapi.yaml', size: 48213 }]);
  return (
    <>
      <LiveLog label="Build output" status={<StatusLine status="run">Running</StatusLine>} maxHeight="sm" lines={[
        '$ nw gen-all specs/slack.yaml', '→ parsing spec (214 operations)', '→ generating connector', '', '✓ wrote out/slack',
      ]} />
      <LiveLog label="Empty log" lines={[]} placeholder="Not run yet." maxHeight="sm" />
      <DropZone label="OpenAPI spec" hint="YAML or JSON, up to 10 MB." accept=".yaml,.yml,.json" onFiles={noop} />
      <DropZone label="Attachments" multiple files={files} onFiles={noop} onRemove={(n) => setFiles((f) => f.filter((x) => x.name !== n))} />
    </>
  );
}

/* --------------------------------- Nav ------------------------------------- */

export function NavDemo({ theme }: DemoProps) {
  const [step, setStep] = useState(1);
  const steps = [{ label: 'Spec', done: true }, { label: 'Auth', done: step > 1 }, { label: 'Build' }];
  return (
    <>
      <Breadcrumb label={`Breadcrumb (${theme})`} items={[{ label: 'Connectors', to: '/connectors' }, { label: 'Slack', to: '/connectors' }, { label: 'sandbox' }]} />
      <Row label="Stepper · horizontal (clickable) / vertical">
        <Stepper label={`Build progress (${theme})`} steps={steps} current={step} onStepClick={setStep} />
        <Stepper label={`Setup (${theme})`} orientation="vertical" steps={[{ label: 'Install', done: true }, { label: 'Configure' }, { label: 'Test' }]} current={1} />
      </Row>
      <Row label="ListRow">
        <ListRow to="/connectors" tile={<Tile text="Sl" />} title="Slack" description="Messages, channels, users." meta="42 actions" status={<Chip tone="status" status="ok" mono>Ready</Chip>} />
      </Row>
      <Row label="OptionButton · option (selected / not) / add">
        <Stack gap={2}>
          <OptionButton selected>sandbox</OptionButton>
          <OptionButton>default</OptionButton>
          <OptionButton variant="add" icon="plus">New config</OptionButton>
        </Stack>
      </Row>
    </>
  );
}

interface TenantRow { id: string; name: string; configs: number; enabled: boolean }
const TENANTS: TenantRow[] = [
  { id: 'acme-health', name: 'Acme Health', configs: 3, enabled: true },
  { id: 'globex', name: 'Globex', configs: 1, enabled: true },
  { id: 'initech', name: 'Initech', configs: 0, enabled: false },
];

export function TableDemo() {
  const [picked, setPicked] = useState<string | null>(null);
  const cols = [
    { key: 'name', header: 'Tenant', rowHeader: true, render: (r: TenantRow) => r.name },
    { key: 'id', header: 'Id', width: 'md' as const, render: (r: TenantRow) => <code>{r.id}</code> },
    { key: 'configs', header: 'Configs', align: 'end' as const, width: 'sm' as const, render: (r: TenantRow) => r.configs },
    { key: 'status', header: 'Status', width: 'sm' as const, render: (r: TenantRow) => <Inline gap={1}><StatusDot status={r.enabled ? 'ok' : 'idle'} />{r.enabled ? 'Enabled' : 'Disabled'}</Inline> },
  ];
  return (
    <>
      <Text role="caption">With <code>onRowClick</code>, rows hover like ListRow: a rounded tint past the content edges, with the dividers beside it hidden.</Text>
      <DataTable label="Tenants" columns={cols} rows={TENANTS} rowKey={(r) => r.id} onRowClick={(r) => setPicked(r.id)} muted={(r) => !r.enabled} />
      {picked && <InlineStatus kind="info">Picked {picked}</InlineStatus>}
      <DataTable label="Tenants (compact, empty)" density="sm" columns={cols} rows={[]} rowKey={(r) => r.id} empty="No tenants yet." />
    </>
  );
}

/* ------------------------------- Overlays ---------------------------------- */

const ACTIONS = [
  { value: 'post_message', label: 'Post a message', hint: 'post_message', group: 'Messages' },
  { value: 'update_message', label: 'Update a message', hint: 'update_message', group: 'Messages' },
  { value: 'list_channels', label: 'List channels', hint: 'list_channels', group: 'Channels', description: 'Read only' },
  { value: 'archive', label: 'Archive a channel', hint: 'archive', group: 'Channels', disabled: true },
];

export function SelectDemo() {
  const [action, setAction] = useState('post_message');
  const [tenant, setTenant] = useState('acme-health');
  const [missing, setMissing] = useState('');
  const tenants = [{ value: 'acme-health', label: 'acme-health' }, { value: 'globex', label: 'globex' }];
  return (
    <>
      <Row label="variant=pill (tenant switcher)">
        <Select variant="pill" label="Tenant" icon="users" mono value={tenant} onValueChange={setTenant} items={tenants} />
      </Row>
      <Row label="warn · sm · disabled">
        <Select label="Action (missing)" warn size="sm" value={missing} onValueChange={setMissing} items={ACTIONS} placeholder="Pick an action" />
        <Select label="Operator (disabled)" disabled value="eq" onValueChange={noop} items={[{ value: 'eq', label: 'equals' }]} />
      </Row>
      <Row label="pinned open">
        <Select label="Action" value={action} onValueChange={setAction} items={ACTIONS} pinned />
      </Row>
    </>
  );
}

export function MenuDemo() {
  const [last, setLast] = useState('');
  const items = [
    { heading: 'Actions' },
    { label: 'Edit', icon: 'pencil' as const, onSelect: () => setLast('Edit'), current: true },
    { label: 'Duplicate', icon: 'copy' as const, onSelect: () => setLast('Duplicate') },
    { label: 'Export', icon: 'download' as const, onSelect: noop, disabled: true },
    'separator' as const,
    { label: 'Delete', icon: 'trash' as const, danger: true, onSelect: () => setLast('Delete') },
  ];
  return (
    <>
      <Row label="trigger=button · pinned open">
        <div className={css.stageSm}>
          <Menu label="Recipe" trigger="button" icon="book" align="start" items={items} pinned />
        </div>
      </Row>
      <Row label="trigger=icon (closed, try it)">
        <Inline gap={3}>
          <Menu label="Row actions" items={items} align="start" />
          {last && <Text role="small" tone="fg2">Picked {last}</Text>}
        </Inline>
      </Row>
    </>
  );
}

export function PopoverDemo() {
  return (
    <div className={css.stageSm}>
      <Popover label="Run settings" pinned trigger={<Button size="sm" icon="settings">Run settings</Button>}>
        <Stack gap={3}>
          <Text role="small" strong>Run settings</Text>
          <Text role="small" tone="fg2">Floating panel (Radix Popover), pinned open.</Text>
        </Stack>
      </Popover>
    </div>
  );
}

export function ComboboxDemo() {
  const [picked, setPicked] = useState('');
  const items = [
    { value: 'ctx.trigger.patient_id', label: 'trigger.patient_id', hint: 'string', group: 'Trigger' },
    { value: 'ctx.steps.read_patient.output.name', label: 'read_patient.output.name', hint: 'string', group: 'Steps' },
    { value: 'ctx.steps.read_patient.output.age', label: 'read_patient.output.age', hint: 'number', group: 'Steps' },
    { value: 'ctx.steps.post.output.ts', label: 'post.output.ts', hint: 'not run yet', group: 'Steps', disabled: true },
  ];
  return (
    <div className={css.stage}>
      <Inline gap={3}>
        <Combobox label="Pick a value from context" items={items} onSelect={setPicked} pinned width="md"
          trigger={<Button size="sm" icon="braces">{picked || 'Bind a value'}</Button>} />
      </Inline>
    </div>
  );
}

export function DialogDemo() {
  const [open, setOpen] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [done, setDone] = useState('');
  return (
    <>
      <Row label="open a real one (native dialog, Esc closes)">
        <Inline gap={3}>
          <Button icon="pencil" onClick={() => setOpen(true)}>Rename circuit</Button>
          <Button variant="danger" icon="trash" onClick={() => setConfirm(true)}>Delete tenant</Button>
          {done && <InlineStatus>{done}</InlineStatus>}
        </Inline>
      </Row>
      <Dialog open={open} onClose={() => setOpen(false)} title="Rename circuit" description="Names show in the gallery and run history."
        footer={<><Button variant="text" onClick={() => setOpen(false)}>Cancel</Button><Button variant="primary" onClick={() => { setOpen(false); setDone('Renamed'); }}>Save</Button></>}>
        <Field label="Name"><TextInput defaultValue="Post-visit summary" /></Field>
      </Dialog>
      <AlertDialog open={confirm} onClose={() => setConfirm(false)} title="Delete acme-health?" body="Its configs and secrets are removed. Runs stay."
        confirmLabel="Delete tenant" confirmText="acme-health" onConfirm={() => { setConfirm(false); setDone('Deleted'); }} />
      <Row label="Dialog · pinned (static)">
        <Dialog pinned open={false} onClose={noop} title="Rename circuit" description="Names show in the gallery and run history."
          footer={<><Button variant="text">Cancel</Button><Button variant="primary">Save</Button></>}>
          <Field label="Name"><TextInput defaultValue="Post-visit summary" /></Field>
        </Dialog>
      </Row>
      <Row label="AlertDialog · pinned (static, type-to-confirm)">
        <AlertDialog pinned open={false} onClose={noop} title="Delete acme-health?" body="Its configs and secrets are removed. Runs stay."
          confirmLabel="Delete tenant" confirmText="acme-health" onConfirm={noop} />
      </Row>
    </>
  );
}

export function ZoomDemo() {
  const [zoom, setZoom] = useState(1);
  return (
    <Inline gap={5}>
      <ZoomControls zoom={zoom} onZoomIn={() => setZoom((z) => Math.min(2, z + 0.1))} onZoomOut={() => setZoom((z) => Math.max(0.2, z - 0.1))} onFit={() => setZoom(1)} onTidy={noop} />
      <ZoomControls zoom={0.75} onZoomIn={noop} onZoomOut={noop} onFit={noop} />
    </Inline>
  );
}

export function LayoutDemo() {
  return (
    <>
      <Row label="Stack gap=2"><Stack gap={2}><span className={css.block} /><span className={css.block} /></Stack></Row>
      <Row label="Inline gap=4 justify=between"><Inline gap={4} justify="between"><span className={css.block} /><span className={css.block} /><span className={css.block} /></Inline></Row>
      <Row label="Grid columns=4 / auto min=narrow">
        <Grid columns={4} gap={2}>{[1, 2, 3, 4].map((i) => <span key={i} className={css.block} />)}</Grid>
        <Grid min="narrow" gap={2}>{[1, 2, 3].map((i) => <span key={i} className={css.block} />)}</Grid>
      </Row>
    </>
  );
}

export function TextDemo() {
  return (
    <>
      <Row label="tone">
        <Stack gap={1}>
          <Text role="body">default</Text>
          <Text role="body" tone="fg2">fg2</Text>
          <Text role="body" tone="muted">muted</Text>
          <Text role="small" strong>strong small</Text>
          <Text role="small" truncate>truncate: a very long line that gets an ellipsis when it runs out of room in its container, no wrapping at all</Text>
        </Stack>
      </Row>
    </>
  );
}

export function IconDemo() {
  return (
    <div className={css.icons}>
      {ICON_NAMES.map((n) => <span key={n} className={css.iconCell}><Icon name={n} size={20} />{n}</span>)}
    </div>
  );
}

/* --------------------------- Step cards / errors --------------------------- */

const SLACK = <Tile text="Sl" size="sm" />;
export const STEP_CASES: { label: string; props: StepCardProps }[] = [
  { label: 'ok', props: { kindLabel: 'SLACK', title: 'Post a message', sub: 'config: sandbox', tile: SLACK, status: 'ok', number: 4 } },
  { label: 'failed', props: { kindLabel: 'SLACK', title: 'Post a message', sub: 'error: channel_not_found', tile: SLACK, status: 'failed', number: 5 } },
  { label: 'failed · selected', props: { kindLabel: 'SLACK', title: 'Post a message', sub: 'error: channel_not_found', tile: SLACK, status: 'failed', number: 5, selected: true } },
  { label: 'skipped', props: { kindLabel: 'EPIC FHIR', title: 'Read patient', sub: 'config: sandbox', tile: <Tile text="E" size="sm" />, status: 'skipped', number: 2 } },
  { label: 'running', props: { kindLabel: 'EPIC FHIR', title: 'Read patient', sub: 'config: sandbox', tile: <Tile text="E" size="sm" />, status: 'running', number: 2 } },
  { label: 'not run', props: { kindLabel: 'SLACK', title: 'Post a message', sub: 'config: sandbox', tile: SLACK, status: 'not_run', number: 6 } },
  { label: 'reused', props: { kindLabel: 'TRIGGER', title: 'Manual trigger', tile: <Tile icon="zap" size="sm" />, status: 'reused', number: 1 } },
  { label: 'condition · badge', props: { kindLabel: 'CONDITION', title: 'Has a phone?', sub: 'patient.phone exists', tile: <Tile icon="git-branch" size="sm" />, status: 'ok', badge: 'true', number: 3 } },
  { label: 'config missing (hard warn)', props: { kindLabel: 'SLACK', title: 'Post a message', sub: 'config: not set', tile: SLACK, warn: 'hard', number: 4 } },
  { label: 'inputs missing (hard warn)', props: { kindLabel: 'SLACK', title: 'Post a message', sub: 'inputs: channel missing', tile: SLACK, warn: 'hard', number: 4 } },
  { label: 'type warning', props: { kindLabel: 'SLACK', title: 'Post a message', sub: 'text ← number (age)', tile: SLACK, warn: 'type', number: 4 } },
  { label: 'selected', props: { kindLabel: 'SLACK', title: 'Post a message', sub: 'config: sandbox', tile: SLACK, selected: true, number: 4 } },
];

export function StepCardDemo() {
  return (
    <div className={css.steps}>
      {STEP_CASES.map((c) => (
        <div key={c.label} className={css.stepCell}>
          <span className={css.rowLabel}>{c.label}</span>
          <StepCard {...c.props} />
        </div>
      ))}
    </div>
  );
}

export const SAMPLE_ERROR: NwError = {
  code: 'NOT_FOUND',
  category: 'BUSINESS',
  message: 'Slack says the channel does not exist or the bot is not in it.',
  details: { channel: '#care-team' },
  attempts: 1,
  retried: false,
  trace_id: '7f3c9a12e4b04d1f',
  vendor_code: 'channel_not_found',
};

export function ErrorDemo() {
  return (
    <ErrorView error={SAMPLE_ERROR} maxAttempts={3} durationMs={412} input={{ channel: '#care-team', text: 'Visit summary' }} ctxPath="post" onRetry={noop} />
  );
}
