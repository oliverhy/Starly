import { webSocket } from '@kit.NetworkKit';
import { DeepSeekRequest, DeepSeekSink } from '../model/DeepSeekModels';

// Debug-only loopback channel. It has no access to the normal pairing store.
class DeepSeekLabClient {
  private endpoint: string = '';
  private socket: webSocket.WebSocket | null = null;
  private listener: DeepSeekSink | null = null;
  private serial: number = 0;
  private ready: boolean = false;

  configure(port: number, key: string): boolean {
    if (!Number.isInteger(port) || port < 1024 || port > 65535 || !/^[a-f0-9]{48}$/.test(key)) return false;
    this.disconnect();
    this.endpoint = `ws://127.0.0.1:${port}/deepseek/${key}`;
    return true;
  }

  isConfigured(): boolean { return this.endpoint.length > 0; }

  route(): string { return this.ready ? `lab:${this.serial}` : ''; }

  observe(listener: DeepSeekSink | null): void { this.listener = listener; }

  connect(): void {
    if (!this.endpoint || this.socket !== null) return;
    const socket = webSocket.createWebSocket();
    this.socket = socket;
    this.serial++;
    socket.on('message', (error, data): void => {
      if (error && error.code !== 0 || this.socket !== socket || typeof data !== 'string') return;
      try {
        const frame = JSON.parse(data) as Record<string, Object>;
        const type = String(frame['type'] ?? '');
        if (type === 'dsh_ready' && frame['dshProtocol'] === 1) {
          this.ready = true;
        } else if (this.ready && type.startsWith('dsh_')) {
          this.listener?.(frame);
        }
      } catch (_error) {
      }
    });
    socket.on('close', (): void => {
      if (this.socket === socket) { this.socket = null; this.ready = false; }
    });
    socket.on('error', (): void => {
      if (this.socket === socket) this.disconnect();
    });
    socket.connect(this.endpoint).catch((): void => { if (this.socket === socket) this.disconnect(); });
  }

  async send(message: DeepSeekRequest): Promise<boolean> {
    if (!this.ready || this.socket === null) return false;
    return await this.socket.send(JSON.stringify(message)).catch((): boolean => false);
  }

  disconnect(): void {
    const socket = this.socket;
    this.ready = false;
    this.socket = null;
    if (socket !== null) socket.close().catch((): void => {});
  }

  clear(): void { this.disconnect(); this.endpoint = ''; }
}

const deepSeekLabClient = new DeepSeekLabClient();
export default deepSeekLabClient;
