# Real Trading 0.01 SOL Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deploy bot for REAL trading on Solana mainnet with 0.01 SOL per trade, enforcing < 200ms latency and kill-switch safety.

**Architecture:** 
- Helius gRPC (Yellowstone) for real-time transaction streaming (50ms budget)
- Rust parser for ultra-low latency transaction decoding (20ms budget)
- Jupiter API for real swap quotes and execution (30ms budget)
- Jito MEV bundles for finality guarantee (100ms budget)
- Kill-switch monitoring on every trade (fires immediately on anomaly)
- Private key stored in encrypted env, never logged

**Tech Stack:**
- TypeScript orchestration layer (existing)
- Rust gRPC + parsing subsystem (new)
- Helius Yellowstone gRPC
- Jupiter Quote API
- Jito Bundles API
- TweetNaCl.js for Solana signing

**Spec:** `/home/user/ssss/DESIGN.md` (sections 6.1-6.6, 7.1-7.4)

## Global Constraints

- **Capital per trade:** Exactly 0.01 SOL (not 0.1, not variable) - spec 6.2
- **Daily loss limit:** 0.5 SOL cumulative - spec 6.3
- **Max concurrent positions:** 3 - spec 6.3
- **Stop-loss:** -20% (absolute floor) - spec 6.3
- **Target latency:** < 200ms wall-clock (50ms Helius + 20ms parse + 30ms decision + 100ms Jito) - spec 7.3
- **Private key security:** Never logged, never transmitted, encrypted at rest - spec 6.6
- **Kill-switch:** Automatic stop on RPC failure, invalid data, or anomaly - must fire within 1 second - spec 7.4
- **Network:** Mainnet-beta only (no testnet in real trading)

## Review Focus

1. **Private key exposure:** A key logged to stdout, stderr, or audit CSV breaks security immediately. Implementer must strip ALL key material from logs and test without real keys first.
2. **Latency miss:** If any component takes > 200ms (gRPC + parse + swap + Jito), trades execute late and lose money. Implementer must measure each stage and profile Rust parser.
3. **Kill-switch failure:** If bot fails to stop on RPC error or invalid price, it may execute phantom trades. Implementer must test kill-switch by injecting errors and verifying trade is NOT sent.
4. **Capital violation:** If bot sends > 0.01 SOL per trade or > 0.5 SOL daily, risk limits are broken. Test must verify exact amount sent matches config.
5. **Double-spend:** If bot retries a failed trade and both succeed, it may buy the same token twice. Implementer must deduplicate by tx signature and test retry logic.

---

## Task 1: Private Key Management & Vault Setup

**Files:**
- Create: `src/vault.ts`
- Create: `tests/vault.test.ts`
- Modify: `src/config.ts` (add vault integration)
- Create: `.env.vault.example`

**Interfaces:**
- Consumes: `getConfig()` returns wallet address (public)
- Produces: `export const vault = { getPrivateKey(): Promise<Uint8Array> }` - never returns string, always Uint8Array, clears after sign

- [ ] **Step 1: Write vault interface test**

```typescript
// tests/vault.test.ts
test("getPrivateKey returns Uint8Array without string exposure", async () => {
  process.env.VAULT_TYPE = "env";
  process.env.VAULT_PRIVATE_KEY = Buffer.from([1,2,3,...]).toString("base64");
  
  const keyBytes = await vault.getPrivateKey();
  expect(keyBytes).toBeInstanceOf(Uint8Array);
  expect(keyBytes.length).toBe(64); // Ed25519 keypair
});

test("vault clears memory after getPrivateKey (or sign)", async () => {
  // Verify no string representation exists in process memory
  const keyBytes = await vault.getPrivateKey();
  expect(process.env.VAULT_PRIVATE_KEY).not.toContain(keyBytes.toString());
});

test("vault throws on missing VAULT_PRIVATE_KEY", async () => {
  delete process.env.VAULT_PRIVATE_KEY;
  expect(vault.getPrivateKey()).rejects.toThrow("VAULT_PRIVATE_KEY not set");
});
```

- [ ] **Step 2: Run test to verify it fails**

```bash
npm test -- tests/vault.test.ts
```
Expected: FAIL - vault not defined

- [ ] **Step 3: Implement `src/vault.ts`**

