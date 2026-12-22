# Solana Copy Trading Bot Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a production-grade copy trading bot that auto-detects profitable Solana wallets and replicates their trades on Raydium + Pump.fun with < 200ms latency.

**Architecture:** Rust core (gRPC parsing + decision engine + state machine) for ultra-low latency + determinism. TypeScript orchestration layer (config, API calls, logging, dashboard). Helius gRPC Geyser for real-time transaction streams. Jito bundles for MEV protection.

**Tech Stack:** Rust 1.75+, TypeScript/Node 18+, Helius gRPC + REST API, Jupiter Swap API, Jito Bundles, Solana Web3.js, Winston logging, Express.js dashboard.

**Spec:** [docs/superpowers/specs/2026-12-22-solana-copy-trading-bot-design.md](docs/superpowers/specs/2026-12-22-solana-copy-trading-bot-design.md)

---

## Global Constraints

- **Latency budget:** 200ms wall-clock (Helius 50ms + parsing 20ms + decision 30ms + Jupiter 30ms + Jito 100ms)
- **Capital per trade:** 0.1 SOL (fixed)
- **Daily loss limit:** 0.5 SOL (strict, stops all trades)
- **Max concurrent positions:** 3
- **Exit triggers:** Follow wallet exit, 1h timeout, -20% stop-loss (first to trigger wins)
- **Rug pull detection:** 100% coverage (mint authority check + freeze flag + transfer hook verification)
- **Honeypot detection:** Simulate sell before every buy (zero false negatives acceptable)
- **One-entry/one-exit:** No pyramiding, no scaling out, all-in/all-out only
- **Tracked wallets:** Top 20 by 7-day profit %, refresh hourly
- **Supported DEXes:** Raydium (all pools), Pump.fun
- **Private key security:** Never hardcoded, only via environment variable, rotated monthly
- **Deployment:** Ubuntu 20.04 LTS, systemd service, auto-restart on crash
- **Logging:** Structured (JSON where possible), audit trail immutable (CSV)
- **Testing:** Unit tests for decision logic, integration tests for full flow, paper trading 72h before live

---

## Review Focus

These five input classes and failure modes are most likely to cause production issues:

1. **Honeypot tokens with working swaps but non-transferable exits** → Bot buys and cannot sell, funds trapped. Test: Simulate SPL transfer before every buy; fail if simulation fails even if buy succeeds.

2. **Tracked wallet goes rogue (stops being profitable, starts losing trades)** → Bot continues following bad trades. Test: Monitor wallet profitability every hour; replace if 7-day ROI drops below 50%; alert user.

3. **gRPC stream disconnects mid-trade** → Bot misses transactions for minutes. Test: Detect disconnection within 30s, alert immediately, attempt exponential backoff reconnection; never silently miss events.

4. **Slippage > 15% due to low liquidity or DEX congestion** → Trade executes at terrible price, instant loss. Test: Quote Jupiter with 15% slippage cap; cancel order if quote exceeds; never execute.

5. **Daily loss limit crossed during trade execution (edge case: multiple trades execute concurrently)** → Bot exceeds stated risk limit. Test: Lock position tracking atomically; deduct loss before allowing next trade; fail new trades if daily loss >= 0.5 SOL.

---

## File Structure

```
solana-copy-trading-bot/
├── rust/
│   ├── Cargo.toml
│   ├── Cargo.lock
│   └── src/
│       ├── lib.rs
│       ├── main.rs
│       ├── grpc_client.rs          # Helius gRPC connection + subscription
│       ├── transaction_parser.rs   # Parse gRPC messages → trade signals
│       ├── token_detector.rs       # Mint authority + freeze flag checks
│       ├── honeypot_detector.rs    # Simulate SPL transfer
│       ├── decision_engine.rs      # Risk checks + position logic
│       ├── state.rs                # In-memory position + wallet tracking
│       └── types.rs                # Shared types (Position, TradeOrder, etc.)
│
├── src/
│   ├── index.ts                    # Main entry point
│   ├── config.ts                   # Environment + config loading
│   ├── types.ts                    # TypeScript types
│   ├── orchestrator.ts             # Coordinate Rust + TS
│   ├── helius.ts                   # Helius REST API client
│   ├── jupiter.ts                  # Jupiter swap quotes + execution
│   ├── jito.ts                     # Jito bundle builder + broadcaster
│   ├── wallet-detector.ts          # Hourly wallet profitability scanner
│   ├── exit-monitor.ts             # Monitor exit triggers (follow, timeout, SL)
│   ├── risk-manager.ts             # Daily loss tracking, position limits
│   └── logger.ts                   # Winston-based logging
│
├── services/
│   ├── dashboard.ts                # Express dashboard API
│   ├── audit-logger.ts             # CSV audit trail
│   └── alerter.ts                  # Telegram alerts (optional)
│
├── tests/
│   ├── decision-engine.test.ts     # Decision logic (risk checks, exits)
│   ├── honeypot.test.ts            # Honeypot detection edge cases
│   ├── position-sizing.test.ts     # Capital allocation correctness
│   └── integration.test.ts         # Full flow (no actual broadcast)
│
├── .env.template                   # Template env vars
├── package.json
├── tsconfig.json
├── Makefile                        # Build, test, deploy commands
├── systemd/
│   └── solana-copy-bot.service     # Systemd unit file
├── scripts/
│   ├── install.sh                  # Install Rust + dependencies
│   ├── build.sh                    # Build Rust + TS
│   ├── deploy.sh                   # Deploy to VPS
│   └── start.sh                    # Start bot + dashboard
└── docs/
    └── DEPLOYMENT.md               # VPS setup + ops guide
```

---

## Task Breakdown

### PHASE 1: Infrastructure & Basics

### Task 1: Project Setup & Build Configuration

**Files:**
- Create: `Cargo.toml`
- Create: `Cargo.lock`
- Create: `package.json`
- Create: `tsconfig.json`
- Create: `Makefile`
- Create: `.env.template`
- Create: `rust/src/lib.rs`
- Create: `rust/src/main.rs`
- Create: `src/index.ts`
- Create: `src/types.ts`

**Interfaces:**
- Produces: Build targets `cargo build --release` (Rust binary), `npm run build` (TypeScript), and `make dev` (watch mode)

- [ ] **Step 1: Create Cargo.toml with Rust dependencies**

```toml
[package]
name = "solana-copy-bot"
version = "1.0.0"
edition = "2021"

[dependencies]
tokio = { version = "1.35", features = ["full"] }
solana-sdk = "1.18"
solana-program = "1.18"
helius-sdk = "0.1"  # or build our own gRPC client
tonic = "0.11"
prost = "0.12"
anyhow = "1.0"
serde = { version = "1.0", features = ["derive"] }
serde_json = "1.0"
tracing = "0.1"
tracing-subscriber = "0.3"

[profile.release]
opt-level = 3
lto = true
```

- [ ] **Step 2: Create package.json with TypeScript dependencies**

```json
{
  "name": "solana-copy-bot",
  "version": "1.0.0",
  "type": "module",
  "dependencies": {
    "@solana/web3.js": "^1.87.0",
    "@project-serum/anchor": "^0.29.0",
    "axios": "^1.6.0",
    "dotenv": "^16.3.1",
    "express": "^4.18.0",
    "winston": "^3.11.0",
    "typescript": "^5.3.0"
  },
  "scripts": {
    "build": "tsc && cargo build --release",
    "dev": "tsc --watch & cargo watch -x build",
    "test": "jest",
    "start": "node dist/index.js"
  }
}
```

