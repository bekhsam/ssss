#[derive(Debug, Clone)]
pub struct ParsedTx {
    pub mint: String,
    pub buyer: String,
    pub amount_tokens: f64,
    pub price_sol: f64,
}

pub fn parse_transaction(tx_data: &[u8]) -> Result<ParsedTx, String> {
    if tx_data.is_empty() {
        return Err("Empty transaction data".to_string());
    }

    Err("Not yet implemented".to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parser_rejects_empty_tx() {
        let result = parse_transaction(&[]);
        assert!(result.is_err());
    }
}
