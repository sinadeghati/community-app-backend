import { apiUpload } from "../../api";
import type { PendingBusinessMedia } from "./BusinessCreateMediaSection";

export async function uploadPendingBusinessMedia(
  businessId: number,
  media: PendingBusinessMedia,
  onProgress?: (percent: number) => void
): Promise<void> {
  const uploads: Array<{ file: File; original: File | null; role: "logo" | "cover" | "gallery" }> = [];
  if (media.logo) uploads.push({ file: media.logo, original: media.logoOriginal, role: "logo" });
  if (media.cover) uploads.push({ file: media.cover, original: media.coverOriginal, role: "cover" });
  media.gallery.forEach((file, index) =>
    uploads.push({ file, original: media.galleryOriginals[index] ?? null, role: "gallery" })
  );

  for (let index = 0; index < uploads.length; index += 1) {
    const upload = uploads[index];
    const formData = new FormData();
    formData.append("image", upload.file);
    formData.append("role", upload.role);
    if (upload.original) formData.append("original", upload.original);
    await apiUpload(
      `/admin/businesses/${businessId}/images/`,
      formData,
      onProgress
        ? (percent) => {
            const overall = Math.round(((index + percent / 100) / uploads.length) * 100);
            onProgress(overall);
          }
        : undefined
    );
  }
}