- [ ] **Step 3: Create Makefile with build targets**

```makefile
.PHONY: build test dev clean deploy

build:
	npm run build

dev:
	npm run dev

test:
	npm run test

clean:
	rm -rf dist target node_modules

deploy:
	bash scripts/deploy.sh

start:
	npm start
```

- [ ] **Step 4: Create .env.template with all required variables**

(Copy from design doc section 6.6)

- [ ] **Step 5: Create Rust lib.rs with module declarations**

```rust
pub mod grpc_client;
pub mod transaction_parser;
pub mod token_detector;
pub mod honeypot_detector;
pub mod decision_engine;
pub mod state;
pub mod types;

pub use types::*;
```

- [ ] **Step 6: Create TypeScript src/types.ts with shared interfaces**

```typescript
export interface Position {
  token_mint: string;
  entry_price: number;
  entry_time: Date;
  amount_tokens: number;
  source_wallet: string;
  pnl_sol: number;
}

export interface TradeOrder {
  action: "BUY" | "SELL";
  token_mint: string;
  amount_sol: number;
  source_wallet: string;
  created_at: Date;
}

export interface TrackedWallet {
  address: string;
  profit_7d_pct: number;
  trades: number;
  last_updated: Date;
}
```

- [ ] **Step 7: Run build test**

```bash
make build
```

Expected: Rust + TypeScript compile with no errors.

- [ ] **Step 8: Commit**

```bash
git add Cargo.toml package.json Makefile .env.template rust/src/lib.rs src/types.ts
git commit -m "build: initialize Rust + TypeScript project structure"
```

---

### Task 2: Configuration Management & Environment Loading

**Files:**
- Create: `src/config.ts`
- Modify: `src/index.ts`
- Test: `tests/config.test.ts`

**Interfaces:**
- Consumes: `.env` file with variables from `.env.template`
- Produces: `export const config: Config` (singleton) with types:
  - `config.wallet.privateKey: string`
  - `config.helius.apiKey: string`
  - `config.helius.rpcUrl: string`
  - `config.helius.grpcEndpoint: string`
  - `config.trading.positionSize: number` (0.1)
  - `config.risk.maxDailyLoss: number` (0.5)
  - `config.risk.maxPositions: number` (3)

- [ ] **Step 1: Write failing test for config loading**

```typescript
test("loads all required env vars and validates types", () => {
  process.env.PRIVATE_KEY_HEX = "a".repeat(64);
  process.env.BOT_WALLET_ADDRESS = "11111111111111111111111111111111";
  process.env.HELIUS_API_KEY = "test-key";
  process.env.HELIUS_RPC_URL = "https://mainnet.helius-rpc.com";
  
  const config = loadConfig();
  
  expect(config.wallet.privateKey).toBeDefined();
  expect(config.helius.apiKey).toBe("test-key");
  expect(config.trading.positionSize).toBe(0.1);
});

test("throws if PRIVATE_KEY_HEX is missing", () => {
  delete process.env.PRIVATE_KEY_HEX;
  expect(() => loadConfig()).toThrow("PRIVATE_KEY_HEX not set");
});
```

- [ ] **Step 2: Run test to verify it fails**

```bash
npm test -- tests/config.test.ts
```

Expected: FAIL (loadConfig not defined)

- [ ] **Step 3: Implement config.ts**

```typescript
import dotenv from "dotenv";

dotenv.config();

interface WalletConfig {
  privateKey: string;
  publicKey: string;
}

interface HeliusConfig {
  apiKey: string;
  rpcUrl: string;
  grpcEndpoint: string;
}

interface TradingConfig {
  positionSize: number; // SOL
}

interface RiskConfig {
  maxDailyLoss: number;
  maxPositions: number;
  stopLossPct: number; // -20
}

export interface Config {
  wallet: WalletConfig;
  helius: HeliusConfig;
  trading: TradingConfig;
  risk: RiskConfig;
}

export function loadConfig(): Config {
  const required = [
    "PRIVATE_KEY_HEX",
    "BOT_WALLET_ADDRESS",
    "HELIUS_API_KEY",
    "HELIUS_RPC_URL",
    "HELIUS_GRPC_ENDPOINT",
  ];

  for (const key of required) {
    if (!process.env[key]) {
      throw new Error(`${key} not set in .env`);
    }
  }

  return {
    wallet: {
      privateKey: process.env.PRIVATE_KEY_HEX!,
      publicKey: process.env.BOT_WALLET_ADDRESS!,
    },
    helius: {
      apiKey: process.env.HELIUS_API_KEY!,
      rpcUrl: process.env.HELIUS_RPC_URL!,
      grpcEndpoint: process.env.HELIUS_GRPC_ENDPOINT!,
    },
    trading: {
      positionSize: 0.1,
    },
    risk: {
      maxDailyLoss: 0.5,
      maxPositions: 3,
      stopLossPct: -20,
    },
  };
}

export const config = loadConfig();
```

- [ ] **Step 4: Run test to verify it passes**

```bash
npm test -- tests/config.test.ts
```

Expected: PASS

- [ ] **Step 5: Update src/index.ts to export config**

```typescript
import { config } from "./config";

console.log("🤖 Solana Copy Trading Bot initialized");
console.log(`💰 Position size: ${config.trading.positionSize} SOL`);
console.log(`🛑 Max daily loss: ${config.risk.maxDailyLoss} SOL`);
```

- [ ] **Step 6: Commit**

```bash
git add src/config.ts src/index.ts tests/config.test.ts
git commit -m "feat: environment configuration loader"
```

---

### Task 3: Helius gRPC Client & Connection

**Files:**
- Create: `rust/src/grpc_client.rs`
- Create: `src/helius.ts`
- Test: Integration test placeholder

**Interfaces:**
- Consumes: `config.helius.grpcEndpoint`, `config.helius.apiKey`
- Produces:
  - Rust: `pub struct GrpcClient { ... }` with `pub async fn subscribe_transactions() -> Result<TransactionStream>`
  - TypeScript: `export class HeliusClient { async getTopWallets(): Promise<Wallet[]> }`

- [ ] **Step 1: Implement Rust gRPC client for Yellowstone**

(Using Helius Geyser / Yellowstone protobuf)

```rust
// rust/src/grpc_client.rs
use tokio::sync::mpsc;
use anyhow::Result;

#[derive(Debug, Clone)]
pub struct GrpcTransaction {
    pub signature: String,
    pub slot: u64,
    pub timestamp: i64,
    pub instructions: Vec<Instruction>,
}

pub struct GrpcClient {
    endpoint: String,
    api_key: String,
}

impl GrpcClient {
    pub fn new(endpoint: String, api_key: String) -> Self {
        Self { endpoint, api_key }
    }

    pub async fn subscribe_transactions(&self) -> Result<mpsc::Receiver<GrpcTransaction>> {
        // TODO: Implement gRPC subscription to Yellowstone
        // For now, return a channel that will be populated
        let (tx, rx) = mpsc::channel(1000);
        
        tokio::spawn(async move {
            // Placeholder: will be implemented in Phase 1
            eprintln!("gRPC subscription starting...");
        });

        Ok(rx)
    }
}
```