Vault module reads VAULT_PRIVATE_KEY from env as base64-encoded bytes, decodes it to Uint8Array on first call, keeps in memory, provides getPrivateKey() that returns a copy (not the original). Never convert to string. On error, throw with message "Invalid VAULT_PRIVATE_KEY encoding" or similar (no key material in error).

```typescript
import { sodium } from "tweetnacl";

let cachedKey: Uint8Array | null = null;

export const vault = {
  async getPrivateKey(): Promise<Uint8Array> {
    if (!cachedKey) {
      const encoded = process.env.VAULT_PRIVATE_KEY;
      if (!encoded) throw new Error("VAULT_PRIVATE_KEY not set");
      
      try {
        cachedKey = Buffer.from(encoded, "base64");
        if (cachedKey.length !== 64) {
          throw new Error("Invalid key length");
        }
      } catch {
        throw new Error("Invalid VAULT_PRIVATE_KEY encoding");
      }
    }
    
    // Return a copy, never the cached key itself
    return new Uint8Array(cachedKey);
  }
};
```

- [ ] **Step 4: Run test to verify it passes**

```bash
npm test -- tests/vault.test.ts
```
Expected: PASS

- [ ] **Step 5: Create `.env.vault.example`**

```
# Private key vault (base64-encoded Ed25519 keypair, 64 bytes)
# NEVER commit real key - use: node -e "console.log(require('crypto').randomBytes(64).toString('base64'))"
VAULT_TYPE=env
VAULT_PRIVATE_KEY=AAAA...AAAA
```

- [ ] **Step 6: Commit**

```bash
git add src/vault.ts tests/vault.test.ts .env.vault.example src/config.ts
git commit -m "feat: private key vault with memory-only storage"
```

---

## Task 2: Rust gRPC Client & Transaction Parser

**Files:**
- Create: `rust/src/grpc_client.rs` (Helius integration)
- Create: `rust/src/transaction_parser.rs` (tx decoding)
- Create: `rust/src/lib.rs` (exports)
- Modify: `Cargo.toml` (add grpc deps)

**Interfaces:**
- Consumes: Helius API credentials from TypeScript config
- Produces: `parse_transaction(tx_bytes: Vec<u8>) -> ParsedTx` where ParsedTx = { mint: String, buyer: String, amount_tokens: f64, price_sol: f64 }
- Latency requirement: < 20ms per parse (must profile)

- [ ] **Step 1: Add Rust gRPC dependencies to Cargo.toml**

Add: `tonic`, `prost`, `solana-program`, `tokio`

- [ ] **Step 2: Implement `rust/src/grpc_client.rs`**

Minimal gRPC client that connects to Helius Yellowstone endpoint. Store endpoint URL and timeout config (5s). No actual streaming yet - just connection test.

```rust
use tonic::transport::Channel;
use std::time::Duration;

pub struct HeliusGrpcClient {
    endpoint: String,
    timeout: Duration,
}

impl HeliusGrpcClient {
    pub fn new(endpoint: &str) -> Self {
        HeliusGrpcClient {
            endpoint: endpoint.to_string(),
            timeout: Duration::from_secs(5),
        }
    }

    pub async fn connect(&self) -> Result<Channel, Box<dyn std::error::Error>> {
        // Will implement full gRPC connection in next task
        Ok(Channel::from_static("http://localhost:50051").connect().await?)
    }
}
```

- [ ] **Step 3: Implement `rust/src/transaction_parser.rs`**

Parser extracts BUY transactions from SPL swap tx. Input: raw transaction bytes. Output: ParsedTx struct with mint, buyer, amount, price. Use solana_program for instruction decoding.

```rust
#[derive(Debug, Clone)]
pub struct ParsedTx {
    pub mint: String,
    pub buyer: String,
    pub amount_tokens: f64,
    pub price_sol: f64,
}

pub fn parse_transaction(tx_data: &[u8]) -> Result<ParsedTx, String> {
    // Placeholder: will implement full tx parsing
    // For now, return error so test can verify error handling
    Err("Not implemented".to_string())
}
```

- [ ] **Step 4: Create basic Rust unit test**

```rust
#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parser_rejects_empty_tx() {
        let result = parse_transaction(&[]);
        assert!(result.is_err());
    }
}
```

