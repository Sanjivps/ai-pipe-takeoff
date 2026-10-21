import { Eye, EyeOff } from 'lucide-react';
import { forwardRef, useState } from 'react';

import { Input, type InputProps } from '@/components/ui';

/** Password field with a show/hide toggle. */
export const PasswordInput = forwardRef<HTMLInputElement, Omit<InputProps, 'type' | 'rightSlot'>>(
  function PasswordInput(props, ref) {
    const [visible, setVisible] = useState(false);
    return (
      <Input
        ref={ref}
        {...props}
        type={visible ? 'text' : 'password'}
        rightSlot={
          <button
            type="button"
            className="focus-ring flex size-6 items-center justify-center rounded text-ink-subtle hover:text-ink [&_svg]:size-4"
            aria-label={visible ? 'Hide password' : 'Show password'}
            aria-pressed={visible}
            onClick={() => setVisible((v) => !v)}
          >
            {visible ? <EyeOff aria-hidden="true" /> : <Eye aria-hidden="true" />}
          </button>
        }
      />
    );
  },
);
