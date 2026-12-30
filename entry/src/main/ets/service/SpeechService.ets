import { audio } from '@kit.AudioKit';
import { speechRecognizer } from '@kit.CoreSpeechKit';

export interface SpeechListener {
  onStateChanged(isListening: boolean, message: string): void;
  onResult(text: string, isFinal: boolean): void;
  onError(message: string): void;
}

class SpeechService {
  private engine: speechRecognizer.SpeechRecognitionEngine | null = null;
  private capturer: audio.AudioCapturer | null = null;
  private listener: SpeechListener | null = null;
  private sessionId: string = '';
  private pendingAudio: Uint8Array = new Uint8Array(0);
  private listening: boolean = false;
  private generation: number = 0;

  setListener(listener: SpeechListener | null): void {
    this.listener = listener;
  }

  async start(): Promise<boolean> {
    if (this.listening) {
      return true;
    }
    const generation = ++this.generation;
    await this.resetSession();
    if (generation !== this.generation) return false;
    try {
      this.sessionId = `starly_${Date.now()}`;
      const engine = await speechRecognizer.createEngine({
        language: 'zh-CN',
        online: 1
      });
      if (generation !== this.generation) {
        engine.shutdown();
        return false;
      }
      this.engine = engine;
      const recognitionListener: speechRecognizer.RecognitionListener = {
        onStart: (_sessionId: string, _eventMessage: string): void => {
          if (generation !== this.generation || !this.listening) return;
          this.listener?.onStateChanged(true, '正在聆听');
        },
        onEvent: (_sessionId: string, _eventCode: number, _eventMessage: string): void => {
        },
        onResult: (_sessionId: string, result: speechRecognizer.SpeechRecognitionResult): void => {
          if (generation === this.generation && result.result.length > 0) {
            this.listener?.onResult(result.result, result.isFinal || result.isLast);
          }
        },
        onComplete: (_sessionId: string, _eventMessage: string): void => {
          if (generation !== this.generation) return;
          this.release().catch((): void => {});
          this.listener?.onStateChanged(false, '识别完成');
        },
        onError: (_sessionId: string, errorCode: number, errorMessage: string): void => {
          if (generation !== this.generation) return;
          this.release().catch((): void => {});
          this.listener?.onError(`语音识别失败（${errorCode}）：${errorMessage}`);
        }
      };
      engine.setListener(recognitionListener);

      const options: audio.AudioCapturerOptions = {
        streamInfo: {
          samplingRate: audio.AudioSamplingRate.SAMPLE_RATE_16000,
          channels: audio.AudioChannel.CHANNEL_1,
          sampleFormat: audio.AudioSampleFormat.SAMPLE_FORMAT_S16LE,
          encodingType: audio.AudioEncodingType.ENCODING_TYPE_RAW
        },
        capturerInfo: {
          source: audio.SourceType.SOURCE_TYPE_MIC,
          capturerFlags: 0
        }
      };
      const capturer = await audio.createAudioCapturer(options);
      if (generation !== this.generation) {
        await capturer.release();
        return false;
      }
      this.capturer = capturer;
      this.pendingAudio = new Uint8Array(0);
      capturer.on('readData', (buffer: ArrayBuffer) => {
        if (generation === this.generation) this.writeAudio(buffer);
      });
      engine.startListening({
        sessionId: this.sessionId,
        audioInfo: {
          audioType: 'pcm',
          sampleRate: 16000,
          soundChannel: 1,
          sampleBit: 16
        }
      });
      if (generation !== this.generation) return false;
      await capturer.start();
      if (generation !== this.generation) return false;
      this.listening = true;
      this.listener?.onStateChanged(true, '正在聆听');
      return true;
    } catch (error) {
      if (generation !== this.generation) return false;
      this.listener?.onError(`无法启动语音识别：${JSON.stringify(error)}`);
      await this.release();
      return false;
    }
  }

  async stop(): Promise<void> {
    if (!this.listening) {
      return;
    }
    this.listening = false;
    const generation = this.generation;
    const capturer = this.capturer;
    this.capturer = null;
    if (capturer !== null) await this.releaseCapturer(capturer);
    if (generation !== this.generation) return;
    try {
      this.engine?.finish(this.sessionId);
      if (generation !== this.generation) return;
      this.listener?.onStateChanged(false, '正在整理识别结果');
    } catch (error) {
      if (generation !== this.generation) return;
      this.release().catch((): void => {});
      this.listener?.onError(`结束识别失败：${JSON.stringify(error)}`);
    }
  }

  async release(): Promise<void> {
    // Invalidate callbacks synchronously, even if audio cleanup is delayed.
    this.generation++;
    await this.resetSession();
  }

  private async resetSession(): Promise<void> {
    this.listening = false;
    const capturer = this.capturer;
    this.capturer = null;
    this.shutdownEngine();
    this.pendingAudio = new Uint8Array(0);
    if (capturer !== null) await this.releaseCapturer(capturer);
  }

  private async releaseCapturer(capturer: audio.AudioCapturer): Promise<void> {
    try { capturer.off('readData'); } catch (_error) {}
    try { await capturer.stop(); } catch (_error) {}
    try { await capturer.release(); } catch (_error) {}
  }

  private writeAudio(buffer: ArrayBuffer): void {
    if (!this.listening || this.engine === null) {
      return;
    }
    const incoming = new Uint8Array(buffer);
    const combined = new Uint8Array(this.pendingAudio.length + incoming.length);
    combined.set(this.pendingAudio, 0);
    combined.set(incoming, this.pendingAudio.length);
    let offset = 0;
    while (combined.length - offset >= 1280) {
      try {
        this.engine.writeAudio(this.sessionId, combined.slice(offset, offset + 1280));
      } catch (error) {
        this.release().catch((): void => {});
        this.listener?.onError(`音频传输失败：${JSON.stringify(error)}`);
        return;
      }
      offset += 1280;
    }
    this.pendingAudio = combined.slice(offset);
  }

  private shutdownEngine(): void {
    if (this.engine !== null) {
      try {
        this.engine.shutdown();
      } catch (_error) {
      }
      this.engine = null;
    }
  }
}

export default new SpeechService();
