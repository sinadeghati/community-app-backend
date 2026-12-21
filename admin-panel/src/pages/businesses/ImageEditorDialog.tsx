import { useEffect, useMemo, useRef, useState, type CSSProperties, type PointerEvent, type RefObject } from "react";
import {
  COVER_BACKGROUND,
  COVER_DIM,
  COVER_HEIGHT,
  GALLERY_BACKGROUND,
  INFO_CARD_TOP,
  LOGO_BACKGROUND,
  LOGO_OVERLAP,
  LOGO_RADIUS,
  LOGO_SIZE,
  MOBILE_SCREEN_WIDTH,
  SCREEN_INSET_TOP,
  SPACING_MD,
  TOOLBAR_BUTTON,
  baseScale,
  drawFrame,
  editableImageUrl,
  maximumZoom,
  orientedSize,
  outputSize,
  type DrawState,
  type FitMode,
  type FrameRole,
} from "./imageFrame";

const PREVIEW_WIDTH = 280;

type Props = {
  role: FrameRole;
  sourceUrl: string;
  fileName: string;
  businessName: string;
  category?: string;
  coverUrl?: string | null;
  logoUrl?: string | null;
  saving?: boolean;
  onCancel: () => void;
  onSave: (edited: File) => Promise<void> | void;
};

const ROLE_LABEL = {
  cover: "Cover image",
  logo: "Logo",
  gallery: "Gallery image",
  hero: "Home hero",
  banner: "Explore banner",
};

function defaultBackground(role: FrameRole) {
  if (role === "cover" || role === "hero" || role === "banner") return COVER_BACKGROUND;
  if (role === "logo") return LOGO_BACKGROUND;
  return GALLERY_BACKGROUND;
}

