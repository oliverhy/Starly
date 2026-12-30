import { PairingConfig } from '../model/PairingConfig';
import gatewayCryptoService from './GatewayCryptoService';

// An authenticated move is only for the currently selected, already paired
// computer. Do not bootstrap trust, accept an invitation or reset counters.
export function canMoveGateway(config: PairingConfig, bridgeId: string): boolean {
  const pinned = config.gatewayVerifiedPeerKeys[bridgeId] ?? '';
  return bridgeId.length > 0 && config.targetDeviceId === bridgeId &&
    config.hasLan() && config.hasGateway() && config.gatewayDeviceCredential.length >= 32 &&
    config.gatewayPrivateKey.length > 0 && config.gatewayPublicKey.length > 0 &&
    config.gatewayUrl.startsWith('wss://') && pinned.length > 0 &&
    config.gatewayPeerPublicKeys[bridgeId] === pinned;
}

function validEndpoint(url: string): boolean {
  if (url.length > 298 || url !== url.trim()) return false;
  const parts = /^wss:\/\/([a-z0-9.-]{1,253})(?::([1-9][0-9]{0,4}))?\/ws$/.exec(url);
  if (parts === null || (parts[2] && Number(parts[2]) > 65535)) return false;
  const labels = parts[1].split('.');
  return labels.length >= 2 && labels.every((s: string): boolean =>
    /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$/.test(s));
}

export async function verifiedGatewayMove(config: PairingConfig, challenge: string,
  sealed: Record<string, Object>): Promise<string> {
  const bridgeId = config.targetDeviceId;
  if (!/^[a-f0-9]{32}$/.test(challenge) || !canMoveGateway(config, bridgeId) ||
    sealed['senderDeviceId'] !== bridgeId || sealed['version'] !== 2 || sealed['counter'] !== 1 ||
    typeof sealed['ciphertext'] !== 'string' || String(sealed['ciphertext']).length > 4096) return '';
  const temp = new PairingConfig();
  temp.pairingId = 'starly-lan-endpoint-v1:' + challenge;
  temp.deviceId = config.deviceId;
  temp.gatewayPrivateKey = config.gatewayPrivateKey;
  temp.gatewayPublicKey = config.gatewayPublicKey;
  temp.gatewayVerifiedPeerKeys[bridgeId] = config.gatewayVerifiedPeerKeys[bridgeId];
  temp.gatewayPeerPublicKeys[bridgeId] = config.gatewayVerifiedPeerKeys[bridgeId];
  const pairingId = config.pairingId;
  const move = await gatewayCryptoService.decrypt(sealed, temp);
  if (!canMoveGateway(config, bridgeId) || config.deviceId !== temp.deviceId ||
    config.gatewayPrivateKey !== temp.gatewayPrivateKey || config.gatewayPublicKey !== temp.gatewayPublicKey ||
    config.gatewayVerifiedPeerKeys[bridgeId] !== temp.gatewayVerifiedPeerKeys[bridgeId] ||
    config.pairingId !== pairingId || move['type'] !== 'gateway_move' ||
    move['challenge'] !== challenge || move['phoneId'] !== temp.deviceId ||
    move['pairingId'] !== pairingId || typeof move['fromUrl'] !== 'string' || typeof move['url'] !== 'string') return '';
  const from = String(move['fromUrl']);
  const next = String(move['url']);
  if (!validEndpoint(from) || !validEndpoint(next) ||
    from.replace(':443/ws', '/ws') !== config.gatewayUrl.replace(':443/ws', '/ws') ||
    next.replace(':443/ws', '/ws') === config.gatewayUrl.replace(':443/ws', '/ws')) return '';
  return next;
}
