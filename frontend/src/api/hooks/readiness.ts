import { useQuery } from '@tanstack/react-query';

export interface Readiness {
  status: 'ready' | 'not_ready';
  checks: { database: boolean; scheduler: boolean };
}
export function useReadiness() {
  return useQuery({
    queryKey: ['service', 'readiness'],
    queryFn: async ({ signal }): Promise<Readiness> => {
      const response = await fetch(
        (import.meta.env.VITE_API_BASE ?? '') + '/ready',
        {
          signal,
          credentials: 'include',
          headers: { Accept: 'application/json' },
        },
      );
      const value: unknown = await response.json();
      if (
        !value ||
        typeof value !== 'object' ||
        !('checks' in value) ||
        !('status' in value)
      )
        throw new Error('服务就绪状态不可用');
      if (!response.ok && response.status !== 503)
        throw new Error('服务就绪检查失败');
      return value as Readiness;
    },
    refetchInterval: 30_000,
    retry: 1,
  });
}
