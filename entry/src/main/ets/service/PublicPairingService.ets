import { webSocket } from '@kit.NetworkKit';
import { PairingConfig, PublicPairingRequest } from '../model/PairingConfig';
import gatewayCryptoService from './GatewayCryptoService';

class PublicPairingJoinMessage {
  type: string = 'gateway_pairing_join';
  pairingProtocol: number = 2;
  sessionId: string = '';
  secret: string = '';
  code: string = '';
  deviceId: string = '';
  devicePublicKey: string = '';
  displayName: string = 'Starly HarmonyOS';
}

export type PublicPairingStatusCallback = (message: string, verificationCode: string) => void;

class PublicPairingService {
  private confirmAction: (() => void) | null = null;

  confirmFingerprints(): void {
    this.confirmAction?.();
  }

  async createIdentity(): Promise<PairingConfig> {
    const config = new PairingConfig();
    config.deviceId = `phone-${Date.now().toString(16)}-${Math.floor(
      Math.random() * 0x7fffffff).toString(16)}`;
    await gatewayCryptoService.ensureIdentity(config);
    return config;
  }

  async openLanInvitation(envelope: Record<string, Object>, senderKey: string,
    identity: PairingConfig): Promise<PublicPairingRequest | null> {
    const sender = String(envelope['senderDeviceId'] ?? '');
    if (!/^lan-invite-[0-9a-f]{32}$/.test(sender) || !/^[A-Za-z0-9+/]{59}=$/.test(senderKey)) {
      return null;
    }
    const temporary = new PairingConfig();
    temporary.deviceId = identity.deviceId;
    temporary.pairingId = 'starly-lan-invite-v1';
    temporary.gatewayPrivateKey = identity.gatewayPrivateKey;
    temporary.gatewayPublicKey = identity.gatewayPublicKey;
    temporary.gatewayPeerPublicKeys[sender] = senderKey;
    const value = await gatewayCryptoService.decrypt(envelope, temporary);
    const request = new PublicPairingRequest();
    request.sessionId = String(value['sessionId'] ?? '');
    request.secret = String(value['secret'] ?? '');
    request.expiresAt = Number(value['expiresAt'] ?? 0);
    request.gatewayUrl = String(value['gatewayUrl'] ?? '');
    const validUrl = /^wss:\/\/(?:[A-Za-z0-9.-]+|\[[0-9a-fA-F:]+\])(?::[0-9]{1,5})?\/ws\?pair=1$/;
    return validUrl.test(request.gatewayUrl) && request.isComplete() ? request : null;
  }

