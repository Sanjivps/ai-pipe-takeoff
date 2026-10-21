/**
 * Dev-only gallery of the UI kit at `/__ui` (not included in production builds).
 * Use it to check a component's states while building features.
 */
import {
  Download,
  FileText,
  MoreHorizontal,
  MousePointer2,
  PenLine,
  Ruler,
  Trash2,
} from 'lucide-react';
import { useState } from 'react';

import { PageContainer, PageHeader, useBreadcrumbs } from '@/components/layout';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  Checkbox,
  ColorDot,
  ConfirmDialog,
  Dialog,
  DialogContent,
  DialogTrigger,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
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
  SegmentedControl,
  Select,
  Skeleton,
  Spinner,
  Switch,
  Table,
  TableContainer,
  TBody,
  TD,
  TFoot,
  TH,
  THead,
  TR,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  toast,
} from '@/components/ui';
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

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="flex flex-col gap-3">
      <h2 className="text-lg font-semibold text-ink">{title}</h2>
      {children}
    </section>
  );
}

export function UiGallery() {
  useBreadcrumbs([{ label: 'UI kit' }]);
  const vocab = useVocabulary();
  const [tool, setTool] = useState<'select' | 'draw' | 'measure'>('select');
  const [units, setUnits] = useState<'ftin' | 'decimal'>('ftin');
  const [system, setSystem] = useState<string | null>('SAN');
  const [waste, setWaste] = useState<number | null>(10);
  const [on, setOn] = useState(true);
  const [checked, setChecked] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const total = LINES.reduce((sum, l) => sum + l.lf, 0);

  return (
    <PageContainer className="flex flex-col gap-10">
      <PageHeader
        title="UI kit"
        description="Every primitive in one place. Development only."
        actions={
          <>
            <Button leftIcon={<Download />}>Export</Button>
            <Button variant="primary">Upload drawings</Button>
          </>
        }
      />

      <Section title="Buttons">
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="primary">Primary</Button>
          <Button>Secondary</Button>
          <Button variant="ghost">Ghost</Button>
          <Button variant="danger" leftIcon={<Trash2 />}>
            Delete
          </Button>
          <Button loading>Saving</Button>
          <Button disabled>Disabled</Button>
          <Button size="sm">Small</Button>
          <Button size="lg" variant="primary">
            Large
          </Button>
          <IconButton label="More actions" icon={<MoreHorizontal />} />
          <IconButton label="Select" icon={<MousePointer2 />} pressed shortcut={<Kbd>V</Kbd>} />
        </div>
      </Section>

      <Section title="Form controls">
        <div className="grid max-w-3xl grid-cols-1 gap-4 sm:grid-cols-2">
          <Field label="Project name" hint="Shown on exports.">
            <Input placeholder="e.g. Client Elementary" />
          </Field>
          <Field label="Client" error="Client is required">
            <Input defaultValue="" />
          </Field>
          <Field label="Waste factor">
            <NumberInput value={waste} onChange={setWaste} min={0} max={50} suffix="%" />
          </Field>
          <Field label="System">
            <Select
              value={system}
              onValueChange={setSystem}
              options={vocab.systems.map((s) => ({ value: s.code, label: s.name, color: s.color }))}
            />
          </Field>
          <Switch
            checked={on}
            onCheckedChange={setOn}
            label="Include existing pipe"
            description="Count (E) pipe in material totals."
          />
          <Checkbox checked={checked} onCheckedChange={setChecked} label="Mark sheet as reviewed" />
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
            size="sm"
            options={[
              { value: 'ftin', label: `ft-in` },
              { value: 'decimal', label: 'Decimal' },
            ]}
          />
          <span className="text-sm text-ink-muted">
            Undo <Kbd combo="mod+z" />
          </span>
        </div>
      </Section>

      <Section title="Status">
        <div className="flex flex-wrap items-center gap-2">
          <Badge>Detected</Badge>
          <Badge tone="accent" dot>
            Analyzing
          </Badge>
          <Badge tone="success" dot>
            Ready
          </Badge>
          <Badge tone="warning">Half-size set?</Badge>
          <Badge tone="danger">Failed</Badge>
          <Badge outline>Raster</Badge>
          <Spinner label="Loading" />
        </div>
        <div className="flex max-w-md flex-col gap-3">
          <ProgressBar value={0.62} label="Analyzing sheets" />
          <ProgressBar value={null} label="Uploading" />
          <Skeleton className="h-4 w-48" />
        </div>
      </Section>

      <Section title="Table">
        <TableContainer maxHeight={360}>
          <Table>
            <THead>
              <tr>
                <TH>System</TH>
                <TH numeric>Size</TH>
                <TH>Material</TH>
                <TH numeric sort="desc" onSort={() => {}}>
                  Length
                </TH>
                <TH numeric>Sticks</TH>
              </tr>
            </THead>
            <TBody>
              {LINES.map((line, i) => (
                <TR key={i} interactive selected={i === 1}>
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
                </TR>
              ))}
            </TBody>
            <TFoot>
              <tr>
                <TD colSpan={3}>Total</TD>
                <TD numeric>{units === 'ftin' ? formatFeetInches(total) : formatFeet(total)}</TD>
                <TD />
              </tr>
            </TFoot>
          </Table>
        </TableContainer>
      </Section>

      <Section title="Overlays">
        <div className="flex flex-wrap items-center gap-2">
          <Dialog>
            <DialogTrigger asChild>
              <Button>Open dialog</Button>
            </DialogTrigger>
            <DialogContent
              title="Set scale"
              description="Pick the scale printed on the sheet, or calibrate from a known dimension."
              footer={
                <>
                  <Button>Cancel</Button>
                  <Button variant="primary">Apply scale</Button>
                </>
              }
            >
              <Field label="Known distance">
                <Input placeholder={`e.g. 12'-6"`} />
              </Field>
            </DialogContent>
          </Dialog>
          <Button variant="danger" onClick={() => setConfirmOpen(true)}>
            Delete project
          </Button>
          <ConfirmDialog
            open={confirmOpen}
            onOpenChange={setConfirmOpen}
            title="Delete this project?"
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
              <DropdownMenuItem icon={<FileText />}>Rename</DropdownMenuItem>
              <DropdownMenuItem icon={<Download />} shortcut={<Kbd combo="mod+e" />}>
                Export
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem icon={<Trash2 />} danger>
                Delete
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
          <Popover>
            <PopoverTrigger asChild>
              <Button>Popover</Button>
            </PopoverTrigger>
            <PopoverContent>
              <p className="text-sm text-ink-muted">Anchored panel for quick edits.</p>
            </PopoverContent>
          </Popover>
          <Button
            onClick={() => toast.success('Export ready', 'Client takeoff.xlsx was downloaded.')}
          >
            Success toast
          </Button>
          <Button onClick={() => toast.error('Upload failed', 'The file is not a PDF.')}>
            Error toast
          </Button>
        </div>
      </Section>

      <Section title="Tabs, cards and empty states">
        <Card>
          <CardHeader
            title="P1.0A Plumbing floor plan"
            description={`1/4" = 1'-0"`}
            actions={<Button size="sm">Open</Button>}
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
                  compact
                  title="No pipes selected"
                  description="Click a pipe on the drawing to edit it."
                />
              </TabsContent>
              <TabsContent value="fittings" className="pt-4">
                Fittings
              </TabsContent>
              <TabsContent value="fixtures" className="pt-4">
                Fixtures
              </TabsContent>
            </Tabs>
          </CardBody>
        </Card>
        <FileDropzone
          accept=".pdf,application/pdf"
          multiple
          title="Drop PDF drawing sets here, or click to browse"
          hint="Vector PDFs (CAD exports) get automatic detection. Scanned sheets can be measured manually."
          onFiles={(files) => toast.info(`${files.length} file(s) selected`)}
          onReject={(r) => toast.error('Some files were skipped', r.map((x) => x.reason).join(' '))}
        />
      </Section>
    </PageContainer>
  );
}