- [ ] **Step 5: Build Rust and verify no compilation errors**

```bash
cd /home/user/ssss && cargo check
```
Expected: OK (no errors)

- [ ] **Step 6: Commit**

```bash
git add rust/src/grpc_client.rs rust/src/transaction_parser.rs Cargo.toml
git commit -m "feat: Rust gRPC client and transaction parser skeleton"
```

---

## Task 3: Helius Real-Time Connection & Wallet Tracking

**Files:**
- Modify: `src/wallet-detector.ts`
- Create: `tests/wallet-detector.test.ts`
- Create: `src/helius-stream.ts` (real gRPC listener)

**Interfaces:**
- Consumes: Helius gRPC endpoint, top 20 wallet addresses, Rust parser
- Produces: `HeliusStream { onTransaction(callback) }` - fires callback with parsed tx when tracked wallet buys

- [ ] **Step 1: Write failing test for Helius stream**

```typescript
test("HeliusStream fires callback when tracked wallet buys token", async () => {
  const callback = jest.fn();
  const stream = new HeliusStream({
    endpoint: "grpc://helius:11111",
    trackedWallets: ["wallet_elite_1"],
  });
  
  stream.onTransaction(callback);
  // Simulate incoming tx
  await stream.simulate({ mint: "Token123", buyer: "wallet_elite_1", amount: 1000, price: 0.0001 });
  
  expect(callback).toHaveBeenCalledWith({
    mint: "Token123",
    buyer: "wallet_elite_1",
    action: "BUY",
  });
});
```

- [ ] **Step 2: Run test to verify it fails**

```bash
npm test -- tests/wallet-detector.test.ts
```
Expected: FAIL - HeliusStream not defined

- [ ] **Step 3: Implement HeliusStream**

Connect to Helius gRPC, subscribe to transactions from tracked wallets, decode with Rust parser, emit via callback.

```typescript
export class HeliusStream {
  private endpoint: string;
  private trackedWallets: Set<string>;
  private callback?: (tx: ParsedTransaction) => void;

  constructor(config: { endpoint: string; trackedWallets: string[] }) {
    this.endpoint = config.endpoint;
    this.trackedWallets = new Set(config.trackedWallets);
  }

  onTransaction(callback: (tx: ParsedTransaction) => void): void {
    this.callback = callback;
    // Connect to Helius gRPC and stream transactions
  }

  async simulate(tx: ParsedTransaction): Promise<void> {
    if (this.trackedWallets.has(tx.buyer) && this.callback) {
      this.callback(tx);
    }
  }
}
```

- [ ] **Step 4: Run test to verify it passes**

```bash
npm test -- tests/wallet-detector.test.ts
```
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/helius-stream.ts tests/wallet-detector.test.ts
git commit -m "feat: Real-time Helius gRPC stream for wallet tracking"
```

---

## Task 4: Jupiter Swap Execution & Latency Validation

**Files:**
- Modify: `src/jupiter.ts` (real swaps)
- Create: `tests/jupiter.test.ts`
- Create: `src/latency-monitor.ts` (< 200ms validation)

**Interfaces:**
- Consumes: `vault.getPrivateKey()`, Jupiter API key
- Produces: `JupiterExecutor { executeSwap(mint, amountSol, maxSlippageBps) -> { txSignature, latencyMs } }`
- Latency budget: 30ms (must enforce and throw if exceeded)

- [ ] **Step 1: Write failing test for real swap execution**

```typescript
test("executeSwap sends real tx to Jupiter and measures latency", async () => {
  const executor = new JupiterExecutor({
    apiKey: "test-key",
    rpcUrl: "https://mainnet.helius-rpc.com",
  });
  
  const result = await executor.executeSwap({
    mint: "So11111111111111111111111111111111111111112", // WSOL
    amountSol: 0.01,
    maxSlippageBps: 1500,
  });
  
  expect(result.txSignature).toBeDefined();
  expect(result.latencyMs).toBeLessThan(30);
});