  async pair(request: PublicPairingRequest | null, manualCode: string,
    configuredGatewayUrl: string, statusCallback: PublicPairingStatusCallback,
    identity: PairingConfig | null = null, lanBridgeId: string = ''): Promise<PairingConfig> {
    const pairUrl = request?.gatewayUrl ?? this.pairUrl(configuredGatewayUrl);
    if (!pairUrl.startsWith('wss://') || !pairUrl.endsWith('/ws?pair=1')) {
      throw new Error('请先扫描电脑二维码，或配置有效的公网 Gateway 地址');
    }
    const normalizedCode = manualCode.toUpperCase().replace('-', '').trim();
    if (request === null && normalizedCode.length !== 8) {
      throw new Error('请输入电脑端显示的 8 位公网配对码');
    }
    const config = identity ?? await this.createIdentity();
    config.mode = 'gateway';
    config.gatewayUrl = pairUrl.split('?', 1)[0];

    return await new Promise<PairingConfig>((resolve, reject): void => {
      const socket = webSocket.createWebSocket();
      let settled = false;
      let waitingStarted = false;
      let waitingVerified = false;
      let userConfirmed = false;
      let pendingCompletion: PairingConfig | null = null;
      let expectedPairingId = '';
      let expectedBridgeId = '';
      let expectedBridgeKey = '';
      let messageChain: Promise<void> = Promise.resolve();
      const timeoutId = setTimeout((): void => {
        if (!settled) {
          settled = true;
          this.confirmAction = null;
          socket.close().catch((): boolean => false);
          reject(new Error('公网配对已超时，请在电脑端重新生成配对码'));
        }
      }, 130000);
      const finish = (result: PairingConfig | null, errorMessage: string = ''): void => {
        if (settled) {
          return;
        }
        settled = true;
        clearTimeout(timeoutId);
        this.confirmAction = null;
        socket.close().catch((): boolean => false);
        if (result !== null) {
          resolve(result);
        } else {
          reject(new Error(errorMessage || '公网配对失败'));
        }
      };
      socket.on('open', (error, _value): void => {
        if (error) {
          finish(null, `连接配对服务失败：${error.message}`);
          return;
        }
        const join = new PublicPairingJoinMessage();
        join.sessionId = request?.sessionId ?? '';
        join.secret = request?.secret ?? '';
        join.code = normalizedCode;
        join.deviceId = config.deviceId;
        join.devicePublicKey = config.gatewayPublicKey;
        socket.send(JSON.stringify(join)).catch((): boolean => false);
      });
      const handlePairingMessage = async (value: string): Promise<void> => {
        const message = JSON.parse(value) as Record<string, Object>;
        const type = String(message['type'] ?? '');
        if (type === 'gateway_pairing_waiting') {
          if (waitingStarted || Number(message['pairingProtocol'] ?? 0) !== 2) {
            throw new Error('请先将电脑桥接和网关升级到支持独立核验的版本');
          }
          waitingStarted = true;
          expectedPairingId = String(message['pairingId'] ?? '');
          expectedBridgeId = String(message['targetDeviceId'] ?? '');
          expectedBridgeKey = String(message['targetPublicKey'] ?? '');
          if (!expectedPairingId || !expectedBridgeId || !expectedBridgeKey ||
            (lanBridgeId.length > 0 && expectedBridgeId !== lanBridgeId)) {
            throw new Error('配对身份信息不完整，请更新网关后重试');
          }
          const pcFingerprint = await gatewayCryptoService.deviceKeyFingerprint(expectedBridgeKey);
          const phoneFingerprint = await gatewayCryptoService.deviceKeyFingerprint(config.gatewayPublicKey);
          if (settled) return;
          waitingVerified = true;
          this.confirmAction = (): void => {
            if (settled || userConfirmed) return;
            userConfirmed = true;
            config.gatewayVerifiedPeerKeys[expectedBridgeId] = expectedBridgeKey;
            statusCallback('已确认本机指纹，等待电脑端允许…',
              `电脑指纹：${pcFingerprint}\n手机指纹：${phoneFingerprint}`);
            if (pendingCompletion !== null) finish(pendingCompletion);
          };
          statusCallback('请在两端核对以下指纹，再在桥接电脑上允许。',
            `电脑指纹：${pcFingerprint}\n手机指纹：${phoneFingerprint}`);
          return;
        }
        if (type === 'gateway_pairing_complete') {
          if (!waitingVerified || Number(message['pairingProtocol'] ?? 0) !== 2 ||
            String(message['pairingId'] ?? '') !== expectedPairingId ||
            String(message['deviceId'] ?? '') !== config.deviceId ||
            String(message['targetDeviceId'] ?? '') !== expectedBridgeId ||
            String(message['targetPublicKey'] ?? '') !== expectedBridgeKey) {
            throw new Error('配对身份发生变化，已拒绝连接，请重新核对');
          }
          config.pairingId = expectedPairingId;
          config.gatewayDeviceCredential = String(message['deviceCredential'] ?? '');
          config.targetDeviceId = expectedBridgeId;
          config.gatewayPeerPublicKeys[expectedBridgeId] = expectedBridgeKey;
          if (!config.isComplete()) {
            throw new Error('Gateway 返回的设备凭证不完整');
          }
          if (!userConfirmed) {
            pendingCompletion = config;
            statusCallback('请先核对两个指纹，并在手机端确认。',
              `电脑指纹：${await gatewayCryptoService.deviceKeyFingerprint(expectedBridgeKey)}\n` +
              `手机指纹：${await gatewayCryptoService.deviceKeyFingerprint(config.gatewayPublicKey)}`);
          } else {
            finish(config);
          }
          return;
        }
        if (type === 'gateway_pairing_rejected' || type === 'gateway_pairing_error') {
          finish(null, String(message['message'] ?? '电脑端拒绝了配对'));
        }
      };
      socket.on('message', (error, value): void => {
        if (error || typeof value !== 'string') {
          return;
        }
        messageChain = messageChain.then((): Promise<void> => handlePairingMessage(value)).catch((failure: Error): void => {
          finish(null, failure.message || 'Gateway 返回了无效的配对消息');
        });
      });
      socket.on('error', (error): void => {
        finish(null, `公网配对网络错误：${error.message}`);
      });
      socket.connect(pairUrl).catch((error: Error): void => {
        finish(null, `无法连接公网配对服务：${error.message}`);
      });
    });
  }

  private pairUrl(gatewayUrl: string): string {
    const trimmed = gatewayUrl.trim().split('?', 1)[0].replace(/\/$/, '');
    return trimmed.endsWith('/ws') ? `${trimmed}?pair=1` : `${trimmed}/ws?pair=1`;
  }
}

export default new PublicPairingService();
