import { JupiterExecutor } from "./jupiter-executor";

export interface TradeExecution {
  action: string;
  token_mint?: string;
  amount_sol?: number;
  latencyMs?: number;
  dryRun: boolean;
}

export class SimulationMode {
  private executor = new JupiterExecutor();

  async processSimulatedTx(params: {
    mint: string;
    amount: number;
    price: number;
  }): Promise<TradeExecution> {
    const startMs = performance.now();

    const quote = await this.executor.executeSwap({
      mint: params.mint,
      amountSol: 0.01,
      maxSlippageBps: 1500,
    });

    const totalLatency = performance.now() - startMs;
    if (totalLatency > 200) {
      throw new Error(`Total latency exceeded 200ms: ${totalLatency}ms`);
    }

    return {
      action: "BUY",
      token_mint: params.mint,
      amount_sol: 0.01,
      latencyMs: totalLatency,
      dryRun: true,
    };
  }
}
