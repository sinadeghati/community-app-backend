export type BusinessListRow = {
  id: number;
  title: string;
  business_name: string;
  city: string;
  status: string;
  is_featured: boolean;
  thumbnail_url: string | null;
};

export type BusinessImage = {
  id: number;
  image: string;
  image_url: string | null;
  original_image_url?: string | null;
  filename?: string;
  file_size?: number | null;
  role: "cover" | "logo" | "gallery";
  media_status: string;
  moderation_reason: string;
  uploaded_at: string;
  reviewed_at: string | null;
};

export const ALLOWED_IMAGE_TYPES = ["image/jpeg", "image/png", "image/webp"];
export const ALLOWED_IMAGE_EXTENSIONS = [".jpg", ".jpeg", ".png", ".webp"];
export const MAX_IMAGE_BYTES = 8 * 1024 * 1024;

export function validateImageFile(file: File): string | null {
  const extension = file.name.slice(file.name.lastIndexOf(".")).toLowerCase();
  if (
    !ALLOWED_IMAGE_TYPES.includes(file.type) &&
    !ALLOWED_IMAGE_EXTENSIONS.includes(extension)
  ) {
    return "Unsupported format. Please upload PNG, JPEG, or WEBP.";
  }
  if (file.size > MAX_IMAGE_BYTES) {
    return "Image must be 8 MB or smaller.";
  }
  return null;
}

