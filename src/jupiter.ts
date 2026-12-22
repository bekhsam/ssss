export interface SwapQuote {
  inputMint: string;
  outputMint: string;
  inAmount: string;
  outAmount: string;
  priceImpactPct: number;
  slippage: number;
}

export class JupiterClient {
  private baseUrl = "https://quote-api.jup.ag/v6";

  async getQuote(
    inputMint: string,
    outputMint: string,
    amount: number,
    slippageBps: number = 1500
  ): Promise<SwapQuote> {
    return {
      inputMint,
      outputMint,
      inAmount: (amount * 1e9).toString(),
      outAmount: "0",
      priceImpactPct: 0,
      slippage: slippageBps / 10000,
    };
  }

  async buildSwapTransaction(
    quote: SwapQuote,
    userPublicKey: string
  ): Promise<string> {
    return "mock-tx";
  }
}
