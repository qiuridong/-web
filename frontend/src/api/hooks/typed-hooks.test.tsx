import type { PropsWithChildren } from 'react';
import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { paths } from '@/api/schema';

type FetchInput = Parameters<typeof fetch>[0];
type FetchInit = Parameters<typeof fetch>[1];

const { transport, toastInfo, toastSuccess } = vi.hoisted(() => ({
  transport: vi.fn<(input: FetchInput, init?: FetchInit) => Promise<Response>>(),
  toastInfo: vi.fn(),
  toastSuccess: vi.fn(),
}));

vi.mock('@/api/client', async () => {
  const { default: createClient } = await import('openapi-fetch');
  // jsdom's AbortSignal and Node's Request belong to different implementations.
  // These wire-contract tests exercise serialization, not AbortSignal bridging.
  class WireRequest extends Request {
    constructor(input: FetchInput, init?: FetchInit) {
      const options = { ...init };
      delete options.signal;
      super(input, options);
    }
  }
  return { apiClient: createClient<paths>({ baseUrl: 'http://panel.test', fetch: transport, Request: WireRequest }) };
});
vi.mock('sonner', () => ({ toast: { info: toastInfo, success: toastSuccess, error: vi.fn(), warning: vi.fn() } }));

import { useCreateInstance, useInstances, usePauseInstance } from './instances';
import { useRuns } from './runs';
import { useCreateRule, useNotificationChannels } from './notifications';
import { useScriptFile, useScriptFileSave, useScriptFullDelete } from './useScriptFiles';
import { useUploadScriptFromUrl } from './useUploadScriptFromUrl';
import { useBackupImport } from './settings';
import { useDashboardUpcoming } from './dashboard';

const clients: QueryClient[] = [];
function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } });
  clients.push(client);
  return function Wrapper({ children }: PropsWithChildren) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
}

function requestAt(index: number): Request {
  const value = transport.mock.calls[index]?.[0];
  if (!(value instanceof Request)) throw new Error('Expected the typed client to construct a Request');
  return value;
}

beforeEach(() => {
  transport.mockReset();
  toastInfo.mockReset();
  toastSuccess.mockReset();
});
afterEach(() => {
  for (const client of clients.splice(0)) client.clear();
  vi.unstubAllGlobals();
});

