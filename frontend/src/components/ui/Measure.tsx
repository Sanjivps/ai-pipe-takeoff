import { Children, Fragment, isValidElement, type ReactElement, type ReactNode } from 'react';

/**
 * A hyphen inside a measurement (`1'-0"`, `1-1/2"`), not a leading minus sign: a hyphen that
 * follows a non-space character.
 */
const JOINING_HYPHEN = /(?<=\S)-/;

/**
 * Splits `text` so each joining hyphen sits in a `.tnum-off` span. Inter's tabular figures
 * (`tnum`, on `.num`) also give the hyphen a full figure width, which reads as `1 - 1/2"`; the
 * digits keep their tabular width so a column of lengths still lines up.
 */
export function measureText(text: string): ReactNode {
  if (!JOINING_HYPHEN.test(text)) return text;
  const parts = text.split(/(?<=\S)-/);
  return parts.map((part, i) => (
    <Fragment key={i}>
      {i > 0 ? <span className="tnum-off">-</span> : null}
      {part}
    </Fragment>
  ));
}

function transform(node: ReactNode): ReactNode {
  return Children.map(node, (child) => {
    if (typeof child === 'string') return measureText(child);
    if (isValidElement(child) && child.type === Fragment) {
      const fragment = child as ReactElement<{ children?: ReactNode }>;
      return <Fragment key={fragment.key}>{transform(fragment.props.children)}</Fragment>;
    }
    return child;
  });
}

/**
 * Feet-inches, fractional sizes and scales (`12'-8"`, `1-1/2"`, `1/4" = 1'-0"`) inside tabular
 * figures (`.num`): keeps the digits tabular and the hyphens proportional, so the value reads
 * as one. `TD numeric` applies it to its text already; use it for other `num` places that show
 * a measurement. Text outside `.num` (a headline, a chip) needs no wrapper. Only direct text
 * (and text inside fragments) is changed; elements pass through as they are.
 */
export function Measure({ children }: { children?: ReactNode }) {
  return <>{transform(children)}</>;
}