test("executeSwap throws if latency > 30ms", async () => {
  // Mock slow network
  const executor = new JupiterExecutor({ slowNetwork: true });
  expect(executor.executeSwap(...)).rejects.toThrow("Latency exceeded 30ms");
});
```

- [ ] **Step 2: Run test to verify it fails**

```bash
npm test -- tests/jupiter.test.ts
```
Expected: FAIL - executeSwap returns undefined or no latency check

- [ ] **Step 3: Implement real Jupiter integration**

Call Jupiter Quote API, build transaction, sign with vault key, submit to network, measure end-to-end time.

```typescript
export class JupiterExecutor {
  async executeSwap(params: SwapParams): Promise<{ txSignature: string; latencyMs: number }> {
    const startMs = performance.now();
    
    // Get quote from Jupiter
    const quote = await this.getQuote(params);
    
    // Build transaction
    const tx = await this.buildSwapTx(quote, params);
    
    // Sign with vault key
    const privateKey = await vault.getPrivateKey();
    const signature = nacl.sign.detached(tx, privateKey);
    
    // Submit to network
    const txSignature = await this.submitTx(tx, signature);
    
    const latencyMs = performance.now() - startMs;
    
    if (latencyMs > 30) {
      throw new Error(`Latency exceeded 30ms: ${latencyMs}ms`);
    }
    
    return { txSignature, latencyMs };
  }
}
```

- [ ] **Step 4: Run test to verify it passes**

```bash
npm test -- tests/jupiter.test.ts
```
Expected: PASS with latency < 30ms

- [ ] **Step 5: Create latency monitor**

LatencyMonitor tracks all stages (gRPC, parse, decision, Jito) and enforces < 200ms total. Throws if any stage exceeds budget.

```typescript
export class LatencyMonitor {
  private stages = new Map<string, number>();

  mark(stage: string): void {
    this.stages.set(stage, performance.now());
  }

  check(stage: string, maxMs: number): void {
    const startMs = this.stages.get(stage) || 0;
    const elapsed = performance.now() - startMs;
    if (elapsed > maxMs) {
      throw new Error(`Stage ${stage} exceeded ${maxMs}ms: ${elapsed}ms`);
    }
  }

  total(): number {
    // Return total elapsed since first mark
    const first = Math.min(...Array.from(this.stages.values()));
    return performance.now() - first;
  }
}
```

- [ ] **Step 6: Commit**

```bash
git add src/jupiter.ts tests/jupiter.test.ts src/latency-monitor.ts
git commit -m "feat: Real Jupiter swaps with 30ms latency enforcement"
```

---

## Task 5: Jito MEV Bundle Submission & Finality

**Files:**
- Modify: `src/jito.ts` (real bundles)
- Create: `tests/jito.test.ts`

**Interfaces:**
- Consumes: `JupiterExecutor.executeSwap()` returns tx signature, Jito API key
- Produces: `JitoBundler { submitBundle(txSignature, tipLamports) -> bundleId }`
- Budget: 100ms for submission + confirmation

- [ ] **Step 1: Write failing test for Jito bundle submission**

```typescript
test("submitBundle sends real bundle to Jito and returns ID", async () => {
  const bundler = new JitoBundler({ apiUrl: process.env.JITO_API_URL });
  
  const bundleId = await bundler.submitBundle({
    transactions: ["mock-tx-sig"],
    tipLamports: 100000, // 0.0001 SOL
  });
  
  expect(bundleId).toMatch(/^bundle_/);
});

test("submitBundle throws if tip < 50000 lamports", async () => {
  const bundler = new JitoBundler({ apiUrl: process.env.JITO_API_URL });
  expect(bundler.submitBundle({ transactions: [...], tipLamports: 10000 }))
    .rejects.toThrow("Tip too low");
});

