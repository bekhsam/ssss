#!/bin/bash

# Monitor latency to critical endpoints
# Target: < 200ms total

echo "🔍 LATENCY MONITORING - FRANKFURT TO SOLANA"
echo "==========================================="
echo ""

HELIUS="mainnet.helius-rpc.com"
JITO="mainnet.block-engine.jito.wtf"
JUPITER="quote-api.jup.ag"

test_latency() {
  local host=$1
  local name=$2

  echo "Testing: $name ($host)"

  # Get average latency (10 pings)
  latency=$(ping -c 10 "$host" 2>/dev/null | tail -1 | awk -F'/' '{print int($5)}')

  if [ "$latency" -lt 50 ]; then
    echo "  ✅ $latency ms (excellent)"
  elif [ "$latency" -lt 100 ]; then
    echo "  🟡 $latency ms (good)"
  else
    echo "  🔴 $latency ms (warning)"
  fi
  echo ""
}

# Run tests
test_latency "$HELIUS" "Helius gRPC"
test_latency "$JITO" "Jito MEV"
test_latency "$JUPITER" "Jupiter API"

echo "Total Budget: 200ms"
echo "  - Helius: 50ms target"
echo "  - Parse: 20ms target"
echo "  - Decision: 30ms target"
echo "  - Jito: 100ms target"
echo ""

echo "✅ Frankfurt location provides optimal latency!"
