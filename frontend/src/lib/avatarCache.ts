/**
 * Module-level cache-busting token for avatar image URLs.
 *
 * Avatars are served from a stable path (e.g. `/user_images/1.png`), so a
 * freshly uploaded photo has the *same* URL as the old one and the browser
 * keeps showing the cached image until a full reload. Bumping this token after
 * a photo change makes {@link resolveAvatarUrl} append a new `?v=` query param,
 * which changes the `<img>` `src` and forces a re-fetch.
 */
let cacheToken = 0

/**
 * Invalidates cached avatar images so the next render re-fetches them. Call
 * after a profile photo is uploaded or replaced.
 */
export function bumpAvatarCacheToken(): void {
  cacheToken = Date.now()
}

/**
 * Returns the current avatar cache-busting token (`0` until the first photo
 * change, so initial URLs stay clean and cacheable).
 *
 * @returns The current token.
 */
export function getAvatarCacheToken(): number {
  return cacheToken
}

/**
 * Points a signed photo URL at the small avatar variant.
 *
 * The signed `t` token is left intact. The server still rejects a bad token
 * before it reads either file.
 *
 * @param src - Absolute or same-origin photo URL.
 * @returns The same URL with `variant=avatar`.
 */
export function withAvatarVariant(src: string): string {
  const hashAt = src.indexOf('#')
  const hash = hashAt >= 0 ? src.slice(hashAt) : ''
  const withoutHash = hashAt >= 0 ? src.slice(0, hashAt) : src
  const queryAt = withoutHash.indexOf('?')
  const path = queryAt >= 0 ? withoutHash.slice(0, queryAt) : withoutHash
  const params = new URLSearchParams(queryAt >= 0 ? withoutHash.slice(queryAt + 1) : '')
  params.set('variant', 'avatar')
  return `${path}?${params.toString()}${hash}`
}