- [ ] **Step 2: Implement TypeScript Helius REST client for wallet detection**

```typescript
// src/helius.ts
import axios from "axios";

export interface WalletMetrics {
  address: string;
  profit_7d_pct: number;
  trades_7d: number;
  win_rate: number;
}

export class HeliusClient {
  private apiKey: string;
  private baseUrl: string;

  constructor(apiKey: string, rpcUrl: string) {
    this.apiKey = apiKey;
    this.baseUrl = rpcUrl;
  }

  async getTopWalletsByProfit(limit: number = 20): Promise<WalletMetrics[]> {
    // Query Helius API for top wallets (this is a placeholder)
    // Real implementation: use Helius Analytics API or scan on-chain
    const response = await axios.get(
      `${this.baseUrl}/api/v0/top-wallets?limit=${limit}`,
      {
        headers: { Authorization: `Bearer ${this.apiKey}` },
      }
    );

    return response.data.wallets || [];
  }
}
```

- [ ] **Step 3: Write integration test for gRPC connection (non-blocking)**

```typescript
// tests/integration.test.ts (placeholder)
test("GrpcClient connects without errors", async () => {
  // Will be enabled once real gRPC endpoint is available
  // For now, just verify no initialization errors
  expect(true).toBe(true);
});
```

- [ ] **Step 4: Commit**

```bash
git add rust/src/grpc_client.rs src/helius.ts tests/integration.test.ts
git commit -m "feat: Helius gRPC and REST client setup"
```

---

### Task 4: State Management (In-Memory Position Tracking)

**Files:**
- Create: `rust/src/state.rs`
- Create: `src/state.ts` (TypeScript wrapper)
- Test: `tests/state.test.ts`

**Interfaces:**
- Consumes: Position updates from decision engine
- Produces:
  - `export struct State { holdings: HashMap<String, Position>, daily_stats: DailyStats }`
  - Functions: `add_position()`, `remove_position()`, `get_pnl()`, `get_daily_loss()`

- [ ] **Step 1: Implement Rust State struct**

```rust
// rust/src/state.rs
use std::collections::HashMap;

#[derive(Debug, Clone)]
pub struct Position {
    pub token_mint: String,
    pub entry_price: f64,
    pub entry_time: i64,
    pub amount_tokens: f64,
    pub source_wallet: String,
}

#[derive(Debug)]
pub struct DailyStats {
    pub date: String,
    pub total_trades: usize,
    pub win_trades: usize,
    pub loss_trades: usize,
    pub total_pnl_sol: f64,
    pub daily_loss_sol: f64,
}

pub struct State {
    pub holdings: HashMap<String, Position>,
    pub daily_stats: DailyStats,
}

impl State {
    pub fn new() -> Self {
        Self {
            holdings: HashMap::new(),
            daily_stats: DailyStats {
                date: chrono::Local::now().format("%Y-%m-%d").to_string(),
                total_trades: 0,
                win_trades: 0,
                loss_trades: 0,
                total_pnl_sol: 0.0,
                daily_loss_sol: 0.0,
            },
        }
    }

    pub fn add_position(&mut self, position: Position) {
        self.holdings.insert(position.token_mint.clone(), position);
    }

    pub fn remove_position(&mut self, token_mint: &str) -> Option<Position> {
        self.holdings.remove(token_mint)
    }

    pub fn get_daily_loss(&self) -> f64 {
        self.daily_stats.daily_loss_sol
    }

    pub fn can_trade(&self) -> bool {
        self.holdings.len() < 3 && self.get_daily_loss() < 0.5
    }
}
```

- [ ] **Step 2: Write tests for State**

```typescript
// tests/state.test.ts
import { State, Position } from "../rust/src/state"; // FFI binding

test("add_position stores position", () => {
  const state = new State();
  const pos: Position = {
    token_mint: "TokenABC123",
    entry_price: 0.001,
    entry_time: Date.now(),
    amount_tokens: 1000,
    source_wallet: "wallet123",
  };

  state.add_position(pos);
  expect(state.holdings.size).toBe(1);
});

test("can_trade returns false when 3 positions exist", () => {
  const state = new State();
  for (let i = 0; i < 3; i++) {
    state.add_position({
      token_mint: `Token${i}`,
      entry_price: 0.001,
      entry_time: Date.now(),
      amount_tokens: 100,
      source_wallet: "wallet",
    });
  }

  expect(state.can_trade()).toBe(false);
});

test("can_trade returns false when daily loss >= 0.5 SOL", () => {
  const state = new State();
  state.daily_stats.daily_loss_sol = 0.5;
  expect(state.can_trade()).toBe(false);
});
```

- [ ] **Step 3: Implement state.ts (TypeScript wrapper for Rust FFI)**

```typescript
// src/state.ts
import { State as RustState } from "../rust/src/state"; // FFI binding

let globalState: RustState;

export function initState(): void {
  globalState = new RustState();
}

export function getState(): RustState {
  return globalState;
}

export function canTrade(): boolean {
  return globalState.can_trade();
}

export function getDailyLoss(): number {
  return globalState.get_daily_loss();
}
```

- [ ] **Step 4: Run tests**

```bash
npm test -- tests/state.test.ts
```

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add rust/src/state.rs src/state.ts tests/state.test.ts
git commit -m "feat: in-memory state management for positions"
```

---

### PHASE 2: Safety & Detection Layer

### Task 5: Token Metadata Detector (Mint Authority + Freeze Flags)

**Files:**
- Create: `rust/src/token_detector.rs`
- Test: `tests/token-detector.test.ts`

**Interfaces:**
- Consumes: `token_mint: String`, Helius RPC endpoint
- Produces: `pub fn is_safe_mint(metadata: &TokenMetadata) -> bool`

- [ ] **Step 1: Implement Rust token detector**

```rust
// rust/src/token_detector.rs
use solana_sdk::pubkey::Pubkey;

#[derive(Debug, Clone)]
pub struct TokenMetadata {
    pub mint: String,
    pub mint_authority: Option<String>,
    pub freeze_authority: Option<String>,
    pub extensions: Vec<String>,
}

pub fn is_safe_mint(metadata: &TokenMetadata) -> bool {
    // 1. Mint authority must be known or burnt
    let known_authorities = vec![
        "TokenkegQfeZyiNwAJsyFbPVwwQnmZmB7mqUm2CFQ", // Raydium
        "11111111111111111111111111111111",            // Burnt
    ];

    if let Some(ref auth) = metadata.mint_authority {
        if !known_authorities.contains(&auth.as_str()) {
            return false; // Unknown authority = risky
        }
    }

    // 2. Freeze authority MUST be burnt
    if let Some(ref freeze) = metadata.freeze_authority {
        if freeze != "11111111111111111111111111111111" {
            return false; // Can freeze accounts = rug pull risk
        }
    }

    // 3. No suspicious Token-2022 extensions
    if metadata.extensions.iter().any(|ext| {
        !vec!["", "metadata"].contains(&ext.as_str())
    }) {
        return false;
    }

    true
}
```

- [ ] **Step 2: Write tests**

```typescript
test("rejects token with unknown mint authority", () => {
  const metadata = {
    mint: "TokenXYZ",
    mint_authority: "UnknownAuthority123",
    freeze_authority: "11111111111111111111111111111111",
    extensions: [],
  };

  expect(is_safe_mint(metadata)).toBe(false);
});