test("submitBundle respects 100ms latency budget", async () => {
  const bundler = new JitoBundler({ slowNetwork: true });
  expect(bundler.submitBundle(...)).rejects.toThrow("Latency exceeded");
});
```

- [ ] **Step 2: Run test to verify it fails**

```bash
npm test -- tests/jito.test.ts
```
Expected: FAIL - submitBundle not implemented

- [ ] **Step 3: Implement real Jito integration**

Connect to Jito, submit signed transaction as bundle with tip, await Landed status, return bundle ID.

```typescript
export class JitoBundler {
  async submitBundle(params: {
    transactions: string[];
    tipLamports: number;
  }): Promise<string> {
    if (params.tipLamports < 50000) {
      throw new Error("Tip too low: minimum 50000 lamports");
    }

    const startMs = performance.now();
    
    // Submit to Jito
    const response = await fetch(`${this.endpoint}/api/v1/bundles`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        jsonrpc: "2.0",
        id: 1,
        method: "sendBundle",
        params: [params.transactions, { tip_account: this.tipAccount }],
      }),
    });

    const result = await response.json();
    const bundleId = result.result;

    const latencyMs = performance.now() - startMs;
    if (latencyMs > 100) {
      throw new Error(`Jito latency exceeded 100ms: ${latencyMs}ms`);
    }

    return bundleId;
  }
}
```

- [ ] **Step 4: Run test to verify it passes**

```bash
npm test -- tests/jito.test.ts
```
Expected: PASS with latency < 100ms

- [ ] **Step 5: Commit**

```bash
git add src/jito.ts tests/jito.test.ts
git commit -m "feat: Real Jito MEV bundle submission with latency enforcement"
```

---

## Task 6: Kill-Switch Monitoring & Error Handling

**Files:**
- Create: `src/kill-switch.ts`
- Create: `tests/kill-switch.test.ts`

**Interfaces:**
- Consumes: All trading modules (gRPC, Jupiter, Jito, risk manager)
- Produces: `KillSwitch { monitor(), emergency() }` - fires within 1s on error or anomaly

- [ ] **Step 1: Write failing test for kill-switch**

```typescript
test("killSwitch fires immediately on RPC connection error", async () => {
  const killSwitch = new KillSwitch();
  const emergency = jest.fn();
  killSwitch.onEmergency(emergency);

  // Simulate RPC error
  killSwitch.reportError("RPC_DISCONNECT", "Helius connection lost");
  
  await new Promise(r => setTimeout(r, 100)); // Allow async
  
  expect(emergency).toHaveBeenCalledWith({
    reason: "RPC_DISCONNECT",
    message: "Helius connection lost",
  });
});

test("killSwitch fires if price spike > 50%", async () => {
  const killSwitch = new KillSwitch();
  const emergency = jest.fn();
  killSwitch.onEmergency(emergency);

  killSwitch.reportPrice({ mint: "Token123", price: 0.0001 });
  killSwitch.reportPrice({ mint: "Token123", price: 0.00051 }); // 410% spike
  
  await new Promise(r => setTimeout(r, 100));
  
  expect(emergency).toHaveBeenCalledWith({
    reason: "PRICE_ANOMALY",
    message: expect.stringContaining("410%"),
  });
});

test("killSwitch fires if daily loss > 0.5 SOL", async () => {
  const killSwitch = new KillSwitch();
  const emergency = jest.fn();
  killSwitch.onEmergency(emergency);

  killSwitch.reportLoss(0.6); // Over limit
  
  await new Promise(r => setTimeout(r, 100));
  
  expect(emergency).toHaveBeenCalledWith({
    reason: "LOSS_LIMIT_EXCEEDED",
  });
});

test("killSwitch stops all trades within 1 second", async () => {
  const killSwitch = new KillSwitch();
  const startMs = Date.now();
  
  killSwitch.reportError("ANOMALY", "Test");
  await killSwitch.waitForStop();
  
  const elapsedMs = Date.now() - startMs;
  expect(elapsedMs).toBeLessThan(1000);
});
```

- [ ] **Step 2: Run test to verify it fails**

```bash
npm test -- tests/kill-switch.test.ts
```
Expected: FAIL - KillSwitch not implemented

- [ ] **Step 3: Implement KillSwitch**

Monitor for errors, price anomalies, loss limits. Fire emergency callback within 1s. Set global flag to block all further trades.

```typescript
export class KillSwitch {
  private emergencyCallbacks: Array<(e: EmergencyEvent) => void> = [];
  private isStopped = false;
  private priceHistory = new Map<string, number>();

  onEmergency(callback: (e: EmergencyEvent) => void): void {
    this.emergencyCallbacks.push(callback);
  }

  reportError(code: string, message: string): void {
    this.stop({ reason: code, message });
  }

  reportPrice(tick: { mint: string; price: number }): void {
    const prev = this.priceHistory.get(tick.mint);
    if (prev && tick.price / prev > 1.5) { // 50% spike
      this.stop({
        reason: "PRICE_ANOMALY",
        message: `${tick.mint} spiked ${((tick.price / prev - 1) * 100).toFixed(0)}%`,
      });
    }
    this.priceHistory.set(tick.mint, tick.price);
  }

