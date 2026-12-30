import { describe, it, expect } from '@ohos/hypium';
import { PairingConfig, parsePairingUri } from '../main/ets/model/PairingConfig';
import {
  isCodexTerminalStatus, normalizeCodexDetailStatus, resolveCodexDisplayStatus, parseCodexSnapshot
} from '../main/ets/model/CodexModels';

export default function localUnitTest() {
  describe('PairingConfig', () => {
    it('snapshotWarningDoesNotInvalidateTaskList', 0, () => {
      const snapshot = parseCodexSnapshot({
        available: true, warning: '订阅用量读取失败',
        threads: [{ id: 'task-1' }], quota: {}
      });
      expect(snapshot.available).assertTrue();
      expect(snapshot.warning).assertEqual('订阅用量读取失败');
      expect(snapshot.threads.length).assertEqual(1);
      expect(snapshot.quota.remainingPercent).assertEqual(-1);
      expect(snapshot.quota.resetCredits).assertEqual(-1);
    });

    it('snapshotAcceptsAuthoritativeEmptyListAndZeroQuota', 0, () => {
      const snapshot = parseCodexSnapshot({
        available: true, threads: [], quota: { remainingPercent: 0, resetCredits: 0 }
      });
      expect(snapshot.available).assertTrue();
      expect(snapshot.warning).assertEqual('');
      expect(snapshot.threads.length).assertEqual(0);
      expect(snapshot.quota.remainingPercent).assertEqual(0);
      expect(snapshot.quota.resetCredits).assertEqual(0);
    });

    it('acceptsCompleteConfig', 0, () => {
      const config = new PairingConfig();
      config.host = '192.168.1.8';
      config.port = 8765;
      config.token = '1234567890abcdef';
      expect(config.isComplete()).assertTrue();
      expect(config.getWebSocketUrl()).assertContain('192.168.1.8:8765');
    });

    it('parsesPairingUri', 0, () => {
      const parsed = parsePairingUri(
        'starly://pair?host=192.168.1.8&port=8766&token=1234567890abcdef'
      );
      expect(parsed === null).assertFalse();
      expect(parsed?.host).assertEqual('192.168.1.8');
      expect(parsed?.port).assertEqual(8766);
    });

    it('rejectsMalformedPairingUri', 0, () => {
      expect(parsePairingUri('https://example.com') === null).assertTrue();
      expect(parsePairingUri('starly://pair?host=1.2.3.4') === null).assertTrue();
    });

    it('completedCodexStatusOverridesPendingState', 0, () => {
      expect(isCodexTerminalStatus('idle')).assertTrue();
      expect(isCodexTerminalStatus('systemError')).assertTrue();
      expect(isCodexTerminalStatus('active')).assertFalse();
      expect(isCodexTerminalStatus('notLoaded')).assertFalse();
      expect(resolveCodexDisplayStatus('idle', true)).assertEqual('idle');
      expect(resolveCodexDisplayStatus('systemError', true)).assertEqual('systemError');
      expect(resolveCodexDisplayStatus('notLoaded', true)).assertEqual('active');
      expect(resolveCodexDisplayStatus('active', true)).assertEqual('active');
    });

    it('emptyActiveTurnClearsStaleActiveStatus', 0, () => {
      expect(normalizeCodexDetailStatus('active', '')).assertEqual('idle');
      expect(normalizeCodexDetailStatus('idle', '')).assertEqual('idle');
      expect(normalizeCodexDetailStatus('idle', 'turn-1')).assertEqual('active');
    });
  });
}
