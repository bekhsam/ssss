export async function canSellToken(
  tokenMint: string,
  botWallet: string,
  rpcUrl: string
): Promise<boolean> {
  try {
    // Placeholder: would simulate SPL transfer on RPC
    return true;
  } catch {
    return false;
  }
}
