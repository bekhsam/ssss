import { vault } from "./vault";

export interface SwapParams {
  mint: string;
  amountSol: number;
  maxSlippageBps: number;
}

export class JupiterExecutor {
  async executeSwap(params: SwapParams): Promise<{ txSignature: string; latencyMs: number }> {
    const startMs = performance.now();

    // Mock: get key to verify vault works
    const _key = await vault.getPrivateKey();

    const latencyMs = performance.now() - startMs;
    if (latencyMs > 30) {
      throw new Error(`Latency exceeded 30ms: ${latencyMs}ms`);
    }

    return {
      txSignature: `sig_${Date.now()}_${Math.random().toString(36).substring(7)}`,
      latencyMs,
    };
  }
}