export function formatFileSize(bytes?: number | null): string {
  if (!bytes) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export type BusinessDetail = {
  id: number;
  user_id: number;
  owner_id: number | null;
  is_unclaimed: boolean;
  title: string;
  business_name: string;
  city: string;
  state: string;
  address: string;
  price: string | null;
  description: string | null;
  about: string | null;
  contact_info: string;
  phone: string;
  website: string;
  instagram: string;
  category: string;
  latitude: number | null;
  longitude: number | null;
  status: string;
  is_featured: boolean;
  is_sponsored: boolean;
  premium_status: string;
  premium_start_date: string | null;
  premium_end_date: string | null;
  display_priority: number;
  verified_badge: boolean;
  verified_at: string | null;
  admin_note: string;
  created_at: string;
  updated_at: string;
  images: BusinessImage[];
};

export type BusinessFormValues = {
  business_name: string;
  description: string;
  about: string;
  category: string;
  address: string;
  city: string;
  state: string;
  latitude: string;
  longitude: string;
  phone: string;
  contact_info: string;
  website: string;
  instagram: string;
  status: string;
  is_featured: boolean;
  is_sponsored: boolean;
  premium_status: string;
  premium_start_date: string;
  premium_end_date: string;
  display_priority: string;
  verified_badge: boolean;
  admin_note: string;
  price: string;
  owner_id: string;
};

export const STATUS_OPTIONS = [
  { value: "", label: "All statuses" },
  { value: "draft", label: "Draft" },
  { value: "published", label: "Published" },
  { value: "hidden", label: "Hidden" },
];

export const PREMIUM_STATUS_OPTIONS = [
  { value: "none", label: "None" },
  { value: "trial", label: "Trial" },
  { value: "active", label: "Active" },
  { value: "expired", label: "Expired" },
  { value: "paused", label: "Paused" },
];

function toDateTimeLocal(value: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const offset = date.getTimezoneOffset();
  const local = new Date(date.getTime() - offset * 60_000);
  return local.toISOString().slice(0, 16);
}

export function emptyBusinessForm(): BusinessFormValues {
  return {
    business_name: "",
    description: "",
    about: "",
    category: "",
    address: "",
    city: "",
    state: "",
    latitude: "",
    longitude: "",
    phone: "",
    contact_info: "",
    website: "",
    instagram: "",
    status: "draft",
    is_featured: false,
    is_sponsored: false,
    premium_status: "none",
    premium_start_date: "",
    premium_end_date: "",
    display_priority: "0",
    verified_badge: false,
    admin_note: "",
    price: "",
    owner_id: "unclaimed",
  };
}

export function businessToFormValues(business: BusinessDetail): BusinessFormValues {
  return {
    business_name: business.business_name?.trim() || business.title?.trim() || "",
    description: business.description || "",
    about: business.about || "",
    category: business.category || "",
    address: business.address || "",
    city: business.city || "",
    state: business.state || "",
    latitude: business.latitude != null ? String(business.latitude) : "",
    longitude: business.longitude != null ? String(business.longitude) : "",
    phone: business.phone || "",
    contact_info: business.contact_info || "",
    website: business.website || "",
    instagram: business.instagram || "",
    status: business.status || "draft",
    is_featured: business.is_featured,
    is_sponsored: business.is_sponsored,
    premium_status: business.premium_status || "none",
    premium_start_date: toDateTimeLocal(business.premium_start_date),
    premium_end_date: toDateTimeLocal(business.premium_end_date),
    display_priority: String(business.display_priority ?? 0),
    verified_badge: business.verified_badge,
    admin_note: business.admin_note || "",
    price: business.price ?? "",
    owner_id: business.owner_id != null ? String(business.owner_id) : "unclaimed",
  };
}

/** Snapshot for dirty-checking the main business edit form (owner saved separately). */
export function businessFormMainSnapshot(values: BusinessFormValues): string {
  const { owner_id: _owner, ...rest } = values;
  return JSON.stringify(rest);
}

/** PATCH payload for the unified business edit form (excludes owner assignment). */
export function formValuesToBusinessPatch(values: BusinessFormValues): Record<string, unknown> {
  const payload = formValuesToPayload(values);
  delete payload.owner_id;
  return payload;
}

export function formValuesToPayload(values: BusinessFormValues): Record<string, unknown> {
  const name = values.business_name.trim();
  const payload: Record<string, unknown> = {
    title: name,
    business_name: name,
    description: values.description.trim() || null,
    about: values.about.trim() || null,
    category: values.category.trim(),
    address: values.address.trim(),
    city: values.city.trim(),
    state: values.state.trim(),
    contact_info: values.contact_info.trim(),
    phone: values.phone.trim(),
    website: values.website.trim(),
    instagram: values.instagram.trim(),
    status: values.status,
    is_featured: values.is_featured,
    is_sponsored: values.is_sponsored,
    premium_status: values.premium_status,
    premium_start_date: values.premium_start_date || null,
    premium_end_date: values.premium_end_date || null,
    display_priority: Number(values.display_priority || 0),
    verified_badge: values.verified_badge,
    admin_note: values.admin_note.trim(),
    price: values.price.trim() ? values.price.trim() : null,
    latitude: values.latitude.trim() ? Number(values.latitude) : null,
    longitude: values.longitude.trim() ? Number(values.longitude) : null,
  };
  const ownerRaw = values.owner_id.trim();
  if (ownerRaw && ownerRaw !== "unclaimed") {
    payload.owner_id = Number(ownerRaw);
  } else if (!ownerRaw || ownerRaw === "unclaimed") {
    payload.owner_id = null;
  }
  return payload;
}

export function validateBusinessFormRequired(values: BusinessFormValues): string | null {
  if (!values.business_name.trim()) return "Business name is required.";
  if (!values.category.trim()) return "Category is required.";
  if (!values.address.trim()) return "Street address (including ZIP) is required.";
  if (!values.city.trim()) return "City is required.";
  if (!values.state.trim()) return "State is required.";
  return null;
}

export function buildBusinessListEndpoint(params: {
  page: number;
  search: string;
  city: string;
  status: string;
}): string {
  const qs = new URLSearchParams();
  qs.set("page_size", "25");
  qs.set("page", String(params.page));
  if (params.search.trim()) qs.set("search", params.search.trim());
  if (params.city.trim()) qs.set("city", params.city.trim());
  if (params.status) qs.set("status", params.status);
  return `/admin/businesses/?${qs.toString()}`;
}