describe('OpenAPI hook wire contracts', () => {
  it('sends instance node/status/pagination filters as real query parameters', async () => {
    transport.mockResolvedValueOnce(Response.json({ items: [], total: 0, page: 2, page_size: 7 }));
    const { result } = renderHook(() => useInstances({ node_id: 3, enabled: false, status: 'failure', page: 2, page_size: 7 }), { wrapper: wrapper() });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    const url = new URL(requestAt(0).url);
    expect(url.pathname).toBe('/api/v1/instances');
    expect(Object.fromEntries(url.searchParams)).toEqual({ node_id: '3', enabled: 'false', status: 'failure', page: '2', page_size: '7' });
  });

  it('keeps historic node filtering and maps legacy run limit to page_size', async () => {
    transport.mockResolvedValueOnce(Response.json({ items: [], total: 0, page: 1, page_size: 12 }));
    const { result } = renderHook(() => useRuns({ node_id: 9, limit: 12, order: 'asc' }), { wrapper: wrapper() });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    const url = new URL(requestAt(0).url);
    expect(url.pathname).toBe('/api/v1/runs');
    expect(url.searchParams.get('node_id')).toBe('9');
    expect(url.searchParams.get('page_size')).toBe('12');
    expect(url.searchParams.has('limit')).toBe(false);
  });

  it('uses instance_id templates and explicit backend-equivalent create defaults', async () => {
    transport.mockResolvedValueOnce(Response.json({ id: 17, name: 'Fixture' }));
    transport.mockResolvedValueOnce(new Response(null, { status: 204 }));
    const { result } = renderHook(() => ({ create: useCreateInstance(), pause: usePauseInstance() }), { wrapper: wrapper() });
    await act(async () => { await result.current.create.mutateAsync({ script_slug: 'fixture', name: 'Fixture', config: {} }); });
    expect(await requestAt(0).json()).toMatchObject({ max_retries: 0, retry_interval_sec: 60, relay_enabled: false });
    await act(async () => { await result.current.pause.mutateAsync({ id: 17, payload: { until: '2026-09-10T00:00:00Z' } }); });
    expect(new URL(requestAt(1).url).pathname).toBe('/api/v1/instances/17/pause');
  });

  it('encodes nested file paths and sends the exact text body rather than JSON quotes', async () => {
    transport.mockResolvedValueOnce(Response.json({ content: 'old', slug: 'fixture', path: 'helpers/test file.py' }));
    transport.mockResolvedValueOnce(Response.json({ saved: true, path: 'helpers/test file.py', backup_path: null, dry_run: null }));
    const { result } = renderHook(() => ({ file: useScriptFile('fixture', 'helpers/test file.py'), save: useScriptFileSave() }), { wrapper: wrapper() });
    await waitFor(() => expect(result.current.file.data).toBe('old'));
    const source = 'print("synthetic")\n';
    await act(async () => { await result.current.save.mutateAsync({ slug: 'fixture', path: 'helpers/test file.py', content: source, skip_dry_run: true }); });
    const request = requestAt(1);
    expect(decodeURIComponent(new URL(request.url).pathname)).toBe('/api/v1/scripts/fixture/files/helpers/test file.py');
    expect(new URL(request.url).searchParams.get('skip_dry_run')).toBe('true');
    expect(request.headers.get('content-type')).toBe('text/plain; charset=utf-8');
    expect(await request.text()).toBe(source);
  });

  it('retains delete confirmation and disk deletion flags in typed query params', async () => {
    transport.mockResolvedValueOnce(new Response(null, { status: 204 }));
    const { result } = renderHook(() => useScriptFullDelete(), { wrapper: wrapper() });
    await act(async () => { await result.current.mutateAsync('fixture'); });
    const request = requestAt(0);
    expect(request.method).toBe('DELETE');
    expect(Object.fromEntries(new URL(request.url).searchParams)).toEqual({ confirm: 'true', delete_files: 'true' });
  });

  it('preserves complete source URLs and comma-separated sync node IDs', async () => {
    transport.mockResolvedValueOnce(Response.json({ slug: 'fixture', saved_path: 'scripts/fixture', files_written: [], total_bytes: 0, dry_run: null, script_record: null, sync_requested_node_ids: [2, 3] }));
    const { result } = renderHook(() => useUploadScriptFromUrl(), { wrapper: wrapper() });
    const source = 'https://scripts.test/fixture.zip?a=1&b=two';
    await act(async () => { await result.current.mutateAsync({ zip_url: source, sync_to_nodes: [2, 3], dry_run: false }); });
    const url = new URL(requestAt(0).url);
    expect(url.pathname).toBe('/api/v1/scripts/upload-from-url');
    expect(url.searchParams.get('zip_url')).toBe(source);
    expect(url.searchParams.get('sync_to_nodes')).toBe('2,3');
    expect(url.searchParams.get('dry_run')).toBe('false');
  });

  it('accepts the new monitoring events and does not invent unsupported channel queries', async () => {
    transport.mockResolvedValueOnce(Response.json({ items: [{ id: 1, name: 'Enabled', type: 'apprise', enabled: true }, { id: 2, name: 'Disabled', type: 'apprise', enabled: false }] }));
    transport.mockResolvedValueOnce(Response.json({ id: 4, name: 'Recovery', event: 'node_recovered' }));
    const { result } = renderHook(() => ({ channels: useNotificationChannels({ enabled: false }), create: useCreateRule() }), { wrapper: wrapper() });
    await waitFor(() => expect(result.current.channels.data?.[0]?.id).toBe(2));
    expect(new URL(requestAt(0).url).search).toBe('');
    await act(async () => { await result.current.create.mutateAsync({ name: 'Recovery', scope: 'global', event: 'node_recovered', channel_id: 1 }); });
    expect(await requestAt(1).json()).toMatchObject({ event: 'node_recovered', enabled: true, min_interval_sec: 0 });
  });

  it('keeps errors as errors rather than returning fake empty dashboard data', async () => {
    transport.mockResolvedValueOnce(Response.json({ error: { code: 'SERVICE_UNAVAILABLE', message: 'Synthetic outage', details: {} } }, { status: 503 }));
    const { result } = renderHook(() => useDashboardUpcoming(8), { wrapper: wrapper() });
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(result.current.data).toBeUndefined();
    expect(new URL(requestAt(0).url).searchParams.get('limit')).toBe('8');
  });

  it('returns the real 202 staging receipt without claiming the database was restored', async () => {
    const staged = { parsed: { version: '0.1.0', exported_at: '2026-09-09T00:00:00Z', includes_key: false, schema_version: 1 }, message: 'Staged only', staging_dir: '/fixture/staging' };
    transport.mockResolvedValueOnce(Response.json(staged, { status: 202 }));
    vi.stubGlobal('fetch', transport);
    const { result } = renderHook(() => useBackupImport(), { wrapper: wrapper() });
    let receipt;
    await act(async () => { receipt = await result.current.mutateAsync({ file: new File(['synthetic'], 'fixture.zip'), overwrite: true }); });
    expect(receipt).toEqual(staged);
    expect(toastInfo).toHaveBeenCalledWith('备份已暂存，尚未恢复', expect.any(Object));
    expect(toastSuccess).not.toHaveBeenCalled();
    const form = transport.mock.calls[0]?.[1]?.body;
    expect(form).toBeInstanceOf(FormData);
    expect((form as FormData).has('overwrite')).toBe(false);
  });
});
