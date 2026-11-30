/**
 * streamWithAuth Tests
 * 
 * Comprehensive tests for the streamWithAuth function in fetchClient.
 * Verifies streaming response behavior, authentication, error handling.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiPath } from '../apiPaths';
import { AuthInteractionRequiredError, getAccessToken } from '@/shared/session/lib/auth-token';
import { NetworkError } from '@/lib/errors/NetworkError';
import { fetchWithAuth, streamWithAuth as sendStreamWithAuth } from '@/shared/api/client/fetchClient';

vi.mock('@/shared/session/lib/auth-token', () => ({
  getAccessToken: vi.fn(),
  AuthInteractionRequiredError: class extends Error {},
}));
const token = vi.mocked(getAccessToken);

// Store original fetch to restore later
const originalFetch = globalThis.fetch;

describe('streamWithAuth', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    token.mockReset().mockResolvedValue(null);
  });

  afterEach(() => {
    // Restore original fetch
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  describe('successful responses', () => {
    it('should return Response with body intact for streaming', async () => {
      // Mock a streaming response
      const mockStream = new ReadableStream({
        start(controller) {
          controller.enqueue(new TextEncoder().encode('data: {"message": "hello"}\n\n'));
          controller.close();
        },
      });
      
      const mockResponse = new Response(mockStream, {
        status: 200,
        headers: { 'Content-Type': 'text/event-stream' },
      });

      globalThis.fetch = vi.fn().mockResolvedValue(mockResponse);

      const { streamWithAuth } = await import('@/shared/api/client/fetchClient');
      
      const response = await streamWithAuth(apiPath('/stream'));
      
      // Verify body is still available for reading
      expect(response.body).toBeDefined();
      expect(response.body).not.toBeNull();
      
      // Read the stream to verify it wasn't consumed
      const reader = response.body!.getReader();
      const { value, done } = await reader.read();
      expect(done).toBe(false);
      expect(new TextDecoder().decode(value)).toContain('data: {"message": "hello"}');
    });

    it('should include credentials by default', async () => {
      const mockResponse = new Response(null, { status: 200 });
      globalThis.fetch = vi.fn().mockResolvedValue(mockResponse);

      const { streamWithAuth } = await import('@/shared/api/client/fetchClient');
      
      await streamWithAuth(apiPath('/stream'));
      
      expect(globalThis.fetch).toHaveBeenCalledWith(
        apiPath('/stream'),
        expect.objectContaining({
          credentials: 'include',
        })
      );
    });

    it('should merge custom init options with defaults', async () => {
      const mockResponse = new Response(null, { status: 200 });
      globalThis.fetch = vi.fn().mockResolvedValue(mockResponse);

      const { streamWithAuth } = await import('@/shared/api/client/fetchClient');
      
      await streamWithAuth(apiPath('/stream'), {
        headers: {
          'Accept': 'text/event-stream',
          'X-Custom-Header': 'custom-value',
        },
        method: 'GET',
      });

      expect(globalThis.fetch).toHaveBeenCalledWith(
        apiPath('/stream'),
        expect.objectContaining({
          credentials: 'include', // Default
          headers: expect.any(Headers),
          method: 'GET',
        })
      );
      const [, init] = vi.mocked(globalThis.fetch).mock.calls[0];
      const headers = (init as RequestInit).headers as Headers;
      expect(headers.get('Accept')).toBe('text/event-stream');
      expect(headers.get('X-Custom-Header')).toBe('custom-value');
    });

    it('should preserve Response properties (status, headers, ok)', async () => {
      const mockResponse = new Response(null, {
        status: 200,
        statusText: 'OK',
        headers: { 
          'Content-Type': 'text/event-stream',
          'Cache-Control': 'no-cache',
        },
      });
      globalThis.fetch = vi.fn().mockResolvedValue(mockResponse);

      const { streamWithAuth } = await import('@/shared/api/client/fetchClient');
      
      const response = await streamWithAuth(apiPath('/stream'));
      
      expect(response.ok).toBe(true);
      expect(response.status).toBe(200);
      expect(response.headers.get('Content-Type')).toBe('text/event-stream');
    });
  });

  describe('error handling - non-ok responses', () => {
    it('should throw FetchError on 401 response without consuming body', async () => {
      const mockBody = new ReadableStream({
        start(controller) {
          controller.enqueue(new TextEncoder().encode('{"error": "unauthorized"}'));
          controller.close();
        },
      });
      
      const mockResponse = new Response(mockBody, {
        status: 401,
        statusText: 'Unauthorized',
      });
      
      // Track if body was read
      let bodyRead = false;
      const originalGetReader = mockResponse.body!.getReader.bind(mockResponse.body);
      vi.spyOn(mockResponse.body!, 'getReader').mockImplementation(() => {
        bodyRead = true;
        return originalGetReader();
      });

      globalThis.fetch = vi.fn().mockResolvedValue(mockResponse);

      const { streamWithAuth, FetchError } = await import('@/shared/api/client/fetchClient');
      
      await expect(streamWithAuth(apiPath('/stream'))).rejects.toThrow(FetchError);
      
      // Body should NOT be consumed by streamWithAuth
      expect(bodyRead).toBe(false);
    });

    it('should throw FetchError on 500 response', async () => {
      const mockResponse = new Response(null, {
        status: 500,
        statusText: 'Internal Server Error',
      });
      globalThis.fetch = vi.fn().mockResolvedValue(mockResponse);

      const { streamWithAuth, FetchError } = await import('@/shared/api/client/fetchClient');
      
      await expect(streamWithAuth(apiPath('/stream'))).rejects.toThrow(FetchError);
    });

    it('should include status in FetchError', async () => {
      const mockResponse = new Response(null, {
        status: 403,
        statusText: 'Forbidden',
      });
      globalThis.fetch = vi.fn().mockResolvedValue(mockResponse);

      const { streamWithAuth, FetchError } = await import('@/shared/api/client/fetchClient');
      
      try {
        await streamWithAuth(apiPath('/stream'));
        expect.fail('Should have thrown');
      } catch (error) {
        expect(error).toBeInstanceOf(FetchError);
        if (error instanceof FetchError) {
          expect(error.status).toBe(403);
        }
      }
    });

    it('should include Response in FetchError for status inspection', async () => {
      const mockResponse = new Response(null, {
        status: 404,
        statusText: 'Not Found',
      });
      globalThis.fetch = vi.fn().mockResolvedValue(mockResponse);

      const { streamWithAuth, FetchError } = await import('@/shared/api/client/fetchClient');
      
      try {
        await streamWithAuth(apiPath('/stream'));
        expect.fail('Should have thrown');
      } catch (error) {
        expect(error).toBeInstanceOf(FetchError);
        if (error instanceof FetchError) {
          expect(error.response).toBeDefined();
          expect(error.response?.status).toBe(404);
        }
      }
    });
  });

  describe('network errors', () => {
    it('should throw FetchError on network failure', async () => {
      const networkError = new TypeError('Failed to fetch');
      globalThis.fetch = vi.fn().mockRejectedValue(networkError);

      const { streamWithAuth, FetchError } = await import('@/shared/api/client/fetchClient');
      
      await expect(streamWithAuth(apiPath('/stream'))).rejects.toThrow(FetchError);
    });

    it('should have normalized error info on network failure', async () => {
      const networkError = new TypeError('NetworkError when attempting to fetch resource');
      globalThis.fetch = vi.fn().mockRejectedValue(networkError);

      const { streamWithAuth, FetchError } = await import('@/shared/api/client/fetchClient');
      
      try {
        await streamWithAuth(apiPath('/stream'));
        expect.fail('Should have thrown');
      } catch (error) {
        expect(error).toBeInstanceOf(FetchError);
        if (error instanceof FetchError) {
          expect(error.normalized).toBeDefined();
          expect(error.normalized.userMessage).toBeDefined();
          // Should NOT have status since it's a network error
          expect(error.status).toBeUndefined();
        }
      }
    });

    it('should handle AbortError from AbortController', async () => {
      const abortError = new DOMException('Aborted', 'AbortError');
      globalThis.fetch = vi.fn().mockRejectedValue(abortError);

      const { streamWithAuth, FetchError } = await import('@/shared/api/client/fetchClient');
      
      await expect(streamWithAuth(apiPath('/stream'))).rejects.toThrow(FetchError);
    });
  });

  describe('request configuration', () => {
    it('should allow custom signal for abort', async () => {
      const mockResponse = new Response(null, { status: 200 });
      globalThis.fetch = vi.fn().mockResolvedValue(mockResponse);

      const { streamWithAuth } = await import('@/shared/api/client/fetchClient');
      
      const controller = new AbortController();
      await streamWithAuth(apiPath('/stream'), { signal: controller.signal });
      
      expect(globalThis.fetch).toHaveBeenCalledWith(
        apiPath('/stream'),
        expect.objectContaining({
          signal: controller.signal,
        })
      );
    });

    it('should accept full URL strings', async () => {
      const mockResponse = new Response(null, { status: 200 });
      globalThis.fetch = vi.fn().mockResolvedValue(mockResponse);

      const { streamWithAuth } = await import('@/shared/api/client/fetchClient');
      
      await streamWithAuth('https://api.example.com/stream');
      
      expect(globalThis.fetch).toHaveBeenCalledWith(
        'https://api.example.com/stream',
        expect.any(Object)
      );
    });

    it('should not override credentials when explicitly set', async () => {
      const mockResponse = new Response(null, { status: 200 });
      globalThis.fetch = vi.fn().mockResolvedValue(mockResponse);

      const { streamWithAuth } = await import('@/shared/api/client/fetchClient');
      
      await streamWithAuth(apiPath('/stream'), { credentials: 'same-origin' });
      
      expect(globalThis.fetch).toHaveBeenCalledWith(
        apiPath('/stream'),
        expect.objectContaining({ credentials: 'same-origin' }),
      );
    });
  });
});

// Both public entry points must exhibit the Axios session contract; only their
// transport mechanics and compatible FetchError wrapper differ.
describe.each([
  ['request', fetchWithAuth],
  ['stream', sendStreamWithAuth],
] as const)('%s session policy', (_name, send) => {
  beforeEach(() => {
    token.mockReset().mockResolvedValue('initial-token');
    vi.spyOn(window, 'dispatchEvent');
  });
  afterEach(() => {
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });
  const invalidations = () => vi.mocked(window.dispatchEvent).mock.calls.filter(([event]) => event.type === 'auth:session-invalidated');

  it('returns a successful response with its body unread', async () => {
    const response = new Response('stream contents');
    globalThis.fetch = vi.fn().mockResolvedValue(response);
    const result = await send(apiPath('/policy'));
    expect(result).toBe(response);
    expect(result.bodyUsed).toBe(false);
    expect(await result.text()).toBe('stream contents');
    expect(new Headers(vi.mocked(fetch).mock.calls[0][1]?.headers).get('Authorization')).toBe('Bearer initial-token');
    expect(invalidations()).toHaveLength(0);
  });

  it('refreshes once and retries with the original body, signal and caller headers', async () => {
    token.mockResolvedValueOnce('expired').mockResolvedValueOnce('renewed');
    globalThis.fetch = vi.fn().mockResolvedValueOnce(new Response('old failure', { status: 401 })).mockResolvedValueOnce(new Response('result'));
    const controller = new AbortController();
    const body = JSON.stringify({ message: 'hello' });
    const result = await send(apiPath('/policy'), { method: 'POST', body, headers: { 'X-Context': 'kept' }, signal: controller.signal });
    expect(result.bodyUsed).toBe(false);
    expect(fetch).toHaveBeenCalledTimes(2);
    const first = vi.mocked(fetch).mock.calls[0][1]!;
    const retry = vi.mocked(fetch).mock.calls[1][1]!;
    expect(new Headers(first.headers).get('Authorization')).toBe('Bearer expired');
    expect(new Headers(retry.headers).get('Authorization')).toBe('Bearer renewed');
    expect(new Headers(retry.headers).get('X-Context')).toBe('kept');
    expect(retry.body).toBe(body);
    expect(retry.signal).toBe(controller.signal);
    expect(token.mock.calls).toEqual([[], [{ forceRefresh: true }]]);
    expect(invalidations()).toHaveLength(0);
  });

  it.each(['second-401', 'interaction', 'missing-token'] as const)('invalidates once for %s', async (outcome) => {
    token.mockResolvedValueOnce('expired');
    if (outcome === 'interaction') token.mockRejectedValueOnce(new AuthInteractionRequiredError());
    else token.mockResolvedValueOnce(outcome === 'missing-token' ? null : 'renewed');
    globalThis.fetch = vi.fn().mockImplementation(() => Promise.resolve(new Response('unauthorized', { status: 401 })));
    await expect(send(apiPath('/policy'))).rejects.toMatchObject({ status: 401, normalized: { original: { metadata: { authSessionInvalidated: true } } } });
    expect(fetch).toHaveBeenCalledTimes(outcome === 'second-401' ? 2 : 1);
    expect(token).toHaveBeenCalledTimes(2);
    expect(invalidations()).toHaveLength(1);
  });

  it('invalidates on interactive initial token failure without making a request', async () => {
    const error = new AuthInteractionRequiredError();
    token.mockRejectedValue(error);
    globalThis.fetch = vi.fn();
    await expect(send(apiPath('/policy'))).rejects.toMatchObject({ normalized: { original: error } });
    expect(fetch).not.toHaveBeenCalled();
    expect(invalidations()).toHaveLength(1);
  });

  it.each(['refresh', 'retry-network'] as const)('preserves the session and diagnostic for %s failure', async (phase) => {
    const error = new NetworkError('Temporarily unavailable');
    token.mockResolvedValueOnce('expired');
    if (phase === 'refresh') token.mockRejectedValueOnce(error);
    else token.mockResolvedValueOnce('renewed');
    globalThis.fetch = vi.fn().mockResolvedValueOnce(new Response(null, { status: 401 })).mockRejectedValueOnce(error);
    await expect(send(apiPath('/policy'))).rejects.toMatchObject({ normalized: { original: error } });
    expect(fetch).toHaveBeenCalledTimes(phase === 'refresh' ? 1 : 2);
    expect(invalidations()).toHaveLength(0);
  });

  it.each([403, 500])('does not renew or invalidate for HTTP %s', async (status) => {
    globalThis.fetch = vi.fn().mockResolvedValue(new Response(null, { status }));
    await expect(send(apiPath('/policy'))).rejects.toMatchObject({ status });
    expect(token).toHaveBeenCalledTimes(1);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(invalidations()).toHaveLength(0);
  });

  it.each(['https://external.example.com/policy', '//external.example.com/policy'])('does not attach Sonic credentials or invalidate on an external 401: %s', async (url) => {
    globalThis.fetch = vi.fn().mockResolvedValue(new Response(null, { status: 401 }));
    await expect(send(url)).rejects.toMatchObject({ status: 401 });
    expect(new Headers(vi.mocked(fetch).mock.calls[0][1]?.headers).has('Authorization')).toBe(false);
    expect(token).not.toHaveBeenCalled();
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(invalidations()).toHaveLength(0);
  });

  it.each(['initial', 'refresh'] as const)('stops during %s token acquisition, ignoring a late interaction error', async (phase) => {
    let rejectToken!: (error: unknown) => void;
    const pending = new Promise<string | null>((_resolve, reject) => { rejectToken = reject; });
    token.mockReset();
    if (phase === 'refresh') token.mockResolvedValueOnce('expired');
    token.mockReturnValueOnce(pending);
    globalThis.fetch = vi.fn().mockResolvedValue(new Response(null, { status: 401 }));
    const controller = new AbortController();
    const work = send(apiPath('/policy'), { signal: controller.signal });
    const assertion = expect(work).rejects.toMatchObject({ normalized: { original: { name: 'AbortError' } } });
    await vi.waitFor(() => expect(token).toHaveBeenCalledTimes(phase === 'refresh' ? 2 : 1));
    controller.abort();
    await assertion;
    rejectToken(new AuthInteractionRequiredError());
    await Promise.resolve();
    expect(fetch).toHaveBeenCalledTimes(phase === 'refresh' ? 1 : 0);
    expect(invalidations()).toHaveLength(0);
  });

  it('does no work when already cancelled', async () => {
    const controller = new AbortController();
    controller.abort();
    globalThis.fetch = vi.fn();
    await expect(send(apiPath('/policy'), { signal: controller.signal })).rejects.toMatchObject({ normalized: { original: { name: 'AbortError' } } });
    expect(token).not.toHaveBeenCalled();
    expect(fetch).not.toHaveBeenCalled();
    expect(invalidations()).toHaveLength(0);
  });

  it('stops a cancelled retry without invalidation or another request', async () => {
    const controller = new AbortController();
    token.mockResolvedValueOnce('expired').mockResolvedValueOnce('renewed');
    globalThis.fetch = vi.fn().mockResolvedValueOnce(new Response(null, { status: 401 })).mockImplementationOnce(() => {
      controller.abort();
      return Promise.reject(controller.signal.reason);
    });
    await expect(send(apiPath('/policy'), { signal: controller.signal })).rejects.toMatchObject({ normalized: { original: { name: 'AbortError' } } });
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(token).toHaveBeenCalledTimes(2);
    expect(invalidations()).toHaveLength(0);
  });

  it('preserves a streaming upload instead of replaying it', async () => {
    const body = new ReadableStream({ start(controller) { controller.close(); } });
    globalThis.fetch = vi.fn().mockResolvedValue(new Response(null, { status: 401 }));
    await expect(send(apiPath('/policy'), { method: 'POST', body })).rejects.toMatchObject({ status: 401 });
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(token).toHaveBeenCalledTimes(2);
    expect(invalidations()).toHaveLength(0);
  });
});

describe('Request inputs', () => {
  beforeEach(() => { token.mockReset().mockResolvedValue('token'); });
  afterEach(() => { globalThis.fetch = originalFetch; vi.restoreAllMocks(); });

  it('retains Request headers, credentials and cancellation', async () => {
    const controller = new AbortController();
    const request = new Request(new URL(apiPath('/policy'), window.location.origin), { headers: { 'X-Context': 'source' }, credentials: 'omit', signal: controller.signal });
    globalThis.fetch = vi.fn().mockResolvedValue(new Response('ok'));
    await fetchWithAuth(request);
    const options = vi.mocked(fetch).mock.calls[0][1]!;
    expect(options.credentials).toBe('omit');
    expect(options.signal).toBe(request.signal);
    expect(new Headers(options.headers).get('X-Context')).toBe('source');
  });

  it('does not reuse a Request body consumed by the first send', async () => {
    const request = new Request(new URL(apiPath('/policy'), window.location.origin), { method: 'POST', body: 'one-use input' });
    globalThis.fetch = vi.fn().mockImplementation(async (input, options) => {
      const sent = new Request(input, options);
      expect(await sent.text()).toBe('one-use input');
      return new Response(null, { status: 401 });
    });
    await expect(fetchWithAuth(request)).rejects.toMatchObject({ status: 401 });
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it('replays an explicit body override without copying an unknown Request stream', async () => {
    const request = new Request(new URL(apiPath('/policy'), window.location.origin), { method: 'POST', body: 'unused source' });
    let attempts = 0;
    globalThis.fetch = vi.fn().mockImplementation(async (input, options) => {
      const sent = new Request(input, options);
      expect(await sent.text()).toBe('replayable override');
      return new Response(null, { status: ++attempts === 1 ? 401 : 200 });
    });
    await expect(fetchWithAuth(request, { body: 'replayable override' })).resolves.toMatchObject({ status: 200 });
    expect(fetch).toHaveBeenCalledTimes(2);
  });
});
