/**
 * Dev-only gallery of the design system at `/dev/ui` (not included in production builds).
 * Every primitive with its states, plus the tokens. The spec is docs/design/DESIGN_SYSTEM.md.
 */
import {
  Download,
  Eye,
  FileText,
  FolderOpen,
  MoreHorizontal,
  MousePointer2,
  PenLine,
  Plus,
  Ruler,
  Trash2,
  Upload,
} from 'lucide-react';
import { useState, type ReactNode } from 'react';

import {
  ErrorPanel,
  MetaDot,
  openCommandPalette,
  PageContainer,
  PageHeader,
  SectionHeader,
  useBreadcrumbs,
} from '@/components/layout';
import {
  Badge,
  Button,
  Callout,
  Card,
  CardBody,
  CardFooter,
  CardHeader,
  Checkbox,
  ColorDot,
  ConfirmDialog,
  CountBadge,
  DelayedSpinner,
  Dialog,
  DialogContent,
  DialogTrigger,
  Drawer,
  DrawerContent,
  DrawerTrigger,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  EmptyState,
  Field,
  FileDropzone,
  IconButton,
  Input,
  Kbd,
  NumberInput,
  Popover,
  PopoverContent,
  PopoverTrigger,
  ProgressBar,
  RowActions,
  SegmentedControl,
  Select,
  SelectionBar,
  Skeleton,
  SkeletonText,
  Spinner,
  STATUS_SPECS,
  StatGroup,
  StatTile,
  StatusBadge,
  Switch,
  Table,
  TableContainer,
  TableEmptyRow,
  TableSkeletonRows,
  TBody,
  TD,
  Textarea,
  TFoot,
  TH,
  THead,
  TR,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  toast,
  Tooltip,
  type Status,
} from '@/components/ui';
import { ApiError } from '@/api/client';
import { formatFeet, formatFeetInches, formatInteger, formatSize } from '@/lib/format';
import { useVocabulary } from '@/lib/systems';

const LINES = [
  { system: 'SAN', size: 4, material: 'PVC DWV Sch 40', lf: 412.6, sticks: 23 },
  { system: 'SAN', size: 2, material: 'PVC DWV Sch 40', lf: 188.25, sticks: 11 },
  { system: 'VENT', size: 2, material: 'PVC DWV Sch 40', lf: 241.1, sticks: 14 },
  { system: 'CW', size: 0.75, material: 'Copper Type L', lf: 96.4, sticks: 6 },
  { system: 'HW', size: 0.5, material: 'Copper Type L', lf: 74.9, sticks: 5 },
  { system: 'GAS', size: 1.25, material: 'Black Steel Sch 40', lf: 58, sticks: 4 },
];

const SWATCHES: Array<[string, string]> = [
  ['canvas', 'bg-canvas'],
  ['surface', 'bg-surface'],
  ['subtle', 'bg-subtle'],
  ['muted', 'bg-muted'],
  ['line', 'bg-line'],
  ['line-strong', 'bg-line-strong'],
  ['ink-faint', 'bg-ink-faint'],
  ['ink-subtle', 'bg-ink-subtle'],
  ['ink-muted', 'bg-ink-muted'],
  ['ink', 'bg-ink'],
  ['accent', 'bg-accent'],
  ['accent-subtle', 'bg-accent-subtle'],
  ['success', 'bg-success'],
  ['warning', 'bg-warning'],
  ['danger', 'bg-danger'],
  ['review', 'bg-review'],
];

function Section({
  id,
  title,
  description,
  children,
}: {
  id: string;
  title: string;
  description?: string;
  children: ReactNode;
}) {
  return (
    <section id={id} className="flex scroll-mt-20 flex-col gap-4">
      <SectionHeader title={title} description={description} />
      {children}
    </section>
  );
}

function Label({ children }: { children: ReactNode }) {
  return <p className="text-xs font-medium text-ink-subtle">{children}</p>;
}