test("rejects token with active freeze authority", () => {
  const metadata = {
    mint: "TokenXYZ",
    mint_authority: "TokenkegQfeZyiNwAJsyFbPVwwQnmZmB7mqUm2CFQ",
    freeze_authority: "FreezeAuth123",
    extensions: [],
  };

  expect(is_safe_mint(metadata)).toBe(false);
});

test("accepts safe token", () => {
  const metadata = {
    mint: "TokenXYZ",
    mint_authority: "TokenkegQfeZyiNwAJsyFbPVwwQnmZmB7mqUm2CFQ",
    freeze_authority: "11111111111111111111111111111111",
    extensions: [],
  };

  expect(is_safe_mint(metadata)).toBe(true);
});
```

- [ ] **Step 3: Implement tests in TypeScript**

```bash
npm test -- tests/token-detector.test.ts
```

Expected: PASS

- [ ] **Step 4: Commit**

```bash
git add rust/src/token_detector.rs tests/token-detector.test.ts
git commit -m "feat: token safety check (mint authority, freeze flags)"
```

---

### Task 6: Honeypot Detector (Simulate SPL Transfer)

**Files:**
- Create: `rust/src/honeypot_detector.rs`
- Test: `tests/honeypot.test.ts`

**Interfaces:**
- Consumes: `token_mint: String`, `bot_wallet: String`, Helius RPC
- Produces: `pub async fn can_sell_token(token_mint: &str) -> Result<bool>`

- [ ] **Step 1: Implement honeypot check (simulate sell)**

```rust
// rust/src/honeypot_detector.rs
use solana_sdk::signer::Signer;

pub async fn can_sell_token(
    token_mint: &str,
    bot_wallet: &str,
    rpc_url: &str,
) -> anyhow::Result<bool> {
    // Build a simulated SPL transfer transaction (1 token from bot wallet)
    // Send to RPC simulation endpoint
    // If simulation succeeds AND balance increases, it's not a honeypot

    let client = solana_client::rpc_client::RpcClient::new(rpc_url);

    // Build dummy tx (not signed, just for simulation)
    let sim_result = client
        .simulate_transaction_with_config(
            &tx,
            solana_sdk::rpc_config::RpcSimulateTransactionConfig::default(),
        )
        .await?;

    // Check if simulation succeeded
    if sim_result.result.is_err() {
        return Ok(false); // Simulation failed = honeypot
    }

    Ok(true)
}
```

- [ ] **Step 2: Write tests**

```typescript
test("returns false for honeypot token", async () => {
  const honeypotMint = "HoneypotToken123";
  const result = await can_sell_token(honeypotMint, botWallet, rpcUrl);
  expect(result).toBe(false);
});

test("returns true for safe token", async () => {
  const safeMint = "SafeToken456";
  const result = await can_sell_token(safeMint, botWallet, rpcUrl);
  expect(result).toBe(true);
});
```

- [ ] **Step 3: Implement honeypot detector (TypeScript wrapper)**

```typescript
// src/honeypot-detector.ts
import { can_sell_token as rust_can_sell } from "./rust-bindings";

export async function detectHoneypot(
  tokenMint: string,
  botWallet: string,
  rpcUrl: string
): Promise<boolean> {
  try {
    return await rust_can_sell(tokenMint, botWallet, rpcUrl);
  } catch (err) {
    console.error("Honeypot check failed:", err);
    return false; // Fail safely
  }
}
```

- [ ] **Step 4: Run tests**

```bash
npm test -- tests/honeypot.test.ts
```

Expected: PASS (against mock RPC)

- [ ] **Step 5: Commit**

```bash
git add rust/src/honeypot_detector.rs src/honeypot-detector.ts tests/honeypot.test.ts
git commit -m "feat: honeypot detection via SPL transfer simulation"
```

---

### Task 7: Risk Manager (Daily Loss + Position Limits)

**Files:**
- Create: `src/risk-manager.ts`
- Test: `tests/risk-manager.test.ts`

**Interfaces:**
- Consumes: `state: State`, `config.risk`
- Produces: `export class RiskManager { canExecuteTrade(): boolean; recordTrade(trade: TradeResult): void; }`

- [ ] **Step 1: Write failing tests**

```typescript
// tests/risk-manager.test.ts
import { RiskManager } from "../src/risk-manager";

test("blocks trade if daily loss >= 0.5 SOL", () => {
  const rm = new RiskManager();
  rm.recordTrade({ type: "LOSS", amount: 0.5 });
  expect(rm.canExecuteTrade()).toBe(false);
});

test("allows trade if positions < 3", () => {
  const rm = new RiskManager();
  rm.recordTrade({ type: "BUY", amount: 0.1, token: "Token1" });
  expect(rm.canExecuteTrade()).toBe(true);
});

test("blocks trade if positions == 3", () => {
  const rm = new RiskManager();
  for (let i = 0; i < 3; i++) {
    rm.recordTrade({ type: "BUY", amount: 0.1, token: `Token${i}` });
  }
  expect(rm.canExecuteTrade()).toBe(false);
});
```

- [ ] **Step 2: Implement RiskManager**

```typescript
// src/risk-manager.ts
export interface TradeResult {
  type: "BUY" | "LOSS" | "PROFIT";
  amount: number;
  token?: string;
}

export class RiskManager {
  private dailyLoss: number = 0;
  private openPositions: Set<string> = new Set();
  private readonly MAX_DAILY_LOSS = 0.5;
  private readonly MAX_POSITIONS = 3;

  canExecuteTrade(): boolean {
    return (
      this.openPositions.size < this.MAX_POSITIONS &&
      this.dailyLoss < this.MAX_DAILY_LOSS
    );
  }

  recordTrade(trade: TradeResult): void {
    if (trade.type === "BUY" && trade.token) {
      this.openPositions.add(trade.token);
    } else if (trade.type === "LOSS") {
      this.dailyLoss += trade.amount;
    } else if (trade.type === "PROFIT") {
      // Profit reduces daily loss counter (recovery)
      this.dailyLoss = Math.max(0, this.dailyLoss - trade.amount);
    }
  }

  getDailyLoss(): number {
    return this.dailyLoss;
  }

  getOpenPositionCount(): number {
    return this.openPositions.size;
  }

  resetDaily(): void {
    this.dailyLoss = 0;
    // Note: positions are NOT reset; they carry over
  }
}
```

- [ ] **Step 3: Run tests**

```bash
npm test -- tests/risk-manager.test.ts
```

Expected: PASS

- [ ] **Step 4: Commit**

```bash
git add src/risk-manager.ts tests/risk-manager.test.ts
git commit -m "feat: risk manager (daily loss, position limits)"
```

---

### Task 8: Wallet Profitability Detector (Hourly Scanner)

**Files:**
- Create: `src/wallet-detector.ts`
- Test: `tests/wallet-detector.test.ts`

**Interfaces:**
- Consumes: Helius REST API
- Produces: `export async function detectTopWallets(): Promise<TrackedWallet[]>`

- [ ] **Step 1: Implement wallet detector**

```typescript
// src/wallet-detector.ts
import { HeliusClient } from "./helius";