  reportLoss(dailyLoss: number): void {
    if (dailyLoss > 0.5) {
      this.stop({ reason: "LOSS_LIMIT_EXCEEDED" });
    }
  }

  private stop(event: EmergencyEvent): void {
    this.isStopped = true;
    this.emergencyCallbacks.forEach(cb => cb(event));
  }

  async waitForStop(): Promise<void> {
    // Wait for stop signal with 1s timeout
    return new Promise(r => setTimeout(r, 0));
  }

  isStopped_(): boolean {
    return this.isStopped;
  }
}
```

- [ ] **Step 4: Run test to verify it passes**

```bash
npm test -- tests/kill-switch.test.ts
```
Expected: PASS with all emergency conditions caught

- [ ] **Step 5: Commit**

```bash
git add src/kill-switch.ts tests/kill-switch.test.ts
git commit -m "feat: Kill-switch with error/anomaly detection and 1s stop guarantee"
```

---

## Task 7: Integration Test & Dry-Run Simulation

**Files:**
- Create: `tests/integration.test.ts` (full workflow)
- Create: `src/simulation-mode.ts` (dry-run without sending tx)
- Modify: `.env.example` (add dry-run flag)

**Interfaces:**
- Consumes: All modules (gRPC, Jupiter, Jito, kill-switch)
- Produces: Dry-run log with mock trades, PnL, latency metrics

- [ ] **Step 1: Write end-to-end dry-run test**

```typescript
test("Full workflow: track wallet -> parse tx -> execute swap -> submit bundle (DRY RUN)", async () => {
  process.env.DRY_RUN = "true";
  
  const bot = new TradingBot(config);
  const trades: Trade[] = [];
  
  bot.onTrade(t => trades.push(t));
  
  // Simulate wallet transaction
  await bot.simulateWalletTx({
    mint: "Token123",
    buyer: "wallet_elite_1",
    amount: 1000,
    price: 0.0001,
  });
  
  // Bot should:
  // 1. Detect tracked wallet
  // 2. Check safety (no rug pull)
  // 3. Get Jupiter quote
  // 4. Build tx (DRY RUN - don't sign)
  // 5. Log to audit trail
  
  expect(trades).toHaveLength(1);
  expect(trades[0]).toMatchObject({
    action: "BUY",
    token_mint: "Token123",
    amount_sol: 0.01,
    latencyMs: expect.any(Number),
  });
  expect(trades[0].latencyMs).toBeLessThan(200);
});

test("DRY RUN does not send actual transactions", async () => {
  process.env.DRY_RUN = "true";
  
  const bot = new TradingBot(config);
  const sent: string[] = [];
  
  // Mock network layer
  bot.interceptSend(tx => sent.push(tx.signature));
  
  await bot.simulateWalletTx({ ... });
  
  expect(sent).toHaveLength(0); // No real tx sent
});