export function UiGallery() {
  useBreadcrumbs([{ label: 'Design system' }]);
  const vocab = useVocabulary();
  const [tool, setTool] = useState<'select' | 'draw' | 'measure'>('select');
  const [units, setUnits] = useState<'ftin' | 'decimal'>('ftin');
  const [system, setSystem] = useState<string | null>('SAN');
  const [waste, setWaste] = useState<number | null>(10);
  const [on, setOn] = useState(true);
  const [checked, setChecked] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [selected, setSelected] = useState<number[]>([1]);
  const [tableState, setTableState] = useState<'data' | 'loading' | 'empty'>('data');
  const [pipeTotal, setPipeTotal] = useState(1071.25);
  const total = LINES.reduce((sum, l) => sum + l.lf, 0);

  const toggleRow = (i: number) =>
    setSelected((prev) => (prev.includes(i) ? prev.filter((x) => x !== i) : [...prev, i]));

  return (
    <PageContainer className="flex flex-col gap-12">
      <PageHeader
        title="Design system"
        status={<StatusBadge status="approved">Foundation</StatusBadge>}
        meta={
          <>
            <span>Every primitive and its states</span>
            <MetaDot />
            <span>Development only</span>
          </>
        }
        actions={
          <>
            <Button leftIcon={<Download />} onClick={openCommandPalette}>
              Open ⌘K
            </Button>
            <Button variant="primary" leftIcon={<Upload />}>
              Upload drawings
            </Button>
          </>
        }
      />

      <Section
        id="tokens"
        title="Tokens"
        description="Colors, type, radii and elevation from index.css."
      >
        <div className="grid grid-cols-4 gap-3 sm:grid-cols-8">
          {SWATCHES.map(([name, cls]) => (
            <div key={name} className="flex flex-col gap-1.5">
              <div className={`h-10 rounded border border-line ${cls}`} />
              <span className="truncate text-2xs text-ink-muted">{name}</span>
            </div>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-3">
          {vocab.systems.slice(0, 10).map((s) => (
            <span key={s.code} className="inline-flex items-center gap-1.5 text-sm text-ink-muted">
              <ColorDot color={s.color} /> {s.name}
            </span>
          ))}
        </div>
        <div className="grid gap-6 lg:grid-cols-2">
          <div className="flex flex-col gap-2">
            <p className="text-4xl font-semibold text-ink">Sign-in title 30</p>
            <p className="text-3xl font-semibold text-ink">Page title 24</p>
            <p className="text-xl font-semibold text-ink">Section title 18</p>
            <p className="text-lg font-semibold text-ink">Card title 16</p>
            <p className="text-base text-ink">Body 14 — The takeoff counts 1,456 LF of pipe.</p>
            <p className="text-sm text-ink-muted">Dense UI 13 — secondary text</p>
            <p className="text-xs font-medium text-ink-muted">Label 12 — column header</p>
            <p className="num text-sm text-ink">Tabular 1,234.50 · 12&apos;-8&quot; · 4 EA</p>
          </div>
          <div className="flex flex-wrap items-end gap-4">
            {[
              ['rounded-sm', '4 · inner'],
              ['rounded', '6 · controls'],
              ['rounded-md', '8 · cards'],
              ['rounded-lg', '12 · dialogs'],
            ].map(([cls, label]) => (
              <div key={cls} className="flex flex-col items-center gap-1.5">
                <div className={`size-14 border border-line-strong bg-surface ${cls}`} />
                <span className="text-2xs text-ink-muted">{label}</span>
              </div>
            ))}
            {[
              ['shadow-xs', 'xs'],
              ['shadow-sm', 'sm'],
              ['shadow-popover', 'popover'],
              ['shadow-dialog', 'dialog'],
            ].map(([cls, label]) => (
              <div key={cls} className="flex flex-col items-center gap-1.5">
                <div className={`size-14 rounded-md bg-surface ${cls}`} />
                <span className="text-2xs text-ink-muted">{label}</span>
              </div>
            ))}
          </div>
        </div>
      </Section>

      <Section
        id="buttons"
        title="Buttons"
        description="One primary per view; verbs that name the result."
      >
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="primary">Create project</Button>
          <Button>Export to Excel</Button>
          <Button variant="ghost">Cancel</Button>
          <Button variant="danger" leftIcon={<Trash2 />}>
            Delete project
          </Button>
          <Button loading>Saving</Button>
          <Button disabled>Disabled</Button>
          <Button size="sm" leftIcon={<Plus />}>
            Small
          </Button>
          <Button size="lg" variant="primary">
            Large
          </Button>
          <IconButton label="More actions" icon={<MoreHorizontal />} />
          <IconButton label="Select" icon={<MousePointer2 />} pressed shortcut={<Kbd>V</Kbd>} />
          <IconButton label="Delete" icon={<Trash2 />} variant="secondary" />
        </div>
      </Section>

      <Section
        id="forms"
        title="Form controls"
        description="Labels above, help below, errors replace help."
      >
        <div className="grid max-w-3xl grid-cols-1 gap-4 sm:grid-cols-2">
          <Field label="Project name" hint="Shown on exports.">
            <Input placeholder="e.g. Harbor Point Senior Living" />
          </Field>
          <Field label="Client" error="Enter the client’s name.">
            <Input defaultValue="" />
          </Field>
          <Field label="Waste factor" hint="Added to measured pipe. 0 to 50%.">
            <NumberInput value={waste} onChange={setWaste} min={0} max={50} suffix="%" />
          </Field>
          <Field label="System">
            <Select
              value={system}
              onValueChange={setSystem}
              options={vocab.systems.map((s) => ({ value: s.code, label: s.name, color: s.color }))}
            />
          </Field>
          <Field label="Search" hideLabel>
            <Input placeholder="Search sheets…" data-page-search leftIcon={<FileText />} />
          </Field>
          <Field label="Disabled" disabled>
            <Input defaultValue="Read only value" />
          </Field>
          <Field label="Notes" className="sm:col-span-2">
            <Textarea placeholder="Anything the next estimator should know" />
          </Field>
          <Switch
            checked={on}
            onCheckedChange={setOn}
            label="Include existing work"
            description="Pipe and fittings marked existing count in the totals."
          />
          <Checkbox
            checked={checked}
            onCheckedChange={setChecked}
            label="Mark sheet reviewed"
            description="Reviewed sheets count toward approval."
          />
        </div>
        <div className="flex flex-wrap items-center gap-4">
          <SegmentedControl
            aria-label="Tool"
            value={tool}
            onValueChange={setTool}
            iconOnly
            options={[
              { value: 'select', label: 'Select', icon: <MousePointer2 /> },
              { value: 'draw', label: 'Draw pipe', icon: <PenLine /> },
              { value: 'measure', label: 'Calibrate', icon: <Ruler /> },
            ]}
          />
          <SegmentedControl
            aria-label="Length format"
            value={units}
            onValueChange={setUnits}
            options={[
              { value: 'ftin', label: `ft-in` },
              { value: 'decimal', label: 'Decimal' },
            ]}
          />
          <span className="flex items-center gap-2 text-sm text-ink-muted">
            Undo <Kbd combo="mod+z" /> · Palette <Kbd combo="mod+k" /> · Help <Kbd>?</Kbd>
          </span>
        </div>
      </Section>

      <Section
        id="status"
        title="Status"
        description="One vocabulary: a dot or mark plus a label, never color alone."
      >
        <div className="flex flex-wrap items-center gap-2">
          {(Object.keys(STATUS_SPECS) as Status[]).map((s) => (
            <StatusBadge key={s} status={s} />
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Badge outline>Vector</Badge>
          <Badge outline>CAD</Badge>
          <Badge tone="warning">Half-size set?</Badge>
          <Badge tone="info" icon={<Eye />}>
            View only
          </Badge>
          <span className="inline-flex items-center gap-1.5 text-sm text-ink">
            Sheets <CountBadge count={12} />
          </span>
          <span className="inline-flex items-center gap-1.5 text-sm text-ink">
            Needs review <CountBadge count={3} tone="warning" />
          </span>
        </div>
      </Section>

      <Section
        id="callouts"
        title="Callouts"
        description="Persistent guidance tied to a section. One per condition."
      >
        <div className="grid gap-3 lg:grid-cols-2">
          <Callout
            title="Next: review each sheet"
            actions={<Button size="sm">Review sheets</Button>}
          >
            3 of 7 takeoff sheets still need a look.
          </Callout>
          <Callout tone="success" title="Every takeoff sheet is reviewed">
            Approve the takeoff to lock its quantities.
          </Callout>
          <Callout
            tone="warning"
            title="Scale not confirmed on 2 views"
            actions={<Button size="sm">Set scale</Button>}
          >
            Lengths on these views may be off until the scale is set.
          </Callout>
          <Callout tone="danger" title="Analysis failed for P2.1" onDismiss={() => {}}>
            The page couldn’t be read. Re-analyze it or upload an unlocked copy.
          </Callout>
        </div>
      </Section>

      <Section
        id="stats"
        title="Stat tiles"
        description="Label over value, tabular figures; totals count to new values."
      >
        <StatGroup aria-label="Takeoff summary" className="max-w-3xl">
          <StatTile label="Sheets" value={7} format={formatInteger} />
          <StatTile label="Reviewed" value="5 of 7" note="2 to go" />
          <StatTile
            label="Measured pipe"
            value={pipeTotal}
            format={(n) => formatInteger(n)}
            unit="LF"
            note="+94 LF existing"
            info="New pipe measured on plans, without waste. Existing and reference-only pipe are listed separately."
          />
          <StatTile label="Fixtures" value="" loading />
        </StatGroup>
        <div>
          <Button
            size="sm"
            onClick={() => setPipeTotal((v) => Math.round(v + 37 + Math.random() * 120))}
          >
            Add a pipe (count up)
          </Button>
        </div>
      </Section>

      <Section
        id="table"
        title="Table"
        description="40px rows, hairlines, sticky header, row actions on hover."
      >
        <div className="flex items-center gap-3">
          <SegmentedControl
            aria-label="Table state"
            size="sm"
            value={tableState}
            onValueChange={setTableState}
            options={[
              { value: 'data', label: 'Data' },
              { value: 'loading', label: 'Loading' },
              { value: 'empty', label: 'Filtered empty' },
            ]}
          />
        </div>
        <SelectionBar count={selected.length} noun="lines selected" onClear={() => setSelected([])}>
          <Button size="sm" variant="ghost">
            Change size
          </Button>
          <Button size="sm" variant="ghost">
            Mark reviewed
          </Button>
          <Button size="sm" variant="ghost" leftIcon={<Trash2 />}>
            Delete
          </Button>
        </SelectionBar>
        <TableContainer maxHeight={380}>
          <Table>
            <THead>
              <tr>
                <TH width={40}>
                  <Checkbox
                    aria-label="Select all"
                    checked={selected.length === LINES.length}
                    indeterminate={selected.length > 0 && selected.length < LINES.length}
                    onCheckedChange={(c) => setSelected(c ? LINES.map((_, i) => i) : [])}
                  />
                </TH>
                <TH sort={false} onSort={() => {}}>
                  System
                </TH>
                <TH numeric>Size</TH>
                <TH>Material</TH>
                <TH numeric sort="desc" onSort={() => {}}>
                  Length ({units === 'ftin' ? 'ft-in' : 'ft'})
                </TH>
                <TH numeric>Sticks</TH>
                <TH width={88}>
                  <span className="sr-only">Actions</span>
                </TH>
              </tr>
            </THead>
            <TBody>
              {tableState === 'loading' ? (
                <TableSkeletonRows columns={7} rows={5} numericColumns={[2, 4, 5]} />
              ) : tableState === 'empty' ? (
                <TableEmptyRow colSpan={7}>
                  No lines match these filters.{' '}
                  <button type="button" className="font-medium text-accent hover:text-accent-hover">
                    Clear filters
                  </button>
                </TableEmptyRow>
              ) : (
                LINES.map((line, i) => (
                  <TR
                    key={i}
                    interactive
                    selected={selected.includes(i)}
                    onClick={() => toggleRow(i)}
                  >
                    <TD onClick={(e) => e.stopPropagation()}>
                      <Checkbox
                        aria-label={`Select ${vocab.systemName(line.system)} ${formatSize(line.size)}`}
                        checked={selected.includes(i)}
                        onCheckedChange={() => toggleRow(i)}
                      />
                    </TD>
                    <TD>
                      <span className="inline-flex items-center gap-2">
                        <ColorDot color={vocab.systemColor(line.system)} />
                        {vocab.systemName(line.system)}
                      </span>
                    </TD>
                    <TD numeric>{formatSize(line.size)}</TD>
                    <TD muted>{line.material}</TD>
                    <TD numeric>
                      {units === 'ftin' ? formatFeetInches(line.lf) : formatFeet(line.lf)}
                    </TD>
                    <TD numeric>{formatInteger(line.sticks)}</TD>
                    <TD onClick={(e) => e.stopPropagation()}>
                      <RowActions>
                        <IconButton size="sm" label="Show on drawing" icon={<Eye />} />
                        <DropdownMenu>
                          <DropdownMenuTrigger asChild>
                            <IconButton
                              size="sm"
                              label="More actions"
                              icon={<MoreHorizontal />}
                              tooltip={false}
                            />
                          </DropdownMenuTrigger>
                          <DropdownMenuContent>
                            <DropdownMenuItem icon={<Eye />}>Show on drawing</DropdownMenuItem>
                            <DropdownMenuSeparator />
                            <DropdownMenuItem icon={<Trash2 />} danger shortcut={<Kbd>Del</Kbd>}>
                              Delete
                            </DropdownMenuItem>
                          </DropdownMenuContent>
                        </DropdownMenu>
                      </RowActions>
                    </TD>
                  </TR>
                ))
              )}
            </TBody>
            {tableState === 'data' ? (
              <TFoot>
                <tr>
                  <TD />
                  <TD colSpan={3}>Total</TD>
                  <TD numeric>{units === 'ftin' ? formatFeetInches(total) : formatFeet(total)}</TD>
                  <TD numeric>{formatInteger(LINES.reduce((s, l) => s + l.sticks, 0))}</TD>
                  <TD />
                </tr>
              </TFoot>
            ) : null}
          </Table>
        </TableContainer>
      </Section>

      <Section
        id="overlays"
        title="Overlays and feedback"
        description="Dialogs for focused tasks, drawers for context, toasts for off-screen results."
      >
        <div className="flex flex-wrap items-center gap-2">
          <Dialog>
            <DialogTrigger asChild>
              <Button>Dialog</Button>
            </DialogTrigger>
            <DialogContent
              title="New project"
              description="Name it after the job. You’ll upload the drawings next."
              footer={
                <>
                  <Button>Cancel</Button>
                  <Button variant="primary">Create project</Button>
                </>
              }
            >
              <div className="flex flex-col gap-4">
                <Field label="Project name" required>
                  <Input placeholder="e.g. Harbor Point Senior Living" />
                </Field>
                <Field label="Client" hint="Optional.">
                  <Input />
                </Field>
              </div>
            </DialogContent>
          </Dialog>
          <Drawer>
            <DrawerTrigger asChild>
              <Button>Drawer</Button>
            </DrawerTrigger>
            <DrawerContent
              title="Edit sheet"
              description="Sheet number, title and discipline."
              footer={
                <>
                  <Button>Cancel</Button>
                  <Button variant="primary">Save changes</Button>
                </>
              }
            >
              <div className="flex flex-col gap-4">
                <Field label="Sheet number">
                  <Input defaultValue="P1.1" />
                </Field>
                <Field label="Title">
                  <Input defaultValue="Plumbing plan – level 1" />
                </Field>
              </div>
            </DrawerContent>
          </Drawer>
          <Button onClick={() => setConfirmOpen(true)}>Confirm (destructive)</Button>
          <ConfirmDialog
            open={confirmOpen}
            onOpenChange={setConfirmOpen}
            title="Delete Harbor Point Senior Living?"
            description="All drawings, sheets and takeoff items are removed. This can’t be undone."
            confirmLabel="Delete project"
            tone="danger"
            onConfirm={() => new Promise((r) => setTimeout(r, 800))}
          />
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button rightIcon={<MoreHorizontal />}>Menu</Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent>
              <DropdownMenuLabel>Project</DropdownMenuLabel>
              <DropdownMenuItem icon={<FolderOpen />}>Open</DropdownMenuItem>
              <DropdownMenuItem icon={<Download />} shortcut={<Kbd combo="mod+e" />}>
                Export to Excel
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem icon={<Trash2 />} danger>
                Delete project…
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
          <Popover>
            <PopoverTrigger asChild>
              <Button>Popover</Button>
            </PopoverTrigger>
            <PopoverContent>
              <Field label="Tolerance" hint="Differences under this are shown as matching.">
                <NumberInput value={5} onChange={() => {}} suffix="%" />
              </Field>
            </PopoverContent>
          </Popover>
          <Tooltip content="Draw pipe" shortcut={<Kbd>P</Kbd>}>
            <Button variant="ghost" leftIcon={<PenLine />}>
              Tooltip
            </Button>
          </Tooltip>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button onClick={() => toast.success('Takeoff approved')}>Success toast</Button>
          <Button
            onClick={() =>
              toast.undo('Pipe deleted', () => toast.info('Pipe restored'), {
                description: '4" sanitary, 12\'-6"',
              })
            }
          >
            Undo toast
          </Button>
          <Button
            onClick={() => toast.warning('Scale not confirmed', 'Lengths may be off on P1.1.')}
          >
            Warning toast
          </Button>
          <Button
            onClick={() =>
              toast.error('Couldn’t upload set.pdf', 'The file is password-protected.')
            }
          >
            Error toast
          </Button>
        </div>
      </Section>

      <Section id="tabs" title="Tabs, cards and empty states">
        <Card>
          <CardHeader
            title="P1.0A Plumbing floor plan"
            description={`1/4" = 1'-0"`}
            actions={<Button size="sm">Open sheet</Button>}
          />
          <CardBody>
            <Tabs defaultValue="pipes">
              <TabsList aria-label="Items">
                <TabsTrigger value="pipes" count={42}>
                  Pipes
                </TabsTrigger>
                <TabsTrigger value="fittings" count={30}>
                  Fittings
                </TabsTrigger>
                <TabsTrigger value="fixtures" count={12}>
                  Fixtures
                </TabsTrigger>
              </TabsList>
              <TabsContent value="pipes" className="pt-4">
                <EmptyState
                  variant="inline"
                  title="Nothing selected"
                  description="Click a pipe on the drawing to edit it here."
                />
              </TabsContent>
              <TabsContent value="fittings" className="pt-4">
                <SkeletonText lines={3} className="max-w-md" />
              </TabsContent>
              <TabsContent value="fixtures" className="pt-4">
                <p className="text-sm text-ink-muted">12 fixtures on this sheet.</p>
              </TabsContent>
            </Tabs>
          </CardBody>
          <CardFooter>
            <Button variant="ghost">Cancel</Button>
            <Button variant="primary">Save changes</Button>
          </CardFooter>
        </Card>
        <div className="grid gap-4 lg:grid-cols-2">
          <EmptyState
            variant="section"
            icon={<FileText />}
            title="No drawings yet"
            description="Add a drawing set and each sheet appears here, sorted by discipline."
            action={
              <Button variant="primary" leftIcon={<Upload />}>
                Add drawings
              </Button>
            }
          />
          <Card interactive className="p-4">
            <p className="text-sm font-medium text-ink">Interactive card</p>
            <p className="mt-1 text-sm text-ink-muted">
              Hover lifts the border and adds a faint shadow.
            </p>
          </Card>
        </div>
        <FileDropzone
          accept=".pdf,application/pdf"
          multiple
          title="Drop drawing sets here, or click to browse"
          hint="PDF, DWG or DXF. Vector drawings get automatic detection."
          onFiles={(files) => toast.info(`${files.length} file(s) selected`)}
          onReject={(r) => toast.error('Some files were skipped', r.map((x) => x.reason).join(' '))}
        />
      </Section>

      <Section
        id="loading"
        title="Loading and errors"
        description="Skeletons for known shapes; spinners only after 250 ms."
      >
        <div className="grid gap-6 lg:grid-cols-3">
          <div className="flex flex-col gap-3">
            <Label>Skeleton</Label>
            <Skeleton className="h-5 w-48" />
            <SkeletonText lines={3} />
          </div>
          <div className="flex flex-col gap-3">
            <Label>Progress</Label>
            <ProgressBar value={0.62} label="Analyzing sheets" />
            <ProgressBar value={null} label="Uploading" />
            <div className="flex items-center gap-3 text-sm text-ink-muted">
              <Spinner size="sm" label="Working" /> Analyzing sheets: 3 of 7
            </div>
            <DelayedSpinner label="Loading" />
          </div>
          <Card>
            <ErrorPanel
              title="Couldn’t load sheets"
              error={new ApiError(500, 'Internal server error')}
              onRetry={() => toast.info('Retrying')}
              showHomeLink={false}
            />
          </Card>
        </div>
      </Section>
    </PageContainer>
  );
}
