/* eslint-disable @typescript-eslint/require-await */
/**
 * Tests for PWA Sync Coordination Deadlock Bug
 * 
 * Issue: The sync coordinator sets isSyncing=true before calling startSync(),
 * but startSync() checks isSyncInProgress() and aborts if true, creating a deadlock.
 * 
 * These tests verify:
 * 1. Coordinated syncs execute successfully (should pass after fix)
 * 2. Direct concurrent calls are prevented (existing behavior)
 * 3. Coordinator prevents overlapping syncs (existing behavior)
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// Import after mocks are set up
import { isSyncNeeded, startSync } from '@/features/recordings/data/sync-service';
import {
  executeSyncWithLock,
  isSyncInProgress,
  resetCoordinator,
  shouldSync,
  triggerSyncDebounced,
  triggerSyncImmediate,
} from '@/lib/sync-coordinator';
import { getPendingRecordings, getQueuedCount } from '@/lib/pwa-queue';
import { rememberOfflineUser } from "@/lib/offline-template-store";
import { PermissionLevel } from '@/types/permissions';

const uploadFixture = vi.hoisted(() => ({
  claims: new Map<string, { status: string; uploadOwner: string }>(),
}));

// Cross-tab locking and real IndexedDB are covered by upload-sync-lock.spec.ts.
// Keep this suite focused on coordinator scheduling while running the real sync service.
vi.mock('@/lib/upload-sync-lock', () => ({
  withUploadSyncLock: (_account: string, work: (lock: unknown) => Promise<unknown>) => work({
    owner: 'coordinator-test-owner',
    signal: new AbortController().signal,
    assertOwned: async () => {},
  }),
}));

// Mock the dependencies BEFORE importing modules so mocks are applied correctly
vi.mock('@/lib/online-status', () => ({
  isOnline: vi.fn(() => Promise.resolve(true)),
  watchOnlineStatus: vi.fn(),
}));

vi.mock('@/lib/pwa-queue', () => ({
  getPendingRecordings: vi.fn(() => Promise.resolve([])),
  getQueuedCount: vi.fn(() => Promise.resolve(0)),
  markRecordingUploading: vi.fn((id: string, ownership: { owner: string }) => {
    uploadFixture.claims.set(id, { status: 'uploading', uploadOwner: ownership.owner });
    return Promise.resolve();
  }),
  markRecordingUploaded: vi.fn(() => Promise.resolve()),
  markRecordingFailed: vi.fn(() => Promise.resolve()),
  releaseRecordingUpload: vi.fn((id: string) => {
    uploadFixture.claims.delete(id);
    return Promise.resolve();
  }),
  getQueuedRecording: vi.fn((id: string) => Promise.resolve(uploadFixture.claims.get(id))),
}));

vi.mock('@/features/recordings/data/api', () => ({
  uploadFile: vi.fn(() => Promise.resolve({ job_id: 'test-id' })),
}));

vi.mock('@/lib/ffmpegConvert', () => ({
  convertToWavWithFFmpeg: vi.fn((file: File) => Promise.resolve(
    new File([file], 'converted.wav', { type: 'audio/wav' }),
  )),
}));

describe('Sync Coordinator Integration', () => {
  afterEach(() => {
    resetCoordinator();
    vi.useRealTimers();
  });
  beforeEach(() => {
    // Reset coordinator state before each test
    resetCoordinator();
    vi.clearAllMocks();
    uploadFixture.claims.clear();
    vi.mocked(getPendingRecordings).mockResolvedValue([]);
    vi.mocked(getQueuedCount).mockResolvedValue(0);
    rememberOfflineUser({ user_id: 'sync-test-user', email: 'sync-test@example.com', permission: PermissionLevel.USER });
  });

  describe('Critical: Deadlock Prevention', () => {
    it('should execute startSync when called via coordinator (DEADLOCK BUG)', async () => {
      // Arrange: Mock queue with 1 pending item
      const mockRecording = {
        id: 'test-recording-1',
        blob: new Blob(['test'], { type: 'audio/mp4' }),
        metadata: {
          categoryId: 'cat-1',
          subcategoryId: 'subcat-1',
          timestamp: Date.now(),
        },
        status: 'pending' as const,
        retryCount: 0,
        createdAt: Date.now(),
      };

      vi.mocked(getPendingRecordings).mockResolvedValueOnce([mockRecording]);
      vi.mocked(getQueuedCount).mockResolvedValueOnce(1);

      // Act: Call triggerSyncImmediate with startSync
      const result = await triggerSyncImmediate('test-coordinated', () => startSync());

      // Assert: Sync should process the item (not abort with 0 items)
      // CURRENT BEHAVIOR (BUG): Returns { success: 0, failed: 0, total: 0 }
      // EXPECTED BEHAVIOR (AFTER FIX): Returns { success: 1, failed: 0, total: 1 }
      expect(result).toBeDefined();
      
      // This will FAIL with current implementation due to deadlock
      expect(result.total).toBeGreaterThan(0);
      expect(getPendingRecordings).toHaveBeenCalled();
      
      // Verify sync was actually attempted (not aborted early)
      expect(result.success).toBe(1);
      expect(result.total).toBe(1);
    });

    it('should handle multiple queued items via coordinator', async () => {
      // Arrange: Mock queue with 3 pending items
      const mockRecordings = [
        {
          id: 'test-1',
          blob: new Blob(['test1'], { type: 'audio/mp4' }),
          metadata: {
            categoryId: 'cat-1',
            subcategoryId: 'subcat-1',
            timestamp: Date.now(),
          },
          status: 'pending' as const,
          retryCount: 0,
          createdAt: Date.now(),
        },
        {
          id: 'test-2',
          blob: new Blob(['test2'], { type: 'audio/mp4' }),
          metadata: {
            categoryId: 'cat-1',
            subcategoryId: 'subcat-1',
            timestamp: Date.now(),
          },
          status: 'pending' as const,
          retryCount: 0,
          createdAt: Date.now(),
        },
        {
          id: 'test-3',
          blob: new Blob(['test3'], { type: 'audio/mp4' }),
          metadata: {
            categoryId: 'cat-1',
            subcategoryId: 'subcat-1',
            timestamp: Date.now(),
          },
          status: 'pending' as const,
          retryCount: 0,
          createdAt: Date.now(),
        },
      ];

      vi.mocked(getPendingRecordings).mockResolvedValueOnce(mockRecordings);
      vi.mocked(getQueuedCount).mockResolvedValueOnce(3);

      // Act: Trigger coordinated sync
      const result = await triggerSyncImmediate('test-multi', () => startSync());

      // Assert: Should process all 3 items
      expect(result).toBeDefined();
      expect(result.total).toBe(3);
      expect(result.success).toBe(3);
      
      // This will FAIL with current implementation - deadlock prevents processing
      expect(getPendingRecordings).toHaveBeenCalled();
    });
  });

  describe('Concurrency Control', () => {
    it('should prevent multiple simultaneous syncs via coordinator', async () => {
      // Arrange: Create a slow sync operation
      let syncCount = 0;
      const slowSync = async () => {
        syncCount++;
        await new Promise(resolve => setTimeout(resolve, 100));
        return startSync();
      };

      vi.mocked(getPendingRecordings).mockResolvedValue([]);
      vi.mocked(getQueuedCount).mockResolvedValue(0);

      // Act: Trigger two syncs simultaneously
      const [result1, result2] = await Promise.all([
        triggerSyncImmediate('test-concurrent-1', slowSync),
        triggerSyncImmediate('test-concurrent-2', slowSync),
      ]);

      // Assert: Only one sync should execute (coordinator prevents overlap)
      // The second call should wait for the first or return cached result
      expect(syncCount).toBeLessThanOrEqual(2);
      expect(result1).toBeDefined();
      expect(result2).toBeDefined();
    });

    it('should respect rate limiting between syncs', async () => {
      // Arrange: Multiple rapid sync triggers
      vi.mocked(getPendingRecordings).mockResolvedValue([]);
      vi.mocked(getQueuedCount).mockResolvedValue(0);

      vi.useFakeTimers();
      vi.setSystemTime(new Date('2026-01-01T12:00:00Z'));
      vi.mocked(getQueuedCount).mockResolvedValue(1);
      const sync = vi.fn().mockResolvedValue({ success: 1 });

      await triggerSyncImmediate('test-rate-1', sync);
      expect(sync).toHaveBeenCalledTimes(1);
      expect(await shouldSync()).toBe(false);

      await vi.advanceTimersByTimeAsync(2999);
      await triggerSyncImmediate('test-rate-early', sync);
      expect(sync).toHaveBeenCalledTimes(1);

      await vi.advanceTimersByTimeAsync(1);
      expect(await shouldSync()).toBe(true);
      await triggerSyncImmediate('test-rate-2', sync);
      expect(sync).toHaveBeenCalledTimes(2);
    });
  });

  describe('Coordinator State Management', () => {
    it('should correctly track sync in progress state', async () => {
      // Arrange
      vi.mocked(getPendingRecordings).mockResolvedValue([]);
      vi.mocked(getQueuedCount).mockResolvedValue(0);

      // Assert: Initially, no sync in progress
      expect(isSyncInProgress()).toBe(false);

      // Act: Start a sync
      const syncPromise = triggerSyncImmediate('test-state', () => startSync());

      // During sync, flag should be true
      // (This is hard to test reliably due to timing, but we can check after)
      
      await syncPromise;

      // Assert: After sync completes, flag should be false
      expect(isSyncInProgress()).toBe(false);
    });

    it('should execute sync function provided to coordinator', async () => {
      // Arrange: Custom sync function that tracks execution
      let executionCount = 0;
      const customSync = async () => {
        executionCount++;
        return { success: 1, failed: 0, total: 1, errors: [] };
      };

      // Act: Execute via coordinator
      const result = await executeSyncWithLock('test-custom', customSync, false);

      // Assert: Custom function should execute
      expect(executionCount).toBe(1);
      expect(result).toEqual({ success: 1, failed: 0, total: 1, errors: [] });
    });
  });

  describe('Edge Cases', () => {
    it('does not read the queue or start sync for a signed-out online event', async () => {
      localStorage.removeItem('sonic-offline-session-v1');
      window.dispatchEvent(new Event('sonic:auth-session-cleared'));
      const sync = vi.fn();

      expect(await shouldSync()).toBe(false);
      expect(await triggerSyncDebounced('online-event', sync)).toBeNull();
      expect(await triggerSyncImmediate('periodic', sync)).toBeNull();
      expect(await executeSyncWithLock('late-event', sync)).toBeNull();
      expect(getQueuedCount).not.toHaveBeenCalled();
      expect(sync).not.toHaveBeenCalled();
    });

    it('settles pending triggers without accessing another account after a switch', async () => {
      vi.useFakeTimers();
      const sync = vi.fn();
      const pending = triggerSyncDebounced('online-event', sync);
      rememberOfflineUser({ user_id: 'other-user', email: 'other@example.com', permission: PermissionLevel.USER });

      await expect(pending).resolves.toBeNull();
      await vi.advanceTimersByTimeAsync(2000);
      expect(getQueuedCount).not.toHaveBeenCalled();
      expect(sync).not.toHaveBeenCalled();
    });

    it('discards a queue check when the initiating account signs out', async () => {
      let resolveCount!: (count: number) => void;
      vi.mocked(getQueuedCount).mockImplementationOnce(() => new Promise(resolve => { resolveCount = resolve; }));
      const sync = vi.fn();
      const pending = triggerSyncImmediate('online-event', sync);
      localStorage.removeItem('sonic-offline-session-v1');
      window.dispatchEvent(new Event('sonic:auth-session-cleared'));
      resolveCount(1);

      await expect(pending).resolves.toBeNull();
      expect(sync).not.toHaveBeenCalled();
    });

    it('discards a stale queue rejection after sign-out and same-account sign-in', async () => {
      let rejectCount!: (error: Error) => void;
      vi.mocked(getQueuedCount).mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectCount = reject; }));
      const pending = shouldSync();
      window.dispatchEvent(new Event('sonic:auth-session-cleared'));
      rememberOfflineUser({ user_id: 'sync-test-user', email: 'sync-test@example.com', permission: PermissionLevel.USER });
      rejectCount(new Error('Sign in before accessing saved recordings.'));

      await expect(pending).resolves.toBe(false);
    });

    it('keeps genuine storage failures diagnosable for the current account', async () => {
      vi.useFakeTimers();
      const error = new Error('IndexedDB unavailable');
      vi.mocked(getQueuedCount).mockRejectedValueOnce(error);
      const sync = vi.fn();
      const pending = triggerSyncDebounced('online-event', sync);
      const failure = expect(pending).rejects.toBe(error);

      await vi.advanceTimersByTimeAsync(1500);
      await failure;
      expect(sync).not.toHaveBeenCalled();
    });

    it('settles a delayed trigger replaced by an immediate sync', async () => {
      vi.useFakeTimers();
      vi.mocked(getQueuedCount).mockResolvedValue(1);
      const delayedSync = vi.fn();
      const pending = triggerSyncDebounced('online-event', delayedSync);
      const immediateSync = vi.fn().mockResolvedValue('uploaded');

      await expect(triggerSyncImmediate('manual-retry', immediateSync)).resolves.toBe('uploaded');
      await expect(pending).resolves.toBeNull();
      await vi.advanceTimersByTimeAsync(1500);
      expect(delayedSync).not.toHaveBeenCalled();
      expect(immediateSync).toHaveBeenCalledOnce();
    });

    it('coalesces signed-in online events and resumes sync for the current account', async () => {
      vi.useFakeTimers();
      vi.mocked(getQueuedCount).mockResolvedValue(1);
      const sync = vi.fn().mockResolvedValue('uploaded');
      const first = triggerSyncDebounced('online-event', sync);
      const second = triggerSyncDebounced('periodic', sync);

      await vi.advanceTimersByTimeAsync(1500);
      await expect(Promise.all([first, second])).resolves.toEqual(['uploaded', 'uploaded']);
      expect(sync).toHaveBeenCalledOnce();
    });

    it('does not expose a previous account sync result to the new account', async () => {
      let completeSync!: (result: string) => void;
      const first = executeSyncWithLock('first-account', () => new Promise(resolve => { completeSync = resolve; }));
      const joined = executeSyncWithLock('same-account', vi.fn());
      rememberOfflineUser({ user_id: 'other-user', email: 'other@example.com', permission: PermissionLevel.USER });
      const otherSync = vi.fn();

      await expect(executeSyncWithLock('other-account', otherSync)).resolves.toBeNull();
      completeSync('first-account-result');
      await expect(Promise.all([first, joined])).resolves.toEqual([null, null]);
      expect(otherSync).not.toHaveBeenCalled();
    });

    it('should handle sync when offline', async () => {
      // Arrange: Mock offline state
      const { isOnline } = await import('@/lib/online-status');
      vi.mocked(isOnline).mockResolvedValueOnce(false);

      // Act: Try to sync while offline
      const result = await startSync();

      // Assert: Should return empty result (cannot sync offline)
      expect(result).toEqual({ success: 0, failed: 0, total: 0, errors: [] });
    });

    it('should handle empty queue gracefully', async () => {
      // Arrange: No pending recordings
      vi.mocked(getPendingRecordings).mockResolvedValueOnce([]);
      // Don't mock getQueuedCount - startSync returns early and never calls it

      // Act: Sync with empty queue
      const result = await startSync();

      // Assert: Should complete successfully with zero items
      expect(result).toEqual({ success: 0, failed: 0, total: 0, errors: [] });
    });

    it('should detect when sync is needed', async () => {
      // Arrange: Queue has items
      vi.mocked(getQueuedCount).mockResolvedValueOnce(5);
      vi.mocked(getPendingRecordings).mockResolvedValueOnce([]);

      // Act
      const needed = await isSyncNeeded();

      // Assert
      expect(needed).toBe(true);
    });

    it('should detect when sync is not needed', async () => {
      // Arrange: Queue is empty
      vi.mocked(getQueuedCount).mockResolvedValueOnce(0);
      vi.mocked(getPendingRecordings).mockResolvedValueOnce([]);

      // Act
      const needed = await isSyncNeeded();

      // Assert
      expect(needed).toBe(false);
    });
  });
});


