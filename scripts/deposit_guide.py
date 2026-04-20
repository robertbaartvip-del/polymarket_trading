#!/usr/bin/env python3
"""
Guide to deposit USDC into Polymarket
Shows you the easiest way to get your $4.99 USDC into trading
"""

print("\n" + "="*70)
print("  DEPOSIT USDC INTO POLYMARKET TRADING")
print("="*70 + "\n")

print("Your wallet has: $4.99 USDC (verified on Polygonscan)")
print("Trading balance: $0.00 (not yet deposited)\n")

print("OPTIONS TO DEPOSIT:\n")

print("1️⃣  USE POLYMARKET WEB UI (Easiest)")
print("   ✓ Go to: https://polymarket.com/")
print("   ✓ Click: 'Deposit' in top-right")
print("   ✓ Select: 'Polygon USDC' → 'Deposit'")
print("   ✓ Amount: 4.99 USDC")
print("   ✓ Confirm transaction")
print("   ✓ Wait for confirmation (~1 min)\n")

print("   Your balance will then show in:")
print("   → python scripts/check_wallet.py\n")

print("2️⃣  MANUAL APPROVAL + CLOB DEPOSIT")
print("   (More technical - use Option 1 first)\n")

print("="*70)
print("\n✓ RECOMMENDED: Use Polymarket's web interface (Option 1)")
print("  It's the simplest and safest way.\n")

print("After depositing, run:")
print("  python scripts/check_wallet.py\n")

print("You should see your $4.99 balance.\n")

print("Then start trading:")
print("  .\\scripts\\run_live.ps1\n")

print("="*70 + "\n")
