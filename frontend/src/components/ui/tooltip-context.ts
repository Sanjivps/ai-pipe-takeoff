import { createContext } from 'react';

/** True inside `<TooltipProvider>`; lets `<Tooltip>` work standalone (e.g. in tests). */
export const TooltipProviderContext = createContext(false);
