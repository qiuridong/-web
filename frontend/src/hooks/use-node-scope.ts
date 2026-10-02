import { useSearchParams } from 'react-router';
export function useNodeScope() {
  const [params, setParams] = useSearchParams();
  const raw = params.get('node');
  const value = raw === null ? NaN : Number(raw);
  const nodeId = Number.isSafeInteger(value) && value > 0 ? value : undefined;
  const clearNodeScope = () =>
    setParams(
      (previous) => {
        const next = new URLSearchParams(previous);
        next.delete('node');
        return next;
      },
      { replace: true },
    );
  return { nodeId, clearNodeScope };
}
