import { useHealth } from '@/api/hooks';

export type HealthState = 'checking' | 'offline' | 'ai-on' | 'ai-off';

export const HEALTH_LABELS: Record<HealthState, string> = {
  checking: 'Connecting',
  offline: 'Server offline',
  'ai-on': 'AI assist on',
  'ai-off': 'AI assist off',
};

export function useHealthState(): { state: HealthState; health: ReturnType<typeof useHealth> } {
  const health = useHealth();
  const state: HealthState = health.isError
    ? 'offline'
    : !health.data
      ? 'checking'
      : health.data.llm_available
        ? 'ai-on'
        : 'ai-off';
  return { state, health };
}

