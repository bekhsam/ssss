import axios from "axios";
import { TrackedWallet } from "./types";

export class HeliusClient {
  private apiKey: string;
  private baseUrl: string;

  constructor(apiKey: string, rpcUrl: string) {
    this.apiKey = apiKey;
    this.baseUrl = rpcUrl;
  }

  async getTopWalletsByProfit(limit: number = 20): Promise<TrackedWallet[]> {
    // Simplified mock - real implementation queries Helius Analytics API
    return [];
  }

  async getTokenMetadata(mint: string): Promise<any> {
    try {
      const response = await axios.get(
        `${this.baseUrl}/api/v0/token/${mint}`,
        { headers: { Authorization: `Bearer ${this.apiKey}` } }
      );
      return response.data;
    } catch {
      return null;
    }
  }
}
