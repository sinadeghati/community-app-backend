/**
 * Frame geometry copied from the published Korook mobile profile.
 * Source: app/profile/v2.tsx and components/business/BusinessGalleryGrid.tsx.
 * Cover is the device width by 260pt with resizeMode "cover", not 16:9.
 */

export const MOBILE_SCREEN_WIDTH = 390;
export const COVER_HEIGHT = 260;
export const INFO_CARD_TOP = 204;
export const LOGO_SIZE = 82;
export const LOGO_OVERLAP = 36;
export const LOGO_RADIUS = 16;
export const TOOLBAR_BUTTON = 42;
export const SCREEN_INSET_TOP = 47;
export const SPACING_MD = 16;
export const GALLERY_TILE_HEIGHT = 132;
export const GALLERY_GAP = 10;

export const COVER_OUTPUT = { width: 1170, height: 780 };
export const LOGO_OUTPUT = { width: 820, height: 820 };
export const HERO_OUTPUT = { width: 1170, height: 2532 };
export const BANNER_OUTPUT = { width: 1170, height: 540 };

export const COVER_BACKGROUND = "#0A1F44";
export const LOGO_BACKGROUND = "#EEEEEE";
export const GALLERY_BACKGROUND = "#E8EAED";
export const COVER_DIM = "rgba(15, 43, 51, 0.28)";

export type FrameRole = "cover" | "logo" | "gallery" | "hero" | "banner";
export type FitMode = "fit" | "fill";

export function coverAspect(): number {
  return MOBILE_SCREEN_WIDTH / COVER_HEIGHT;
}

export function galleryTileSize(screenWidth = MOBILE_SCREEN_WIDTH) {
  const inner = screenWidth - SPACING_MD * 4;
  const width = (inner - GALLERY_GAP) / 2;
  return { width, height: GALLERY_TILE_HEIGHT, aspect: width / GALLERY_TILE_HEIGHT };
}

export function orientedSize(width: number, height: number, rotation: number) {
  const turns = ((rotation % 360) + 360) % 360;
  if (turns === 90 || turns === 270) return { width: height, height: width };
  return { width, height };
}

export function baseScale(
  mode: FitMode,
  frameWidth: number,
  frameHeight: number,
  imageWidth: number,
  imageHeight: number
) {
  const scaleX = frameWidth / imageWidth;
  const scaleY = frameHeight / imageHeight;
  return mode === "fill" ? Math.max(scaleX, scaleY) : Math.min(scaleX, scaleY);
}

/** Extra zoom stops once a source pixel would be drawn more than twice as large. */
export function maximumZoom(scale: number) {
  if (scale <= 0) return 1;
  return Math.max(1, Math.min(4, 2 / scale));
}

export function outputSize(
  role: FrameRole,
  galleryFrame: "original" | "tile",
  sourceWidth: number,
  sourceHeight: number,
  rotation: number
) {
  if (role === "cover") return COVER_OUTPUT;
  if (role === "hero") return HERO_OUTPUT;
  if (role === "banner") return BANNER_OUTPUT;
  if (role === "logo") return LOGO_OUTPUT;
  if (galleryFrame === "tile") {
    const tile = galleryTileSize();
    const scale = 6;
    return {
      width: Math.round(tile.width * scale),
      height: Math.round(tile.height * scale),
    };
  }
  const oriented = orientedSize(sourceWidth, sourceHeight, rotation);
  const longEdge = Math.max(oriented.width, oriented.height);
  const scale = longEdge > 1600 ? 1600 / longEdge : 1;
  return {
    width: Math.max(1, Math.round(oriented.width * scale)),
    height: Math.max(1, Math.round(oriented.height * scale)),
  };
}

export type DrawState = {
  mode: FitMode;
  zoom: number;
  rotation: number;
  offsetX: number;
  offsetY: number;
  background: string;
  transparent: boolean;
};

export function drawFrame(
  ctx: CanvasRenderingContext2D,
  image: CanvasImageSource,
  sourceWidth: number,
  sourceHeight: number,
  outputWidth: number,
  outputHeight: number,
  state: DrawState
) {
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, outputWidth, outputHeight);
  if (!state.transparent) {
    ctx.fillStyle = state.background;
    ctx.fillRect(0, 0, outputWidth, outputHeight);
  }
  const oriented = orientedSize(sourceWidth, sourceHeight, state.rotation);
  const scale =
    baseScale(state.mode, outputWidth, outputHeight, oriented.width, oriented.height) *
    state.zoom;
  ctx.translate(outputWidth / 2 + state.offsetX, outputHeight / 2 + state.offsetY);
  ctx.rotate((state.rotation * Math.PI) / 180);
  ctx.scale(scale, scale);
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(image, -sourceWidth / 2, -sourceHeight / 2, sourceWidth, sourceHeight);
  ctx.setTransform(1, 0, 0, 1, 0, 0);
}

export function editableImageUrl(url: string): string {
  if (!url || url.startsWith("blob:") || url.startsWith("data:")) return url;
  if (typeof window === "undefined") return url;
  if (url.startsWith(window.location.origin)) return url;
  const mediaPath = url.match(/\/media\/[^?#]*/);
  if (mediaPath && import.meta.env.DEV) return mediaPath[0];
  return url;
}