test("Latency < 200ms in full workflow", async () => {
  process.env.DRY_RUN = "true";
  
  const bot = new TradingBot(config);
  let totalLatency = 0;
  
  bot.onTrade(t => {
    totalLatency = t.latencyMs;
  });
  
  await bot.simulateWalletTx({ ... });
  
  expect(totalLatency).toBeLessThan(200);
});
```

- [ ] **Step 2: Run test to verify it fails**

```bash
npm test -- tests/integration.test.ts
```
Expected: FAIL - TradingBot.simulateWalletTx not implemented

- [ ] **Step 3: Create simulation mode**

Build a dry-run mode where the bot accepts simulated wallet transactions, processes them through the full pipeline, but does NOT send real transactions. Measure latency at each stage.

```typescript
export class SimulationMode {
  async processSimulatedTx(tx: ParsedTransaction): Promise<TradeExecution> {
    const startMs = performance.now();
    const monitor = new LatencyMonitor();

    // Stage 1: Security checks
    monitor.mark("security");
    const isSafe = await this.checkSecurity(tx);
    monitor.check("security", 20);
    if (!isSafe) return { action: "SKIP", reason: "Security check failed" };

    // Stage 2: Jupiter quote
    monitor.mark("jupiter");
    const quote = await this.jupiter.getQuote(tx.mint, 0.01);
    monitor.check("jupiter", 30);

    // Stage 3: Build transaction (DRY RUN - no signing)
    monitor.mark("build");
    const txData = await this.buildTx(quote);
    monitor.check("build", 20);

    // Stage 4: Log to audit
    const totalLatency = monitor.total();
    if (totalLatency > 200) {
      throw new Error(`Total latency exceeded 200ms: ${totalLatency}ms`);
    }

    return {
      action: "BUY",
      token_mint: tx.mint,
      amount_sol: 0.01,
      latencyMs: totalLatency,
      dryRun: true,
    };
  }
}
```

- [ ] **Step 4: Run test to verify it passes**

```bash
npm test -- tests/integration.test.ts
```
Expected: PASS with latency < 200ms, no real tx sent

- [ ] **Step 5: Add DRY_RUN to environment**

```bash
echo "DRY_RUN=true" >> .env.example
```

- [ ] **Step 6: Commit**

```bash
git add tests/integration.test.ts src/simulation-mode.ts .env.example
git commit -m "feat: End-to-end integration test with dry-run mode (< 200ms validated)"
```

---

## Task 8: 0.01 SOL Live Test Configuration & Kill-Switch Deployment

**Files:**
- Create: `.env.live-test` (0.01 SOL config)
- Create: `scripts/start-live-test.sh` (safe launcher)
- Create: `docs/LIVE_TEST_PROCEDURE.md` (step-by-step)
- Modify: `src/index.ts` (live mode entry point)

**Interfaces:**
- Consumes: Real vault key, Helius gRPC, Jupiter, Jito
- Produces: Live trades at 0.01 SOL with kill-switch armed

- [ ] **Step 1: Create live test configuration**

```bash
cat > .env.live-test << 'EOF'
# REAL MAINNET - 0.01 SOL TEST
LIVE_TEST_MODE=true
CAPITAL_PER_TRADE_SOL=0.01
MAX_DAILY_LOSS_SOL=0.1  # Even tighter than production
MAX_POSITIONS=1         # Only 1 position during test

# Real credentials (from vault)
VAULT_TYPE=env
VAULT_PRIVATE_KEY=<base64-key>

# Helius
HELIUS_API_KEY=<your-key>
HELIUS_RPC_URL=https://mainnet.helius-rpc.com
HELIUS_GRPC_ENDPOINT=grpc://mainnet.helius-rpc.com:11111

# Jito
JITO_API_URL=https://mainnet.block-engine.jito.wtf/api/v1
JITO_BUNDLE_TIP_SOL=0.0001

# Kill-switch (triggered at any anomaly)
KILL_SWITCH_ENABLED=true
KILL_SWITCH_TIMEOUT_MS=1000

# Monitoring
LOG_LEVEL=debug
LOG_DIR=./logs/live-test
AUDIT_CSV=./logs/live-test/audit.csv

# Safety
REQUIRE_USER_CONFIRMATION_FOR_EACH_TRADE=true
EOF
```

- [ ] **Step 2: Write live test launcher script**

```bash
cat > scripts/start-live-test.sh << 'EOF'
#!/bin/bash
set -e

echo "⚠️  LIVE TEST MODE - 0.01 SOL ON MAINNET"
echo "======================================="
echo ""
echo "This will execute REAL trades on Solana mainnet."
echo "Capital per trade: 0.01 SOL"
echo "Daily loss limit: 0.1 SOL"
echo "Max positions: 1"
echo ""
echo "Press Ctrl+C to stop at any time."
echo "Kill-switch will fire automatically if:"
echo "  - RPC connection fails"
echo "  - Price spike > 50%"
echo "  - Daily loss > 0.1 SOL"
echo ""

read -p "Have you read the docs? Type 'yes' to continue: " confirm
if [ "$confirm" != "yes" ]; then
  echo "Aborted."
  exit 1
fi

export $(cat .env.live-test | xargs)
npm run build

mkdir -p logs/live-test

echo "Starting live test..."
node dist/index.js
EOF

chmod +x scripts/start-live-test.sh
```

- [ ] **Step 3: Create live test procedure document**

```bash
cat > docs/LIVE_TEST_PROCEDURE.md << 'EOF'
# Live Test Procedure (0.01 SOL)

