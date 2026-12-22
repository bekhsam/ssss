export function isSafeMint(metadata: any): boolean {
  if (!metadata.mint_authority) return true;
  if (metadata.mint_authority.includes("unknown")) return false;
  if (metadata.freeze_authority && !metadata.freeze_authority.includes("burnt")) return false;
  return true;
}
