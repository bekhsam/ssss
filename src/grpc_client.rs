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

    pub fn endpoint(&self) -> &str {
        &self.endpoint
    }

    pub fn timeout(&self) -> Duration {
        self.timeout
    }
}