export default function ImageEditorDialog({
  role,
  sourceUrl,
  fileName,
  businessName,
  category,
  coverUrl,
  logoUrl,
  saving = false,
  onCancel,
  onSave,
}: Props) {
  const editorRef = useRef<HTMLCanvasElement>(null);
  const previewRef = useRef<HTMLCanvasElement>(null);
  const imageRef = useRef<HTMLImageElement | null>(null);
  const dragRef = useRef<{ x: number; y: number; offsetX: number; offsetY: number } | null>(null);
  const [sourceSize, setSourceSize] = useState<{ width: number; height: number } | null>(null);
  const [loadError, setLoadError] = useState("");
  const [saveError, setSaveError] = useState("");
  const [mode, setMode] = useState<FitMode>("fit");
  const [zoom, setZoom] = useState(1);
  const [rotation, setRotation] = useState(0);
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  const [background, setBackground] = useState(defaultBackground(role));
  const [transparent, setTransparent] = useState(false);
  const [galleryFrame, setGalleryFrame] = useState<"original" | "tile">("original");

  useEffect(() => {
    const image = new Image();
    image.onload = () => {
      imageRef.current = image;
      setSourceSize({ width: image.naturalWidth, height: image.naturalHeight });
      setLoadError("");
    };
    image.onerror = () => setLoadError("This image could not be opened for editing.");
    image.src = editableImageUrl(sourceUrl);
    return () => {
      image.onload = null;
      image.onerror = null;
    };
  }, [sourceUrl]);

  const frame = useMemo(() => {
    if (!sourceSize) return { width: 1, height: 1 };
    return outputSize(role, galleryFrame, sourceSize.width, sourceSize.height, rotation);
  }, [galleryFrame, role, rotation, sourceSize]);

  const zoomLimit = useMemo(() => {
    if (!sourceSize) return 1;
    const oriented = orientedSize(sourceSize.width, sourceSize.height, rotation);
    return maximumZoom(baseScale(mode, frame.width, frame.height, oriented.width, oriented.height));
  }, [frame.height, frame.width, mode, rotation, sourceSize]);

  useEffect(() => {
    setZoom((current) => Math.min(current, zoomLimit));
  }, [zoomLimit]);

  useEffect(() => {
    const canvas = editorRef.current;
    const image = imageRef.current;
    if (!canvas || !image || !sourceSize) return;
    canvas.width = frame.width;
    canvas.height = frame.height;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const state: DrawState = {
      mode,
      zoom: Math.min(zoom, zoomLimit),
      rotation,
      offsetX: offset.x,
      offsetY: offset.y,
      background,
      transparent,
    };
    drawFrame(ctx, image, sourceSize.width, sourceSize.height, frame.width, frame.height, state);
    const preview = previewRef.current;
    const previewCtx = preview?.getContext("2d");
    if (preview && previewCtx) {
      preview.width = canvas.width;
      preview.height = canvas.height;
      previewCtx.clearRect(0, 0, preview.width, preview.height);
      previewCtx.drawImage(canvas, 0, 0);
    }
  }, [background, frame.height, frame.width, mode, offset.x, offset.y, rotation, sourceSize, transparent, zoom, zoomLimit]);

  const reset = () => {
    setMode("fit");
    setZoom(1);
    setRotation(0);
    setOffset({ x: 0, y: 0 });
    setBackground(defaultBackground(role));
    setTransparent(false);
    setGalleryFrame("original");
    setSaveError("");
  };

  const onPointerDown = (event: PointerEvent<HTMLCanvasElement>) => {
    event.currentTarget.setPointerCapture(event.pointerId);
    dragRef.current = { x: event.clientX, y: event.clientY, offsetX: offset.x, offsetY: offset.y };
  };

  const onPointerMove = (event: PointerEvent<HTMLCanvasElement>) => {
    const drag = dragRef.current;
    const canvas = editorRef.current;
    if (!drag || !canvas) return;
    const rect = canvas.getBoundingClientRect();
    const scaleX = canvas.width / rect.width;
    const scaleY = canvas.height / rect.height;
    setOffset({
      x: drag.offsetX + (event.clientX - drag.x) * scaleX,
      y: drag.offsetY + (event.clientY - drag.y) * scaleY,
    });
  };

  const save = async () => {
    const canvas = editorRef.current;
    if (!canvas || loadError) return;
    setSaveError("");
    const mime = transparent ? "image/png" : "image/jpeg";
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, mime, 0.9));
    if (!blob) {
      setSaveError("The edited image could not be created. Reload the page and try again.");
      return;
    }
    if (blob.size > 8 * 1024 * 1024) {
      setSaveError("The edited image is larger than 8 MB. Choose a simpler crop and try again.");
      return;
    }
    const extension = transparent ? "png" : "jpg";
    const edited = new File([blob], `edited-${role}.${extension}`, { type: mime });
    await onSave(edited);
  };

  const previewScale = PREVIEW_WIDTH / MOBILE_SCREEN_WIDTH;
  const aspect = frame.width / frame.height;

  return (
    <div className="modal-backdrop image-editor-backdrop">
      <div className="image-editor" role="dialog" aria-modal="true" aria-labelledby="image-editor-title" data-testid="image-editor">
        <div className="image-editor-heading">
          <div>
            <h2 id="image-editor-title">Edit {ROLE_LABEL[role]}</h2>
            <p className="muted">{fileName}</p>
          </div>
          <p className="muted image-editor-size">
            Saved image {frame.width} × {frame.height}
            {role === "cover" ? " · phone header 390 × 260 pt (3:2)" : ""}
            {role === "hero" ? " · full phone 390 × 844 pt" : ""}
            {role === "banner" ? " · Explore banner 390 × 180 pt" : ""}
            {role === "logo" ? " · square 1:1" : ""}
          </p>
        </div>

        <div className="image-editor-layout">
          <div className="image-editor-stage-wrap">
            {loadError ? (
              <p className="field-error">{loadError}</p>
            ) : (
              <canvas
                ref={editorRef}
                className="image-editor-stage"
                style={{ aspectRatio: `${frame.width} / ${frame.height}` }}
                onPointerDown={onPointerDown}
                onPointerMove={onPointerMove}
                onPointerUp={() => {
                  dragRef.current = null;
                }}
                onPointerCancel={() => {
                  dragRef.current = null;
                }}
              />
            )}
            <p className="muted image-editor-hint">
              {mode === "fit"
                ? "Fit keeps the entire image inside the frame. Empty space uses the background."
                : "Fill covers the frame and crops whatever does not fit."}
            </p>
          </div>

          <MobilePreview
            role={role}
            previewRef={previewRef}
            aspect={aspect}
            scale={previewScale}
            businessName={businessName}
            category={category || "Business"}
            coverUrl={coverUrl}
            logoUrl={logoUrl}
          />
        </div>

        <div className="image-editor-controls">
          <button type="button" onClick={() => setZoom((current) => Math.min(zoomLimit, current * 1.15))} disabled={zoom >= zoomLimit - 0.01}>
            Zoom in
          </button>
          <button type="button" className="secondary" onClick={() => setZoom((current) => Math.max(0.25, current / 1.15))}>
            Zoom out
          </button>
          <button type="button" className="secondary" onClick={() => setRotation((current) => (current + 270) % 360)}>
            Rotate left
          </button>
          <button type="button" className="secondary" onClick={() => setRotation((current) => (current + 90) % 360)}>
            Rotate right
          </button>
          <button
            type="button"
            className={mode === "fit" ? "" : "secondary"}
            onClick={() => {
              setMode("fit");
              setZoom(1);
              setOffset({ x: 0, y: 0 });
            }}
          >
            Fit image
          </button>
          <button
            type="button"
            className={mode === "fill" ? "" : "secondary"}
            onClick={() => {
              setMode("fill");
              setZoom(1);
              setOffset({ x: 0, y: 0 });
            }}
          >
            Fill frame
          </button>
          {role === "gallery" ? (
            <button
              type="button"
              className="secondary"
              onClick={() => setGalleryFrame((current) => (current === "original" ? "tile" : "original"))}
            >
              {galleryFrame === "original" ? "Crop to gallery tile" : "Use original shape"}
            </button>
          ) : null}
          <label className="image-editor-color">
            Background
            <input
              type="color"
              value={background}
              disabled={transparent}
              onChange={(event) => setBackground(event.target.value)}
            />
          </label>
          <label className="image-editor-check">
            <input
              type="checkbox"
              checked={transparent}
              onChange={(event) => setTransparent(event.target.checked)}
            />
            Transparent padding
          </label>
          <button type="button" className="secondary" onClick={reset}>
            Reset to original
          </button>
        </div>

        {saveError ? <p className="field-error">{saveError}</p> : null}

        <div className="modal-actions">
          <button type="button" className="secondary" onClick={onCancel} disabled={saving}>
            Cancel
          </button>
          <button type="button" onClick={() => void save()} disabled={saving || Boolean(loadError) || !sourceSize}>
            {saving ? "Saving..." : "Save edited image"}
          </button>
        </div>
      </div>
    </div>
  );
}

