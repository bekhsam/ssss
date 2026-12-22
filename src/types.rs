use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Position {
    pub token_mint: String,
    pub entry_price: f64,
    pub entry_time: i64,
    pub amount_tokens: f64,
    pub source_wallet: String,
    pub pnl_sol: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TradeOrder {
    pub action: String,
    pub token_mint: String,
    pub amount_sol: f64,
    pub source_wallet: String,
    pub created_at: i64,
}

#[derive(Debug, Clone)]
pub struct TokenMetadata {
    pub mint: String,
    pub mint_authority: Option<String>,
    pub freeze_authority: Option<String>,
    pub extensions: Vec<String>,
}
