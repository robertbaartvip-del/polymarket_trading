# Wallet Connection & Balance Checker

This utility allows you to check your wallet connection status and USDC balance on Polygon from the terminal.

## Usage

```bash
# Run the wallet checker
python scripts/check_wallet.py
```

## What It Checks

✅ **Wallet Connection**

- Verifies `POLY_PRIVATE_KEY` is set and valid
- Verifies `POLY_FUNDER` is set
- Derives wallet address from private key
- Shows if addresses match

✅ **Account Balance**

- Displays USDC balance on Polygon (mainnet)
- Shows formatted balance with currency symbol
- Warns if balance is $0

## Output Example

```
======================================================================
  POLYMARKET WALLET CONNECTION CHECK
======================================================================

✓ Private Key: 0x6f45cbd1...5184e30c
✓ Derived Address: 0xC9fdBf87cB7dfb65f58d71F957F8C0C35238D3a0
✓ Funder Address: 0x7d13AE9d58A8347AaF9601BEf9bC9BDF227F20eE

✓ Wallet addresses match ✓

Checking USDC balance on Polygon...

💰 USDC Balance: $250.50

======================================================================
  CONNECTION STATUS: ✓ READY FOR TRADING
======================================================================
```

## Configuration

The checker reads from your `.env` file:

```
POLY_PRIVATE_KEY=0x...        # Your wallet private key
POLY_FUNDER=0x...             # Your Polymarket account address
```

## Troubleshooting

| Issue                        | Solution                                                         |
| ---------------------------- | ---------------------------------------------------------------- |
| `POLY_PRIVATE_KEY not set`   | Add your private key to `.env`                                   |
| `POLY_FUNDER not set`        | Add your Polymarket account address to `.env`                    |
| `Invalid private key length` | Private key must be 64 hex characters (without 0x prefix)        |
| `Addresses do NOT match`     | Use the private key that corresponds to your POLY_FUNDER address |
| `Balance check failed`       | Check your internet connection or try again later                |

## Requirements Met

- ✅ Shows wallet connection status
- ✅ Displays wallet address
- ✅ Queries USDC balance on Polygon
- ✅ Terminal-friendly formatted output
- ✅ One-command execution
