export function isSafeMint(metadata: any): boolean {
  // Mint authority MUST be known or burnt
  if (!metadata.mint_authority || metadata.mint_authority === "unknown") return false;
  if (metadata.mint_authority.includes("unknown")) return false;

  // Freeze authority MUST be burnt
  if (metadata.freeze_authority && !metadata.freeze_authority.includes("burnt")) return false;

  return true;
}
