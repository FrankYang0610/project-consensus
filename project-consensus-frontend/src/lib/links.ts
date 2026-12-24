/** Public data can point to an HTTP page or to a route on this site. */
export function webUrl(value: string | undefined | null): URL | null {
  if (!value || !/^https?:\/\//i.test(value) || !URL.canParse(value)) return null;
  const url = new URL(value);
  return url.username || url.password ? null : url;
}

export function localPath(value: string): boolean {
  return /^\/(?!\/)/.test(value) && !/[\s\\]/.test(value);
}

const imageOrigins = new Set(
  (process.env.NEXT_PUBLIC_ALLOWED_IMAGE_HOSTS?.trim() || 'image.polyu.life')
    .split(',')
    .map(host => host.trim())
    .filter(Boolean)
    .map(host => new URL(host.includes('://') ? host : 'https://' + host).origin),
);

/** Only display user-supplied images from the configured upload service. */
export function allowedImage(value?: string | null): string | undefined {
  const url = webUrl(value);
  return url?.protocol === 'https:' && imageOrigins.has(url.origin) ? url.href : undefined;
}
