export class TokenValidator {
  private knownTokens: Set<string> = new Set();

  addKnownToken(mint: string): void {
    this.knownTokens.add(mint);
  }

  /**
   * Check if token is new (not owned by tracked wallets)
   * Returns true if token is SAFE to buy (new token, not in wallet history)
   */
  isNewToken(mint: string): boolean {
    return !this.knownTokens.has(mint);
  }

  /**
   * Register wallet's token holdings so we don't copy their existing positions
   */
  registerWalletTokens(walletAddress: string, tokenMints: string[]): void {
    for (const mint of tokenMints) {
      this.knownTokens.add(mint);
    }
  }

  getKnownTokenCount(): number {
    return this.knownTokens.size;
  }
}