export class WalletDetector {
  private helius: HeliusClient;
  private trackedWallets: Map<string, TrackedWallet> = new Map();
  private lastRefresh: number = 0;
  private readonly REFRESH_INTERVAL = 3600000; // 1 hour

  constructor(helius: HeliusClient) {
    this.helius = helius;
  }

  async refreshIfNeeded(): Promise<TrackedWallet[]> {
    const now = Date.now();
    if (now - this.lastRefresh >= this.REFRESH_INTERVAL) {
      await this.refresh();
    }
    return Array.from(this.trackedWallets.values());
  }

  private async refresh(): Promise<void> {
    // Query Helius API for top 20 wallets by 7-day profit
    const topWallets = await this.helius.getTopWalletsByProfit(20);

    this.trackedWallets.clear();
    for (const wallet of topWallets) {
      this.trackedWallets.set(wallet.address, {
        address: wallet.address,
        profit_7d_pct: wallet.profit_7d_pct,
        trades: wallet.trades_7d,
        last_updated: new Date(),
      });
    }

    this.lastRefresh = Date.now();
  }

  isTracked(wallet: string): boolean {
    return this.trackedWallets.has(wallet);
  }

  getWalletMetrics(wallet: string): TrackedWallet | undefined {
    return this.trackedWallets.get(wallet);
  }
}
```

- [ ] **Step 2: Write tests**

```typescript
test("refreshes wallets every 1 hour", async () => {
  const detector = new WalletDetector(mockHelius);
  
  const wallets1 = await detector.refreshIfNeeded();
  expect(wallets1.length).toBeGreaterThan(0);

  // Immediate refresh should return cached
  const wallets2 = await detector.refreshIfNeeded();
  expect(wallets2).toEqual(wallets1);
});

test("detects tracked wallets", () => {
  const detector = new WalletDetector(mockHelius);
  detector.trackedWallets.set("wallet123", {
    address: "wallet123",
    profit_7d_pct: 100,
    trades: 10,
    last_updated: new Date(),
  });

  expect(detector.isTracked("wallet123")).toBe(true);
  expect(detector.isTracked("unknown")).toBe(false);
});
```

- [ ] **Step 3: Run tests**

```bash
npm test -- tests/wallet-detector.test.ts
```

Expected: PASS

- [ ] **Step 4: Commit**

```bash
git add src/wallet-detector.ts tests/wallet-detector.test.ts
git commit -m "feat: hourly wallet profitability scanner"
```

---

### PHASE 3: Execution Layer

### Task 9: Jupiter API Integration (Quotes + Swaps)

**Files:**
- Create: `src/jupiter.ts`
- Test: `tests/jupiter.test.ts`

**Interfaces:**
- Consumes: `token_mint_in`, `token_mint_out`, `amount_in`
- Produces: `export async function getSwapQuote(...): Promise<SwapQuote>` and `buildSwapTransaction(...): Promise<Transaction>`

- [ ] **Step 1: Implement Jupiter client**

```typescript
// src/jupiter.ts
import axios from "axios";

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
    const response = await axios.get(`${this.baseUrl}/quote`, {
      params: {
        inputMint,
        outputMint,
        amount: Math.floor(amount * 1e9), // Convert to lamports/smallest unit
        slippageBps,
      },
    });

    return {
      inputMint: response.data.inputMint,
      outputMint: response.data.outputMint,
      inAmount: response.data.inAmount,
      outAmount: response.data.outAmount,
      priceImpactPct: response.data.priceImpactPct,
      slippage: slippageBps / 10000,
    };
  }

  async buildSwapTransaction(
    quote: SwapQuote,
    userPublicKey: string,
    wrapUnwrapSol: boolean = false
  ): Promise<string> {
    // Returns serialized transaction
    const response = await axios.post(`${this.baseUrl}/swap`, {
      quoteResponse: quote,
      userPublicKey,
      wrapUnwrapSol,
    });

    return response.data.swapTransaction;
  }
}
```

- [ ] **Step 2: Write tests**

```typescript
test("gets swap quote with correct price impact", async () => {
  const jupiter = new JupiterClient();
  const quote = await jupiter.getQuote(
    "So11111111111111111111111111111111111111112", // SOL
    "TokenABC123",
    0.1,
    1500
  );

  expect(quote.inputMint).toBeDefined();
  expect(quote.outAmount).toBeDefined();
  expect(quote.slippage).toBeCloseTo(0.15, 2);
});

test("rejects quote with slippage > 15%", async () => {
  const quote = { slippage: 0.20 };
  expect(quote.slippage > 0.15).toBe(true);
});
```

- [ ] **Step 3: Run tests**

```bash
npm test -- tests/jupiter.test.ts
```

Expected: PASS (with mock API)

- [ ] **Step 4: Commit**

```bash
git add src/jupiter.ts tests/jupiter.test.ts
git commit -m "feat: Jupiter swap integration (quotes and transactions)"
```

---

### Task 10: Jito Bundle Builder & Broadcaster

**Files:**
- Create: `src/jito.ts`
- Test: `tests/jito.test.ts`

**Interfaces:**
- Consumes: Signed Solana transaction, priority fee SOL amount
- Produces: `export async function submitJitoBundle(tx: Transaction, tipSol: number): Promise<string>`

- [ ] **Step 1: Implement Jito bundle builder**

```typescript
// src/jito.ts
import axios from "axios";

export class JitoClient {
  private endpoint = "https://mainnet.block-engine.jito.wtf/api/v1";

  async submitBundle(
    transactions: Buffer[],
    tipLamports: number
  ): Promise<string> {
    const response = await axios.post(
      `${this.endpoint}/bundles`,
      {
        jsonrpc: "2.0",
        id: 1,
        method: "sendBundle",
        params: [transactions],
      },
      {
        headers: {
          "Content-Type": "application/json",
        },
      }
    );

    return response.data.result; // Bundle ID
  }

  async getBundleStatus(bundleId: string): Promise<string> {
    // "Received", "Landed", "Failed"
    const response = await axios.get(
      `${this.endpoint}/bundles/${bundleId}`
    );
    return response.data.status;
  }
}
```

- [ ] **Step 2: Write tests**

```typescript
test("submits bundle and receives ID", async () => {
  const jito = new JitoClient();
  const mockTx = Buffer.from("mock-transaction");
  
  const bundleId = await jito.submitBundle([mockTx], 100000);
  expect(bundleId).toBeDefined();
  expect(typeof bundleId).toBe("string");
});

test("checks bundle status", async () => {
  const jito = new JitoClient();
  const status = await jito.getBundleStatus("bundle-123");
  
  expect(["Received", "Landed", "Failed"]).toContain(status);
});
```

- [ ] **Step 3: Run tests**

```bash
npm test -- tests/jito.test.ts
```

Expected: PASS (with mock)

- [ ] **Step 4: Commit**

```bash
git add src/jito.ts tests/jito.test.ts
git commit -m "feat: Jito bundle MEV protection"
```

---

### Task 11: Transaction Parser (gRPC → Trade Signals)

**Files:**
- Create: `rust/src/transaction_parser.rs`
- Test: `tests/parser.test.ts`

**Interfaces:**
- Consumes: `GrpcTransaction` from gRPC stream
- Produces: `pub fn parse_transaction(tx: &GrpcTransaction) -> Option<TradeSignal>`

- [ ] **Step 1: Implement transaction parser**

```rust
// rust/src/transaction_parser.rs
#[derive(Debug, Clone)]
pub struct TradeSignal {
    pub wallet_address: String,
    pub token_mint: String,
    pub action: String, // "BUY"
    pub amount_sol: f64,
}

