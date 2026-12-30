import { photoAccessHelper } from '@kit.MediaLibraryKit';
import { image } from '@kit.ImageKit';
import { fileIo, picker as filePicker } from '@kit.CoreFileKit';
import { media } from '@kit.MediaKit';
import { CodexComposerImage } from '../model/CodexComposerDrafts';
import { util } from '@kit.ArkTS';

export interface EncodedImage {
  dataUrl: string;
  mimeType: string;
  byteLength: number;
}

const MAX_IMAGE_BYTES: number = 6 * 1024 * 1024;
const MAX_IMAGE_DIMENSION: number = 2048;

class ImageTransferService {
  async pickImages(limit: number, allowVideo: boolean = false): Promise<string[]> {
    if (limit < 1) return [];
    const picker = new photoAccessHelper.PhotoViewPicker();
    const result = await picker.select({
      MIMEType: allowVideo ? photoAccessHelper.PhotoViewMIMETypes.IMAGE_VIDEO_TYPE :
        photoAccessHelper.PhotoViewMIMETypes.IMAGE_TYPE,
      maxSelectNumber: limit,
      isPhotoTakingSupported: true,
      isOriginalSupported: false
    });
    return result.photoUris;
  }

  async pickFiles(limit: number): Promise<string[]> {
    if (limit < 1) return [];
    return new filePicker.DocumentViewPicker().select({ maxSelectNumber: limit });
  }

  async prepareFile(uri: string, limit: number): Promise<CodexComposerImage> {
    const file = await fileIo.open(uri, fileIo.OpenMode.READ_ONLY);
    try {
      const stat = await fileIo.stat(file.fd);
      if (stat.size <= 0 || stat.size > limit) throw new Error('单文件限局域网 1 GB、公网 200 MB，且不能为空');
      const item = new CodexComposerImage(uri, '', stat.size);
      item.fileName = file.name || decodeURIComponent(uri.split('?')[0].split('/').pop() ?? '');
      if (!item.fileName) throw new Error('无法读取文件名，请重新选择');
      item.transferId = 'file-v1-' + util.generateRandomUUID(true);
      item.isVideo = /\.(mp4|mov|m4v|webm|mkv|avi|3gp)$/i.test(item.fileName);
      if (item.isVideo) {
        try {
          await this.prepareVideo(item, file.fd);
        } catch (_error) {
          // A missing device codec must not prevent sending the original.
        }
      }
      return item;
    } finally {
      await fileIo.close(file);
    }
  }

  private async prepareVideo(item: CodexComposerImage, fd: number): Promise<void> {
    const metadata = await media.createAVMetadataExtractor();
    let width = 192;
    let height = 108;
    try {
      metadata.fdSrc = { fd: fd, offset: 0, length: item.size };
      const info = await metadata.fetchMetadata();
      const seconds = Math.max(0, Math.round(Number(info.duration) / 1000));
      if (Number.isFinite(seconds)) {
        item.duration = Math.floor(seconds / 60) + ':' + (seconds % 60).toString().padStart(2, '0');
      }
      const w = Number(info.videoWidth);
      const h = Number(info.videoHeight);
      if (w > 0 && h > 0) {
        const scale = Math.min(1, 240 / Math.max(w, h));
        width = Math.max(2, Math.round(w * scale));
        height = Math.max(2, Math.round(h * scale));
      }
    } finally {
      await metadata.release();
    }
    const generator = await media.createAVImageGenerator();
    try {
      generator.fdSrc = { fd: fd, offset: 0, length: item.size };
      const frame = await generator.fetchFrameByTime(0, media.AVImageQueryOptions.AV_IMAGE_QUERY_NEXT_SYNC,
        { width: width, height: height });
      const packer = image.createImagePacker();
      try {
        const bytes = await packer.packToData(frame, { format: 'image/jpeg', quality: 76, bufferSize: 160 * 1024 });
        item.poster = 'data:image/jpeg;base64,' + await new util.Base64Helper().encodeToString(new Uint8Array(bytes));
      } finally {
        await frame.release();
        await packer.release();
      }
    } finally {
      await generator.release();
    }
  }

  async encodeImage(uri: string): Promise<EncodedImage> {
    // Photo picker URIs carry temporary access. Opening the URI first and
    // decoding from its file descriptor avoids ImageSource waiting forever on
    // some devices when a media-library URI is passed directly.
    const selectedFile = fileIo.openSync(uri, fileIo.OpenMode.READ_ONLY);
    try {
      const source = image.createImageSource(selectedFile.fd);
      if (source === undefined) {
        throw new Error('无法读取所选图片');
      }
      try {
        const info = await source.getImageInfo();
        const originalWidth = Math.max(1, info.size.width);
        const originalHeight = Math.max(1, info.size.height);
        const largestSide = Math.max(originalWidth, originalHeight);
        const scale = largestSide > MAX_IMAGE_DIMENSION ? MAX_IMAGE_DIMENSION / largestSide : 1;
        const pixelMap = await source.createPixelMap({
          desiredSize: {
            width: Math.max(1, Math.round(originalWidth * scale)),
            height: Math.max(1, Math.round(originalHeight * scale))
          }
        });
        const packer = image.createImagePacker();
        try {
          const packed = await packer.packToData(pixelMap, {
            format: 'image/jpeg',
            quality: 78,
            bufferSize: MAX_IMAGE_BYTES
          });
          if (packed.byteLength > MAX_IMAGE_BYTES) {
            throw new Error('图片压缩后仍超过 6 MB，请选择较小的图片');
          }
          const base64 = new util.Base64Helper().encodeToStringSync(new Uint8Array(packed));
          return {
            dataUrl: `data:image/jpeg;base64,${base64}`,
            mimeType: 'image/jpeg',
            byteLength: packed.byteLength
          };
        } finally {
          await packer.release();
          await pixelMap.release();
        }
      } finally {
        await source.release();
      }
    } finally {
      fileIo.closeSync(selectedFile);
    }
  }
}

export default new ImageTransferService();