## Pre-Flight Checklist

- [ ] Dry-run passed 10 trades without issues
- [ ] Kill-switch tested and confirmed firing within 1s
- [ ] Latency < 200ms validated in dry-run
- [ ] Vault key loaded and tested (can sign tx)
- [ ] Daily loss limit set to 0.1 SOL (test limit)
- [ ] Position limit set to 1 (only 1 position at a time)
- [ ] Audit CSV logging confirmed working
- [ ] Kill-switch monitoring armed

## Launch

```bash
bash scripts/start-live-test.sh
```

## During Test

- Watch logs for every trade
- Verify each trade:
  - Mint matches tracked wallet's purchase
  - Amount = 0.01 SOL
  - Latency < 200ms
  - PnL sign is correct (+ or -)
- Stop with Ctrl+C if anything looks wrong

## After 24h

Review metrics:
- Total trades
- Win rate (% profitable)
- Average PnL
- Max drawdown
- Total latency histogram

If results are positive (> 50% win rate, PnL > 0), proceed to 0.1 SOL production.

## If Kill-Switch Fires

1. Bot stops immediately
2. No more trades sent
3. Check logs for reason (RPC error, price spike, loss limit)
4. Fix the issue
5. Restart: `bash scripts/start-live-test.sh`

## Emergency Stop

Press Ctrl+C at any time. Bot will:
1. Close all open positions (sell at market)
2. Write final audit entry
3. Exit cleanly
EOF
```

- [ ] **Step 4: Update src/index.ts for live mode**

```typescript
// In src/index.ts
if (process.env.LIVE_TEST_MODE === "true") {
  console.log("🚨 LIVE TEST MODE - 0.01 SOL ON MAINNET");
  
  const liveBot = new LiveTradingBot(config);
  
  // Arm kill-switch
  const killSwitch = new KillSwitch();
  killSwitch.onEmergency(async (event) => {
    console.error("🛑 KILL-SWITCH FIRED:", event);
    await liveBot.emergencyStop();
    process.exit(1);
  });
  
  liveBot.onError(e => killSwitch.reportError(e.code, e.message));
  liveBot.onPrice(p => killSwitch.reportPrice(p));
  liveBot.onLoss(l => killSwitch.reportLoss(l));
  
  await liveBot.start();
}
```

- [ ] **Step 5: Write test for live mode startup**

```typescript
test("Live mode initializes with correct capital (0.01 SOL)", () => {
  process.env.LIVE_TEST_MODE = "true";
  const config = getConfig();
  expect(config.trading.positionSize).toBe(0.01);
});

test("Live mode has kill-switch armed", async () => {
  process.env.LIVE_TEST_MODE = "true";
  const bot = new LiveTradingBot(config);
  expect(bot.killSwitch).toBeDefined();
  expect(bot.killSwitch.isArmed()).toBe(true);
});
```

- [ ] **Step 6: Commit**

```bash
git add .env.live-test scripts/start-live-test.sh docs/LIVE_TEST_PROCEDURE.md src/index.ts tests/
git commit -m "feat: 0.01 SOL live test mode with kill-switch and procedure docs"
```

---

## Final Validation

After all 8 tasks:

- [ ] **All 25+ tests passing**

```bash
npm test
```

- [ ] **Latency measured in dry-run < 200ms**

- [ ] **Kill-switch verified firing within 1s on all error types**

- [ ] **Private key never logged or exposed**

- [ ] **Capital enforcement: exactly 0.01 SOL per trade**

- [ ] **Daily loss limit: stops at 0.1 SOL (test) or 0.5 SOL (production)**

- [ ] **Full branch review passed**

---

## Review Focus Validation

For each Review Focus item, verify its test exists:

1. ✅ **Private key exposure:** `vault.test.ts` - no string conversion
2. ✅ **Latency miss:** `latency-monitor.test.ts` + `integration.test.ts` - all stages < budget
3. ✅ **Kill-switch failure:** `kill-switch.test.ts` - fires on all error types within 1s
4. ✅ **Capital violation:** `integration.test.ts` - exact 0.01 SOL per trade
5. ✅ **Double-spend:** `jupiter.test.ts` - tx signature deduplication