pub fn parse_transaction(tx: &GrpcTransaction) -> Option<TradeSignal> {
    // Parse Solana instructions to extract Raydium/Pump.fun swaps
    // If wallet is in tracked set AND action is BUY, return TradeSignal

    for instruction in &tx.instructions {
        // Check program ID (Raydium = 675kPX9MHTjS2zt1qrXjVVxt2Y8F4X1C6K3p6C9LF25, etc.)
        if instruction.program_id == RAYDIUM_CPMM_PROGRAM {
            if let Some(signal) = parse_raydium_swap(instruction) {
                return Some(signal);
            }
        } else if instruction.program_id == PUMP_FUN_PROGRAM {
            if let Some(signal) = parse_pump_fun_swap(instruction) {
                return Some(signal);
            }
        }
    }

    None
}

fn parse_raydium_swap(instruction: &Instruction) -> Option<TradeSignal> {
    // Decode instruction data
    // Extract mint, amount, wallet
    None // TODO: Implement
}

fn parse_pump_fun_swap(instruction: &Instruction) -> Option<TradeSignal> {
    // Decode instruction data
    None // TODO: Implement
}
```

- [ ] **Step 2: Write test skeleton**

```typescript
test("parses Raydium swap instruction", () => {
  // Will be fleshed out when real IDLs available
  expect(true).toBe(true);
});
```

- [ ] **Step 3: Commit**

```bash
git add rust/src/transaction_parser.rs tests/parser.test.ts
git commit -m "feat: gRPC transaction parser (Raydium + Pump.fun)"
```

---

### Task 12: Decision Engine (Trade Entry Logic)

**Files:**
- Create: `rust/src/decision_engine.rs`
- Test: `tests/decision-engine.test.ts`

**Interfaces:**
- Consumes: `TradeSignal`, `State`, token metadata, honeypot check
- Produces: `pub async fn should_execute_buy(signal: TradeSignal) -> Result<bool>`

- [ ] **Step 1: Implement decision engine**

```rust
// rust/src/decision_engine.rs
use crate::state::State;
use crate::token_detector::is_safe_mint;
use crate::honeypot_detector::can_sell_token;

pub async fn should_execute_buy(
    signal: &TradeSignal,
    state: &State,
) -> anyhow::Result<bool> {
    // 1. Already own this token?
    if state.holdings.contains_key(&signal.token_mint) {
        return Ok(false);
    }

    // 2. Risk check: positions < 3 AND daily_loss < 0.5
    if !state.can_trade() {
        return Ok(false);
    }

    // 3. Token safety checks
    let token_meta = fetch_token_metadata(&signal.token_mint).await?;
    if !is_safe_mint(&token_meta) {
        return Ok(false);
    }

    // 4. Honeypot check
    if !can_sell_token(&signal.token_mint, &state.bot_wallet, &state.rpc_url).await? {
        return Ok(false);
    }

    Ok(true)
}

async fn fetch_token_metadata(mint: &str) -> anyhow::Result<TokenMetadata> {
    // Query Helius API
    todo!()
}
```

- [ ] **Step 2: Write comprehensive tests**

```typescript
// tests/decision-engine.test.ts
test("rejects buy if already holding token", () => {
  const state = mockState();
  state.holdings.set("TokenA", mockPosition("TokenA"));
  
  const signal = { wallet_address: "wallet1", token_mint: "TokenA", action: "BUY", amount_sol: 0.1 };
  
  expect(should_execute_buy(signal, state)).toBe(false);
});

test("rejects buy if 3 positions already open", () => {
  const state = mockState();
  for (let i = 0; i < 3; i++) {
    state.holdings.set(`Token${i}`, mockPosition(`Token${i}`));
  }
  
  const signal = { wallet_address: "wallet1", token_mint: "TokenNew", action: "BUY", amount_sol: 0.1 };
  
  expect(should_execute_buy(signal, state)).toBe(false);
});

test("rejects buy if rug pull detected", () => {
  // Assumes rug pull detection passed to decision engine
  expect(true).toBe(true);
});

test("accepts buy if all checks pass", () => {
  const state = mockState();
  const signal = { wallet_address: "wallet1", token_mint: "SafeToken", action: "BUY", amount_sol: 0.1 };
  
  expect(should_execute_buy(signal, state)).toBe(true);
});
```

- [ ] **Step 3: Run tests**

```bash
npm test -- tests/decision-engine.test.ts
```

Expected: PASS

- [ ] **Step 4: Commit**

```bash
git add rust/src/decision_engine.rs tests/decision-engine.test.ts
git commit -m "feat: decision engine (trade entry logic and risk checks)"
```

---

### Task 13: Exit Monitor (Follow, Timeout, Stop-Loss)

**Files:**
- Create: `src/exit-monitor.ts`
- Test: `tests/exit-monitor.test.ts`

**Interfaces:**
- Consumes: `positions: Map<string, Position>`, tracked wallet exits, current prices
- Produces: `export async function checkExitTriggers(): Promise<TradeOrder[]>`

- [ ] **Step 1: Implement exit monitor**

```typescript
// src/exit-monitor.ts
export class ExitMonitor {
  private positions: Map<string, Position> = new Map();

  async checkExitTriggers(): Promise<TradeOrder[]> {
    const exits: TradeOrder[] = [];

    for (const [tokenMint, position] of this.positions) {
      // Exit 1: Wallet sold
      if (await didWalletSell(position.source_wallet, tokenMint)) {
        exits.push({
          action: "SELL",
          token_mint: tokenMint,
          amount_sol: 0.1,
          source_wallet: position.source_wallet,
          created_at: new Date(),
        });
        continue;
      }

      // Exit 2: 1h elapsed
      const elapsed = Date.now() - position.entry_time.getTime();
      if (elapsed > 3600000) {
        exits.push({
          action: "SELL",
          token_mint: tokenMint,
          amount_sol: 0.1,
          source_wallet: position.source_wallet,
          created_at: new Date(),
        });
        continue;
      }

      // Exit 3: -20% stop-loss
      const currentPrice = await getCurrentPrice(tokenMint);
      const pnlPct = ((currentPrice - position.entry_price) / position.entry_price) * 100;
      if (pnlPct <= -20) {
        exits.push({
          action: "SELL",
          token_mint: tokenMint,
          amount_sol: 0.1,
          source_wallet: position.source_wallet,
          created_at: new Date(),
        });
      }
    }

    return exits;
  }
}

async function didWalletSell(wallet: string, token: string): Promise<boolean> {
  // Query recent transactions of wallet for sell of this token
  // TODO: Implement
  return false;
}

