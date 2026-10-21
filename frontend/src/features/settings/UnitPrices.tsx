/**
 * Optional prices per fitting and fixture type ($ each). Shown only when the project turns
 * pricing on (pricing is outside the takeoff scope). A blank price means "not priced".
 */
import { NumberInput, Table, TBody, TD, TH, THead, TR } from '@/components/ui';
import { useVocabulary } from '@/lib/systems';

import { withPrice } from './pricingModel';

export interface UnitPricesProps {
  fittingCosts: Record<string, number>;
  fixtureCosts: Record<string, number>;
  onFittingChange: (costs: Record<string, number>) => void;
  onFixtureChange: (costs: Record<string, number>) => void;
  /** View-only accounts: prices shown, not editable. */
  readOnly?: boolean;
}

export function UnitPrices({
  fittingCosts,
  fixtureCosts,
  onFittingChange,
  onFixtureChange,
  readOnly = false,
}: UnitPricesProps) {
  const vocab = useVocabulary();
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <PriceList
        title="Fittings"
        items={vocab.fittingTypes.map((f) => ({ code: f.code, name: f.name }))}
        costs={fittingCosts}
        readOnly={readOnly}
        onChange={(code, value) => onFittingChange(withPrice(fittingCosts, code, value))}
      />
      <PriceList
        title="Fixtures and equipment"
        items={vocab.fixtureTypes.map((f) => ({ code: f.code, name: f.name }))}
        costs={fixtureCosts}
        readOnly={readOnly}
        onChange={(code, value) => onFixtureChange(withPrice(fixtureCosts, code, value))}
      />
    </div>
  );
}

function PriceList({
  title,
  items,
  costs,
  onChange,
  readOnly,
}: {
  title: string;
  items: { code: string; name: string }[];
  costs: Record<string, number>;
  onChange: (code: string, value: number | null) => void;
  readOnly: boolean;
}) {
  if (items.length === 0) return null;
  return (
    <div className="max-h-96 overflow-auto rounded-md border border-line">
      <Table dense aria-label={`${title} prices`}>
        <THead>
          <TR>
            <TH>{title}</TH>
            <TH numeric width={136}>
              $ each
            </TH>
          </TR>
        </THead>
        <TBody>
          {items.map((item) => {
            const cost = costs[item.code] ?? 0;
            return (
              <TR key={item.code}>
                <TD className="text-ink">{item.name}</TD>
                <TD>
                  <NumberInput
                    size="sm"
                    aria-label={`${item.name} price in dollars`}
                    value={cost > 0 ? cost : null}
                    disabled={readOnly}
                    placeholder="Not priced"
                    onChange={(v) => onChange(item.code, v)}
                    min={0}
                    step={0.5}
                    precision={2}
                  />
                </TD>
              </TR>
            );
          })}
        </TBody>
      </Table>
    </div>
  );
}