function MobilePreview({
  role,
  previewRef,
  aspect,
  scale,
  businessName,
  category,
  coverUrl,
  logoUrl,
}: {
  role: FrameRole;
  previewRef: RefObject<HTMLCanvasElement | null>;
  aspect: number;
  scale: number;
  businessName: string;
  category: string;
  coverUrl?: string | null;
  logoUrl?: string | null;
}) {
  const coverHeight = COVER_HEIGHT * scale;
  if (role === "gallery" || role === "banner" || role === "hero") {
    const title = role === "hero" ? "Home preview" : role === "banner" ? "Explore preview" : "Gallery preview";
    const note = role === "hero"
      ? "Full-screen Home image. The app keeps its bundled fallback when no Home image is active."
      : role === "banner"
        ? "Explore banner. Paid banners are labeled Sponsored."
        : "Photos use the saved shape. The tile crop matches the profile grid.";
    return (
      <aside className="phone-preview-card">
        <h3>{title}</h3>
        <p className="muted">{note}</p>
        <canvas ref={previewRef} className="gallery-preview-canvas" style={{ aspectRatio: String(aspect) }} />
      </aside>
    );
  }

  return (
    <aside className="phone-preview-card">
      <h3>Mobile preview</h3>
      <p className="muted">This matches the business profile header. Overlays are not saved into the image.</p>
      <div className="phone-shell" style={{ width: PREVIEW_WIDTH, height: coverHeight + 92 }}>
        <div className="phone-cover" style={{ height: coverHeight, background: COVER_BACKGROUND }}>
          {role === "cover" ? (
            <canvas ref={previewRef} className="phone-cover-canvas" />
          ) : coverUrl ? (
            <img src={editableImageUrl(coverUrl)} alt="" className="phone-cover-canvas" />
          ) : (
            <div className="phone-cover-canvas" />
          )}
          <div className="phone-dim" style={{ background: COVER_DIM }} />
          <div
            className="phone-safe"
            style={{
              top: (SCREEN_INSET_TOP + TOOLBAR_BUTTON + 8) * scale,
              left: SPACING_MD * scale,
              right: SPACING_MD * scale,
              bottom: (COVER_HEIGHT - INFO_CARD_TOP) * scale,
            }}
          />
          <div
            className="phone-toolbar"
            style={{ top: SCREEN_INSET_TOP * scale, left: SPACING_MD * scale, right: SPACING_MD * scale }}
          >
            <span style={toolbarButton(scale)}>‹</span>
            <span style={toolbarButton(scale)}>•••</span>
          </div>
        </div>
        <div
          className="phone-info"
          style={{
            top: INFO_CARD_TOP * scale,
            left: SPACING_MD * scale,
            right: SPACING_MD * scale,
            borderRadius: 18 * scale,
          }}
        >
          <div
            className="phone-logo-slot"
            style={{
              width: LOGO_SIZE * scale,
              height: LOGO_SIZE * scale,
              marginTop: -LOGO_OVERLAP * scale,
              borderRadius: LOGO_RADIUS * scale,
            }}
          >
            {role === "logo" ? (
              <canvas ref={previewRef} />
            ) : logoUrl ? (
              <img src={editableImageUrl(logoUrl)} alt="" />
            ) : (
              <span>Logo</span>
            )}
          </div>
          <strong>{businessName}</strong>
          <span>{category}</span>
        </div>
      </div>
    </aside>
  );
}

function toolbarButton(scale: number): CSSProperties {
  const size = TOOLBAR_BUTTON * scale;
  return {
    width: size,
    height: size,
    borderRadius: 14 * scale,
    fontSize: 16 * scale,
  };
}