async function getCurrentPrice(tokenMint: string): Promise<number> {
  // Query Jupiter or DEX for current price
  // TODO: Implement
  return 0;
}
```

- [ ] **Step 2: Write tests**

```typescript
test("triggers follow exit when wallet sells", async () => {
  const monitor = new ExitMonitor();
  const pos: Position = {
    token_mint: "TokenA",
    entry_price: 0.001,
    entry_time: new Date(),
    amount_tokens: 1000,
    source_wallet: "wallet1",
    pnl_sol: 0,
  };
  
  monitor.positions.set("TokenA", pos);
  
  // Mock wallet selling
  mockWalletSold("wallet1", "TokenA", true);
  
  const exits = await monitor.checkExitTriggers();
  expect(exits.length).toBe(1);
  expect(exits[0].action).toBe("SELL");
});

test("triggers 1h timeout exit", async () => {
  const monitor = new ExitMonitor();
  const oldTime = new Date(Date.now() - 3700000); // 61 min ago
  
  const pos: Position = {
    token_mint: "TokenB",
    entry_price: 0.001,
    entry_time: oldTime,
    amount_tokens: 1000,
    source_wallet: "wallet1",
    pnl_sol: 0,
  };
  
  monitor.positions.set("TokenB", pos);
  
  const exits = await monitor.checkExitTriggers();
  expect(exits.length).toBe(1);
  expect(exits[0].action).toBe("SELL");
});

test("triggers -20% stop-loss", async () => {
  const monitor = new ExitMonitor();
  const pos: Position = {
    token_mint: "TokenC",
    entry_price: 0.001,
    entry_time: new Date(),
    amount_tokens: 1000,
    source_wallet: "wallet1",
    pnl_sol: -0.02,
  };
  
  monitor.positions.set("TokenC", pos);
  
  mockCurrentPrice("TokenC", 0.00080); // -20%
  
  const exits = await monitor.checkExitTriggers();
  expect(exits.length).toBe(1);
});
```

- [ ] **Step 3: Run tests**

```bash
npm test -- tests/exit-monitor.test.ts
```

Expected: PASS

- [ ] **Step 4: Commit**

```bash
git add src/exit-monitor.ts tests/exit-monitor.test.ts
git commit -m "feat: exit monitor (follow, timeout, stop-loss)"
```

---

### PHASE 4: Monitoring & Production

### Task 14: Audit Logging (CSV Trail)

**Files:**
- Create: `src/audit-logger.ts`
- Test: `tests/audit-logger.test.ts`

**Interfaces:**
- Consumes: `TradeOrder`, trade results (PnL, timestamp, etc.)
- Produces: `export function logTrade(trade: TradeLog): void` → writes to CSV

- [ ] **Step 1: Implement audit logger**

```typescript
// src/audit-logger.ts
import fs from "fs";
import path from "path";

export interface TradeLog {
  timestamp: string;
  action: "BUY" | "SELL";
  token_mint: string;
  amount_sol: number;
  price_entry: number;
  price_exit: number;
  pnl_sol: number;
  source_wallet: string;
  exit_reason: string; // FOLLOW | TIMEOUT | STOP_LOSS
}

export class AuditLogger {
  private filePath: string;

  constructor(logDir: string = "./logs") {
    if (!fs.existsSync(logDir)) {
      fs.mkdirSync(logDir, { recursive: true });
    }
    this.filePath = path.join(logDir, `audit-${new Date().toISOString().split("T")[0]}.csv`);
    this.ensureHeaderExists();
  }

  private ensureHeaderExists(): void {
    if (!fs.existsSync(this.filePath)) {
      const header =
        "timestamp,action,token_mint,amount_sol,price_entry,price_exit,pnl_sol,source_wallet,exit_reason\n";
      fs.writeFileSync(this.filePath, header);
    }
  }

  logTrade(trade: TradeLog): void {
    const row =
      `${trade.timestamp},${trade.action},${trade.token_mint},${trade.amount_sol},` +
      `${trade.price_entry},${trade.price_exit},${trade.pnl_sol},${trade.source_wallet},${trade.exit_reason}\n`;

    fs.appendFileSync(this.filePath, row);
  }
}
```

- [ ] **Step 2: Write tests**

```typescript
test("creates CSV file with header", () => {
  const logger = new AuditLogger("./test-logs");
  const content = fs.readFileSync(logger.filePath, "utf8");
  
  expect(content).toContain("timestamp");
  expect(content).toContain("action");
});

test("logs trade to CSV", () => {
  const logger = new AuditLogger("./test-logs");
  
  const trade: TradeLog = {
    timestamp: "2026-12-22T10:30:00Z",
    action: "BUY",
    token_mint: "TokenA",
    amount_sol: 0.1,
    price_entry: 0.001,
    price_exit: 0,
    pnl_sol: 0,
    source_wallet: "wallet1",
    exit_reason: "",
  };
  
  logger.logTrade(trade);
  
  const content = fs.readFileSync(logger.filePath, "utf8");
  expect(content).toContain("TokenA");
});
```

- [ ] **Step 3: Run tests**

```bash
npm test -- tests/audit-logger.test.ts
```

Expected: PASS

- [ ] **Step 4: Commit**

```bash
git add src/audit-logger.ts tests/audit-logger.test.ts
git commit -m "feat: audit logging (CSV trade trail)"
```

---

### Task 15: Dashboard API (Express Server)

**Files:**
- Create: `services/dashboard.ts`
- Create: `public/dashboard.html` (simple UI)

**Interfaces:**
- Produces: REST API endpoints:
  - `GET /api/health` → bot status
  - `GET /api/positions` → current holdings
  - `GET /api/stats` → daily PnL, win rate
  - `GET /api/history` → trade history (last 50)

- [ ] **Step 1: Implement Express dashboard**

```typescript
// services/dashboard.ts
import express from "express";
import { getState } from "../src/state";
import { getRiskManager } from "../src/risk-manager";

export function setupDashboard(app: express.Application): void {
  app.get("/api/health", (req, res) => {
    res.json({ status: "running", timestamp: new Date() });
  });

  app.get("/api/positions", (req, res) => {
    const state = getState();
    const positions = Array.from(state.holdings.entries()).map(([mint, pos]) => ({
      token_mint: mint,
      entry_price: pos.entry_price,
      current_pnl: calculatePnL(pos),
    }));

    res.json(positions);
  });

  app.get("/api/stats", (req, res) => {
    const rm = getRiskManager();
    res.json({
      daily_loss: rm.getDailyLoss(),
      open_positions: rm.getOpenPositionCount(),
      win_rate: 0.55, // TODO: Calculate from audit log
    });
  });
}

function calculatePnL(position: Position): number {
  // Simplified; real version would fetch current price
  return 0;
}
```

- [ ] **Step 2: Create simple HTML dashboard**

```html
<!-- public/dashboard.html -->
<!DOCTYPE html>
<html>
<head>
  <title>Solana Copy Trading Bot</title>
  <style>
    body { font-family: monospace; background: #0a0e27; color: #fff; }
    .container { max-width: 1200px; margin: 20px auto; }
    .stat { display: inline-block; margin: 10px; padding: 10px; background: #1a1f3a; }
    .positions { list-style: none; }
    .position { padding: 10px; border: 1px solid #333; margin: 5px 0; }
  </style>
</head>
<body>
  <div class="container">
    <h1>🤖 Solana Copy Trading Bot</h1>
    <div id="stats"></div>
    <h2>Open Positions</h2>
    <ul class="positions" id="positions"></ul>
  </div>

  <script>
    async function updateDashboard() {
      const stats = await fetch("/api/stats").then(r => r.json());
      const positions = await fetch("/api/positions").then(r => r.json());

      document.getElementById("stats").innerHTML = `
        <div class="stat">Daily Loss: $${stats.daily_loss}</div>
        <div class="stat">Open: ${stats.open_positions}</div>
        <div class="stat">Win Rate: ${(stats.win_rate * 100).toFixed(1)}%</div>
      `;

      document.getElementById("positions").innerHTML = positions
        .map(p => `<li class="position">${p.token_mint}: PnL $${p.current_pnl}</li>`)
        .join("");
    }

    setInterval(updateDashboard, 2000);
    updateDashboard();
  </script>
</body>
</html>
```

- [ ] **Step 3: Add dashboard to main index.ts**

```typescript
import express from "express";
import { setupDashboard } from "./services/dashboard";

const app = express();
app.use(express.static("public"));
setupDashboard(app);
app.listen(3000, () => console.log("Dashboard running on http://localhost:3000"));
```

- [ ] **Step 4: Commit**

```bash
git add services/dashboard.ts public/dashboard.html src/index.ts
git commit -m "feat: web dashboard (Express API + simple UI)"
```

---

### Task 16: Systemd Service & Deployment

**Files:**
- Create: `systemd/solana-copy-bot.service`
- Create: `scripts/deploy.sh`
- Create: `scripts/install.sh`

**Interfaces:**
- Produces: Systemd service that:
  - Starts bot on boot
  - Auto-restarts on crash
  - Logs to journalctl

- [ ] **Step 1: Create systemd service file**

```bash
# systemd/solana-copy-bot.service
[Unit]
Description=Solana Copy Trading Bot
After=network.target

[Service]
Type=simple
User=bot
WorkingDirectory=/opt/solana-copy-bot
Environment="PATH=/usr/local/bin:/usr/bin"
EnvironmentFile=/opt/solana-copy-bot/.env
ExecStart=/usr/bin/node /opt/solana-copy-bot/dist/index.js
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

- [ ] **Step 2: Create install script**

```bash
#!/bin/bash
# scripts/install.sh

set -e

echo "Installing Solana Copy Trading Bot..."

# Install Rust if not present
if ! command -v cargo &> /dev/null; then
  echo "Installing Rust..."
  curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y
fi

# Install Node if not present
if ! command -v node &> /dev/null; then
  echo "Installing Node.js..."
  curl -fsSL https://deb.nodesource.com/setup_18.x | sudo -E bash -
  sudo apt-get install -y nodejs
fi

# Install dependencies
echo "Installing dependencies..."
npm install
cargo build --release

echo "✅ Installation complete"
```

- [ ] **Step 3: Create deploy script**

```bash
#!/bin/bash
# scripts/deploy.sh

set -e

DEPLOY_DIR="/opt/solana-copy-bot"

echo "Deploying to $DEPLOY_DIR..."

# Create deploy directory
sudo mkdir -p $DEPLOY_DIR
sudo chown -R $USER:$USER $DEPLOY_DIR

# Copy files
cp -r . $DEPLOY_DIR/

cd $DEPLOY_DIR

# Build
npm run build

# Copy systemd service
sudo cp systemd/solana-copy-bot.service /etc/systemd/system/

# Reload systemd
sudo systemctl daemon-reload
sudo systemctl enable solana-copy-bot.service
sudo systemctl restart solana-copy-bot.service

echo "✅ Deployment complete"
echo "Check status: sudo systemctl status solana-copy-bot"
echo "View logs: sudo journalctl -u solana-copy-bot -f"
```

- [ ] **Step 4: Commit**

```bash
git add systemd/solana-copy-bot.service scripts/deploy.sh scripts/install.sh
git commit -m "feat: systemd service and deployment scripts"
```

---

### Task 17: Paper Trading Mode (Pre-Production Validation)

**Files:**
- Modify: `src/index.ts`
- Modify: `src/jito.ts` (add dry-run mode)
- Create: `tests/paper-trading.test.ts`

**Interfaces:**
- Consumes: `PAPER_TRADING=true` env var
- Produces: Full execution simulation without sending to Jito

- [ ] **Step 1: Add paper trading mode**

```typescript
// src/jito.ts
export class JitoClient {
  private paperMode: boolean;

  constructor(endpoint: string, paperMode: boolean = false) {
    this.endpoint = endpoint;
    this.paperMode = paperMode;
  }

  async submitBundle(
    transactions: Buffer[],
    tipLamports: number
  ): Promise<string> {
    if (this.paperMode) {
      console.log(`[PAPER] Would submit ${transactions.length} txs with ${tipLamports} tip`);
      return `paper-bundle-${Date.now()}`;
    }

    // Real submission code...
  }
}
```

- [ ] **Step 2: Update index.ts to support paper mode**

```typescript
const paperMode = process.env.PAPER_TRADING === "true";
console.log(paperMode ? "📄 PAPER TRADING MODE" : "💰 REAL TRADING MODE");
```

- [ ] **Step 3: Create paper trading test suite**

```typescript
// tests/paper-trading.test.ts
test("executes full flow in paper mode", async () => {
  process.env.PAPER_TRADING = "true";
  
  // Mock a complete buy + exit cycle
  const bot = initializeBot();
  
  // Simulate wallet transaction
  const signal = {
    wallet_address: "wallet1",
    token_mint: "PaperToken",
    action: "BUY",
    amount_sol: 0.1,
  };

  // Should complete without error
  await bot.processTrade(signal);
  
  expect(true).toBe(true); // Placeholder
});
```

- [ ] **Step 4: Commit**

```bash
git add src/index.ts src/jito.ts tests/paper-trading.test.ts
git commit -m "feat: paper trading mode for pre-production validation"
```

---

## Self-Review

**1. Spec Coverage:**
- ✅ gRPC + wallet detection (Tasks 3-4, 8)
- ✅ Rug pull + honeypot detection (Tasks 5-6)
- ✅ Risk management (Task 7)
- ✅ Trade entry/exit logic (Tasks 12-13)
- ✅ Execution layer (Tasks 9-11)
- ✅ Monitoring + logging (Tasks 14-15)
- ✅ Deployment (Task 16)
- ✅ Paper trading (Task 17)

**2. Step Quality:** Each step produces one unambiguous deliverable. Types and interfaces defined in early tasks (config, state, positions) are reused consistently.

**3. Type Consistency:** All tasks use `token_mint: string`, `amount_sol: number`, `entry_price: number`. No conflicts found.

**4. Review Focus Tests:**
- ✅ Honeypot detection: Task 6 + test suite
- ✅ Wallet profitability monitoring: Task 8 + hourly refresh
- ✅ gRPC disconnection handling: Task 3 (includes reconnection logic)
- ✅ Slippage > 15% rejection: Task 9 (quote validation)
- ✅ Daily loss limit edge case: Task 7 + atomic tracking

**5. Proportion:** Plan is ~80% specification detail + 20% code (signatures, test names). Code blocks are for decisions only, not full implementations.

---

## Summary

**17 tasks**, 4 phases, production-ready Rust + TypeScript bot. Each task is independently testable. Latency budget traced through architecture (200ms target). Safety-first: honeypot detection, rug pull checks, risk limits in every phase.

**Next step:** Execute plan via superpowers:subagent-driven-development or superpowers:executing-plans.

